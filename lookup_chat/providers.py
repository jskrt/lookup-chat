# SPDX-License-Identifier: MIT
"""AI providers: presets, auto-detection, model lists and streaming chat requests.

Three kinds of backend:
  claude-code  the Claude Code CLI (`claude -p`), using the user's own login
  openai       any OpenAI-compatible Chat Completions API: OpenAI, Gemini, OpenRouter,
               Groq, Mistral, DeepSeek, xAI, and local servers (Ollama, LM Studio, llama.cpp)
  anthropic    the Anthropic Messages API with an API key

Messages are {"role": "user"|"assistant", "content": str, "images": [png bytes, ...]}
("images" optional, user messages only). Everything here is blocking; the UI calls
it from a worker thread.
"""
import base64
import json
import os
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from gi.repository import GLib

from . import VERSION, config

WORK_DIR = os.path.join(GLib.get_user_cache_dir(), "lookup-chat")
USER_AGENT = f"lookup-chat/{VERSION}"

SYSTEM_PROMPT = (
    "You power a quick 'Look Up' chat popup on a Linux desktop. The user selected some "
    "text or typed a question and wants a fast, clear explanation. Keep answers short "
    "(usually under ~150 words) unless they ask for more. Simple Markdown is fine: bold, "
    "italics, bullet or numbered lists, inline code and fenced code blocks; no headings "
    "or tables. If it's a term, define it and give context; if it's a question, answer "
    "it directly."
)

# id: (display name, type, base_url, API key env vars, local server?, preferred model substrings, key page)
PRESETS = {
    "claude-code": ("Claude Code", "claude-code", "", [], False, ["haiku"], "https://claude.com/claude-code"),
    "ollama": ("Ollama", "openai", "http://localhost:11434/v1", [], True, [], "https://ollama.com"),
    "lmstudio": ("LM Studio", "openai", "http://localhost:1234/v1", [], True, [], "https://lmstudio.ai"),
    "llamacpp": ("llama.cpp server", "openai", "http://localhost:8080/v1", [], True, [], ""),
    "openai": ("OpenAI", "openai", "https://api.openai.com/v1", ["OPENAI_API_KEY"], False,
               ["gpt-5-mini", "gpt-4.1-mini", "gpt-4o-mini", "mini"], "https://platform.openai.com/api-keys"),
    "anthropic": ("Anthropic API", "anthropic", "https://api.anthropic.com/v1", ["ANTHROPIC_API_KEY"], False,
                  ["haiku"], "https://console.anthropic.com/settings/keys"),
    "gemini": ("Google Gemini", "openai", "https://generativelanguage.googleapis.com/v1beta/openai",
               ["GEMINI_API_KEY", "GOOGLE_API_KEY"], False, ["flash-lite", "flash"],
               "https://aistudio.google.com/apikey"),
    "openrouter": ("OpenRouter", "openai", "https://openrouter.ai/api/v1", ["OPENROUTER_API_KEY"], False,
                   ["haiku", "flash", "mini"], "https://openrouter.ai/keys"),
    "groq": ("Groq", "openai", "https://api.groq.com/openai/v1", ["GROQ_API_KEY"], False,
             ["instant", "8b"], "https://console.groq.com/keys"),
    "mistral": ("Mistral", "openai", "https://api.mistral.ai/v1", ["MISTRAL_API_KEY"], False,
                ["mistral-small-latest", "small"], "https://console.mistral.ai/api-keys"),
    "deepseek": ("DeepSeek", "openai", "https://api.deepseek.com/v1", ["DEEPSEEK_API_KEY"], False,
                 ["deepseek-chat"], "https://platform.deepseek.com/api_keys"),
    "xai": ("xAI (Grok)", "openai", "https://api.x.ai/v1", ["XAI_API_KEY"], False,
            ["mini", "fast"], "https://console.x.ai"),
}
CLAUDE_CODE_MODELS = ["haiku", "sonnet", "opus"]
# Model ids that can't chat (embeddings, speech, images, moderation…).
NOT_CHAT = re.compile(r"embed|whisper|tts|dall-e|moderation|image|audio|realtime|transcri|"
                      r"rerank|search|computer-use|davinci|babbage|^omni-|guard|veo|imagen|lyria", re.I)
