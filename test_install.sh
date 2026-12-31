#!/bin/sh
# Exercise a clean installation without touching real user data.
set -eu
cd "$(dirname "$0")"
tmp=$(mktemp -d)
pid=
cleanup() {
    if [ -n "$pid" ]; then
        kill "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
    fi
    rm -rf "$tmp"
}
trap cleanup EXIT
export UV_CACHE_DIR="${UV_CACHE_DIR:-$HOME/.cache/uv}"
export HOME="$tmp/home"
mkdir -p "$HOME" "$tmp/clean checkout"
git ls-files -z | tar --null -T - -cf - | tar -xf - -C "$tmp/clean checkout"
cd "$tmp/clean checkout"
./install.sh
test -s "$HOME/.local/state/lab-board/board.sqlite"
./install.sh --start --port 0 >"$tmp/start.log" &
pid=$!
for i in $(seq 1 100); do
    grep -q '^http://' "$tmp/start.log" && break
    kill -0 "$pid"
    sleep 0.1
done
url=$(grep '^http://' "$tmp/start.log")
curl -fsS "$url" | grep -q 'Open tasks · 0'
"$HOME/.local/bin/lab-board" --init
"$HOME/.local/bin/lab-gpu" --help >/dev/null
"$HOME/.local/bin/lab-watch" worker --help >/dev/null
echo 'PASS clean install, reinstall, database, dashboard and launchers'
