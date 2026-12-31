"""Sample approved devices from the board host. No shell inputs from the message board."""

import argparse
import json
import subprocess
import time
import sys
from concurrent.futures import ThreadPoolExecutor

import swarm as s

# Local operator allowlist only. Never infer permission from a reservation.
from hardware import SETTINGS as HOSTS

PROBE = r"""
import json,subprocess,xml.etree.ElementTree as ET
from pathlib import Path
doc=ET.fromstring(subprocess.check_output(['nvidia-smi','-i',GPU_INDEX,'-q','-x'],timeout=5))
g=doc.find('gpu')
def metric(key):
    try:return int(g.findtext(key).split()[0])
    except (ValueError,TypeError,AttributeError,IndexError):return None
ps=g.find('processes')
processes=None if ps is None or (ps.text or '').strip()=='N/A' else sum(
    Path(p.findtext('process_name','')).name not in {'kwin_wayland','Xwayland','gnome-shell','Xorg','plasmashell'}
    for p in ps.findall('process_info'))
locked=None
if lock_file:
    import os
    lock=Path.home()/lock_file
    if lock.exists():
        st=lock.stat()
        key=(os.major(st.st_dev),os.minor(st.st_dev),st.st_ino)
        locked=False
        for line in Path('/proc/locks').read_text().splitlines():
            for field in line.split():
                if field.count(':')==2:
                    a,b,i=field.split(':')
                    if (int(a,16),int(b,16),int(i))==key:
                        locked=True
print(json.dumps([g.findtext('product_name'),metric('fb_memory_usage/free'),metric('fb_memory_usage/total'),metric('utilization/gpu_util'),processes,locked]))
"""


def probe_script(index, lock_file=""):
    return f"GPU_INDEX={str(index)!r}\nlock_file={lock_file!r}\n{PROBE}".encode()


def sample(device):
    item = HOSTS[device]
    host, model, index = item["host"], item["model"], item["index"]
    try:
        if not host or host.startswith("-") or not model or type(index) is not int or index < 0:
            raise ValueError("Configure a host, model and GPU index in devices.json")
        row = json.loads(
            subprocess.check_output(
                [
                    "ssh",
                    "-T",
                    "-oBatchMode=yes",
                    "-oConnectTimeout=4",
                    "-oStrictHostKeyChecking=yes",
                    host,
                    "python3 -",
                ],
                input=probe_script(index, item.get("lock_file", "")),
                timeout=12,
                stderr=subprocess.DEVNULL,
            )
        )
        if len(row) != 6 or model not in row[0]:
            raise ValueError("device changed")
        return (device, int(time.time()), *row[1:])
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return (device, int(time.time()), None, None, None, None, None)


def collect(force=False):
    if not s.DB.exists():
        return
    if not any(item["host"] for item in HOSTS.values()) and not force:
        return
    now = int(time.time())
    with s.transaction(False) as c:
        active = c.execute(
            """SELECT 1 FROM work w JOIN windows d ON d.id=w.task
            WHERE w.state IN ('working','blocked') AND (d.deadline>? OR (d.deadline IS NULL AND w.updated>?)) LIMIT 1""",
            (now, now - 8100),
        ).fetchone()
    if not active and not force:
        return
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows = list(pool.map(sample, HOSTS))
    with s.transaction() as c:
        c.executemany("INSERT OR REPLACE INTO gpu_samples VALUES(?,?,?,?,?,?,?)", rows)
        c.execute("DELETE FROM gpu_samples WHERE ts<?", (now - 14 * 86400,))
    print(json.dumps(rows))
    missing = [row[0] for row in rows if row[2] is None]
    if missing:
        print("GPU telemetry unavailable for " + ", ".join(missing), file=sys.stderr)
        if len(missing) == len(rows):
            raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--once", action="store_true", help="Sample even if no work is active"
    )
    collect(parser.parse_args().once)
