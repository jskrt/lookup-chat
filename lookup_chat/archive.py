# SPDX-License-Identifier: MIT
"""Personal context for local models: a profile file plus a searchable archive of past
Claude Code conversations.

Only providers running on your own machine or network get this (see is_local).

  profile   ~/.config/lookup-chat/profile.md, written by you (or generated for you)
  archive   your Claude Code transcripts (~/.claude/projects/*/*.jsonl): your messages and
            Claude's replies, without tool calls or tool output, split into excerpts and
            embedded with a small local Ollama model so the relevant ones can be found by
            meaning. Stored in ~/.local/state/lookup-chat/archive/.
"""
import array
import ipaddress
import json
import math
import os
import re
import time
import urllib.parse
from datetime import datetime

from gi.repository import GLib

from . import config
from .providers import WORK_DIR, ProviderError, _request

PROFILE = os.path.join(config.CONFIG_DIR, "profile.md")
TRANSCRIPTS = os.path.expanduser("~/.claude/projects")
STATE = os.path.join(GLib.get_user_state_dir(), "lookup-chat", "archive")
EMBED_MODEL = "embeddinggemma:300m"
DIMS = 256                      # shortened vectors (the model supports it); fast to search in plain Python
CHUNK_WORDS = 220
MIN_SCORE = 0.38                # below this an excerpt isn't relevant enough to include
INDEX_VERSION = 2               # bump when the text that gets embedded changes
SKIP = re.compile(r"^\s*<(system-reminder|command-name|command-message|command-args|local-command-stdout|"
                  r"local-command-caveat|bash-stdout|bash-stderr|task-notification)")
TAGS = re.compile(r"<(system-reminder|bash-stdout|bash-stderr|pasted_content)[^>]*>.*?</\1>", re.S)


# ---- settings ------------------------------------------------------------------

def enabled():
    return config.load().get("general", "context", fallback="on") != "off"


def is_local(provider):
    """True for providers on this computer or the local network (never cloud services)."""
    if provider.type == "claude-code" or not provider.base_url:
        return False
    host = urllib.parse.urlparse(provider.base_url).hostname or ""
    if host in ("localhost", "::1") or host.endswith((".local", ".lan", ".home.arpa")):
        return True
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return False


def profile():
    try:
        with open(PROFILE) as f:
            return f.read().strip()
    except OSError:
        return ""


def system_context():
    """Text appended to the system prompt for local models (empty when off or missing)."""
    text = profile() if enabled() else ""
    if not text:
        return ""
    return ("\n\nAbout the user, from their own notes. Use it when it helps (their setup, projects, "
            "preferences), but don't bring it up otherwise:\n" + text)


# ---- reading transcripts -----------------------------------------------------------

def _text(content):
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")


def read_session(path):
    """(title, project folder, [(iso time, role, text)]) for one Claude Code transcript."""
    title, cwd, turns = "", "", []
    with open(path, errors="replace") as f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            kind = e.get("type")
            if kind == "ai-title":
                title = e.get("title") or e.get("aiTitle") or title
            if kind not in ("user", "assistant") or e.get("isMeta") or e.get("isSidechain"):
                continue
            cwd = cwd or e.get("cwd", "")
            text = _text((e.get("message") or {}).get("content"))
            if not text.strip() or SKIP.match(text):
                continue
            text = TAGS.sub("", text).strip()
            if text:
                turns.append((e.get("timestamp", ""), kind, text))
    return title, cwd, turns


def sessions():
    """Transcript files, excluding lookup-chat's own quick-answer sessions."""
    for root, _dirs, files in os.walk(TRANSCRIPTS):
        name = os.path.basename(root)
        if name.endswith(("-cache-lookup-chat", "-cache-lookup")) or os.sep + "memory" in root:
            continue
        for f in files:
            if f.endswith(".jsonl"):
                yield os.path.join(root, f)


def chunks_of(path):
    """Split a session into excerpts of about CHUNK_WORDS words, labelled by speaker."""
    title, cwd, turns = read_session(path)
    project = cwd.replace(os.path.expanduser("~"), "~") or "?"
    out, lines, words, start, speaker = [], [], 0, "", None

    def flush():
        nonlocal lines, words, speaker
        if words:
            out.append((start, "\n".join(lines)))
        lines, words, speaker = [], 0, None

    for ts, role, text in turns:
        who = "User" if role == "user" else "Claude"
        for para in (p.strip() for p in re.split(r"\n{2,}", text)):
            if not para:
                continue
            n = len(para.split())
            if n > CHUNK_WORDS * 2:  # very long pastes: keep the start
                para, n = " ".join(para.split()[:CHUNK_WORDS * 2]) + " …", CHUNK_WORDS * 2
            if words and words + n > CHUNK_WORDS:
                flush()
            if not words:
                start = ts
            if who != speaker:
                lines.append(f"{who}:")
                speaker = who
            lines.append(para)
            words += n
    flush()
    return [{"session": os.path.basename(path)[:-6], "title": title, "project": project,
             "date": ts[:10], "text": text.strip()} for ts, text in out]


# ---- index -------------------------------------------------------------------------

def _paths():
    return os.path.join(STATE, "index.json"), os.path.join(STATE, "vectors.f32")


