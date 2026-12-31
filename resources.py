"""Task-tree membership for shared resources. Registration never configures a probe."""

import json
import os
from pathlib import Path
import re
import socket
import time
from typing import Any

import swarm as s

SCHEMA = """
CREATE TABLE IF NOT EXISTS task_resources(
 root INTEGER NOT NULL REFERENCES tasks(id), device TEXT NOT NULL, kind TEXT NOT NULL,
 capacity INTEGER NOT NULL CHECK(capacity>0), owner TEXT NOT NULL,
 PRIMARY KEY(root,device));
CREATE INDEX IF NOT EXISTS resource_name ON task_resources(device);
CREATE VIEW IF NOT EXISTS current_resources AS
 SELECT r.*,d.deadline FROM task_resources r JOIN tasks t ON t.id=r.root JOIN windows d ON d.id=r.root
 WHERE t.closed IS NULL;
"""


def root_for(c, task):
    row = c.execute("SELECT root FROM task_roots WHERE id=?", (task,)).fetchone()
    if not row:
        raise ValueError("Unknown task")
    return row[0]


def canonical(value):
    name = value.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.:/-]{0,95}", name):
        raise ValueError("Use a stable resource key such as host/npu0")
    return name


def location(device):
    """Expose only the operator's display alias, never a probe destination."""
    import hardware as hw

    host = hw.SETTINGS.get(device, {}).get("machine")
    if not host and "/" in device:
        host = device.partition("/")[0]
    local = socket.gethostname().lower()
    where = (
        "unlabeled"
        if not host
        else ("local" if host.lower() in (local, local.split(".")[0]) else "remote")
    )
    return dict(host=host, location=where)


def qualified(device, host):
    import hardware as hw

    key = canonical(device)
    if host:
        host = canonical(host)
        if "/" in host or host in ("local", "localhost", "remote"):
            raise ValueError("Supply the machine's stable name")
        if key in hw.CAPACITY:
            if location(key)["host"] != host:
                raise ValueError("Use the configured machine label or omit host")
        elif "/" not in key:
            key = canonical(f"{host}/{key}")
        elif key.partition("/")[0] != host:
            raise ValueError("Device key and machine disagree")
    if "/" in key and (not key.partition("/")[2] or "//" in key):
        raise ValueError("Expected host/device")
    return key


def resource_register(
    agent: str,
    task: int,
    device: str,
    kind: str,
    capacity: int = 1,
    remove: bool = False,
    host: str = "",
) -> dict[str, Any]:
    """Share a resource with this task tree. Pass host and device separately or one stable host/device key. Reserve with the returned device. Use a display name, never credentials or an SSH command. Kind is free-form (npu, cpu, gpu, simulator...). Capacity is simultaneous slots. Never starts jobs or probes. Owner or root creator may remove an unused registration."""
    import hardware as hw

    agent = s.actor(agent)
    device, kind = qualified(device, host), canonical(kind)
    if not 1 <= capacity <= 2147483647:
        raise ValueError("Use a positive slot count")
    with s.transaction() as c:
        now = int(time.time())
        t = s.task_row(c, task)
        root = root_for(c, task)
        creator = s.task_row(c, root)["creator"]
        if s.timing(c, task, now)["expired"] and not remove:
            raise ValueError("Task expired")
        own = c.execute(
            "SELECT * FROM task_resources WHERE root=? AND device=?", (root, device)
        ).fetchone()
        if remove:
            if not own or agent not in (creator, own["owner"]):
                raise ValueError("Registration owner or root creator required")
            if hw.live(c, device, now) or hw.offers(c, now, device=device):
                raise ValueError("Finish reservations and offers first")
            c.execute(
                "DELETE FROM task_resources WHERE root=? AND device=?", (root, device)
            )
            return dict(root=root, removed=True)
        if (
            agent not in (creator, t["creator"])
            and not c.execute(
                """SELECT 1 FROM work w JOIN task_roots r ON w.task=r.id JOIN windows d ON d.id=w.task
            WHERE r.root=? AND w.agent=? AND w.state='working'
            AND (d.deadline IS NULL OR d.deadline>?)""",
                (root, agent, now),
            ).fetchone()
        ):
            raise ValueError("Task creator or active contributor required")
        if device in hw.CAPACITY and (kind != "gpu" or capacity != hw.CAPACITY[device]):
            raise ValueError("Use the configured GPU kind and capacity")
        conflict = c.execute(
            """SELECT kind,capacity FROM current_resources
            WHERE device=? AND (kind<>? OR capacity<>?) AND (deadline IS NULL OR deadline>?)""",
            (device, kind, capacity, now),
        ).fetchone()
        if conflict:
            raise ValueError(
                f"Already registered as {conflict['kind']} with {conflict['capacity']} slots"
            )
        if not own:
            c.execute(
                "INSERT INTO task_resources VALUES(?,?,?,?,?)",
                (root, device, kind, capacity, agent),
            )
        return dict(
            root=root,
            device=device,
            kind=kind,
            capacity=capacity,
            created=not own,
            **location(device),
        )


