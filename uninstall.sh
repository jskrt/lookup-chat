#!/usr/bin/env bash
# Remove lookup-chat, its GNOME shortcut and its Albert plugin.
set -uo pipefail

KEYS=org.gnome.settings-daemon.plugins.media-keys
KEYPATH=/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/lookup-chat/

rm -f "$HOME/.local/bin/lookup-chat"
rm -rf "${XDG_DATA_HOME:-$HOME/.local/share}/albert/python/plugins/lookup_chat"

if gsettings list-schemas 2>/dev/null | grep -qx "$KEYS"; then
    list=$(gsettings get $KEYS custom-keybindings)
    new=$(echo "$list" | sed "s|, *'$KEYPATH'||; s|'$KEYPATH', *||; s|'$KEYPATH'||")
    [ "$new" = "[]" ] && new="@as []"
    gsettings set $KEYS custom-keybindings "$new"
    gsettings reset-recursively "$KEYS.custom-keybinding:$KEYPATH" 2>/dev/null
fi

echo "Removed lookup-chat. Chat history kept by Claude Code lives in ~/.claude/projects/ (the *lookup-chat* folder)."