def load_index():
    meta_path, vec_path = _paths()
    try:
        with open(meta_path) as f:
            meta = json.load(f)
        vecs = array.array("f")
        with open(vec_path, "rb") as f:
            vecs.frombytes(f.read())
    except (OSError, ValueError):
        return {"files": {}, "chunks": [], "model": EMBED_MODEL, "updated": 0}, array.array("f")
    return meta, vecs


def _embed(base, texts):
    """Unit-length vectors. Texts use EmbeddingGemma's prompt formats ("title: … | text: …"
    for excerpts, "task: search result | query: …" for questions)."""
    data = _request(base + "/api/embed", {"model": EMBED_MODEL, "input": texts, "dimensions": DIMS,
                                          "keep_alive": "5m"}, timeout=600)
    out = []
    for v in data.get("embeddings", []):
        v = v[:DIMS]
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        out.append([x / norm for x in v])
    return out


def ollama_base(cfg=None):
    """The Ollama server to embed with: the configured Ollama provider, or the default port."""
    cfg = cfg or config.load()
    for pid in config.providers(cfg):
        if cfg.get(pid, "preset", fallback="") == "ollama":
            return cfg.get(pid, "base_url", fallback="http://localhost:11434/v1").removesuffix("/v1")
    return "http://localhost:11434"


def has_model(base=None):
    try:
        tags = _request((base or ollama_base()) + "/api/tags", timeout=3)
    except ProviderError:
        return False
    return any(m.get("name", "").startswith(EMBED_MODEL) for m in tags.get("models", []))


def pull_model(base=None):
    _request((base or ollama_base()) + "/api/pull", {"model": EMBED_MODEL, "stream": False}, timeout=3600)


def update(progress=None):
    """Index new or changed transcripts (incremental). Returns (sessions, excerpts)."""
    base = ollama_base()
    meta, vecs = load_index()
    if meta.get("model") != EMBED_MODEL or meta.get("version") != INDEX_VERSION:
        meta, vecs = {"files": {}, "chunks": [], "model": EMBED_MODEL}, array.array("f")
    current = {p: os.path.getmtime(p) for p in sessions()}
    stale = {p for p, m in meta["files"].items() if current.get(p) != m}
    keep = [i for i, c in enumerate(meta["chunks"]) if c["path"] not in stale and c["path"] in current]
    chunks = [meta["chunks"][i] for i in keep]
    kept = array.array("f")
    for i in keep:
        kept.extend(vecs[i * DIMS:(i + 1) * DIMS])
    todo = [p for p in current if p not in meta["files"] or p in stale]
    for n, path in enumerate(todo, 1):
        new = chunks_of(path)
        for i in range(0, len(new), 32):
            batch = new[i:i + 32]
            docs = [f"title: {c['title'] or 'none'} | text: {c['text']}" for c in batch]
            for c, v in zip(batch, _embed(base, docs)):
                c["path"] = path
                chunks.append(c)
                kept.extend(v)
        if progress:
            progress(n, len(todo))
    meta = {"files": current, "chunks": chunks, "model": EMBED_MODEL, "version": INDEX_VERSION,
            "updated": time.time()}
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    meta_path, vec_path = _paths()
    for path, write in ((vec_path, lambda f: f.write(kept.tobytes())),
                        (meta_path, lambda f: f.write(json.dumps(meta).encode()))):
        fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            write(f)
        os.replace(path + ".tmp", path)
    return len(current), len(chunks)


def stale(max_age=24 * 3600):
    meta, _ = load_index()
    return time.time() - meta.get("updated", 0) > max_age


def search(query, k=3, min_score=MIN_SCORE):
    """The k most relevant excerpts as [(score, chunk)], best first."""
    meta, vecs = load_index()
    if not meta["chunks"] or not query.strip():
        return []
    try:
        [q] = _embed(ollama_base(), [f"task: search result | query: {query}"])
    except ProviderError:
        return []
    scores = []
    for i in range(len(meta["chunks"])):
        v = vecs[i * DIMS:(i + 1) * DIMS]
        scores.append((sum(a * b for a, b in zip(q, v)), i))
    scores.sort(reverse=True)
    return [(s, meta["chunks"][i]) for s, i in scores[:k] if s >= min_score]


def relevant_notes(query):
    """(text to put in front of a question, number of excerpts); ("", 0) when off or nothing fits."""
    if not enabled():
        return "", 0
    hits = search(query)
    if not hits:
        return "", 0
    parts = [f"[{c['date']} · {c['title'] or c['project']}]\n{c['text']}" for _s, c in hits]
    return ("Possibly relevant excerpts from my past conversations with Claude Code (use only if they "
            "actually help; don't mention them otherwise):\n\n" + "\n\n---\n\n".join(parts) +
            "\n\n---\n\nMy question: ", len(hits))


def describe():
    """One line for Settings: how big the archive is and when it was updated."""
    meta, _ = load_index()
    if not meta.get("updated"):
        return "Not built yet"
    when = datetime.fromtimestamp(meta["updated"]).strftime("%b %-d, %H:%M")
    convos = len({c["path"] for c in meta["chunks"]})
    return f"{len(meta['chunks'])} excerpts from {convos} conversation{'s' * (convos != 1)} · updated {when}"
