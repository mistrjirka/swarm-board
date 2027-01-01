"""Small, expiring observations, separate from task ownership and device load."""

from typing import Literal
import time

Stage = Literal["preparing", "running", "scoring", "waiting", "reading", "editing"]
SCHEMA = """
CREATE TABLE IF NOT EXISTS board_notices(event INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS client_activity(
 agent TEXT PRIMARY KEY COLLATE NOCASE, action TEXT NOT NULL, observed INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS work_activity(
 work INTEGER PRIMARY KEY REFERENCES work(id), stage TEXT NOT NULL,
 device TEXT, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS resource_requests(
 work INTEGER PRIMARY KEY REFERENCES work(id), device TEXT NOT NULL, expires INTEGER NOT NULL);
CREATE TRIGGER IF NOT EXISTS clear_resource_request AFTER UPDATE OF state ON work
 WHEN NEW.state NOT IN ('working','blocked')
 BEGIN DELETE FROM resource_requests WHERE work=NEW.id; END;
CREATE TRIGGER IF NOT EXISTS clear_work_activity AFTER UPDATE OF state ON work
 BEGIN DELETE FROM work_activity WHERE work=NEW.id; END;
"""
READ_WINDOW = 20
STAGE_WINDOW = 15 * 60


def report(c, work, stage, now, device=None, duration=STAGE_WINDOW):
    c.execute(
        """INSERT OR REPLACE INTO work_activity(work,stage,device,expires)
           VALUES(?,?,?,?)""",
        (work, stage, device, now + duration),
    )


def observed(c, agent, action, now):
    c.execute(
        "INSERT OR REPLACE INTO client_activity(agent,action,observed) VALUES(?,?,?)",
        (agent, action, now),
    )


def client_actions(c, now):
    return {
        name.lower(): action
        for name, action in c.execute(
            "SELECT agent,action FROM client_activity WHERE observed>? AND observed<=?",
            (now - READ_WINDOW, now),
        )
    }


def recent_requests(c, now):
    return [
        dict(row)
        for row in c.execute(
            """SELECT a.device,w.id AS work,w.agent,a.expires FROM resource_requests a
           JOIN work w ON w.id=a.work JOIN windows d ON d.id=w.task
           WHERE a.expires>? AND w.state IN ('working','blocked')
           AND (d.deadline IS NULL OR d.deadline>?) ORDER BY a.expires""",
            (now, now),
        )
    ]


def stages(c, now):
    return {
        work: dict(stage=stage, device=device)
        for work, stage, device in c.execute(
            """SELECT a.work,a.stage,a.device FROM work_activity a JOIN work w ON w.id=a.work
           JOIN windows d ON d.id=w.task WHERE a.expires>? AND w.state IN ('working','blocked')
           AND (d.deadline IS NULL OR d.deadline>?)""",
            (now, now),
        )
    }


def launcher_stage(work, stage, device, duration=STAGE_WINDOW):
    """The supervisor can report activity, never extend the agent's presence."""
    import swarm

    with swarm.transaction() as c:
        if stage:
            report(c, work, stage, int(time.time()), device, duration)
        else:
            c.execute(
                "DELETE FROM work_activity WHERE work=? AND device=?", (work, device)
            )


def describe_device(item):
    """Keep reservation, instantaneous load and owner attribution independent."""
    sample = item["sample"]
    booked = bool(item["reservations"])
    locked = (item.get("lock") or {}).get("held") or (sample and sample["locked"])
    if item["offers"] and not booked:
        return "handoff", "Handoff"
    if sample and sample["busy"] > 10:
        return ("loaded", "Active") if booked else ("unowned", "Active · unbooked")
    if locked:
        label = "Locked" if booked else "Locked · unbooked"
        return "locked", label + (" · low load" if sample else "")
    if booked:
        return "reserved", "Reserved · low load" if sample else "Reserved"
    if sample:
        return "low", "Low load"
    if item.get("lock") and item["lock"]["held"] is False:
        return "free", "Unlocked"
    return "unknown", "Unknown"
