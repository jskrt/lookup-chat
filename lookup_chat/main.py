# SPDX-License-Identifier: MIT
"""lookup-chat: a Mac-style "Look Up" popup for Linux that turns into a small AI chat.

  lookup-chat                 look up the currently selected (highlighted) text
  lookup-chat --ask TEXT      ask the AI about TEXT
  lookup-chat --chat          open an empty chat
  lookup-chat --code [TEXT]   open a Claude Code chat in a terminal instead
  lookup-chat --settings      open the Settings window (providers, models, shortcut, history)
  lookup-chat --setup         choose the AI provider and model in the terminal (see --setup --help)
  lookup-chat --index         update the archive of past Claude Code chats (for local models)
  lookup-chat --search TEXT   show which archived excerpts match TEXT
  lookup-chat --version       print the version

Environment:
  LOOKUP_CHAT_PROVIDER  provider id from the settings to use instead of the default
  LOOKUP_CHAT_MODEL     model to use instead of the provider's saved one
  LOOKUP_CHAT_TERMINAL  terminal for Claude Code and setup (default: first one found)
  LOOKUP_CHAT_DEBUG     1 to print timings to stderr, or a file path to append them to
"""
import sys

from . import APP_ID, VERSION


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args[:1] in (["-h"], ["--help"]):
        print(__doc__.strip())
        return 0
    if args[:1] == ["--version"]:
        print(f"lookup-chat {VERSION}")
        return 0
    if args[:1] == ["--index"]:
        from . import archive
        if not archive.has_model():
            print(f"Downloading the search model {archive.EMBED_MODEL} into Ollama…")
            archive.pull_model()
        n, k = archive.update(lambda i, t: print(f"\r  {i}/{t} conversations", end="", flush=True))
        print(f"\n{archive.describe()}")
        return 0
    if args[:1] == ["--search"]:
        from . import archive
        for score, c in archive.search(" ".join(args[1:]), k=5, min_score=0):
            mark = "✓" if score >= archive.MIN_SCORE else " "
            print(f"{mark} {score:.2f}  {c['date']}  {c['title'][:50]}\n     {c['text'][:160]!r}")
        return 0
    if args[:1] == ["--settings"]:
        from . import settings
        return settings.run(APP_ID)
    if args[:1] == ["--setup"]:
        from .setup_wizard import main as setup
        return setup(args[1:])

    from . import ui
    if args[:1] == ["--code"]:
        from . import terminal
        return 0 if terminal.claude_code(" ".join(args[1:]).strip()) else 1
    mode, text = "selection", ""
    if args[:1] == ["--ask"]:
        mode, text = "ask", " ".join(args[1:]).strip()
    elif args[:1] == ["--chat"]:
        text = " ".join(args[1:]).strip()
        mode = "ask" if text else "chat"
    elif args:
        mode, text = "lookup", " ".join(args).strip()
    return ui.run(text, mode, APP_ID)
