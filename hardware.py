"""Advisory GPU bookings. Only the local timer collects observations. No job control."""

from collections import defaultdict
import json
import os
import resources
from pathlib import Path
import statistics
import time
from typing import Any, Literal

import swarm as s

SCHEMA = """
CREATE TABLE IF NOT EXISTS gpu_samples(
 device TEXT, ts INTEGER, free_mib INTEGER, total_mib INTEGER, busy INTEGER,
 processes INTEGER, locked INTEGER, PRIMARY KEY(device,ts));
CREATE INDEX IF NOT EXISTS sample_time ON gpu_samples(ts);
CREATE TABLE IF NOT EXISTS gpu_bookings(
 id INTEGER PRIMARY KEY, device TEXT NOT NULL, work INTEGER NOT NULL REFERENCES work(id),
 agent TEXT NOT NULL, workload TEXT NOT NULL, exclusive INTEGER NOT NULL, start INTEGER NOT NULL,
 until INTEGER NOT NULL, peak INTEGER NOT NULL, end INTEGER, outcome TEXT, runtime REAL,
 queue REAL, transfer REAL);
CREATE INDEX IF NOT EXISTS gpu_live ON gpu_bookings(device,end,until);
CREATE TABLE IF NOT EXISTS gpu_handoffs(
 booking INTEGER PRIMARY KEY REFERENCES gpu_bookings(id),
 recipient_work INTEGER NOT NULL REFERENCES work(id), recipient TEXT NOT NULL,
 expires INTEGER NOT NULL, state TEXT NOT NULL, next_booking INTEGER REFERENCES gpu_bookings(id));
CREATE VIEW IF NOT EXISTS pending_gpu_handoffs AS
 SELECT h.booking,b.device,b.agent AS sender,h.recipient,h.recipient_work,
   CASE WHEN d.deadline<h.expires THEN d.deadline ELSE h.expires END AS expires
 FROM gpu_handoffs h JOIN gpu_bookings b ON b.id=h.booking
 JOIN work w ON w.id=h.recipient_work JOIN windows d ON d.id=w.task
 WHERE h.state='offered' AND w.state='working' AND w.agent=h.recipient;
CREATE TRIGGER IF NOT EXISTS gpu_offer_close_v1 AFTER UPDATE OF state ON work
 WHEN NEW.state <> 'working'
 BEGIN
   UPDATE gpu_handoffs SET state='withdrawn' WHERE recipient_work=NEW.id AND state='offered';
 END;
-- Legacy clients must not skip acceptance by reserving the offered slot.
CREATE TRIGGER IF NOT EXISTS gpu_accept_first_v1 BEFORE INSERT ON gpu_bookings
 WHEN EXISTS(SELECT 1 FROM pending_gpu_handoffs h WHERE h.device=NEW.device
 AND h.recipient=NEW.agent COLLATE NOCASE AND h.recipient_work=NEW.work AND h.expires>NEW.start)
 BEGIN SELECT RAISE(ABORT,'Pending GPU handoff: accept or decline it first. Check resource_status.'); END;
"""
config = Path(
    os.environ.get("LAB_BOARD_DEVICES", Path(__file__).with_name("devices.json"))
)
SETTINGS = json.loads(config.read_text()) if config.exists() else {}
CAPACITY = {name: item["capacity"] for name, item in SETTINGS.items()}
if any(type(n) is not int or n < 1 for n in CAPACITY.values()):
    raise ValueError("Device capacity must be a positive integer")
DEVICES = tuple(CAPACITY)


def offers(c, now, device=None, agent=None):
    return [
        dict(row)
        for row in c.execute(
            """SELECT h.*,r.root FROM pending_gpu_handoffs h
           JOIN work w ON w.id=h.recipient_work JOIN task_roots r ON r.id=w.task
           WHERE h.expires>? AND (? IS NULL OR h.device=?)
           AND (? IS NULL OR sender=? OR recipient=?) ORDER BY booking""",
            (now, device, device, agent, agent, agent),
        )
    ]


