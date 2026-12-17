# lookup-chat

[![CI](https://github.com/jskrt/lookup-chat/actions/workflows/ci.yml/badge.svg)](https://github.com/jskrt/lookup-chat/actions/workflows/ci.yml)

A Mac-style **Look Up** for the Linux desktop that turns into a small AI chat.
Use Claude, ChatGPT, Gemini, local models through Ollama, or any OpenAI-compatible server.

<p align="center"><img src="docs/demo.gif" alt="lookup-chat: looking up a word, then asking the AI a follow-up" width="560"></p>

Select text in any app and press **Super+I**:

- **A word** shows its dictionary definition (with a ▶ pronunciation button and synonyms you can
  click to look up) and the Wikipedia summary, like the Mac's Look Up.
- **A phrase or question** gets an answer from your AI model, streamed in as it's written, with
  the Wikipedia summary above it when there is one.
- **Keep chatting** in the box at the bottom, or tap a quick action: *Explain simply*, *Example*,
  *Translate* (into your language), *Why it matters* / *Summarize*.
- **Ask about a screenshot:** the camera button captures part of your screen to ask about.
- **Switch models any time** from the menu in the corner; the conversation carries over and each
  answer says which model wrote it. **Copy** or **try again** (with another model) under any answer.
- **Recent look-ups** are kept on your computer and searchable (turn it off in Settings).
- With Claude Code installed, one button moves the conversation into **Claude Code** in a terminal.

## Providers

Settings (or the installer) looks for what you already have. Add as many as you like.

| Provider | Needs | Detected automatically when |
|---|---|---|
| [Claude Code](https://claude.com/claude-code) | Claude Code installed and logged in | `claude` is installed |
| [Ollama](https://ollama.com), [LM Studio](https://lmstudio.ai), llama.cpp server | the server running locally (free, private, offline) | it's running on its default port |
| OpenAI | API key | `OPENAI_API_KEY` is set |
| Anthropic API | API key | `ANTHROPIC_API_KEY` is set |
| Google Gemini | API key | `GEMINI_API_KEY` or `GOOGLE_API_KEY` is set |
| OpenRouter, Groq, Mistral, DeepSeek, xAI | API key | `<NAME>_API_KEY` is set |
| Anything else OpenAI-compatible (vLLM, LocalAI, a homelab box…) | base URL (+ key if needed) | choose "Other server" |

API keys you type in are saved to your desktop keyring (GNOME Keyring / KWallet) when one is
available, otherwise to the settings file, readable only by you. Keys in environment variables
are read from there and never copied. Screenshots need a model that understands images.

> Not affiliated with or endorsed by Anthropic, OpenAI, Google or any other provider.
> Requests go straight from your computer to the provider you choose, using your own account.
> Dictionary entries come from the [Free Dictionary API](https://dictionaryapi.dev/), summaries from
> Wikipedia, and pronunciations from Wikimedia Commons (or your desktop's speech synthesizer).

## Personal context for local models

Local models (Ollama, LM Studio, llama.cpp, or your own server on your network) can know about you.
Cloud providers never get any of this.

- **Your profile:** `~/.config/lookup-chat/profile.md`, a page about you: your setup, projects,
  and how you like answers. It's added to the system prompt (and preloaded when the popup opens,
  so it doesn't slow the first answer much). Edit it from Settings → General.
- **Your past Claude Code conversations:** your messages and Claude's replies from
  `~/.claude/projects` (no tool calls or tool output) are split into short excerpts and indexed
  with a small local embedding model (`embeddinggemma:300m` in Ollama, ~600 MB). For each question,
  the few most relevant excerpts, if any are relevant enough, go in front of it. Answers say when
  your past chats were used. The index lives in `~/.local/state/lookup-chat/archive` and refreshes
  daily, or with **Update** in Settings or `lookup-chat --index`. Try `lookup-chat --search "…"` to
  see what would match.

Turn it all off with the switch in Settings → General.

## Requirements

- A Linux desktop with GTK 4 and libadwaita (1.5 or newer)
- Python 3 with PyGObject
- At least one provider from the table above (dictionary and Wikipedia look-ups work without one)

| Distro | Packages |
|---|---|
| Fedora | `sudo dnf install python3-gobject gtk4 libadwaita` |
| Debian / Ubuntu | `sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1` |
| Arch | `sudo pacman -S python-gobject gtk4 libadwaita` |

### Tested on

| | Install script | Popup + live AI chat | Keyboard shortcut |
|---|---|---|---|
| Fedora 44, GNOME 50 | ✅ | ✅ | ✅ |
| Ubuntu 24.04 (libadwaita 1.5) | ✅ | ✅ | not tested |
| Debian 13 (libadwaita 1.7) | ✅ | ✅ | not tested |
| Arch Linux (libadwaita 1.10) | ✅ | ✅ | not tested |

Every push also runs the test suite on Ubuntu, Fedora and Arch in CI, including window tests on a
virtual display. Providers tested end to end: Claude Code, Ollama, and a custom OpenAI-compatible
URL; the OpenAI and Anthropic APIs are tested against a mock server in CI. KDE and other desktops
haven't been tried yet; [reports are welcome](https://github.com/jskrt/lookup-chat/issues/new/choose).

## Install

```sh
git clone https://github.com/jskrt/lookup-chat
cd lookup-chat
./install.sh
```

This installs `lookup-chat` into `~/.local`, adds **Look Up** to your apps, binds **Super+I** on
GNOME, then helps you pick a provider. Change providers, models, the shortcut, history and the
terminal any time in **Settings** (☰ menu in the popup, right-click Look Up in your apps, or
`lookup-chat --settings`).

<p align="center"><img src="docs/screenshot.png" alt="The lookup-chat popup with a dictionary definition, Wikipedia, an AI follow-up and quick actions" width="520"></p>

Installer options:

- `--shortcut '<Super>l'`: use a different shortcut
- `--no-shortcut`: don't add a shortcut (bind `lookup-chat` yourself on other desktops)
- `--albert`: also install the [Albert](https://albertlauncher.github.io/) launcher plugin
- `--no-setup`: skip choosing a provider (use Settings later)

To remove everything: `./uninstall.sh` (add `--purge` to delete your settings and history too).

## Usage

| Command | What it does |
|---|---|
| `lookup-chat` | Look up the selected (highlighted) text. This is what the shortcut runs. |
| `lookup-chat --ask "question"` | Open the popup with the AI's answer to a question |
| `lookup-chat --chat` | Open an empty chat (what the Look Up app icon does) |
| `lookup-chat --settings` | Open Settings |
| `lookup-chat --setup` | Choose providers in the terminal instead (see `--setup --help` for scripting) |
| `lookup-chat --code ["question"]` | Start Claude Code in a terminal instead (if installed) |
| `lookup-chat --index` | Update the archive of past Claude Code chats used by local models |
| `lookup-chat --search "text"` | Show which archived excerpts match |
| `lookup-chat --version` | Print the version |

Keyboard shortcuts in the popup:

| Key | |
|---|---|
| Enter | Send |
| Esc | Stop the answer being written; press again to close |
| Ctrl+N | New chat |
| Ctrl+H | Recent look-ups |
| Ctrl+, | Settings |

### Setup without prompts

```sh
lookup-chat --setup --list                                   # show detected providers
lookup-chat --setup --provider ollama --model llama3.2
lookup-chat --setup --provider openai --api-key-env OPENAI_API_KEY
lookup-chat --setup --provider custom --name Homelab --base-url http://homelab:8000/v1 --model qwen3
```

Provider ids: `claude-code`, `ollama`, `lmstudio`, `llamacpp`, `openai`, `anthropic`, `gemini`,
`openrouter`, `groq`, `mistral`, `deepseek`, `xai`, `custom`. To store a key without it showing up
in your shell history, pass it as `LOOKUP_CHAT_API_KEY=… lookup-chat --setup --provider …`.

### Albert

With the plugin enabled, type `ai your question` in Albert. **Enter** opens the popup with
the answer; **Alt+Enter** offers Claude Code in a terminal. `ai` on its own starts an empty chat.

### Files and environment

- Settings: `~/.config/lookup-chat/config.ini` (written by Settings / `--setup`)
- Recent look-ups: `~/.local/state/lookup-chat/history.json` (screenshots aren't stored)
- Personal context: `~/.config/lookup-chat/profile.md` and `~/.local/state/lookup-chat/archive/`
- Cached pronunciations and thumbnails: `~/.cache/lookup-chat`

| Environment variable | |
|---|---|
| `LOOKUP_CHAT_PROVIDER` | provider id to use instead of the default |
| `LOOKUP_CHAT_MODEL` | model to use instead of the saved one |
| `LOOKUP_CHAT_DEBUG` | `1` prints timings (focus, selection, dictionary, AI) to the terminal; a path like `/tmp/lookup-chat.log` appends them there, handy for the keyboard shortcut |
| `LOOKUP_CHAT_TERMINAL` | terminal for Claude Code (ptyxis, gnome-terminal, kgx, konsole, xfce4-terminal, alacritty, kitty, foot, wezterm, xterm); overrides Settings |

## How it works

- The selection is read from the Wayland/X11 *primary selection* (whatever is highlighted),
  so nothing needs to be copied first. Apps that don't support the primary selection won't work.
- API providers get a short system prompt plus the conversation through the OpenAI Chat
  Completions or Anthropic Messages streaming APIs. `<think>` blocks from local reasoning models
  are hidden, and Ollama is asked to answer without "thinking" and to keep the model loaded.
- Claude Code answers come from `claude -p` (streaming JSON in and out) with tools disabled, run
  from `~/.cache/lookup-chat`. It skips your user Claude Code settings (`--setting-sources project`),
  which makes answers several times faster, and follow-ups resume the same session.
- Screenshots go through the desktop's screenshot portal, so your desktop's own capture UI is used.
- GNOME doesn't let apps choose where their windows open, so the popup opens centered
  rather than next to the selected word.

## Development

```sh
python3 -m unittest discover -s tests -v    # window tests need a display (CI uses xvfb-run)
```

The tests use a local mock of the OpenAI and Anthropic APIs (`tests/mock_server.py`) to check
streaming, request shapes, images, errors and stopping, plus Markdown, settings, keys, history
and setup.

The README images are rendered from a real session (dictionary and Wikipedia look-up plus a live AI
follow-up with your default provider) by `python3 scripts/render-demo.py`, which needs Pillow.

`scripts/test-in-toolbox.sh` smoke-tests other distros in a [toolbox](https://containertoolbx.org/)
container: install without dependencies, install the README's dependencies, install, set up
providers (Claude Code, and Ollama if it's running on the host), open the popup in each mode,
run a live lookup and follow-up, uninstall. For example:

```sh
toolbox create --distro ubuntu --release 24.04 lc-ubuntu
scripts/test-in-toolbox.sh lc-ubuntu "sudo apt-get install -y python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 python3-pil"
```

The icon (`data/io.github.jskrt.LookupChat.svg`) is a placeholder; a proper one is coming.

## License

[MIT](LICENSE)
