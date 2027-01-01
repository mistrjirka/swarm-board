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
git ls-files | while IFS= read -r path; do
    mkdir -p "$tmp/clean checkout/$(dirname "$path")"
    cp -P "$path" "$tmp/clean checkout/$path"
done
cd "$tmp/clean checkout"
./install.sh </dev/null
test -s "$HOME/.local/state/lab-board/board.sqlite"
old="$HOME/.claude/skills/lab-board/SKILL.md"
test -L "$old"
rm "$old"
echo 'previous local guide' >"$old"
./install.sh --start --port 0 >"$tmp/start.log" &
pid=$!
i=0
while [ "$i" -lt 100 ]; do
    i=$((i + 1))
    grep -q '^http://' "$tmp/start.log" && break
    kill -0 "$pid"
    sleep 0.1
done
for skills in .agents/skills .claude/skills .gemini/config/skills .pi/agent/skills; do
    cmp SKILL.md "$HOME/$skills/lab-board/SKILL.md"
    cmp infra-triage/SKILL.md "$HOME/$skills/infra-triage/SKILL.md"
done
grep -qx 'previous local guide' "$HOME"/.local/state/lab-board/skill-backup.*/SKILL.md
url=$(grep '^http://' "$tmp/start.log")
curl -fsS "$url" >"$tmp/setup.html"
grep -q 'Dashboard locked' "$tmp/setup.html"
grep -Fq '~/.local/bin/swarm-board update-password' "$tmp/setup.html"
test -x "$HOME/.local/bin/swarm-board"
"$HOME/.local/bin/lab-board" --init
"$HOME/.local/bin/lab-gpu" --help >/dev/null
"$HOME/.local/bin/lab-run" --help >/dev/null
"$HOME/.local/bin/lab-watch" worker --help >/dev/null
echo 'PASS clean install, reinstall, database, dashboard and launchers'
