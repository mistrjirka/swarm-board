#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")"
root=$(pwd -P)
bin="$HOME/.local/bin"
start=no
case "${1-}" in
    --start) start=yes; shift ;;
    --help|-h) echo "Usage: ./install.sh [--start [--port PORT]]"; exit 0 ;;
esac
if [ "$#" -gt 0 ] && { [ "$start" != yes ] || [ "$#" -ne 2 ] || [ "$1" != --port ]; }; then
    echo "Usage: ./install.sh [--start [--port PORT]]" >&2
    exit 2
fi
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
# Keep bootstrap packages out of the system Python and the project environment.
if command -v uv >/dev/null 2>&1; then
    uv_bin=$(command -v uv)
else
    uv_bin="$root/.bootstrap/bin/uv"
    if [ ! -x "$uv_bin" ]; then
        python3 -m venv "$root/.bootstrap" || {
            echo "Install uv or Python 3 with venv and pip, then retry." >&2
            exit 1
        }
        "$root/.bootstrap/bin/python" -m pip install 'uv==0.13.16'
    fi
fi
UV_PROJECT_ENVIRONMENT="$root/.venv" "$uv_bin" sync --locked
"$root/bin/lab-board" --init
for name in lab-board lab-watch lab-gpu lab-dashboard; do
    [ -L "$bin/$name" ] || ln -s "$root/bin/$name" "$bin/$name"
done
printf 'MCP command: %s\nDashboard: %s\n' "$bin/lab-board" "$bin/lab-dashboard"
if [ "$start" = yes ]; then
    exec "$bin/lab-dashboard" "$@"
fi
