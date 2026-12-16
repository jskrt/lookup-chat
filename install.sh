#!/usr/bin/env bash
# Install lookup-chat for the current user (no root needed).
#
#   ./install.sh                         install, bind Super+I on GNOME, then run setup
#   ./install.sh --shortcut '<Super>l'   use a different shortcut
#   ./install.sh --no-shortcut           don't add a keyboard shortcut
#   ./install.sh --albert                also install the Albert launcher plugin
#   ./install.sh --no-setup              skip choosing an AI provider (run `lookup-chat --setup` later)
set -euo pipefail

SHORTCUT='<Super>i'
ALBERT=0
SETUP=1
cd "$(dirname "$0")"

while [ $# -gt 0 ]; do
    case "$1" in
        --shortcut) SHORTCUT="$2"; shift ;;
        --no-shortcut) SHORTCUT="" ;;
        --albert) ALBERT=1 ;;
        --no-setup) SETUP=0 ;;
        -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
        *) echo "Unknown option: $1" >&2; exit 1 ;;
    esac
    shift
done

BIN="$HOME/.local/bin"
SHARE="${XDG_DATA_HOME:-$HOME/.local/share}/lookup-chat"
KEYS=org.gnome.settings-daemon.plugins.media-keys
KEYPATH=/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/lookup-chat/

# ---- dependencies ----------------------------------------------------------
if ! python3 -c "import gi; gi.require_version('Gtk','4.0'); gi.require_version('Adw','1'); from gi.repository import Gtk, Adw" 2>/dev/null; then
    echo "✗ GTK 4 + libadwaita Python bindings not found."
    echo "  Fedora: sudo dnf install python3-gobject gtk4 libadwaita"
    echo "  Debian/Ubuntu: sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1"
    echo "  Arch: sudo pacman -S python-gobject gtk4 libadwaita"
    echo "Install the missing pieces above, then run this again."
    exit 1
fi

# ---- program -----------------------------------------------------------------
rm -rf "$SHARE"
mkdir -p "$SHARE/lookup_chat" "$BIN"
install -m 755 lookup-chat "$SHARE/lookup-chat"
install -m 644 lookup_chat/*.py "$SHARE/lookup_chat/"
install -m 644 data/io.github.jskrt.LookupChat.svg "$SHARE/"
rm -f "$BIN/lookup-chat"   # 1.0 installed a copy here; now it's a link
ln -s "$SHARE/lookup-chat" "$BIN/lookup-chat"
# App icon and "Look Up" entry in the app grid (also gives the popup its icon in the dock).
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
APP=io.github.jskrt.LookupChat
mkdir -p "$DATA/icons/hicolor/scalable/apps" "$DATA/applications"
install -m 644 "data/$APP.svg" "$DATA/icons/hicolor/scalable/apps/$APP.svg"
sed "s|@BIN@|$BIN/lookup-chat|g" "data/$APP.desktop.in" > "$DATA/applications/$APP.desktop"
command -v update-desktop-database >/dev/null && update-desktop-database -q "$DATA/applications" 2>/dev/null || true
command -v gtk-update-icon-cache >/dev/null && [ -f "$DATA/icons/hicolor/index.theme" ] && \
    gtk-update-icon-cache -q "$DATA/icons/hicolor" 2>/dev/null || true
echo "✓ Installed lookup-chat $("$BIN/lookup-chat" --version | cut -d' ' -f2) ($BIN/lookup-chat, \"Look Up\" in your apps)"
case ":$PATH:" in *":$BIN:"*) ;; *) echo "  Note: $BIN is not on your PATH." ;; esac

# ---- GNOME keyboard shortcut ---------------------------------------------------
if [ -n "$SHORTCUT" ]; then
    if grep -qx "$KEYS" <<< "$(gsettings list-schemas 2>/dev/null)"; then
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

# ---- AI provider -----------------------------------------------------------------
config="${XDG_CONFIG_HOME:-$HOME/.config}/lookup-chat/config.ini"
if [ "$SETUP" = 1 ] && [ -t 0 ] && [ -t 1 ]; then
    if [ -f "$config" ] && grep -q '^provider *= *.' "$config"; then
        read -rp "Change your AI provider or model now? (y/N) " again
        [[ "$again" =~ ^[Yy] ]] && "$BIN/lookup-chat" --setup || true
    else
        echo
        "$BIN/lookup-chat" --setup || echo "  You can run 'lookup-chat --setup' any time."
    fi
elif [ ! -f "$config" ]; then
    echo "  Next: run 'lookup-chat --setup' to choose an AI provider (dictionary look-ups work without one)."
fi

echo "Done. Select some text anywhere and press your shortcut. Settings: lookup-chat --settings"
