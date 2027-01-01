"""Sample approved devices from the board host. No shell inputs from the message board."""

import argparse
import json
import subprocess
import time
import sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

import swarm as s

# Local operator allowlist only. Never infer permission from a reservation.
from hardware import SETTINGS as HOSTS

PROBE = Path(__file__).with_name("device_probe.py").read_text()
SSH_DIR = Path.home() / ".cache/swarm-board/ssh"
PROBE_TIMEOUT = 90


def probe_script(index, lock_file="", amd_id=None):
    return f"{PROBE}\nreport({index!r}, {lock_file!r}, {amd_id!r})\n".encode()


def probe_command(host):
    if host == "local":
        return [sys.executable, "-"]
    if not host or host.startswith("-"):
        raise ValueError("Invalid probe destination")
    SSH_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    return [
        "ssh",
        "-T",
        "-oBatchMode=yes",
        "-oConnectTimeout=8",
        "-oStrictHostKeyChecking=yes",
        "-oControlMaster=auto",
        "-oControlPersist=180",
        f"-oControlPath={SSH_DIR}/%C",
        "-oServerAliveInterval=15",
        "-oServerAliveCountMax=2",
        host,
        "python3 -",
    ]


def sample(device):
    item = HOSTS[device]
    try:
        index = item.get("index", 0)
        amd_id = item.get("amd_id")
        expected = amd_id or item["model"]
        if not expected or type(index) is not int or index < 0:
            raise ValueError("Check device model and index")
        raw = subprocess.check_output(
            probe_command(item["host"]),
            input=probe_script(index, item.get("lock_file", ""), amd_id),
            timeout=PROBE_TIMEOUT,
            stderr=subprocess.DEVNULL,
        )
        row = json.loads(raw)
        if not isinstance(row, list) or len(row) != 6 or expected not in row[0]:
            raise ValueError("Unexpected device or malformed probe response")
        if type(row[3]) is not int or not 0 <= row[3] <= 100:
            raise ValueError("Missing or invalid load")
        if any(
            value is not None and (type(value) is not int or value < 0)
            for value in (row[1], row[2], row[4])
        ):
            raise ValueError("Invalid device counters")
        return (device, int(time.time()), *row[1:])
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        subprocess.SubprocessError,
    ) as exc:
        print(f"{device}: probe failed ({type(exc).__name__})", file=sys.stderr)
        return (device, int(time.time()), None, None, None, None, None)


def collect(force=False):
    if not s.DB.exists():
        return
    now = int(time.time())
    devices = list(HOSTS)
    if not force:
        with s.transaction(False) as c:
            from hardware import live

            needed = {b["device"] for b in live(c, None, now)}
            needed.update(
                row[0]
                for row in c.execute(
                    """
                SELECT DISTINCT a.device FROM current_resources a JOIN task_roots r USING(root)
                JOIN work w ON w.task=r.id JOIN windows d ON d.id=w.task
                WHERE w.state IN ('working','blocked')
                  AND (d.deadline>? OR (d.deadline IS NULL AND w.updated>?))
            """,
                    (now, now - s.REVIEW - s.GRACE),
                )
            )
        devices = [d for d in devices if d in needed and HOSTS[d].get("host")]
    if not devices:
        return
    rows = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for future in as_completed([pool.submit(sample, d) for d in devices]):
            row = future.result()
            rows.append(row)
            # Do not delay a local reading while a remote machine connects.
            with s.transaction() as c:
                c.execute(
                    "INSERT OR REPLACE INTO gpu_samples VALUES(?,?,?,?,?,?,?)", row
                )
    with s.transaction() as c:
        c.execute("DELETE FROM gpu_samples WHERE ts<?", (now - 14 * 86400,))
    print(json.dumps(rows))
    missing = [row[0] for row in rows if row[4] is None]
    if missing:
        print("GPU telemetry unavailable for " + ", ".join(missing), file=sys.stderr)
    return len(missing) < len(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--once", action="store_true", help="Sample even if no work is active"
    )
    parser.add_argument(
        "--watch", action="store_true", help="Keep connections warm between samples"
    )
    args = parser.parse_args()
    if args.watch and args.once:
        parser.error("Choose --watch or --once")
    if not args.watch:
        raise SystemExit(1 if collect(args.once) is False else 0)
    while True:
        started = time.monotonic()
        collect()
        time.sleep(max(5, 60 - (time.monotonic() - started)))
