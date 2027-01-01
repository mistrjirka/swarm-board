"""Transactional work queue in the board database. Labels are cooperative identities."""

import activity
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

DB = Path.home() / ".local/state/lab-board/board.sqlite"
REVIEW = 7200
GRACE = 900
PRESENCE_TIMEOUT = 3600


def setup(path):
    import coordination
    import hardware
    import resources

    global DB
    DB = path
    with closing(sqlite3.connect(DB, timeout=10)) as db:
        db.executescript("""
  CREATE TABLE IF NOT EXISTS agent_seen(
    agent TEXT PRIMARY KEY COLLATE NOCASE, seen INTEGER NOT NULL);
  CREATE TABLE IF NOT EXISTS tasks(
   id INTEGER PRIMARY KEY, parent INTEGER REFERENCES tasks(id), creator TEXT NOT NULL,
   goal TEXT NOT NULL, check_result TEXT NOT NULL, priority INTEGER NOT NULL,
   parallel INTEGER NOT NULL, invited TEXT NOT NULL, created INTEGER NOT NULL,
   closed INTEGER, conclusion TEXT);
  CREATE TABLE IF NOT EXISTS user_requests(
   id INTEGER PRIMARY KEY, root INTEGER NOT NULL REFERENCES tasks(id),
   agent TEXT NOT NULL, text TEXT NOT NULL, created INTEGER NOT NULL);
  CREATE INDEX IF NOT EXISTS requests_by_root ON user_requests(root,id);
  CREATE VIEW IF NOT EXISTS task_roots AS
    WITH RECURSIVE tree(id,root) AS (
      SELECT id,id FROM tasks WHERE parent IS NULL
      UNION ALL SELECT t.id,p.root FROM tasks t JOIN tree p ON t.parent=p.id
    ) SELECT * FROM tree;
  CREATE TABLE IF NOT EXISTS work(
   id INTEGER PRIMARY KEY, task INTEGER NOT NULL REFERENCES tasks(id), agent TEXT NOT NULL,
   approach TEXT NOT NULL, resource TEXT NOT NULL, state TEXT NOT NULL,
   note TEXT NOT NULL DEFAULT '', updated INTEGER NOT NULL);
  CREATE TABLE IF NOT EXISTS task_actor(
    task INTEGER PRIMARY KEY REFERENCES tasks(id), agent TEXT NOT NULL);
  CREATE TRIGGER IF NOT EXISTS claim_actor AFTER INSERT ON work BEGIN
    INSERT INTO task_actor VALUES(NEW.task,NEW.agent)
    ON CONFLICT(task) DO UPDATE SET agent=excluded.agent;
  END;
  CREATE TRIGGER IF NOT EXISTS change_actor AFTER UPDATE OF state ON work
  WHEN OLD.state<>NEW.state BEGIN
    INSERT INTO task_actor VALUES(NEW.task,NEW.agent)
    ON CONFLICT(task) DO UPDATE SET agent=excluded.agent;
  END;
  CREATE UNIQUE INDEX IF NOT EXISTS active_owner ON work(task,agent)
   WHERE state IN ('working','blocked');
  CREATE TABLE IF NOT EXISTS budgets(task INTEGER PRIMARY KEY REFERENCES tasks(id),deadline INTEGER NOT NULL,wrap INTEGER NOT NULL);
  CREATE TABLE IF NOT EXISTS deadline_notices(work INTEGER, deadline INTEGER, phase TEXT, PRIMARY KEY(work,deadline,phase));
  CREATE VIEW IF NOT EXISTS windows AS
    WITH RECURSIVE tree(id,deadline,wrap) AS (
      SELECT t.id,b.deadline,b.wrap FROM tasks t LEFT JOIN budgets b ON b.task=t.id WHERE t.parent IS NULL
      UNION ALL
      SELECT t.id,
        CASE WHEN b.deadline IS NULL OR p.deadline<=b.deadline THEN p.deadline ELSE b.deadline END,
        CASE WHEN b.wrap IS NULL OR p.wrap<=b.wrap THEN p.wrap ELSE b.wrap END
      FROM tree p JOIN tasks t ON t.parent=p.id LEFT JOIN budgets b ON b.task=t.id
    ) SELECT * FROM tree;
  CREATE TABLE IF NOT EXISTS reviews(agent TEXT PRIMARY KEY,due INTEGER NOT NULL,notified INTEGER);
  """)
        db.executescript(coordination.SCHEMA + hardware.SCHEMA + resources.SCHEMA + activity.SCHEMA)


