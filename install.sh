#!/usr/bin/env bash
# Install lookup-chat for the current user (no root needed).
#
#   ./install.sh                     install, bind Super+I on GNOME
#   ./install.sh --shortcut '<Super>l'   use a different shortcut
#   ./install.sh --no-shortcut       don't add a keyboard shortcut
#   ./install.sh --albert            also install the Albert launcher plugin
set -euo pipefail

SHORTCUT='<Super>i'
ALBERT=0
cd "$(dirname "$0")"

while [ $# -gt 0 ]; do
    case "$1" in
        --shortcut) SHORTCUT="$2"; shift ;;
        --no-shortcut) SHORTCUT="" ;;
        --albert) ALBERT=1 ;;
        -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
        *) echo "Unknown option: $1" >&2; exit 1 ;;
    esac
    shift
done

BIN="$HOME/.local/bin"
KEYS=org.gnome.settings-daemon.plugins.media-keys
KEYPATH=/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/lookup-chat/

# ---- dependencies ----------------------------------------------------------
missing=0
if ! python3 -c "import gi; gi.require_version('Gtk','4.0'); gi.require_version('Adw','1'); from gi.repository import Gtk, Adw" 2>/dev/null; then
    echo "✗ GTK 4 + libadwaita Python bindings not found."
    echo "  Fedora: sudo dnf install python3-gobject gtk4 libadwaita"
    echo "  Debian/Ubuntu: sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1"
    echo "  Arch: sudo pacman -S python-gobject gtk4 libadwaita"
    missing=1
fi
if ! command -v claude >/dev/null && [ ! -x "$HOME/.local/bin/claude" ]; then
    echo "✗ Claude Code CLI not found. Install it from https://claude.com/claude-code, then run 'claude' once to log in."
    missing=1
fi
[ "$missing" = 1 ] && { echo "Install the missing pieces above, then run this again."; exit 1; }

# ---- program -----------------------------------------------------------------
mkdir -p "$BIN"
install -m 755 lookup-chat "$BIN/lookup-chat"
echo "✓ Installed $BIN/lookup-chat"
case ":$PATH:" in *":$BIN:"*) ;; *) echo "  Note: $BIN is not on your PATH." ;; esac

# ---- GNOME keyboard shortcut ---------------------------------------------------
if [ -n "$SHORTCUT" ]; then
    if gsettings list-schemas 2>/dev/null | grep -qx "$KEYS"; then
        list=$(gsettings get $KEYS custom-keybindings)
        if [[ "$list" != *"$KEYPATH"* ]]; then
            if [ "$list" = "@as []" ] || [ "$list" = "[]" ]; then
                list="['$KEYPATH']"
            else
                list="${list%]}, '$KEYPATH']"
            fi
            gsettings set $KEYS custom-keybindings "$list"
        fi
        gsettings set "$KEYS.custom-keybinding:$KEYPATH" name 'Look Up (lookup-chat)'
        gsettings set "$KEYS.custom-keybinding:$KEYPATH" command "$BIN/lookup-chat"
        gsettings set "$KEYS.custom-keybinding:$KEYPATH" binding "$SHORTCUT"
        echo "✓ Shortcut $SHORTCUT looks up the selected text"
    else
        echo "  Not GNOME: bind a keyboard shortcut to '$BIN/lookup-chat' in your desktop's settings."
    fi
fi

# ---- Albert plugin -------------------------------------------------------------
if [ "$ALBERT" = 1 ]; then
    dest="${XDG_DATA_HOME:-$HOME/.local/share}/albert/python/plugins/lookup_chat"
    mkdir -p "$dest"
    install -m 644 albert/lookup_chat/__init__.py "$dest/__init__.py"
    echo "✓ Installed the Albert plugin. Enable \"Lookup Chat\" in Albert's settings → Plugins, then type: ai <question>"
fi

echo "Done. Select some text anywhere and press your shortcut."