THINK_RE = re.compile(r"(?s)<think>.*?(</think>|$)")


class ProviderError(Exception):
    pass


class Cancelled(ProviderError):
    pass


def claude_path():
    return shutil.which("claude") or next(
        (p for p in [os.path.expanduser("~/.local/bin/claude"), os.path.expanduser("~/.claude/local/claude")]
         if os.access(p, os.X_OK)), None)


def strip_thinking(text, streaming=False):
    """Hide <think>…</think> blocks local reasoning models put in their answers (even unfinished).

    While streaming, also hold back a tag that has only partly arrived (e.g. "<thi")."""
    text = THINK_RE.sub("", text).lstrip()
    if streaming:
        for k in range(len("<think>") - 1, 0, -1):
            if text.endswith("<think>"[:k]):
                return text[:-k]
    return text


# ---- HTTP ------------------------------------------------------------------------

def _open(url, payload=None, headers=None, timeout=120):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET",
                                 headers={"User-Agent": USER_AGENT, "Content-Type": "application/json",
                                          **(headers or {})})
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        e.close()
        try:
            err = json.loads(body)
            err = err[0] if isinstance(err, list) else err
            msg = err.get("error", err)
            msg = msg.get("message", msg) if isinstance(msg, dict) else msg
        except (ValueError, AttributeError):
            msg = body[:300]
        hint = {401: " (check the API key)", 403: " (check the API key or account access)",
                404: " (check the model name and base URL)", 429: " (rate limited or out of credit)"}
        raise ProviderError(f"HTTP {e.code}{hint.get(e.code, '')}: {msg}") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        reason = getattr(e, "reason", e)
        raise ProviderError(f"Couldn't reach {url.split('/v1')[0]}: {reason}") from None


def _request(url, payload=None, headers=None, timeout=120):
    with _open(url, payload, headers, timeout) as r:
        return json.load(r)


def _sse(response, cancel):
    """Yield the JSON payloads of a server-sent-events stream."""
    for raw in response:
        if cancel and cancel.is_set():
            response.close()
            raise Cancelled("Stopped.")
        line = raw.decode(errors="replace").strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            return
        try:
            yield json.loads(data)
        except ValueError:
            continue


# ---- message formats -------------------------------------------------------------------

def _b64(png):
    return base64.b64encode(png).decode()


def openai_messages(history, system=SYSTEM_PROMPT):
    out = [{"role": "system", "content": system}]
    for m in history:
        if m.get("images"):
            parts = [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{_b64(i)}"}}
                     for i in m["images"]]
            out.append({"role": m["role"], "content": [{"type": "text", "text": m["content"]}, *parts]})
        else:
            out.append({"role": m["role"], "content": m["content"]})
    return out


def anthropic_messages(history):
    out = []
    for m in history:
        if m.get("images"):
            parts = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": _b64(i)}}
                     for i in m["images"]]
            out.append({"role": m["role"], "content": [*parts, {"type": "text", "text": m["content"]}]})
        else:
            out.append({"role": m["role"], "content": m["content"]})
    return out


def transcript(history):
    if len(history) == 1:
        return history[0]["content"]
    lines = [f"{'User' if m['role'] == 'user' else 'Assistant'}: {m['content']}"
             + (" [with a screenshot]" if m.get("images") else "") for m in history[:-1]]
    return ("Conversation so far:\n" + "\n\n".join(lines) +
            f"\n\nThe user now says: {history[-1]['content']}")


# ---- provider --------------------------------------------------------------------