@contextmanager
def transaction(write=True):
    with closing(sqlite3.connect(DB, timeout=10)) as c, c:
        c.row_factory = sqlite3.Row
        c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield c


def label(s):
    s = s.strip().removeprefix("@")
    if not re.fullmatch(r"[\w.-]{1,64}", s) or s.lower() in ("all", "lab-board-clock"):
        raise ValueError("Use a unique agent label")
    # Resolve spelling against existing work without rewriting history.
    if DB.exists():
        with closing(sqlite3.connect(DB, timeout=10)) as db:
            rows = db.execute(
                "SELECT DISTINCT agent FROM work WHERE agent=? COLLATE NOCASE AND state IN ('working','blocked')",
                (s,),
            ).fetchall()
            if len(rows) > 1:
                if (s,) in rows:
                    return s
                raise ValueError("Ambiguous active labels, use the exact spelling")
            if rows:
                return rows[0][0]
            prev = db.execute(
                "SELECT agent FROM events WHERE agent=? COLLATE NOCASE ORDER BY id LIMIT 1",
                (s,),
            ).fetchone()
            if prev:
                return prev[0]
    return s


# One MCP stdio process per client, including each fork of the SSH bridge.
# Only role() opts in. Legacy tools can still inspect an unbound board.
bound_agent = None


def actor(value):
    name = label(value)
    if bound_agent:
        if name.lower() != bound_agent.lower():
            raise ValueError(
                f"This connection uses agent={bound_agent}. Use that label for every tool."
            )
        return bound_agent
    return name


def clean(s):
    s = " ".join(s.split())
    if not s:
        raise ValueError("Provide non-empty text")
    return s


def emit(c, agent, body, target=""):
    result = c.execute(
        "INSERT INTO events(kind,agent,target,body) VALUES('message',?,?,?)",
        (agent, target, body),
    )
    c.execute("INSERT INTO board_notices(event) VALUES(?)", (result.lastrowid,))


def task_row(c, task):
    r = c.execute("SELECT * FROM tasks WHERE id=?", (task,)).fetchone()
    if not r:
        raise ValueError("Unknown task")
    if r["closed"] is not None:
        raise ValueError("Task closed")
    return r


def active(c, task):
    return c.execute(
        "SELECT * FROM work WHERE task=? AND state IN ('working','blocked')", (task,)
    ).fetchall()


def clear_review(c, agent):
    c.execute(
        "DELETE FROM reviews WHERE agent=? AND NOT EXISTS (SELECT 1 FROM work WHERE agent=? AND state IN ('working','blocked'))",
        (agent, agent),
    )


def utc(seconds):
    return (
        datetime.fromtimestamp(seconds, timezone.utc).isoformat()
        if seconds is not None
        else None
    )


def timing(c, task, now):
    row = c.execute("SELECT deadline,wrap FROM windows WHERE id=?", (task,)).fetchone()
    end, wrap = row
    return dict(
        deadline=utc(end),
        wrap_at=utc(wrap),
        remaining_seconds=None if end is None else max(0, end - now),
        expired=end is not None and end <= now,
    )


