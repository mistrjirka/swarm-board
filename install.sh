#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")"
root=$(pwd -P)
bin="$HOME/.local/bin"
command -v uv >/dev/null || { echo "Install uv first" >&2; exit 1; }
mkdir -p "$bin"
for name in lab-board lab-watch lab-gpu lab-dashboard; do
    dest="$bin/$name"
    if [ -e "$dest" ] || [ -L "$dest" ]; then
        [ "$(readlink "$dest" || true)" = "$root/bin/$name" ] || {
            echo "Keeping existing $dest. Move it first if replacing." >&2
            exit 1
        }
    fi
done
uv sync --frozen
for name in lab-board lab-watch lab-gpu lab-dashboard; do
    [ -L "$bin/$name" ] || ln -s "$root/bin/$name" "$bin/$name"
done
printf 'MCP command: %s\nDashboard: %s\n' "$bin/lab-board" "$bin/lab-dashboard"