LOCK_CONFIG = Path.home() / ".config/swarm-board/locks.json"
LOCK_TABLE = Path("/proc/locks")


def lock_counts(lines):
    """Count granted and queued flock requests by filesystem and inode."""
    counts = {}
    for line in lines:
        fields = line.split()
        waiting = fields[1:2] == ["->"]
        record = fields[2 if waiting else 1:]
        if len(record) < 5 or record[0] != "FLOCK":
            continue
        try:
            major, minor, inode = record[4].split(":")
            key = int(major, 16), int(minor, 16), int(inode)
        except ValueError:
            continue
        state = counts.setdefault(key, dict(held=False, waiting=0))
        if waiting:
            state["waiting"] += 1
        else:
            state["held"] = True
    return counts


def observe_locks(inventory):
    """Only operator-configured local paths. Never open or acquire the lock."""
    try:
        paths = json.loads(LOCK_CONFIG.read_text())
    except (OSError, ValueError):
        return
    if not isinstance(paths, dict):
        return
    counts = None
    for name, item in inventory.items():
        if item["location"] != "local" or name not in paths:
            continue
        item["lock"] = dict(held=None, waiting=None)
        try:
            st = Path(paths[name]).expanduser().stat()
            if counts is None:
                with LOCK_TABLE.open() as table:
                    counts = lock_counts(table)
        except (OSError, ValueError, TypeError, RuntimeError):
            continue
        key = os.major(st.st_dev), os.minor(st.st_dev), st.st_ino
        item["lock"] = counts.get(key, dict(held=False, waiting=0))


def catalog(c, now, root=None):
    import hardware as hw

    result = {}
    for row in c.execute(
        "SELECT * FROM current_resources WHERE deadline IS NULL OR deadline>? ORDER BY device,root",
        (now,),
    ):
        name = row["device"]
        if name not in result:
            result[name] = dict(
                **location(name),
                kind=row["kind"],
                capacity=row["capacity"],
                roots=[],
                reservations=hw.live(c, name, now),
                offers=hw.offers(c, now, device=name),
            )
        result[name]["roots"].append(row["root"])
    selected = {k: v for k, v in result.items() if root is None or root in v["roots"]}
    observe_locks(selected)
    return selected


def resource_status(task: int | None = None) -> dict[str, Any]:
    """List task-tree resources, global bookings and pending transfers. Omit task to discover shared keys. Configured GPU names are optional operator inventory. Optional lock.held and lock.waiting describe a local host queue separately from bookings. Neither measures utilization."""
    import hardware as hw

    with s.transaction(False) as c:
        root = root_for(c, task) if task is not None else None
        return dict(
            root=root,
            resources=catalog(c, int(time.time()), root),
            configured_gpus={
                k: dict(capacity=v, **location(k)) for k, v in hw.CAPACITY.items()
            },
        )


def slots(c, device, work):
    import hardware as hw

    row = c.execute(
        """SELECT a.capacity FROM work w JOIN task_roots r ON r.id=w.task
        JOIN current_resources a ON a.root=r.root WHERE w.id=? AND a.device=?""",
        (work, device),
    ).fetchone()
    return row[0] if row else hw.CAPACITY.get(device)