def set_budget(c, task, deadline, budget_minutes, now):
    if deadline is not None and budget_minutes is not None:
        raise ValueError("Choose deadline or budget_minutes")
    if deadline is not None:
        dt = datetime.fromisoformat(deadline)
        if dt.tzinfo is None:
            raise ValueError("Include a UTC offset or Z in the deadline")
        end = int(dt.timestamp())
    elif budget_minutes is not None:
        end = now + budget_minutes * 60
    else:
        raise ValueError("Specify a deadline or budget_minutes")
    if end <= now or end > 253402300799:
        raise ValueError("Provide a future deadline")
    wrap = end - min(900, max(1, (end - now) // 10))
    c.execute(
        """INSERT INTO budgets(task,deadline,wrap) VALUES(?,?,?)
        ON CONFLICT(task) DO UPDATE SET deadline=excluded.deadline,wrap=excluded.wrap
        WHERE budgets.deadline != excluded.deadline""",
        (task, end, wrap),
    )


def active_deadlines(c):
    # Both snapshots use the same write transaction. Comparing effective
    # deadlines handles inherited limits and excludes independently capped work.
    return {
        (row["agent"], row["task"]): row["deadline"]
        for row in c.execute("""
            SELECT w.agent,w.task,b.deadline FROM work w JOIN windows b ON b.id=w.task
            WHERE w.state IN ('working','blocked') ORDER BY w.agent,w.task
        """)
    }


def task_deadline(agent: str, task: int, deadline: str | None) -> dict[str, Any]:
    """Creator records a user-approved change to an open task's absolute ISO deadline (include offset). Pass explicit null to remove its own limit. Descendants inherit the earliest limit. Active and blocked peers receive a direct notice when their effective deadline changes."""
    agent = actor(agent)
    with transaction() as c:
        row = task_row(c, task)
        if row["creator"] != agent:
            raise ValueError("Only the task creator can revise its time budget")
        now = int(time.time())
        previous = timing(c, task, now)
        before = active_deadlines(c)
        if deadline is None:
            c.execute("DELETE FROM budgets WHERE task=?", (task,))
        else:
            set_budget(c, task, deadline, None, now)
        info = timing(c, task, now)
        notices = {}
        if info["deadline"] != previous["deadline"]:
            change = f"updated to {info['deadline']}" if info["deadline"] else "removed"
            emit(
                c,
                agent,
                f"T{task} deadline {change}. Recheck child budgets.",
            )
            for key, end in active_deadlines(c).items():
                owner, affected = key
                if owner != agent and end != before[key]:
                    when = f"due {utc(end)}" if end is not None else "has no deadline"
                    notices.setdefault(owner, []).append(f"T{affected} {when}")
            for owner, deadlines in notices.items():
                emit(
                    c,
                    agent,
                    f"T{task} deadline change affects your work: {', '.join(deadlines)}. Recheck remaining time before launching.",
                    owner,
                )
        return dict(task=task, notified=list(notices), **info)


def record_request(c, root, agent, text):
    if not text.strip():
        raise ValueError("Provide the original shareable wording")
    last = c.execute(
        "SELECT id,text FROM user_requests WHERE root=? ORDER BY id DESC LIMIT 1",
        (root,),
    ).fetchone()
    if last and last["text"] == text:
        return dict(root=root, request_id=last["id"], created=False)
    request_id = c.execute(
        "INSERT INTO user_requests(root,agent,text,created) VALUES(?,?,?,?)",
        (root, agent, text, int(time.time())),
    ).lastrowid
    return dict(root=root, request_id=request_id, created=True)


def task_request(agent: str, task: int, text: str) -> dict[str, Any]:
    """Append the user's exact shareable words to the root task. Use for an existing request or clarification received directly. Omit secrets and private material. Never quote a peer as the user."""
    agent = actor(agent)
    with transaction() as c:
        task_row(c, task)
        root = c.execute("SELECT root FROM task_roots WHERE id=?", (task,)).fetchone()[0]
        task_row(c, root)
        result = record_request(c, root, agent, text)
        if result["created"]:
            emit(c, agent, f"T{root} user wording updated. Check task_list(task={root}) against the current plan.")
        return result


def task_create(
    agent: str,
    goal: str,
    check_result: str,
    parent: int | None = None,
    parallel: bool = False,
    priority: int = 1,
    invite: str = "",
    deadline: str | None = None,
    budget_minutes: int | None = None,
    original_request: str | None = None,
    pool: str | None = None,
) -> dict[str, Any]:
    """Queue an outcome. For a new root, set pool to the project pool from resource_status to register its devices automatically. On a shared root, copy the user's exact shareable words into original_request before splitting work. Exclude secrets. Children inherit the request. Use task_request for later changes. Omit both time fields for open-ended work. Only set an ISO deadline with offset or budget_minutes when requested. Children inherit the earliest limit. Duplicates keep their original deadline. Priority 0-2 (2 urgent). Parallel allows distinct approaches. Invite asks one peer directly, without assigning them."""
    agent = actor(agent)
    invite = label(invite) if invite else ""
    goal, check_result = clean(goal), clean(check_result)
    if priority not in (0, 1, 2):
        raise ValueError("priority must be 0, 1 or 2")
    with transaction() as c:
        now = int(time.time())
        if pool is not None and parent is not None:
            raise ValueError("Children inherit the root resource pool")
        if parent is not None:
            if original_request is not None:
                raise ValueError("Children inherit the root request. Use task_request for an update.")
            task_row(c, parent)
            if timing(c, parent, now)["expired"]:
                raise ValueError("Parent deadline reached")
        other = c.execute(
            "SELECT id FROM tasks WHERE closed IS NULL AND parent IS ? AND goal=? COLLATE NOCASE",
            (parent, goal),
        ).fetchone()
        if other:
            info = dict(task=other["id"], created=False, **timing(c, other["id"], now))
            if original_request is not None:
                info["instruction"] = "Existing task unchanged. Check task_list and append missing wording with task_request."
            return info
        task = c.execute(
            "INSERT INTO tasks(parent,creator,goal,check_result,priority,parallel,invited,created) VALUES(?,?,?,?,?,?,?,?)",
            (
                parent,
                agent,
                goal,
                check_result,
                priority,
                parallel,
                invite,
                int(time.time()),
            ),
        ).lastrowid
        if original_request is not None:
            record_request(c, task, agent, original_request)
        if deadline is not None or budget_minutes is not None:
            set_budget(c, task, deadline, budget_minutes, now)
        if pool is not None:
            import resources

            resources.attach_pool(c, agent, task, pool)
        info = timing(c, task, now)
        end_note = f" Due {info['deadline']}." if info["deadline"] else ""
        emit(
            c,
            agent,
            f"T{task} open: {goal}.{end_note} See task_list(task={task}).",
            invite,
        )
        return dict(task=task, created=True, **info)


def task_list(
    task: int | None = None, closed: bool = False, offset: int = 0
) -> list[dict]:
    """List open tasks in priority order, 25 per page. Set closed for history. Children includes all direct IDs. Use open_children for pending work. With task=ID compare the root user_requests (agent-reported quotes, oldest first) against the plan before claiming or closing. A task ID includes attempts and child_results with conclusions. Deadline and wrap_at are UTC ISO. Other timestamps are Unix seconds."""
    with transaction(False) as c:
        if task is None:
            rows = c.execute(
                "SELECT * FROM tasks WHERE (closed IS NOT NULL)=? ORDER BY priority DESC,id LIMIT 25 OFFSET ?",
                (closed, max(0, offset)),
            )
        else:
            rows = c.execute("SELECT * FROM tasks WHERE id=?", (task,))
        out = []
        for t in rows:
            item = dict(t, **timing(c, t["id"], int(time.time())))
            item["parallel"] = bool(item["parallel"])
            items = active(c, t["id"])
            item["accepting"] = (
                not item["expired"]
                and t["closed"] is None
                and (not items or bool(t["parallel"]))
            )
            children = c.execute(
                "SELECT id,goal,closed,conclusion FROM tasks WHERE parent=? ORDER BY id",
                (t["id"],),
            ).fetchall()
            item["children"] = [child["id"] for child in children]
            item["open_children"] = [
                child["id"] for child in children if child["closed"] is None
            ]
            item["closed_children"] = [
                child["id"] for child in children if child["closed"] is not None
            ]
            if task is not None:
                item["root"] = c.execute(
                    "SELECT root FROM task_roots WHERE id=?", (task,)
                ).fetchone()[0]
                item["user_requests"] = [
                    dict(row) for row in c.execute(
                        "SELECT id,agent,text,created FROM user_requests WHERE root=? ORDER BY id",
                        (item["root"],),
                    )
                ]
                item["child_results"] = [
                    dict(child) for child in children if child["closed"] is not None
                ]
                items = c.execute(
                    "SELECT * FROM work WHERE task=? ORDER BY id", (task,)
                )
            item["work"] = [dict(r) for r in items]
            if task is None and not item["work"] and not t["closed"]:
                last = c.execute(
                    "SELECT state,note,agent FROM work WHERE task=? ORDER BY updated DESC,id DESC LIMIT 1",
                    (t["id"],),
                ).fetchone()
                if last:
                    item["last_result"] = dict(last)
            out.append(item)
        return out


def task_claim(
    agent: str,
    task: int,
    approach: str,
    resource: str = "",
    recover: int | None = None,
    estimate_minutes: int | None = None,
) -> dict[str, Any]:
    """Take one experiment. Include validation in estimate_minutes. Check remaining_seconds and wrap_at before starting. Resource is a planning note. Use resource_register and resource_reserve separately for shared slots. Recover a stale claim by work ID only after checking owner and running processes."""
    agent = actor(agent)
    approach = clean(approach)
    resource = clean(resource) if resource else ""
    with transaction() as c:
        t = task_row(c, task)
        rows = active(c, task)
        now = int(time.time())
        info = timing(c, task, now)
        if info["expired"]:
            return dict(granted=False, reason="deadline reached", **info)
        if estimate_minutes is not None:
            if estimate_minutes < 0:
                raise ValueError("Negative estimate")
            if (
                info["remaining_seconds"] is not None
                and estimate_minutes * 60 > info["remaining_seconds"]
            ):
                return dict(
                    granted=False, reason="estimate exceeds time remaining", **info
                )
        if recover is not None:
            old = next((r for r in rows if r["id"] == recover), None)
            if not old or now - old["updated"] < REVIEW + GRACE:
                raise ValueError("Claim is current or no longer active")
            c.execute("UPDATE work SET state='superseded' WHERE id=?", (recover,))
            clear_review(c, old["agent"])
            emit(
                c,
                agent,
                f"T{task} reassigned from claim {recover}. Check live jobs before resuming.",
                old["agent"],
            )
            rows = active(c, task)
        for r in rows:
            same = approach.casefold() == r["approach"].casefold()
            if r["agent"] == agent and same and recover is None:
                return dict(granted=True, work=r["id"], existing=True, **info)
            if not t["parallel"] or same or r["agent"] == agent:
                if recover is not None:
                    raise ValueError("Conflicting claim")
                return dict(granted=False, owner=r["agent"], work=r["id"], **info)
        work = c.execute(
            "INSERT INTO work(task,agent,approach,resource,state,updated) VALUES(?,?,?,?,'working',?)",
            (task, agent, approach, resource, now),
        ).lastrowid
        c.execute(
            "INSERT OR IGNORE INTO reviews(agent,due) VALUES(?,?)",
            (agent, now + REVIEW),
        )
        emit(c, agent, f"T{task} claimed W{work}: {approach}. {resource}")
        return dict(granted=True, work=work, existing=False, **info)


def team_work(c, agent, task, now):
    """Show opportunities across the board, including work underway on other roots."""
    # A quiet inbox says nothing about capacity. Look across the entire queue,
    # even when the previous assignment had no parent or closed automatically.
    rows = c.execute(
        """
        SELECT t.id,t.parent,t.goal,t.priority,b.deadline,b.wrap,count(w.id) AS contributors
        FROM tasks t JOIN windows b USING(id)
        LEFT JOIN work w ON w.task=t.id AND w.state IN ('working','blocked')
        WHERE t.closed IS NULL AND (b.deadline IS NULL OR b.deadline>?)
        GROUP BY t.id
        HAVING (contributors=0 AND t.id<>?)
            OR (t.parallel=1 AND contributors>0 AND sum(w.agent=?)=0)
        ORDER BY t.priority DESC, b.deadline IS NULL, b.deadline, t.id
        """,
        (now, task, agent),
    )
    joinable, available = [], []
    for row in rows:
        group = joinable if row["contributors"] else available
        if len(group) == 3:
            continue
        item = dict(
            task=row["id"],
            parent=row["parent"],
            goal=row["goal"],
            priority=row["priority"],
            deadline=utc(row["deadline"]),
            wrap_up=row["wrap"] is not None and row["wrap"] <= now,
        )
        if row["contributors"]:
            item["contributors"] = row["contributors"]
            item["peers"] = [
                r[0]
                for r in c.execute(
                    "SELECT agent FROM work WHERE task=? AND state IN ('working','blocked') ORDER BY id LIMIT 5",
                    (row["id"],),
                )
            ]
        group.append(item)
        if len(joinable) == len(available) == 3:
            break
    return dict(
        joinable=joinable,
        available=available,
        needs_peer=[
            r[0]
            for r in c.execute(
                """SELECT i.work FROM investigations i JOIN work w ON w.id=i.work JOIN windows b ON b.id=w.task
            WHERE i.phase='stagnation' AND w.agent<>? AND w.state IN ('working','blocked') AND (b.wrap IS NULL OR b.wrap>?) ORDER BY i.updated""",
                (agent, now),
            )
        ],
        instruction="Check board_sync for changes. Choose the most useful gap within user scope and deadlines. Consider an independent diagnosis using existing results before another GPU job.",
    )


def task_update(
    agent: str,
    work: int,
    action: Literal["progress", "blocked", "release", "done"],
    note: str,
    resource: str | None = None,
    phase: Literal["exploration", "progress", "stagnation"] | None = None,
    criterion: str = "",
    mechanism: str = "",
    stage: activity.Stage | None = None,
) -> dict[str, Any]:
    """Optional stage describes current work for the office. Use only on real updates. Report evidence and next step. For action=progress, phase=exploration plus criterion and mechanism records a failed test. Distinct mechanisms failing the same check request a peer. phase=stagnation asks directly. phase=progress clears that request after improvement. Progress resumes. Release returns work. Done ends your experiment. Inspect team_work for parallel tasks you can join even with no new messages. During a live budget use task_close separately with evidence. Otherwise done can close a single task without open children. Empty resource clears it."""
    agent = actor(agent)
    note = clean(note)
    state = {
        "progress": "working",
        "blocked": "blocked",
        "release": "released",
        "done": "done",
    }[action]
    with transaction() as c:
        row = c.execute(
            "SELECT * FROM work WHERE id=? AND agent=? AND state IN ('working','blocked')",
            (work, agent),
        ).fetchone()
        if not row:
            raise ValueError("No active claim for this agent and work ID")
        task = row["task"]
        t = task_row(c, task)
        if resource is None:
            resource = row["resource"]
        resource = clean(resource) if resource else ""
        now = int(time.time())
        info = timing(c, task, now)
        if info["expired"] and action in ("blocked", "progress"):
            raise ValueError(
                "Deadline reached. Report done or release with partial results."
            )
        c.execute(
            "UPDATE work SET state=?,note=?,updated=?,resource=? WHERE id=?",
            (state, note, now, resource, work),
        )
        if stage and action in ("progress", "blocked"):
            activity.report(c, work, stage, now)
        auto = (
            action == "done"
            and not t["parallel"]
            and (info["deadline"] is None or info["expired"])
            and not c.execute(
                "SELECT 1 FROM tasks WHERE parent=? AND closed IS NULL", (task,)
            ).fetchone()
        )
        if auto:
            c.execute(
                "UPDATE tasks SET closed=?,conclusion=? WHERE id=?", (now, note, task)
            )
        clear_review(c, agent)
        import coordination

        if (phase or criterion or mechanism) and (action != "progress" or not phase):
            raise ValueError("Use phase with action=progress")
        signal = coordination.record(c, row, phase, note, criterion, mechanism, now)
        if action != "progress" or (
            resource != row["resource"] and signal != "stagnation"
        ):
            emit(
                c,
                agent,
                f"T{task} W{work} {state}: {note}"
                + (
                    f" [{resource}]"
                    if resource and action in ("progress", "blocked")
                    else ""
                ),
            )
        result = dict(task=task, state=state, closed=auto, **info)
        if signal:
            result["phase"] = signal
        if action != "progress":
            result["team_work"] = team_work(c, agent, task, now)
        if not auto and not info["expired"] and action != "progress":
            result.update(
                parent=t["parent"],
                check_result=t["check_result"],
                next_step="Compare evidence against the goal. Check parent, queue and messages. Pursue a useful gap or alternative within scope. Reserve wrap time only if timed. Use task_close only when justified.",
            )
        return result


def task_close(
    agent: str,
    task: int,
    conclusion: str,
    outcome: Literal["met", "blocked", "user_stopped", "partial"] | None = None,
    evidence: str = "",
    alternatives: str = "",
) -> dict[str, Any]:
    """Creator or completed contributor closes one inactive task. Check team_work across other objectives before stopping. Before deadline give outcome and evidence against check_result. For blocked, also give alternatives attempted and why none fit. Partial is for cutoff. Record the user's instruction for user_stopped."""
    agent = actor(agent)
    conclusion = clean(conclusion)
    with transaction() as c:
        t = task_row(c, task)
        if (
            t["creator"] != agent
            and not c.execute(
                "SELECT 1 FROM work WHERE task=? AND agent=? AND state='done'",
                (task, agent),
            ).fetchone()
        ):
            raise ValueError("Creator or completed contributor required")
        if (
            active(c, task)
            or c.execute(
                "SELECT 1 FROM tasks WHERE parent=? AND closed IS NULL", (task,)
            ).fetchone()
        ):
            raise ValueError("Work or children still open")
        now = int(time.time())
        info = timing(c, task, now)
        if (
            info["remaining_seconds"]
            and outcome == "user_stopped"
            and not evidence.strip()
        ):
            return dict(
                task=task,
                closed=False,
                reason="Stop work. Record the user instruction as evidence to close this task.",
                **info,
            )
        if info["remaining_seconds"] and (
            outcome not in ("met", "blocked", "user_stopped")
            or not evidence.strip()
            or (outcome == "blocked" and not alternatives.strip())
        ):
            return dict(
                task=task,
                closed=False,
                team_work=team_work(c, agent, task, now),
                parent=t["parent"],
                check_result=t["check_result"],
                reason="Time remains. Continue on gaps or supply outcome and evidence: met (compare against each criterion), blocked (also supply alternatives tried and why none fit), or user_stopped (user instruction). A finished experiment or peer sign-off is insufficient.",
                **info,
            )
        if outcome:
            conclusion = f"[{outcome}] {conclusion}"
        if evidence:
            conclusion += " Evidence: " + clean(evidence)
        if alternatives:
            conclusion += " Alternatives: " + clean(alternatives)
        c.execute(
            "UPDATE tasks SET closed=?,conclusion=? WHERE id=?",
            (now, conclusion, task),
        )
        c.execute("INSERT OR REPLACE INTO task_actor VALUES(?,?)", (task,agent))
        emit(c, agent, f"T{task} closed: {conclusion}")
        result = dict(task=task, closed=True, **info)
        if outcome != "user_stopped":
            result["team_work"] = team_work(c, agent, task, now)
        if t["parent"] is not None:
            parent = t["parent"]
            result.update(
                parent=parent,
                parent_check=task_row(c, parent)["check_result"],
                parent_remaining_seconds=timing(c, parent, now)["remaining_seconds"],
            )
            if outcome != "user_stopped":
                result["next_step"] = (
                    "Recheck the parent goal and open work. This result ends only the child."
                )
        return result


def check_in(agent, action=None):
    """Only explicit agent calls count. Never refresh from a background listener."""
    if agent:
        with transaction() as c:
            if action:
                activity.observed(c, agent, action, int(time.time()))
            c.execute("""INSERT INTO agent_seen(agent,seen) VALUES(?,?)
                ON CONFLICT(agent) DO UPDATE SET seen=excluded.seen
                WHERE agent_seen.seen < excluded.seen""", (agent, int(time.time())))


def last_seen(c, now):
    # Include messages and claims from older clients that predate check-ins.
    return {row[0].lower(): row[1] for row in c.execute("""
        SELECT lower(agent), max(seen) FROM (
            SELECT agent,seen FROM agent_seen
            UNION ALL SELECT agent,observed FROM client_activity
            UNION ALL SELECT agent,updated FROM work
            UNION ALL SELECT agent,unixepoch(max(ts)) FROM events
                WHERE ts<=datetime(?, 'unixepoch') GROUP BY agent
        ) WHERE seen<=? GROUP BY lower(agent)""",(now,now))}


def presence_state(seen, now):
    return "dead" if now - seen >= PRESENCE_TIMEOUT else "recent"


def presence() -> list[dict]:
    """Agent presence is dead after an hour of silence. last_seen is Unix time. Claim state and stale (135 minutes since work update) are independent. Verify actual jobs before recovery."""
    with transaction(False) as c:
        now = int(time.time())
        seen = last_seen(c, now)
        result = []
        for r in c.execute(
            """SELECT w.id AS work,w.agent,w.task,w.state,w.resource,w.updated,r.due AS review_due,
            (? - w.updated >= ?) AS stale FROM work w LEFT JOIN reviews r USING(agent)
            WHERE w.state IN ('working','blocked') ORDER BY w.agent,w.id""",
            (now, REVIEW + GRACE),
        ):
            last = seen.get(r["agent"].lower(), r["updated"])
            result.append(dict(r, last_seen=last, presence=presence_state(last,now),
                               **timing(c, r["task"], now)))
        return result


def review(agent: str, summary: str) -> dict[str, Any]:
    """Record evidence, blockers and next decision across your active claims. Resets your two-hour reminder. Update each claim separately to show it is still active."""
    agent = actor(agent)
    summary = clean(summary)
    with transaction() as c:
        due = int(time.time()) + REVIEW
        if not c.execute(
            "UPDATE reviews SET due=?,notified=NULL WHERE agent=?", (due, agent)
        ).rowcount:
            raise ValueError("No active work to review")
        emit(c, agent, "Review: " + summary)
        return dict(next_review=due)


def remind():
    with transaction() as c:
        now = int(time.time())
        count = 0
        ending = c.execute(
            """SELECT w.id,w.agent,w.task,b.deadline FROM work w JOIN windows b ON w.task=b.id
            WHERE w.state IN ('working','blocked') AND b.wrap<=?""",
            (now,),
        ).fetchall()
        for work, agent, task, end in ending:
            phase = "end" if now >= end else "wrap"
            if c.execute(
                "INSERT OR IGNORE INTO deadline_notices VALUES(?,?,?)",
                (work, end, phase),
            ).rowcount:
                msg = (
                    "Time budget ended. Stop new work and report results or release."
                    if phase == "end"
                    else "Reserve remaining time for validation and synthesis."
                )
                emit(
                    c,
                    "lab-board-clock",
                    f"T{task} W{work} due {utc(end)}. {msg}",
                    agent,
                )
                count += 1
        rows = c.execute(
            """SELECT agent FROM reviews r WHERE due<=? AND notified IS NULL AND EXISTS (
             SELECT 1 FROM work w JOIN windows b ON w.task=b.id
             WHERE w.agent=r.agent AND w.state IN ('working','blocked') AND (b.wrap IS NULL OR b.wrap>?))""",
            (now, now),
        ).fetchall()
        for row in rows:
            emit(
                c,
                "lab-board-clock",
                "Review due. Identify the unmet check. If different approaches hit the same trade-off, request diagnosis via task_update(action=progress, phase=stagnation, criterion=...). Check board_sync, capacity and remaining time. Record your next decision with review.",
                row[0],
            )
            c.execute("UPDATE reviews SET notified=? WHERE agent=?", (now, row[0]))
        return count + len(rows)


def register(server):
    import coordination
    import hardware
    import resources

    for fn in (
        coordination.board_sync,
        coordination.diagnosis,
        resources.resource_register,
        resources.resource_status,
        hardware.gpu_status,
        hardware.gpu_reserve,
        hardware.gpu_finish,
        hardware.gpu_handoff,
        task_create,
        task_request,
        task_deadline,
        task_list,
        task_claim,
        task_update,
        task_close,
        presence,
        review,
    ):
        server.tool()(fn)
    for fn in (hardware.gpu_reserve, hardware.gpu_finish, hardware.gpu_handoff):
        server.tool(name=fn.__name__.replace("gpu_", "resource_"))(fn)


if __name__ == "__main__":
    remind()
