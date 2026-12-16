# lookup-chat

A Mac-style **Look Up** for the Linux desktop that turns into a small chat with Claude.

<p align="center"><img src="docs/demo.gif" alt="lookup-chat: looking up a word, then asking Claude a follow-up" width="560"></p>

Select text in any app and press **Super+I**. A popup opens with:

- **one word:** a dictionary definition (pronunciation, meanings, examples, synonyms)
- **anything longer** (or a word the dictionary doesn't know): a short explanation from Claude

Then keep typing in the box at the bottom to ask follow-ups; Claude remembers the conversation.
If it turns into real work, the terminal button hands the whole conversation to
[Claude Code](https://claude.com/claude-code) in a terminal window.

> Not affiliated with or endorsed by Anthropic. lookup-chat uses your own Claude Code
> installation and login, so answers count toward your Claude plan.

## Requirements

- A Linux desktop with GTK 4 and libadwaita (1.5 or newer)
- Python 3 with PyGObject
- [Claude Code](https://claude.com/claude-code), installed and logged in (`claude` on your PATH)

| Distro | Packages |
|---|---|
| Fedora | `sudo dnf install python3-gobject gtk4 libadwaita` |
| Debian / Ubuntu | `sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1` |
| Arch | `sudo pacman -S python-gobject gtk4 libadwaita` |

### Tested on

| | Install script | Popup + live Claude chat | Keyboard shortcut |
|---|---|---|---|
| Fedora 44, GNOME 50 | ✅ | ✅ | ✅ |
| Ubuntu 24.04 (libadwaita 1.5) | ✅ | ✅ | not tested |
| Debian 13 (libadwaita 1.7) | ✅ | ✅ | not tested |
| Arch Linux (libadwaita 1.10) | ✅ | ✅ | not tested |

Ubuntu, Debian and Arch were tested in containers on a Fedora GNOME desktop, so the
popup ran under GNOME there too. KDE and other desktops haven't been tried yet;
reports are welcome.

## Install

```sh
git clone https://github.com/jskrt/lookup-chat
cd lookup-chat
./install.sh            # installs ~/.local/bin/lookup-chat and binds Super+I (GNOME)
```

Options:

- `--shortcut '<Super>l'`: use a different shortcut
- `--no-shortcut`: don't add a shortcut (bind `lookup-chat` yourself on other desktops)
- `--albert`: also install the [Albert](https://albertlauncher.github.io/) launcher plugin

To remove everything: `./uninstall.sh`.

## Usage

| Command | What it does |
|---|---|
| `lookup-chat` | Look up the selected (highlighted) text. This is what the shortcut runs. |
| `lookup-chat --ask "question"` | Open the popup with Claude's answer to a question |
| `lookup-chat --chat` | Open an empty chat |
| `lookup-chat --code ["question"]` | Start Claude Code in a terminal instead |
| `lookup-chat --version` | Print the version |

In the popup: **Enter** sends, **Esc** closes, **+** starts a new chat, and the header
buttons copy the last answer, search Wikipedia, or continue in Claude Code.

<p align="center"><img src="docs/screenshot.png" alt="The lookup-chat popup with a dictionary definition and a Claude follow-up" width="520"></p>

### Albert

With the plugin enabled, type `ai your question` in Albert. **Enter** opens the popup with
the answer; **Alt+Enter** offers Claude Code in a terminal. `ai` on its own starts an empty chat.

### Settings

| Environment variable | Default | |
|---|---|---|
| `LOOKUP_CHAT_MODEL` | `haiku` | Claude model alias or id, e.g. `sonnet` for deeper answers |
| `LOOKUP_CHAT_TERMINAL` | first found | Terminal for "continue in Claude Code" (ptyxis, gnome-terminal, kgx, konsole, xfce4-terminal, alacritty, kitty, foot, wezterm, xterm) |

To set one for the shortcut, edit the shortcut's command, e.g. `env LOOKUP_CHAT_MODEL=sonnet lookup-chat`.

## How it works

- The selection is read from the Wayland/X11 *primary selection* (whatever is highlighted),
  so nothing needs to be copied first. Apps that don't support the primary selection won't work.
- Definitions come from the free [Free Dictionary API](https://dictionaryapi.dev/).
- Claude answers come from `claude -p` with tools disabled, run from `~/.cache/lookup-chat`.
  It skips your user Claude Code settings (`--setting-sources project`), which makes answers
  several times faster. Follow-ups use `--resume` on the same session.
- GNOME doesn't let apps choose where their windows open, so the popup opens centered
  rather than next to the selected word.

## Development

The README images are rendered from a real session (dictionary lookup plus a live Claude
follow-up) by `python3 scripts/render-demo.py`, which needs Pillow. Re-run it after UI changes.

`scripts/test-in-toolbox.sh` smoke-tests other distros in a [toolbox](https://containertoolbx.org/)
container: install without dependencies, install the README's dependencies, install, open
the popup in each mode, run a live lookup and Claude follow-up, uninstall. For example:

```sh
toolbox create --distro ubuntu --release 24.04 lc-ubuntu
scripts/test-in-toolbox.sh lc-ubuntu "sudo apt-get install -y python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 python3-pil"
```

## License

[MIT](LICENSE)
