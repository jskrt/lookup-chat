# lookup-chat

A Mac-style **Look Up** for the Linux desktop that turns into a small AI chat.
Use Claude, ChatGPT, Gemini, local models through Ollama, or any OpenAI-compatible server.

<p align="center"><img src="docs/demo.gif" alt="lookup-chat: looking up a word, then asking the AI a follow-up" width="560"></p>

Select text in any app and press **Super+I**. A popup opens with:

- **one word:** a dictionary definition (pronunciation, meanings, examples, synonyms)
- **anything longer** (or a word the dictionary doesn't know): a short explanation from your AI model

Then keep typing in the box at the bottom to ask follow-ups; the conversation is remembered,
even if you switch models halfway through. The model menu in the corner switches between every
provider and model you've set up.

## Providers

The installer looks for what you already have and lets you pick. You can add several and
switch between them in the popup.

| Provider | Needs | Detected automatically when |
|---|---|---|
| [Claude Code](https://claude.com/claude-code) | Claude Code installed and logged in | `claude` is installed |
| [Ollama](https://ollama.com), [LM Studio](https://lmstudio.ai), llama.cpp server | the server running locally (free, private, offline) | it's running on its default port |
| OpenAI | API key | `OPENAI_API_KEY` is set |
| Anthropic API | API key | `ANTHROPIC_API_KEY` is set |
| Google Gemini | API key | `GEMINI_API_KEY` or `GOOGLE_API_KEY` is set |
| OpenRouter, Groq, Mistral, DeepSeek, xAI | API key | `<NAME>_API_KEY` is set |
| Anything else OpenAI-compatible (vLLM, LocalAI, a homelab box…) | base URL (+ key if needed) | choose "Other" |

API keys you type in are saved to your desktop keyring (GNOME Keyring / KWallet) when one is
available, otherwise to the settings file, readable only by you. Keys in environment variables
are read from there and never copied.

> Not affiliated with or endorsed by Anthropic, OpenAI, Google or any other provider.
> Requests go straight from your computer to the provider you choose, using your own account.

## Requirements

- A Linux desktop with GTK 4 and libadwaita (1.5 or newer)
- Python 3 with PyGObject
- At least one provider from the table above (dictionary look-ups work without one)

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

Providers tested end to end: Claude Code, Ollama, and a custom OpenAI-compatible URL. The OpenAI
API was checked for error handling (a rejected key), and the Anthropic API against a mock server.
Ubuntu, Debian and Arch were tested in containers on a Fedora GNOME desktop. KDE and other
desktops haven't been tried yet; reports are welcome.

## Install

```sh
git clone https://github.com/jskrt/lookup-chat
cd lookup-chat
./install.sh
```

This installs `lookup-chat` into `~/.local`, binds **Super+I** on GNOME, then runs the setup:

```
lookup-chat setup: choose which AI answers your look-ups.
Looking for AI tools on this computer…

Which provider?
   1. Claude Code  ✓ available  uses your Claude login
   2. Ollama  ✓ available  running locally, 3 models
   3. LM Studio  local, not running (default http://localhost:1234)
   4. OpenAI  needs an API key
   …
  13. Other OpenAI-compatible server…  any base URL, e.g. vLLM, LocalAI, a homelab box
```

It then lists that provider's models (suggesting a fast, cheap one), sends a test message,
and saves. Run `lookup-chat --setup` any time to change it or add more providers.

Installer options:

- `--shortcut '<Super>l'`: use a different shortcut
- `--no-shortcut`: don't add a shortcut (bind `lookup-chat` yourself on other desktops)
- `--albert`: also install the [Albert](https://albertlauncher.github.io/) launcher plugin
- `--no-setup`: skip the provider setup

To remove everything: `./uninstall.sh` (add `--purge` to delete your settings too).

## Usage

| Command | What it does |
|---|---|
| `lookup-chat` | Look up the selected (highlighted) text. This is what the shortcut runs. |
| `lookup-chat --ask "question"` | Open the popup with the AI's answer to a question |
| `lookup-chat --chat` | Open an empty chat |
| `lookup-chat --setup` | Choose providers and models |
| `lookup-chat --code ["question"]` | Start Claude Code in a terminal instead (if installed) |
| `lookup-chat --version` | Print the version |

In the popup: **Enter** sends, **Esc** closes, **+** starts a new chat, the model menu at the
bottom right switches models, and the header buttons copy the last answer, search Wikipedia,
or (with Claude Code installed) continue the conversation in Claude Code in a terminal.

<p align="center"><img src="docs/screenshot.png" alt="The lookup-chat popup with a dictionary definition, an AI follow-up and the model menu" width="520"></p>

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

### Settings

Settings live in `~/.config/lookup-chat/config.ini` (written by `--setup`). These environment
variables override them, e.g. in the shortcut's command (`env LOOKUP_CHAT_MODEL=sonnet lookup-chat`):

| Environment variable | |
|---|---|
| `LOOKUP_CHAT_PROVIDER` | provider id to use instead of the default |
| `LOOKUP_CHAT_MODEL` | model to use instead of the saved one |
| `LOOKUP_CHAT_DEBUG` | `1` prints timings (focus, selection, dictionary, AI) to the terminal; a path like `/tmp/lookup-chat.log` appends them there, handy for the keyboard shortcut |
| `LOOKUP_CHAT_TERMINAL` | terminal for Claude Code and setup (ptyxis, gnome-terminal, kgx, konsole, xfce4-terminal, alacritty, kitty, foot, wezterm, xterm; default: first found) |

## How it works

- The selection is read from the Wayland/X11 *primary selection* (whatever is highlighted),
  so nothing needs to be copied first. Apps that don't support the primary selection won't work.
- Definitions come from the free [Free Dictionary API](https://dictionaryapi.dev/).
- API providers get a short system prompt plus the conversation, through the OpenAI Chat
  Completions or Anthropic Messages API. `<think>` blocks from local reasoning models are hidden.
- Claude Code answers come from `claude -p` with tools disabled, run from `~/.cache/lookup-chat`.
  It skips your user Claude Code settings (`--setting-sources project`), which makes answers
  several times faster, and follow-ups resume the same session.
- GNOME doesn't let apps choose where their windows open, so the popup opens centered
  rather than next to the selected word.

## Development

The README images are rendered from a real session (dictionary lookup plus a live AI
follow-up with your default provider) by `python3 scripts/render-demo.py`, which needs Pillow.
Re-run it after UI changes.

`scripts/test-in-toolbox.sh` smoke-tests other distros in a [toolbox](https://containertoolbx.org/)
container: install without dependencies, install the README's dependencies, install, set up
providers (Claude Code, and Ollama if it's running on the host), open the popup in each mode,
run a live lookup and follow-up, uninstall. For example:

```sh
toolbox create --distro ubuntu --release 24.04 lc-ubuntu
scripts/test-in-toolbox.sh lc-ubuntu "sudo apt-get install -y python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 python3-pil"
```

## License

[MIT](LICENSE)
