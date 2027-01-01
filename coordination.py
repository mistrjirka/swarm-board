"""Lightweight peer diagnosis and compact snapshots. No automatic reassignment."""

import hashlib
import json
import time
from collections import OrderedDict
from threading import Lock
from typing import Any, Literal

import swarm as s

SCHEMA = """
CREATE TABLE IF NOT EXISTS investigations(
 work INTEGER PRIMARY KEY REFERENCES work(id), phase TEXT NOT NULL, criterion TEXT NOT NULL,
 question TEXT NOT NULL, peer TEXT, answer TEXT, updated INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS observations(
 work INTEGER REFERENCES work(id),criterion TEXT, mechanism TEXT, note TEXT,
 PRIMARY KEY(work,criterion,mechanism));
CREATE TABLE IF NOT EXISTS pending_direct(
 id INTEGER PRIMARY KEY, target TEXT NOT NULL COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS pending_by_target ON pending_direct(target,id);
CREATE TABLE IF NOT EXISTS identities(
 role TEXT PRIMARY KEY COLLATE NOCASE, agent TEXT NOT NULL);
"""


def inbox(c, agent):
    # A queue revision never acknowledges messages. Do not lose gaps to a high cursor.
    count, first, last = c.execute(
        "SELECT count(*),min(id),max(id) FROM pending_direct WHERE target=?", (agent,)
    ).fetchone()
    if not count:
        return {"count": 0}
    return dict(
        count=count,
        latest=last,
        read=dict(agent=agent, after=first - 1, mentions_only=True, pending_only=True),
    )


def role(agent: str, role: str) -> dict[str, Any]:
    """Bind a stable role once or look it up on reconnect. Use the returned agent label for all tools. Never transfers tasks. Use distinct roles for simultaneous sessions."""
    agent = s.label(agent)
    role = s.label(role)
    with s.transaction() as c:
        existing = c.execute(
            "SELECT role FROM identities WHERE agent=? COLLATE NOCASE", (agent,)
        ).fetchone()
        if existing and existing[0].lower() != role.lower():
            raise ValueError(
                f"{agent} already uses role={existing[0]}. Reuse it or choose a separate label."
            )
        c.execute("INSERT OR IGNORE INTO identities VALUES(?,?)", (role, agent))
        owner = c.execute(
            "SELECT agent FROM identities WHERE role=?", (role,)
        ).fetchone()[0]
        return dict(
            agent=owner,
            unread_direct=inbox(c, owner),
            # Take the push boundary in the same snapshot as the inbox.
            channel_after=c.execute(
                "SELECT coalesce(max(id),0) FROM events"
            ).fetchone()[0],
            role=role,
            active_work=[
                dict(x)
                for x in c.execute(
                    "SELECT id,task,state,resource,updated FROM work WHERE agent=? AND state IN ('working','blocked')",
                    (owner,),
                )
            ],
            instruction="Use this agent label on every call. Read unread_direct.read if present. Check live work before resuming your role. Keep one wake mechanism active throughout swarm work, including after final replies. Use lab-watch NAME --task ROOT --after ID in a completion-notifying background tool, or verified native push. On activity rearm with next_after before processing.",
        )


def record(c, row, phase, note, criterion, mechanism, now):
    work = row["id"]
    previous = c.execute(
        "SELECT * FROM investigations WHERE work=?", (work,)
    ).fetchone()
    if not phase:
        return None
    if phase not in ("exploration", "progress", "stagnation"):
        raise ValueError("Invalid phase")
    criterion = " ".join(criterion.lower().split())
    mechanism = " ".join(mechanism.lower().split())
    if phase == "progress":
        c.execute("DELETE FROM observations WHERE work=?", (work,))
        c.execute("DELETE FROM investigations WHERE work=?", (work,))
        return "progress"
    if phase == "exploration" and (criterion or mechanism):
        if not (criterion and mechanism):
            raise ValueError("For a failed check give both criterion and mechanism")
        c.execute(
            "INSERT OR REPLACE INTO observations VALUES(?,?,?,?)",
            (work, criterion, mechanism, note),
        )
        rows = c.execute(
            "SELECT mechanism FROM observations WHERE work=? AND criterion=?",
            (work, criterion),
        ).fetchall()
        if len(rows) > 1:
            phase = "stagnation"
    if previous and previous["phase"] in ("stagnation", "reviewing", "answered"):
        return previous["phase"]
    if phase == "stagnation" and not criterion:
        raise ValueError("Name the repeated failing criterion")
    c.execute(
        "INSERT OR REPLACE INTO investigations VALUES(?,?,?,?,NULL,NULL,?)",
        (work, phase, criterion, note, now),
    )
    if phase == "stagnation":
        s.emit(
            c,
            row["agent"],
            f"T{row['task']} W{work} needs an independent diagnosis: {criterion}. {note} Volunteer with diagnosis(agent=NAME,work={work},action=take). Examine existing evidence first.",
        )
    return phase


