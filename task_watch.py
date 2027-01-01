"""One task-scoped wake per background command, adapted from wait-board-task.py.

Completion wakes a host that supports background tool notifications. The client
rearms with next_after before handling the batch. No receipts or heartbeats.
"""

from contextlib import closing
import fcntl
import json
import re
import sqlite3
import time

import swarm

TASK = re.compile(r"(?<!\w)(?:T|task\s*#?)([0-9]{1,18})\b", re.I)
TREE = """WITH RECURSIVE tree(id) AS (
    SELECT ? UNION SELECT t.id FROM tasks t JOIN tree ON t.parent=tree.id
) SELECT id FROM tree"""


def scan(db, agent, task, cursor, direct=False, topic="", all_broadcasts=False):
    """Read the task and one bounded page from the same SQLite snapshot."""
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2)) as c:
        c.execute("BEGIN")
        state = c.execute(
            "SELECT closed,deadline FROM tasks JOIN windows USING(id) WHERE id=?",
            (task,),
        ).fetchone()
        if not state:
            raise ValueError(f"Unknown task T{task}")
        closed, deadline = state
        if closed is not None:
            return "closed", cursor, []
        if deadline is not None and deadline <= time.time():
            return "expired", cursor, []
        rows = c.execute(
            """SELECT e.id,e.agent,e.target,e.body,p.agent FROM events e
               LEFT JOIN events p ON p.id=e.reply
               WHERE e.kind='message' AND e.id>? ORDER BY e.id LIMIT 200""",
            (cursor,),
        ).fetchall()
        if not rows:
            return "waiting", cursor, []
        tree = {row[0] for row in c.execute(TREE, (task,))}
    matches = []
    me = agent.casefold()
    for cursor, sender, target, body, parent in rows:
        if sender.casefold() == me:
            continue
        target = (target or "").strip().casefold()
        if target == me:
            reason = "direct"
        elif target not in ("", "all", "@all", "*"):
            continue
        elif parent and parent.casefold() == me:
            reason = "reply"
        elif direct:
            continue
        elif all_broadcasts:
            reason = "broadcast"
        elif any(int(t) in tree for t in TASK.findall(body or "")):
            reason = "task"
        elif topic and topic.casefold() in (body or "").casefold():
            reason = "topic"
        else:
            continue
        matches.append({"id": cursor, "agent": sender, "reason": reason})
        if len(matches) == 50:
            break
    return "waiting", cursor, matches


def wait(db, agent, task, after, settle, direct=False, topic="", all_broadcasts=False):
    cursor = after
    batch = []
    ready = None
    failures = 0
    while True:
        try:
            state, last, matches = scan(
                db, agent, task, cursor, direct, topic, all_broadcasts
            )
            failures = 0
        except sqlite3.OperationalError as exc:
            failures += 1
            if failures >= 30:
                raise RuntimeError(
                    f"Board not readable. Resume from --after {after}: {exc}"
                ) from exc
            time.sleep(2)
            continue
        if state != "waiting":
            return dict(task=task, state=state, rearm=False)
        if matches and ready is None:
            ready = time.monotonic() + settle
        batch.extend(matches)
        if len(batch) >= 50 or (ready is not None and time.monotonic() >= ready):
            # Leave any overflow and anything committed after the snapshot for
            # the next invocation. The wake cursor never advances MCP receipts.
            boundary = batch[49]["id"] if len(batch) > 50 else last
            return dict(
                task=task,
                state="activity",
                messages=batch[:50],
                read_after=batch[0]["id"] - 1,
                next_after=boundary,
                rearm=True,
                instruction="Rearm in background with --after next_after now. Read through the last alert ID via MCP. Ignore duplicates.",
            )
        if last == cursor:
            time.sleep(2 if ready is None else min(2, max(0, ready - time.monotonic())))
        cursor = last


def run(args):
    agent = swarm.label(args.watch)
    if not 0 < args.task < 2**63 or not 0 <= args.settle <= 300:
        raise ValueError("Choose a positive task ID and 0 to 300 settle seconds")
    if not args.status and (args.after is None or not 0 <= args.after < 2**63):
        raise ValueError(
            "Supply --after with the previous next_after or first role.watch_after"
        )
    db = swarm.DB
    if not db.is_file():
        raise ValueError("Board database missing. Run on the board host.")
    folder = db.parent / "listeners"
    folder.mkdir(mode=0o700, exist_ok=True)
    # A kernel lock disappears on exit, even if the client kills the command.
    with (folder / f"{args.task}-{agent.casefold()}.lock").open("a") as guard:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            result = dict(state="listening", task=args.task, agent=agent, rearm=False)
        else:
            if args.status:
                result = dict(state="inactive", task=args.task, agent=agent)
            else:
                result = wait(
                    db,
                    agent,
                    args.task,
                    args.after,
                    args.settle,
                    args.mentions_only,
                    args.topic,
                    args.all_broadcasts,
                )
    print(json.dumps(result, ensure_ascii=False))
