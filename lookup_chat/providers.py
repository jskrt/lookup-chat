# SPDX-License-Identifier: MIT
"""AI providers: presets, auto-detection, model lists and chat requests.

Three kinds of backend:
  claude-code  the Claude Code CLI (`claude -p`), using the user's own login
  openai       any OpenAI-compatible Chat Completions API: OpenAI, Gemini, OpenRouter,
               Groq, Mistral, DeepSeek, xAI, and local servers (Ollama, LM Studio, llama.cpp)
  anthropic    the Anthropic Messages API with an API key

Everything here is blocking; the UI calls it from a worker thread.
"""
import json
import os
import re
import shutil
import subprocess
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
    "(usually under ~150 words) unless they ask for more. Plain text; simple bullet "
    "lists and **bold** are fine, but no headings or tables. If it's a term, define it "
    "and give context; if it's a question, answer it directly."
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


class ProviderError(Exception):
    pass


def claude_path():
    return shutil.which("claude") or next(
        (p for p in [os.path.expanduser("~/.local/bin/claude"), os.path.expanduser("~/.claude/local/claude")]
         if os.access(p, os.X_OK)), None)


# ---- HTTP ------------------------------------------------------------------------

def _request(url, payload=None, headers=None, timeout=120):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET",
                                 headers={"User-Agent": USER_AGENT, "Content-Type": "application/json",
                                          **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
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

    @classmethod
    def from_config(cls, cfg, pid):
        s = cfg[pid]
        preset = PRESETS.get(s.get("preset", pid))
        return cls(pid=pid,
                   name=s.get("name") or (preset[0] if preset else pid),
                   type=s.get("type") or (preset[1] if preset else "openai"),
                   base_url=s.get("base_url") or (preset[2] if preset else ""),
                   model=s.get("model", ""),
                   api_key=config.get_key(cfg, pid),
                   models=[m for m in s.get("models", "").split(",") if m])

    @classmethod
    def from_preset(cls, pid, api_key="", base_url=None, name=None):
        p = PRESETS[pid]
        return cls(pid=pid, name=name or p[0], type=p[1], base_url=base_url or p[2], api_key=api_key)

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
        prefs = PRESETS.get(self.pid, PRESETS["openai"])[5] if self.pid in PRESETS else []
        for pref in prefs + ["mini", "flash", "haiku", "small", "instant", "8b", "7b"]:
            match = [m for m in models if pref in m.lower()]
            if match:
                return min(match, key=len)
        return models[0] if models else ""

    # ---- chat ----

    def chat(self, history, state=None, cancel=None):
        """Send the conversation; returns (reply text, new state).

        `history` is a list of {"role": "user"|"assistant", "content": str} ending with the
        user's message. `state` is backend memory (the Claude Code session id).
        `cancel` is a threading.Event that aborts a running Claude Code process.
        """
        if self.type == "claude-code":
            return self._chat_claude_code(history, state, cancel)
        if self.type == "anthropic":
            data = _request(self.base_url.rstrip("/") + "/messages", headers=self._auth(), payload={
                "model": self.model, "max_tokens": 1024, "system": SYSTEM_PROMPT, "messages": history})
            text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        else:
            data = _request(self.base_url.rstrip("/") + "/chat/completions", headers=self._auth(), payload={
                "model": self.model,
                "messages": [{"role": "system", "content": SYSTEM_PROMPT}, *history]})
            msg = (data.get("choices") or [{}])[0].get("message", {})
            text = msg.get("content") or ""
            if isinstance(text, list):  # some servers return content parts
                text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
        # Local reasoning models (DeepSeek-R1, Qwen3…) may inline their thinking.
        text = re.sub(r"(?s)<think>.*?</think>", "", text).strip()
        if not text:
            raise ProviderError(f"{self.name} returned an empty answer.")
        return text, None

    def _chat_claude_code(self, history, state, cancel):
        claude = claude_path()
        if not claude:
            raise ProviderError("Claude Code isn't installed. Get it from https://claude.com/claude-code "
                                "and run `claude` once to log in, or pick another provider with "
                                "`lookup-chat --setup`.")
        session, seen = state or (None, 0)
        # Resume only if that session has seen everything except the new message;
        # otherwise (first turn, or other providers answered meanwhile) send a transcript.
        if session and seen == len(history) - 1:
            prompt = history[-1]["content"]
        else:
            session = None
            prompt = transcript(history)
        os.makedirs(WORK_DIR, exist_ok=True)
        # Skip user settings (hooks, plugins): ~2s per answer instead of ~11s.
        argv = [claude, "-p", "--setting-sources", "project", "--model", self.model or "haiku",
                "--tools", "", "--output-format", "json", "--system-prompt", SYSTEM_PROMPT]
        if session:
            argv += ["--resume", session]
        argv.append(prompt)
        proc = subprocess.Popen(argv, cwd=WORK_DIR, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        while True:
            try:
                out, err = proc.communicate(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                if cancel and cancel.is_set():
                    proc.kill()
                    raise ProviderError("Cancelled.")
        try:
            reply = json.loads(out)
        except ValueError:
            reply = {}
        if reply.get("is_error") or not reply.get("result"):
            raise ProviderError((reply.get("result") or err or out or "No answer.").strip()[-600:])
        return reply["result"].strip(), (reply.get("session_id"), len(history) + 1)

    def test(self):
        reply, _ = self.chat([{"role": "user", "content": "Reply with just the word: ready"}])
        return reply


def transcript(history):
    if len(history) == 1:
        return history[0]["content"]
    lines = [f"{'User' if m['role'] == 'user' else 'Assistant'}: {m['content']}" for m in history[:-1]]
    return ("Conversation so far:\n" + "\n\n".join(lines) +
            f"\n\nThe user now says: {history[-1]['content']}")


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