def diagnosis(
    agent: str, work: int, action: Literal["take", "answer", "release"], note: str = ""
) -> dict[str, Any]:
    """Volunteer for one independent desk review, answer with a falsifiable alternative, or release it. No hardware or edit permission. Owner continues working."""
    agent = s.actor(agent)
    with s.transaction() as c:
        row = c.execute(
            """SELECT i.*,w.agent,w.task,w.state FROM investigations i JOIN work w ON w.id=i.work WHERE i.work=?""",
            (work,),
        ).fetchone()
        if (
            not row
            or row["state"] not in ("working", "blocked")
            or row["agent"] == agent
        ):
            raise ValueError("Need another agent's active request")
        t = row["task"]
        now = int(time.time())
        s.task_row(c, t)
        if action == "take":
            if s.timing(c, t, now)["expired"]:
                raise ValueError("Deadline reached")
            if row["phase"] != "stagnation":
                return dict(
                    granted=row["phase"] == "reviewing" and row["peer"] == agent,
                    phase=row["phase"],
                    peer=row["peer"],
                )
            phase = "reviewing"
        else:
            if (
                row["peer"] != agent
                or row["phase"] != "reviewing"
                or action not in ("release", "answer")
            ):
                raise ValueError("No matching review")
            phase = "answered" if action == "answer" else "stagnation"
        answer = s.clean(note) if action == "answer" else None
        c.execute(
            "UPDATE investigations SET phase=?,peer=?,answer=?,updated=? WHERE work=?",
            (phase, None if action == "release" else agent, answer, now, work),
        )
        s.emit(
            c,
            agent,
            f"T{t} W{work} diagnosis {action}: {answer or row['criterion']}",
            row["agent"],
        )
        return dict(
            granted=True,
            phase=phase,
            question=row["question"],
            criterion=row["criterion"],
            owner=row["agent"],
            evidence=[
                dict(r)
                for r in c.execute(
                    "SELECT mechanism,note FROM observations WHERE work=? AND criterion=?",
                    (work, row["criterion"]),
                )
            ],
        )


_cache = OrderedDict()
_lock = Lock()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:20]


def board_sync(agent: str, since: str = "") -> dict[str, Any]:
    """Open queue plus unread_direct even on an empty delta. Call read with unread_direct.read if present. Pass back revision for changes and removed IDs. Unknown revision gives full snapshot. Check absolute deadlines before launch. When request_id changes read user_requests via task_list(task=ID) and check for missed requirements."""
    import hardware
    import resources

    agent = s.actor(agent)
    now = int(time.time())
    tasks = {}
    s.check_in(agent)
    with s.transaction(False) as c:
        seen = s.last_seen(c, now)
        inventory = resources.catalog(c, now)
        for t in c.execute("""SELECT t.id,t.parent,t.priority,t.goal,t.parallel,b.deadline,b.wrap,
         r.root,(SELECT max(id) FROM user_requests WHERE root=r.root) AS request_id
         FROM tasks t JOIN windows b USING(id) JOIN task_roots r USING(id) WHERE t.closed IS NULL ORDER BY priority DESC,t.id"""):
            end = t["deadline"]
            phase = (
                "expired"
                if end and end <= now
                else "wrap"
                if t["wrap"] and t["wrap"] <= now
                else "open"
            )
            work = []
            for w in c.execute(
                """SELECT w.id,w.agent,w.state,w.approach,w.resource,w.updated,w.note,
              i.phase,i.criterion,i.peer,i.question,i.answer FROM work w LEFT JOIN investigations i ON i.work=w.id
              WHERE w.task=? AND w.state IN ('working','blocked') ORDER BY w.id""",
                (t["id"],),
            ):
                item = dict(
                    work=w["id"],
                    agent=w["agent"],
                    state=w["state"],
                    presence=s.presence_state(seen.get(w["agent"].lower(),w["updated"]),now),
                    approach=w["approach"][:140],
                    resource=w["resource"][:100],
                    updated=w["updated"],
                )
                if w["note"]:
                    item["note"] = w["note"][:160]
                if w["phase"]:
                    item.update(
                        phase=w["phase"], criterion=w["criterion"], peer=w["peer"]
                    )
                if w["phase"] == "stagnation":
                    item["question"] = w["question"][:300]
                if w["agent"] == agent and w["answer"]:
                    item["answer"] = w["answer"]
                if w["state"] == "blocked":
                    item["dependency"] = w["note"][:200]
                work.append(item)
            last = c.execute(
                "SELECT id,state,agent,note FROM work WHERE task=? AND state NOT IN ('working','blocked') ORDER BY updated DESC,id DESC LIMIT 1",
                (t["id"],),
            ).fetchone()
            tasks[t["id"]] = dict(
                last_result=dict(
                    work=last["id"],
                    agent=last["agent"],
                    state=last["state"],
                    note=last["note"][:180],
                )
                if last
                else None,
                task=t["id"],
                parent=t["parent"],
                root=t["root"],
                request_id=t["request_id"],
                resources=[key for key, entry in inventory.items() if t["root"] in entry["roots"]],
                goal=t["goal"][:180],
                priority=t["priority"],
                parallel=bool(t["parallel"]),
                phase=phase,
                deadline=s.utc(end),
                wrap_at=s.utc(t["wrap"]),
                work=work,
            )
        reviews = [
            row[0]
            for row in c.execute(
                """SELECT i.work FROM investigations i JOIN work w ON w.id=i.work
          WHERE i.peer=? AND i.phase='reviewing' AND w.state IN ('working','blocked')""",
                (agent,),
            )
        ]
        unread = inbox(c, agent)
        handoffs = hardware.offers(c, now, agent=agent)
        due = c.execute("SELECT due FROM reviews WHERE agent=?", (agent,)).fetchone()
    current = {k: digest(v) for k, v in tasks.items()}
    revision = digest([agent, current])
    with _lock:
        base = _cache.get((agent, since))
        _cache[agent, revision] = current
        if len(_cache) > 256:
            _cache.popitem(last=False)
    return dict(
        revision=revision,
        unread_direct=unread,
        gpu_handoffs=handoffs,
        resources=inventory,
        full=base is None,
        changed=[t for k, t in tasks.items() if (base or {}).get(k) != current[k]],
        removed=sorted(set(base or {}) - set(tasks)),
        diagnoses=reviews,
        review_due=s.utc(due[0]) if due else None,
        needs_peer=[
            w["work"]
            for t in tasks.values()
            if t["phase"] == "open"
            for w in t["work"]
            if w.get("phase") == "stagnation" and w["agent"] != agent
        ],
    )
