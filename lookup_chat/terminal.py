# SPDX-License-Identifier: MIT
"""Opening a terminal: for "Continue in Claude Code" and `--setup`."""
import os
import shutil
import sys

from gi.repository import GLib

from . import config
from .providers import WORK_DIR, claude_path

# How each supported terminal runs a command: argv prefix before the command.
TERMINALS = {
    "ptyxis": ["--new-window", "--"],
    "gnome-terminal": ["--"],
    "kgx": ["--"],
    "konsole": ["-e"],
    "xfce4-terminal": ["-x"],
    "alacritty": ["-e"],
    "kitty": [],
    "foot": [],
    "wezterm": ["start", "--"],
    "xterm": ["-e"],
}


def installed():
    return [t for t in TERMINALS if shutil.which(t)]


def find():
    """(path, argv prefix) for $LOOKUP_CHAT_TERMINAL, the one chosen in Settings, or the first found."""
    preferred = os.environ.get("LOOKUP_CHAT_TERMINAL") or config.load().get("general", "terminal", fallback="")
    for name in ([preferred] if preferred else []) + list(TERMINALS):
        path = shutil.which(name)
        if path:
            return path, TERMINALS.get(os.path.basename(name), ["-e"])
    return None, None


def run(cmd, cwd=None):
    term, prefix = find()
    if not term:
        print("lookup-chat: no supported terminal found; set LOOKUP_CHAT_TERMINAL", file=sys.stderr)
        return False
    GLib.spawn_async([term, *prefix, *cmd], working_directory=cwd or GLib.get_home_dir())
    return True


def claude_code(text="", session=None):
    """Open a terminal running an interactive Claude Code chat."""
    claude = claude_path()
    if not claude:
        print("lookup-chat: Claude Code isn't installed", file=sys.stderr)
        return False
    cmd = [claude]
    if session:
        cmd += ["--resume", session]
    elif text:
        cmd.append(text)
    os.makedirs(WORK_DIR, exist_ok=True)
    # Resumed sessions live under the directory they were started in.
    return run(cmd, WORK_DIR if session else None)