def live(c, device, now):
    """Use one eligibility rule for conflicts, status, sampling and the dashboard."""
    return [
        dict(row)
        for row in c.execute(
            """SELECT b.id,b.work,b.agent,b.workload,b.exclusive,b.until,b.peak,b.device,r.root
           FROM gpu_bookings b JOIN work w ON w.id=b.work JOIN windows d ON d.id=w.task
           JOIN task_roots r ON r.id=w.task
           WHERE (? IS NULL OR b.device=?) AND b.end IS NULL AND b.until>?
           AND w.state IN ('working','blocked') AND (d.deadline IS NULL OR d.deadline>?)
           ORDER BY b.id""",
            (device, device, now, now),
        )
    ]


SAMPLE_MAX_AGE = 150


def latest_samples(c, now):
    """Only return usable readings. A failed last probe invalidates older readings."""
    return {
        row["device"]: dict(row)
        for row in c.execute(
            """SELECT s.* FROM gpu_samples s
           JOIN (SELECT device, max(ts) ts FROM gpu_samples WHERE ts BETWEEN ? AND ? GROUP BY device) latest
           USING(device,ts) WHERE s.busy IS NOT NULL""",
            (now - SAMPLE_MAX_AGE, now),
        )
    }


def stats(c, device, workload):
    rows = c.execute(
        """SELECT runtime,peak,queue,transfer,outcome FROM gpu_bookings
      WHERE device=? AND workload=? AND end IS NOT NULL AND outcome IN ('valid','invalid') AND runtime>0 ORDER BY end DESC LIMIT 100""",
        (device, workload),
    ).fetchall()
    good = [x for x in rows if x["outcome"] == "valid"]
    solo = [x["runtime"] for x in good if x["peak"] == 1]
    result = dict(valid=len(good), invalid=len(rows) - len(good))
    limit = CAPACITY[device]
    if good:
        for key in ("runtime", "queue", "transfer"):
            values = [x[key] for x in good if x[key] is not None]
            if values:
                result[key + "_median_s"] = round(statistics.median(values), 2)
    if len(solo) >= 3:
        baseline = statistics.median(solo)
        result["solo_s"] = round(baseline, 2)
        for n in range(2, limit + 1):
            parallel = [x for x in rows if x["peak"] == n]
            if len(parallel) < 3:
                continue
            # Lower the suggestion if valid completions per second fall behind solo.
            valid = sum(x["outcome"] == "valid" for x in parallel)
            if n * valid * baseline <= sum(x["runtime"] for x in parallel):
                limit = n - 1
                break
    return result, limit