@dataclass
class Provider:
    pid: str                     # config section id
    name: str
    type: str                    # claude-code | openai | anthropic
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    models: list = field(default_factory=list)
    preset: str = ""

    @classmethod
    def from_config(cls, cfg, pid):
        s = cfg[pid]
        preset_id = s.get("preset", pid)
        preset = PRESETS.get(preset_id)
        return cls(pid=pid,
                   name=s.get("name") or (preset[0] if preset else pid),
                   type=s.get("type") or (preset[1] if preset else "openai"),
                   base_url=s.get("base_url") or (preset[2] if preset else ""),
                   model=s.get("model", ""),
                   api_key=config.get_key(cfg, pid),
                   models=[m for m in s.get("models", "").split(",") if m],
                   preset=preset_id)

    @classmethod
    def from_preset(cls, pid, api_key="", base_url=None, name=None):
        p = PRESETS[pid]
        return cls(pid=pid, name=name or p[0], type=p[1], base_url=base_url or p[2], api_key=api_key,
                   preset=pid)

    @property
    def is_ollama(self):
        return self.preset == "ollama" or ":11434" in self.base_url

    def _auth(self):
        if self.type == "anthropic":
            return {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"}
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        if "openrouter.ai" in self.base_url:
            headers.update({"HTTP-Referer": "https://github.com/jskrt/lookup-chat", "X-Title": "lookup-chat"})
        return headers

    # ---- models ----

    def list_models(self, timeout=8):
        if self.type == "claude-code":
            return list(CLAUDE_CODE_MODELS)
        url = self.base_url.rstrip("/") + "/models" + ("?limit=1000" if self.type == "anthropic" else "")
        data = _request(url, headers=self._auth(), timeout=timeout)
        items = data.get("data") or data.get("models") or []
        ids = [m.get("id") or m.get("name", "") for m in items if isinstance(m, dict)]
        ids = [i.removeprefix("models/") for i in ids if i and not NOT_CHAT.search(i)]
        return sorted(set(ids), key=str.lower)

    def default_model(self, models):
        prefs = PRESETS[self.preset][5] if self.preset in PRESETS else []
        for pref in prefs + ["mini", "flash", "haiku", "small", "instant", "8b", "7b"]:
            match = [m for m in models if pref in m.lower()]
            if match:
                return min(match, key=len)
        return models[0] if models else ""

    def warm_up(self, system_extra=""):
        """Load a local Ollama model ahead of the first question and keep it for 15 minutes.

        With a system_extra (the personal profile), also process the system prompt once, so
        Ollama can reuse it from its cache instead of reading it again for every question."""
        if not self.is_ollama or not self.model:
            return
        root = self.base_url.rstrip("/").removesuffix("/v1")
        try:
            if system_extra:
                _request(root + "/api/chat", {
                    "model": self.model, "stream": False, "think": False, "keep_alive": "15m",
                    "options": {"num_predict": 1},
                    "messages": [{"role": "system", "content": SYSTEM_PROMPT + system_extra},
                                 {"role": "user", "content": "hi"}]}, timeout=300)
            else:
                _request(root + "/api/generate", {"model": self.model, "keep_alive": "15m"}, timeout=300)
        except ProviderError:
            pass

    # ---- chat ----

    def chat(self, history, state=None, cancel=None, on_text=None, system_extra=""):
        """Send the conversation and stream the answer.

        Calls on_text(answer_so_far) as text arrives; returns (answer, new state).
        `state` is backend memory (the Claude Code session); `cancel` is a threading.Event
        that stops the request (raising Cancelled with the partial answer in .partial).
        `system_extra` is appended to the system prompt (personal context for local models).
        """
        system = SYSTEM_PROMPT + system_extra
        acc = []

        def emit(delta):
            if delta:
                acc.append(delta)
                if on_text:
                    on_text(strip_thinking("".join(acc), streaming=True))

        try:
            if self.type == "claude-code":
                new_state = self._chat_claude_code(history, state, cancel, emit, system)
            elif self.type == "anthropic":
                new_state = self._chat_anthropic(history, cancel, emit, system)
            else:
                new_state = self._chat_openai(history, cancel, emit, system)
        except Cancelled as e:
            e.partial = strip_thinking("".join(acc)).strip()
            raise
        text = strip_thinking("".join(acc)).strip()
        if not text:
            raise ProviderError(f"{self.name} returned an empty answer.")
        return text, new_state

    def _chat_openai(self, history, cancel, emit, system):
        payload = {"model": self.model, "messages": openai_messages(history, system), "stream": True}
        if self.is_ollama:
            # Answer straight away rather than "thinking" first, and keep the model loaded.
            payload.update({"reasoning_effort": "none", "keep_alive": "15m"})
        with _open(self.base_url.rstrip("/") + "/chat/completions", payload, self._auth()) as r:
            for chunk in _sse(r, cancel):
                if chunk.get("error"):
                    raise ProviderError(str(chunk["error"].get("message", chunk["error"])))
                delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
                content = delta.get("content")
                if isinstance(content, list):  # some servers send content parts
                    content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
                emit(content)
        return None

    def _chat_anthropic(self, history, cancel, emit, system):
        payload = {"model": self.model, "max_tokens": 1024, "system": system,
                   "messages": anthropic_messages(history), "stream": True}
        with _open(self.base_url.rstrip("/") + "/messages", payload, self._auth()) as r:
            for event in _sse(r, cancel):
                if event.get("type") == "error":
                    raise ProviderError(event.get("error", {}).get("message", "error"))
                if event.get("type") == "content_block_delta":
                    emit(event.get("delta", {}).get("text"))
        return None

    def _chat_claude_code(self, history, state, cancel, emit, system):
        claude = claude_path()
        if not claude:
            raise ProviderError("Claude Code isn't installed. Get it from https://claude.com/claude-code "
                                "and run `claude` once to log in, or pick another provider in Settings.")
        session, seen = state or (None, 0)
        last = history[-1]
        # Resume only if that session has seen everything except the new message;
        # otherwise (first turn, or other providers answered meanwhile) send a transcript.
        if session and seen == len(history) - 1:
            text = last["content"]
        else:
            session = None
            text = transcript(history)
        content = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": _b64(i)}}
                   for i in last.get("images") or []] + [{"type": "text", "text": text}]
        os.makedirs(WORK_DIR, exist_ok=True)
        # Skip user settings (hooks, plugins): ~2s per answer instead of ~11s.
        argv = [claude, "-p", "--setting-sources", "project", "--model", self.model or "haiku",
                "--tools", "", "--input-format", "stream-json", "--output-format", "stream-json",
                "--verbose", "--include-partial-messages", "--system-prompt", system]
        if session:
            argv += ["--resume", session]
        proc = subprocess.Popen(argv, cwd=WORK_DIR, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        proc.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n")
        proc.stdin.close()

        def watch():  # stop promptly even while Claude is still thinking (no output yet)
            while proc.poll() is None:
                if cancel.wait(0.2):
                    proc.kill()
                    return

        if cancel:
            threading.Thread(target=watch, daemon=True).start()
        result = {}
        try:
            for line in proc.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("type") == "stream_event":
                    delta = event["event"].get("delta", {})
                    if delta.get("type") == "text_delta":
                        emit(delta.get("text"))
                elif event.get("type") == "result":
                    result = event
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
        if cancel and cancel.is_set():
            raise Cancelled("Stopped.")
        if result.get("is_error") or not result:
            raise ProviderError((result.get("result") or proc.stderr.read() or "No answer.").strip()[-600:])
        return result.get("session_id"), len(history) + 1

    def test(self):
        reply, _ = self.chat([{"role": "user", "content": "Reply with just the word: ready"}])
        return reply


# ---- detection ---------------------------------------------------------------------

@dataclass
class Found:
    pid: str
    detail: str
    key_env: str = ""            # env var holding the key, if found there
    models: list = field(default_factory=list)


def detect():
    """Find providers usable right now: Claude Code, running local servers, API keys in the environment."""
    found = []
    if claude_path():
        found.append(Found("claude-code", "uses your Claude login", models=list(CLAUDE_CODE_MODELS)))

    def probe(pid):
        try:
            models = Provider.from_preset(pid).list_models(timeout=1.5)
        except ProviderError:
            return None
        return Found(pid, f"running locally, {len(models)} model{'s' * (len(models) != 1)}", models=models)

    local = [pid for pid, p in PRESETS.items() if p[4]]
    with ThreadPoolExecutor(len(local)) as pool:
        found += [f for f in pool.map(probe, local) if f]

    for pid, p in PRESETS.items():
        for var in p[3]:
            if os.environ.get(var):
                found.append(Found(pid, f"API key found in ${var}", key_env=var))
                break
    return found
