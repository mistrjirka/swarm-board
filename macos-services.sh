#!/bin/sh
set -eu
[ "$(uname -s)" = Darwin ] || { echo "Requires macOS launchd" >&2; exit 1; }
case "${1-}" in
    install|remove) ;;
    *) echo "Usage: ./macos-services.sh install|remove" >&2; exit 2 ;;
esac
umask 077
cd "$(dirname "$0")"
domain="gui/$(id -u)"
folder="$HOME/Library/LaunchAgents"
mkdir -p "$folder"
for job in dashboard review; do
    label="org.swarm-board.$job"
    file="$folder/$label.plist"
    if [ "$1" = install ]; then
        .venv/bin/python - "$label" "$job" "$file" <<'PY'
from pathlib import Path
import plistlib,sys
label, job, file = sys.argv[1:]
base = Path.cwd()
args = [str(base/'.venv/bin/python'),str(base/('dashboard.py' if job=='dashboard' else 'swarm.py'))]
unit = dict(Label=label, ProgramArguments=args, RunAtLoad=True, Umask=0o077)
if job == 'dashboard':
    unit["KeepAlive"] = True
else:
    unit["StartInterval"] = 60
Path(file).write_bytes(plistlib.dumps(unit))
PY
        plutil -lint "$file"
    fi
    if launchctl print "$domain/$label" >/dev/null 2>&1; then
        launchctl bootout "$domain/$label"
    fi
    if [ "$1" = install ]; then
        launchctl bootstrap "$domain" "$file"
    else
        rm -f "$file"
    fi
done