def gpu_status(
    workload: str = "",
    min_free_mib: int = 0,
    exclusive: bool = False,
    compatible: list[str] | None = None,
    transfer_s: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Advisory, never authorization. Supply only authorized compatible devices, same workload key and staging times. Check host and lock before launch. No automatic dispatch."""
    workload = workload.strip().lower()
    if min_free_mib < 0 or any(x < 0 for x in (transfer_s or {}).values()):
        raise ValueError("Negative estimate")
    now = int(time.time())
    out = {}
    options = []
    with s.transaction(False) as c:
        samples = latest_samples(c, now)
        active = defaultdict(list)
        handoffs = defaultdict(list)
        for booking in live(c, None, now):
            active[booking["device"]].append(booking)
        for offer in offers(c, now):
            handoffs[offer["device"]].append(offer)
        for d in DEVICES:
            if compatible is not None and d not in compatible:
                continue
            bookings = active[d]
            row = samples.get(d)
            recent = row is not None
            history, limit = stats(c, d, workload)
            reasons = []
            if not recent:
                reasons.append("missing or stale telemetry")
            elif min_free_mib and row["free_mib"] is None:
                reasons.append("unknown free memory")
            elif min_free_mib and row["free_mib"] < min_free_mib:
                reasons.append("insufficient free memory")
            if recent:
                if row["processes"] is None:
                    reasons.append("incomplete telemetry")
                elif row["processes"] or row["busy"] > 10:
                    reasons.append("check live workload")
                if row["locked"]:
                    reasons.append("host lock occupied or queued")
            if any(x["exclusive"] for x in bookings) or (exclusive and bookings):
                reasons.append("exclusive conflict")
            pending = handoffs[d]
            if pending:
                reasons.append("pending handoff")
            if len(bookings) >= limit:
                reasons.append("at suggested concurrency")
            item = dict(
                sample=dict(row) if row else None,
                fresh=recent,
                reservations=bookings,
                handoffs=pending,
                history=history,
                suggested_limit=1 if exclusive else limit,
                check=reasons,
            )
            window = c.execute(
                """SELECT count(*) samples,count(busy) usable,
                    round(avg(busy),1) average_gpu_percent,min(free_mib) minimum_free_mib,
                    sum(CASE WHEN busy<=10 AND processes=0 AND coalesce(locked,0)=0 THEN 1 ELSE 0 END) quiet_samples
                    FROM gpu_samples WHERE device=? AND ts>=?""",
                (d, now - 3600),
            ).fetchone()
            item["last_hour"] = dict(window)
            if compatible and not reasons:
                estimate = history.get("solo_s")
                stage = (transfer_s or {}).get(d)
                if estimate is not None and stage is not None:
                    item["estimated_total_s"] = round(estimate + stage, 2)
                    options.append((estimate + stage, d))
            out[d] = item
    return dict(
        devices=out,
        fastest_measured_option=min(options)[1] if options else None,
        mode="observe only. Cross-check live jobs, access, memory and host locks. Keep paired timings on one resource. Fastest may waste scarce capacity for small checks.",
    )


def gpu_reserve(
    agent: str,
    work: int,
    device: str,
    workload: str,
    minutes: int,
    exclusive: bool = False,
    renew: int | None = None,
) -> dict[str, Any]:
    """Compare resource_status first. Use the least scarce suitable resource for small checks. Record an advisory booking for an active claim. Use exclusive for timing. No host lock or access granted. Renew only with your matching booking ID."""
    agent = s.actor(agent)
    workload = s.clean(workload).lower()
    device = resources.canonical(device)
    if minutes <= 0:
        raise ValueError("Unknown device or invalid duration")
    with s.transaction() as c:
        return _reserve(
            c,
            int(time.time()),
            agent,
            work,
            device,
            workload,
            minutes,
            exclusive,
            renew,
        )


def _reserve(c, now, agent, work, device, workload, minutes, exclusive, renew):
    row = c.execute(
        """SELECT d.deadline FROM work w JOIN windows d ON d.id=w.task
      WHERE w.id=? AND w.agent=? AND w.state='working'""",
        (work, agent),
    ).fetchone()
    if not row:
        raise ValueError("Working claim owned by this label required")
    capacity = resources.slots(c, device, work)
    if capacity is None:
        raise ValueError("Register the resource for this task first")
    until = now + minutes * 60
    if row["deadline"] is not None and until > row["deadline"]:
        return dict(granted=False, reason="past deadline")
    active = live(c, device, now)
    own = next((x for x in active if x["work"] == work and x["agent"] == agent), None)
    if own:
        if own["workload"] != workload or own["exclusive"] != exclusive:
            raise ValueError("Finish your existing booking first")
        if renew is None:
            return dict(
                granted=True, existing=True, booking=own["id"], until=own["until"]
            )
    if renew is not None:
        if not own or own["id"] != renew:
            raise ValueError("No matching live reservation")
        c.execute("UPDATE gpu_bookings SET until=? WHERE id=?", (until, renew))
        return dict(granted=True, booking=renew, until=until)
    def unavailable(reason, **details):
        c.execute(
            "INSERT OR REPLACE INTO resource_requests(work,device,expires) VALUES(?,?,?)",
            (work, device, now + 120),
        )
        return dict(granted=False, reason=reason, **details)

    if active and (exclusive or any(x["exclusive"] for x in active)):
        return unavailable("exclusive booking", conflicts=active)
    pending = offers(c, now, device=device)
    if pending and (
        exclusive
        or len(active) + len(pending) >= capacity
        or any(h["recipient_work"] == work for h in pending)
    ):
        return unavailable("pending handoff", handoffs=pending)
    if len(active) >= capacity:
        return unavailable("resource fully booked", conflicts=active)
    c.execute("DELETE FROM resource_requests WHERE work=?", (work,))
    c.execute("DELETE FROM work_activity WHERE work=? AND stage IN ('preparing','waiting')", (work,))
    n = len(active) + 1
    for x in active:
        c.execute("UPDATE gpu_bookings SET peak=max(peak,?) WHERE id=?", (n, x["id"]))
    if device in CAPACITY:
        task = c.execute("SELECT task FROM work WHERE id=?", (work,)).fetchone()[0]
        resources.register(c, agent, task, device, "gpu", capacity)
    booking = c.execute(
        """INSERT INTO gpu_bookings(device,work,agent,workload,exclusive,start,until,peak)
      VALUES(?,?,?,?,?,?,?,?)""",
        (device, work, agent, workload, exclusive, now, until, n),
    ).lastrowid
    return dict(
        granted=True,
        booking=booking,
        until=until,
        advisory=gpu_advice(c, device, workload, n)
        if device in CAPACITY
        else "Confirm access and acquire any real lock before use.",
    )


def gpu_advice(c, device, workload, n):
    _, limit = stats(c, device, workload)
    return (
        "Above suggested concurrency. Recheck before running."
        if n > limit
        else "Still check device and acquire the existing host lock once."
    )


def gpu_finish(
    agent: str,
    booking: int,
    outcome: Literal["valid", "invalid", "cancelled"],
    runtime_s: float | None = None,
    queue_s: float | None = None,
    transfer_s: float | None = None,
    offer_to_work: int | None = None,
) -> dict[str, Any]:
    """Release after jobs stop. Optional offer_to_work targets a peer working claim. They must accept via resource_handoff within five minutes. Report measured execution, queue and staging seconds separately. Invalid includes contaminated timings."""
    agent = s.actor(agent)
    if outcome not in ("valid", "invalid", "cancelled") or any(
        t is not None and t < 0 for t in (runtime_s, queue_s, transfer_s)
    ):
        raise ValueError("Invalid outcome or duration")
    with s.transaction() as c:
        now = int(time.time())
        source = c.execute(
            "SELECT * FROM gpu_bookings WHERE id=?", (booking,)
        ).fetchone()
        if not c.execute(
            """UPDATE gpu_bookings SET end=?,outcome=?,runtime=?,queue=?,transfer=?
            WHERE id=? AND agent=? AND end IS NULL""",
            (now, outcome, runtime_s, queue_s, transfer_s, booking, agent),
        ).rowcount:
            raise ValueError("Unknown, closed or differently owned booking")
        c.execute("""DELETE FROM work_activity WHERE work=? AND stage='running'
                     AND (device IS NULL OR device=?)""", (source["work"], source["device"]))
        result = dict(released=True, booking=booking)
        if offer_to_work is None:
            return result
        # Invalid handoffs must not leave the sender holding a finished booking.
        target = c.execute(
            """SELECT w.agent,d.deadline FROM work w JOIN windows d ON d.id=w.task
            WHERE w.id=? AND w.state='working' AND w.agent<>? COLLATE NOCASE
            AND (d.deadline IS NULL OR d.deadline>?)""",
            (offer_to_work, agent, now),
        ).fetchone()
        device = source["device"]
        if (
            not target
            or source["until"] <= now
            or not resources.slots(c, device, offer_to_work)
        ):
            return dict(
                **result,
                offered=False,
                reason="Expired booking or invalid recipient claim",
            )
        peer = target["agent"]
        if any(b["work"] == offer_to_work for b in live(c, device, now)) or any(
            h["recipient_work"] == offer_to_work for h in offers(c, now, device=device)
        ):
            return dict(
                **result, offered=False, reason="Recipient already booked or offered"
            )
        expires = min(now + 300, target["deadline"] or now + 300)
        c.execute(
            """INSERT INTO gpu_handoffs(booking,recipient_work,recipient,expires,state)
                   VALUES(?,?,?,?,'offered')""",
            (booking, offer_to_work, peer, expires),
        )
        s.emit(
            c,
            agent,
            f"Resource offer #{booking} on {device} for W{offer_to_work} until {s.utc(expires)}. "
            f"Use resource_handoff with booking={booking}, action=accept, workload and minutes, or decline. "
            "Older clients on the board host: lab-gpu accept NAME OLD_ID KEY MINUTES. Check host and locks. No automatic transfer.",
            peer,
        )
        return dict(**result, offered=True, recipient=peer, expires=expires)


def gpu_handoff(
    agent: str,
    booking: int,
    action: Literal["accept", "decline", "cancel"],
    workload: str = "",
    minutes: int = 0,
    exclusive: bool = False,
) -> dict[str, Any]:
    """Respond to a resource_finish offer using the old booking ID. Only the recipient may accept or decline. Sender may cancel. Acceptance creates a new advisory booking. Check granted and host locks."""
    agent = s.actor(agent)
    if action not in ("accept", "decline", "cancel"):
        raise ValueError("Invalid handoff action")
    with s.transaction() as c:
        now = int(time.time())
        h = c.execute(
            "SELECT * FROM pending_gpu_handoffs WHERE booking=? AND expires>?",
            (booking, now),
        ).fetchone()
        if not h:
            raise ValueError(
                "No current offer for this booking. Check resource_status."
            )
        sender, peer, device = h["sender"], h["recipient"], h["device"]
        if agent != (sender if action == "cancel" else peer):
            raise ValueError("Only the designated participant may perform this action")
        if action != "accept":
            state = "cancelled" if action == "cancel" else "declined"
            c.execute(
                "UPDATE gpu_handoffs SET state=? WHERE booking=?", (state, booking)
            )
            s.emit(
                c,
                agent,
                f"Resource offer #{booking} on {device} {state}. No transfer.",
                peer if action == "cancel" else sender,
            )
            return dict(granted=False, state=state)
        if minutes <= 0:
            raise ValueError("Supply the expected duration in minutes")
        workload = s.clean(workload).lower()
        # One write transaction: failed acceptance leaves the offer available.
        if len(live(c, device, now)) >= (
            resources.slots(c, device, h["recipient_work"]) or 0
        ):
            return dict(granted=False, reason="device fully booked")
        c.execute(
            "UPDATE gpu_handoffs SET state='accepted' WHERE booking=?", (booking,)
        )
        result = _reserve(
            c,
            now,
            agent,
            h["recipient_work"],
            device,
            workload,
            minutes,
            exclusive,
            None,
        )
        if not result["granted"]:
            c.execute(
                "UPDATE gpu_handoffs SET state='offered' WHERE booking=?", (booking,)
            )
            return result
        new = result["booking"]
        c.execute(
            "UPDATE gpu_handoffs SET next_booking=? WHERE booking=?", (new, booking)
        )
        s.emit(
            c,
            agent,
            f"Resource offer #{booking} on {device} accepted by {agent} as booking #{new} for W{h['recipient_work']}.",
            sender,
        )
        return dict(**result, state="accepted", device=device, work=h["recipient_work"])
