#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Smoke-test lookup-chat inside a toolbox container (Fedora's `toolbox`):
#
#   scripts/test-in-toolbox.sh <container> <deps install command> [out dir]
#
#   e.g. scripts/test-in-toolbox.sh lc-ubuntu \
#          "sudo apt-get install -y python3-gi gir1.2-gtk-4.0 gir1.2-adw-1"
#
# 1. runs install.sh before any dependencies are installed (expects a helpful failure),
# 2. installs the README's dependencies with the given command,
# 3. runs install.sh --albert, sets up providers (Ollama if the host runs it, Claude Code),
#    opens the popup in each mode, and runs scripts/render-demo.py
#    (a live dictionary lookup + AI follow-up rendered to a screenshot).
#
# Everything is installed into a throwaway HOME inside the container and GNOME settings
# go to an in-memory backend, so the host's install and shortcuts are untouched.
# Claude Code is taken from the host (/run/host) using the host user's login.
set -uo pipefail

CONTAINER="$1"
DEPS="$2"
OUT="${3:-${TMPDIR:-/tmp}/lookup-chat-test}"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$OUT"

toolbox run -c "$CONTAINER" env REPO="$REPO" OUT="$OUT" DEPS="$DEPS" REAL_HOME="$HOME" bash -s <<'INNER'
set -uo pipefail
export HOME=/var/tmp/lookup-chat-home GSETTINGS_BACKEND=memory
# The container's Mesa may not know the host GPU, and bare images lack locales;
# draw in software and ignore those warnings, since they say nothing about lookup-chat.
export GSK_RENDERER=cairo LIBGL_ALWAYS_SOFTWARE=1
NOISE='^$|Terminated|Gtk-WARNING.*Theme|Fontconfig|MESA|libEGL|Locale not supported|fallback .C. locale|^\s*$'
export PATH="$HOME/.local/bin:$PATH"
rm -rf "$HOME"; mkdir -p "$HOME/.local/bin"
cp -r "$REPO" "$HOME/src"; cd "$HOME/src"; rm -rf docs/*.png docs/*.gif

result() { printf '%-34s %s\n' "$1" "$2"; }
. /etc/os-release; echo "=== $PRETTY_NAME ==="

# 1. install.sh before dependencies: must fail with instructions, not a traceback.
out=$(./install.sh 2>&1); code=$?
if [ $code -ne 0 ] && grep -q "Install the missing pieces" <<<"$out"; then
    result "install.sh without deps" "PASS (explains what's missing)"
else
    result "install.sh without deps" "FAIL (exit $code)"; echo "$out" | sed 's/^/    /'
fi
echo "$out" | grep '✗' | sed 's/^/    /'

# 2. dependencies from the README (+ Pillow and a theme/fonts baseline for the render test).
if bash -c "$DEPS" >"$HOME/deps.log" 2>&1; then result "README dependency command" "PASS"
else result "README dependency command" "FAIL"; tail -5 "$HOME/deps.log" | sed 's/^/    /'; fi

# Claude Code from the host, with the host user's login.
cat > "$HOME/.local/bin/claude" <<EOF
#!/bin/sh
HOME="$REAL_HOME" exec /run/host/usr/bin/claude "\$@"
EOF
chmod +x "$HOME/.local/bin/claude"

# 3. install + run.
if out=$(./install.sh --albert --no-setup 2>&1); then result "install.sh --albert" "PASS"
else result "install.sh --albert" "FAIL"; echo "$out" | sed 's/^/    /'; fi
[ -L "$HOME/.local/bin/lookup-chat" ] && [ -f "$HOME/.local/share/lookup-chat/lookup_chat/ui.py" ] \
    && [ -f "$HOME/.local/share/albert/python/plugins/lookup_chat/__init__.py" ] \
    && result "files installed" "PASS" || result "files installed" "FAIL"

# Providers: Ollama if the host runs it (toolbox shares the host network), then Claude Code
# last so it's the default for the popup tests.
if curl -s -m 2 -o /dev/null http://localhost:11434/v1/models 2>/dev/null || \
   python3 -c "import urllib.request; urllib.request.urlopen('http://localhost:11434/v1/models', timeout=2)" 2>/dev/null; then
    lookup-chat --setup --provider ollama >/dev/null 2>&1 \
        && result "setup: ollama" "PASS" || result "setup: ollama" "FAIL"
fi
out=$(lookup-chat --setup --provider claude-code --model haiku 2>&1) \
    && result "setup: claude-code" "PASS" || { result "setup: claude-code" "FAIL"; echo "$out" | tail -3 | sed 's/^/    /'; }
lookup-chat --setup --list | sed 's/^/    detected: /'

python3 -c "import gi; gi.require_version('Adw','1'); from gi.repository import Adw; print('libadwaita', f'{Adw.get_major_version()}.{Adw.get_minor_version()}.{Adw.get_micro_version()}')" 2>&1 | sed 's/^/    /'
for mode in "" "--chat" "--ask what is a monad"; do
    err=$(timeout 6 lookup-chat $mode 2>&1 >/dev/null | grep -vE "$NOISE")
    [ -z "$err" ] && result "popup: lookup-chat $mode" "PASS (no errors)" \
                  || { result "popup: lookup-chat $mode" "WARN"; echo "$err" | head -8 | sed 's/^/    /'; }
done

if python3 -c "import PIL" 2>/dev/null; then
    if out=$(timeout 120 python3 scripts/render-demo.py 2>&1); then
        id=$(. /etc/os-release; echo "$ID")
        cp docs/screenshot.png "$OUT/screenshot-$id.png"
        result "live lookup + AI follow-up" "PASS → $OUT/screenshot-$id.png"
    else
        result "live lookup + AI follow-up" "FAIL"; echo "$out" | tail -8 | sed 's/^/    /'
    fi
fi

./uninstall.sh >/dev/null 2>&1
[ ! -e "$HOME/.local/bin/lookup-chat" ] && result "uninstall.sh" "PASS" || result "uninstall.sh" "FAIL"
INNER
