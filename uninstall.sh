#!/usr/bin/env bash
# Remove lookup-chat, its GNOME shortcut, its Albert plugin and its saved API keys.
#
#   ./uninstall.sh           keep your settings file (~/.config/lookup-chat)
#   ./uninstall.sh --purge   remove the settings file too
set -uo pipefail

KEYS=org.gnome.settings-daemon.plugins.media-keys
KEYPATH=/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/lookup-chat/
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}/lookup-chat"

rm -f "$HOME/.local/bin/lookup-chat"
rm -rf "${XDG_DATA_HOME:-$HOME/.local/share}/lookup-chat"
rm -rf "${XDG_DATA_HOME:-$HOME/.local/share}/albert/python/plugins/lookup_chat"

if gsettings list-schemas 2>/dev/null | grep -qx "$KEYS"; then
    list=$(gsettings get $KEYS custom-keybindings)
    new=$(echo "$list" | sed "s|, *'$KEYPATH'||; s|'$KEYPATH', *||; s|'$KEYPATH'||")
    [ "$new" = "[]" ] && new="@as []"
    gsettings set $KEYS custom-keybindings "$new"
    gsettings reset-recursively "$KEYS.custom-keybinding:$KEYPATH" 2>/dev/null
fi

# API keys saved in the desktop keyring.
command -v secret-tool >/dev/null && secret-tool clear xdg:schema io.github.jskrt.LookupChat 2>/dev/null

if [ "${1:-}" = "--purge" ]; then
    rm -rf "$CONFIG"
    echo "Removed lookup-chat and its settings."
else
    echo "Removed lookup-chat. Your settings are still in $CONFIG (use --purge to remove them)."
fi
echo "Chat history kept by Claude Code (if you used it) is in ~/.claude/projects/ (the *lookup-chat* folder)."
