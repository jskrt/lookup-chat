# SPDX-License-Identifier: MIT
"""Recent look-ups, kept locally in ~/.local/state/lookup-chat/history.json.

Each entry: {"id", "time", "title", "messages": [{"role", "content", "meta"}]}.
Screenshots aren't stored, only a note that one was attached. Newest first, at
most MAX entries. Turn it off with `history = off` in [general] (or Settings).
"""
import json
import os
import time
import uuid

from gi.repository import GLib

from . import config

# Not in ~/.local/share/lookup-chat: the installer replaces that folder on every upgrade.
PATH = os.path.join(GLib.get_user_state_dir(), "lookup-chat", "history.json")
MAX = 200


def enabled():
    return config.load().get("general", "history", fallback="on") != "off"


def load():
    try:
        with open(PATH) as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write(entries):
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    tmp = PATH + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(entries[:MAX], f, ensure_ascii=False)
    os.replace(tmp, PATH)


def save(entry_id, title, messages):
    """Create or update a conversation; returns its id."""
    if not enabled() or not messages:
        return entry_id
    entry_id = entry_id or uuid.uuid4().hex[:12]
    stored = [{"role": m["role"], "content": m["content"] + (" [screenshot]" if m.get("images") else ""),
               "meta": m.get("meta", "")} for m in messages]
    entries = [e for e in load() if e.get("id") != entry_id]
    entries.insert(0, {"id": entry_id, "time": time.time(), "title": title, "messages": stored})
    _write(entries)
    return entry_id


def delete(entry_id):
    _write([e for e in load() if e.get("id") != entry_id])


def clear():
    _write([])
