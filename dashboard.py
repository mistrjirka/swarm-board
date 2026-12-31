"""Read-only live board. A single SQLite reader feeds all browser connections."""

import argparse
import json
import socket
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime, timezone
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from urllib.parse import parse_qs
import dashboard_auth as auth
import resources
import swarm

DB = Path.home() / ".local/state/lab-board/board.sqlite"
WEB = Path(__file__).with_name("web")
ASSETS = {
    "/style.css": "text/css",
    "/details.js": "text/javascript",
    "/app.js": "text/javascript",
    "/office.js": "text/javascript",
    "/studio.js": "text/javascript",
    "/skins.js": "text/javascript",
    "/vendor/GLTFLoader.min.js": "text/javascript",
    "/vendor/three.module.min.js": "text/javascript",
    "/vendor/three.core.min.js": "text/javascript",
}
RECENT = 15 * 60
VISIBLE = swarm.PRESENCE_TIMEOUT


def stamp(ts):
    return (
        datetime.fromtimestamp(ts, timezone.utc).strftime("%d %b %H:%M") if ts else "—"
    )


CHAT_WINDOW = 180


def conversations(c, now):
    """Recent reciprocal directs only. A single unanswered post is not a conversation."""
    pairs = set()
    names = {}
    talking = set()
    for sender, recipient in c.execute(
        """SELECT agent,target FROM events
           WHERE ts>datetime(?, 'unixepoch') AND ts<=datetime(?, 'unixepoch')
           AND kind='message' AND target IS NOT NULL AND target<>''""",
        (now - CHAT_WINDOW, now),
    ):
        a, b = sender.lower(), recipient.lower()
        if a == b or "lab-board-clock" in (a, b):
            continue
        names[a] = sender
        if (b, a) in pairs:
            talking.update((a, b))
        pairs.add((a, b))
    return {names[key] for key in talking}


def kanban(c, now):
    # A task stays in progress while any contributor is working on it.
    return [
        dict(row)
        for row in c.execute(
            """
        SELECT t.id, a.agent,
        CASE WHEN t.closed IS NOT NULL THEN 'Closed'
             WHEN max(w.state='working') THEN 'Doing'
             WHEN max(w.state='blocked') THEN 'Blocked'
             ELSE 'Ready' END AS lane
        FROM tasks t LEFT JOIN task_actor a ON t.id=a.task
        LEFT JOIN work w ON t.id=w.task AND w.state IN ('working','blocked')
        WHERE t.closed IS NULL OR t.closed>?
        GROUP BY t.id ORDER BY t.closed DESC,t.priority DESC,t.id DESC
    """,
            (now - 3600,),
        )
    ]


def snapshot(db=DB):
    now = int(time.time())
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2)) as c:
        c.row_factory = sqlite3.Row
        c.execute("BEGIN")
        tasks = [dict(t) for t in c.execute("""
            SELECT t.id,t.parent,r.root,t.goal,t.check_result,t.conclusion,t.closed,d.deadline
            FROM tasks t JOIN windows d ON t.id=d.id JOIN task_roots r ON r.id=t.id
            WHERE t.closed IS NULL OR t.closed>?
            ORDER BY t.priority DESC,d.deadline IS NULL,d.deadline,t.id""", (now-3600,))]
        work = [dict(w) for w in c.execute("""
            SELECT w.id,w.agent,w.task,w.state,w.updated,w.note,w.approach
            FROM work w JOIN tasks t ON w.task=t.id
            WHERE t.closed IS NULL OR t.closed>? ORDER BY w.updated DESC""", (now-3600,))]
        messages = [dict(m) for m in c.execute("""
            SELECT id,agent,target,body,unixepoch(ts) AS updated,
                ts>datetime(?, 'unixepoch') AS recent FROM events
            WHERE kind='message' AND agent<>'lab-board-clock'
            ORDER BY id DESC LIMIT 60""", (now-CHAT_WINDOW,))]
        agents = {}
        for w in c.execute(
            """SELECT w.id,w.agent,w.task,w.state,w.updated,d.deadline FROM work w
            JOIN windows d ON w.task=d.id WHERE (w.state IN ('working','blocked') OR w.updated>?)
            ORDER BY w.updated DESC""",
            (now - VISIBLE,),
        ):
            a = agents.setdefault(
                w["agent"].lower(),
                dict(name=w["agent"], last=w["updated"], work=[], blocked=[]),
            )
            if w["deadline"] and w["deadline"] <= now:
                continue
            if w["state"] in ("working", "blocked"):
                a["work" if w["state"] == "working" else "blocked"].append(w["task"])
        seen = swarm.last_seen(c, now)
        speakers = conversations(c, now)
        talking = {name.lower() for name in speakers}
        for name in speakers:
            agents.setdefault(
                name.lower(),
                dict(name=name, last=seen.get(name.lower(), now), work=[], blocked=[]),
            )
        for a in agents.values():
            a["last"] = seen.get(a["name"].lower(), a["last"])
            if swarm.presence_state(a["last"], now) == "dead":
                a["status"] = "Dead"
                continue
            a["status"] = (
                ("Working" if now - a["last"] <= RECENT else "Quiet")
                if a["work"]
                else ("Blocked" if a["blocked"] else "Idle")
            )
        contributors = sorted(agents.values(), key=lambda a: a["name"].lower())
        roster = [a for a in contributors if a["status"] != "Dead"]
        cards = kanban(c, now)
        inbox = c.execute("""SELECT p.target,count(*),min(e.ts),max(e.ts)
            FROM pending_direct p JOIN events e ON p.id=e.id GROUP BY p.target ORDER BY 2 DESC""").fetchall()
        catalog = resources.catalog(c, now)
        # Include active pre-registration bookings from older clients.
        import hardware

        for row in c.execute(
            "SELECT DISTINCT device FROM gpu_bookings WHERE end IS NULL AND until>?",
            (now,),
        ):
            key = row[0]
            if key not in catalog and (bookings := hardware.live(c, key, now)):
                catalog[key] = dict(
                    kind="gpu",
                    capacity=hardware.CAPACITY.get(key, 1),
                    roots=[],
                    reservations=bookings,
                    offers=[],
                )
        devices = []
        for key, item in catalog.items():
            sample = c.execute(
                "SELECT ts,free_mib,busy FROM gpu_samples WHERE device=? ORDER BY ts DESC LIMIT 1",
                (key,),
            ).fetchone()
            fresh = (
                sample
                and 0 <= now - sample["ts"] <= 150
                and sample["free_mib"] is not None
            )
            lock = item.get("lock")
            booked = len(item["reservations"])
            status = f"{booked}/{item['capacity']}"
            if lock and lock["held"]:
                status = "Locked"
                if lock["waiting"]:
                    status += f" · {lock['waiting']} waiting"
            elif lock and lock["held"] is None and not booked:
                status = "Lock unknown"
            devices.append(
                dict(
                    name=key,
                    lock=lock,
                    status=status,
                    busy=bool(booked or (lock and lock["held"])),
                    **resources.location(key),
                    kind=item["kind"],
                    capacity=item["capacity"],
                    roots=item["roots"],
                    bookings=[
                        {k: b[k] for k in ("agent", "work", "until")}
                        for b in item["reservations"]
                    ],
                    offers=len(item["offers"]),
                    sample=dict(sample) if fresh else None,
                )
            )
    counts = {
        k: sum(a["status"] == k for a in roster)
        for k in ("Working", "Quiet", "Blocked", "Idle")
    }
    metrics = "".join(f"<div><b>{v}</b> {k}</div>" for k, v in counts.items())
    people = "".join(
        f"""<article><i class="{a["status"]}"></i><div><strong>{escape(a["name"])}</strong>
        <small>{a["status"]} · <time data-since="{a["last"]}">{stamp(a["last"])}</time></small></div>
        <span>{" ".join("T" + str(i) for i in a["work"] + a["blocked"]) or "—"}</span></article>"""
        for a in roster
    )
    queue = ""
    for t in tasks:
        if t["closed"] is not None:
            continue
        names = [
            escape(a["name"])
            + (" (blocked)" if t["id"] in a["blocked"] else "")
            + (" (Dead)" if a["status"] == "Dead" else "")
            for a in contributors
            if t["id"] in a["work"] + a["blocked"]
        ]
        late = t["deadline"] and t["deadline"] <= now
        queue += f"""<article><b>T{t["id"]}</b><div>{escape(t["goal"])}
            <small>{" · ".join(names) or "Unclaimed"}</small></div>
            <span>{"Overdue" if late else stamp(t["deadline"])}</span></article>"""
    equipment = ""
    for d in devices:
        sample = d["sample"]
        usage = f"{sample['free_mib']} MiB free" if sample else "No live telemetry"
        if sample and sample["busy"] is not None:
            usage += f" · {sample['busy']}% load"
        slots = [
            f"{escape(b['agent'])} · W{b['work']} until {stamp(b['until'])}"
            for b in d["bookings"]
        ]
        if d["offers"]:
            slots.append(f"{d['offers']} pending transfer(s)")
        roots = " ".join("T" + str(i) for i in d["roots"])
        machine = escape(d["host"] or "No machine label")
        equipment += f"""<article><em>{escape(d["kind"].upper())}</em><div><strong>{escape(d["name"])}</strong>
            <small>{machine} · {d["location"]} to board · {roots}</small><small>{usage}</small><small>{"<br>".join(slots) or "No board bookings"}</small></div>
            <span>{d["status"]}</span></article>"""
    receipts = "".join(
        f"<article><div>{escape(name)}<small>{first} to {last}</small></div><b>{n}</b></article>"
        for name, n, first, last in inbox
    )
    return dict(
        details=dict(tasks=tasks, work=work, messages=messages,
                     team=contributors, devices=devices),
        metrics=metrics,
        people=people or "<p>No recent contributors</p>",
        queue=queue,
        equipment=equipment or "<p>No resources registered for open tasks.</p>",
        receipts=receipts,
        tasks=f"Open tasks · {sum(t["closed"] is None for t in tasks)}",
        pending=f"Pending receipts · {sum(r[1] for r in inbox)}",
        scene=dict(
            cards=cards,
            offset=int(
                datetime.fromtimestamp(now).astimezone().utcoffset().total_seconds()
            ),
            zone=time.strftime("%Z", time.localtime(now)),
            agents=[
                dict(
                    name=a["name"],
                    status=a["status"],
                    chatting=a["name"].lower() in talking,
                )
                for a in roster
            ],
            devices=[
                dict(
                    name=d["name"],
                    host=d["host"],
                    location=d["location"],
                    kind=d["kind"],
                    busy=d["busy"],
                )
                for d in devices
            ],
        ),
    )


def render(db=DB):
    data = snapshot(db)
    template = (WEB / "index.html").read_text()
    import re

    return re.sub(r"@@(\w+)@@", lambda m: data[m[1]], template)


class Feed:
    def __init__(self):
        self.condition = threading.Condition()
        self.frame = None

    def run(self):
        while True:
            try:
                frame = json.dumps({k:v for k,v in snapshot().items() if k in ("scene","details","pending","receipts")}, separators=(",", ":")).encode()
            except sqlite3.Error:
                frame = b'{"offline":true}'
            with self.condition:
                if frame != self.frame:
                    self.frame = frame
                    self.condition.notify_all()
            time.sleep(1)

    def send(self, stream, token):
        previous = None
        while True:
            with self.condition:
                changed = self.condition.wait_for(
                    lambda: self.frame != previous, timeout=3
                )
                previous = self.frame
            if not sessions.valid(token):
                stream.write(b"event: expired\ndata: {}\n\n")
                stream.flush()
                return
            stream.write(
                b"data: " + previous + b"\n\n" if changed else b": keepalive\n\n"
            )
            stream.flush()


feed = Feed()
sessions = auth.Sessions()


class Handler(BaseHTTPRequestHandler):
    def valid_host(self):
        address = self.connection.getsockname()[0]
        hosts = {address}
        if address == "127.0.0.1":
            hosts.add("localhost")
        if self.server.server_address[0] == "0.0.0.0":
            hosts.update(
                {socket.gethostname().lower(), socket.gethostname().lower() + ".local"}
            )
        port = self.server.server_port
        allowed = {f"{host}:{port}" for host in hosts}
        if port == 80:
            allowed.update(hosts)
        return self.headers.get("Host", "").lower() in allowed

    def sign_in(self, message="", status=200):
        if auth.version():
            page = (WEB / "login.html").read_text().replace("@@notice@@", escape(message))
        else:
            page = (WEB / "setup.html").read_text().replace("@@host@@", escape(socket.gethostname()))
        self.page(page.encode(), "text/html; charset=utf-8", status)

    def do_POST(self):
        if not self.valid_host() or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
            return self.send_error(403)
        if self.headers.get("Origin", "http://" + self.headers["Host"]) != "http://" + self.headers["Host"]:
            return self.send_error(403)
        token = auth.cookie(self.headers)
        if self.path == "/logout":
            sessions.logout(token)
            token = None
        elif self.path == "/login":
            try:
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= 1048576 or self.headers.get_content_type() != "application/x-www-form-urlencoded":
                    return self.send_error(400)
                self.connection.settimeout(10)
                password = parse_qs(self.rfile.read(length).decode(), keep_blank_values=True, max_num_fields=1)["password"][0]
                token = sessions.login(password, self.client_address[0])
            except (ValueError, KeyError):
                return self.send_error(400)
            except TimeoutError:
                return self.sign_in("Too many attempts. Try again in a minute.", 429)
            if not token:
                return self.sign_in("Incorrect password.", 401)
        else:
            return self.send_error(404)
        self.send_response(303)
        self.send_header("Location", "/")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Set-Cookie", f"swarm_session={token or ''}; HttpOnly; SameSite=Strict; Path=/; Max-Age={auth.TTL if token else 0}")
        self.end_headers()

    def do_GET(self):
        if not self.valid_host():
            return self.send_error(403)
        token = auth.cookie(self.headers)
        if self.path not in ASSETS and not sessions.valid(token):
            if self.path == "/":
                return self.sign_in()
            return self.send_error(401)
        if self.path == "/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            try:
                self.connection.settimeout(20)
                feed.send(self.wfile, token)
            except (TimeoutError, ConnectionError):
                pass
            return
        if self.path in ASSETS:
            page = (WEB / self.path[1:]).read_bytes()
            mime = ASSETS[self.path]
        elif self.path == "/":
            try:
                page = render().encode()
            except sqlite3.Error:
                return self.send_error(503, "Initialize the board first")
            mime = "text/html; charset=utf-8"
        else:
            return self.send_error(404)
        self.page(page, mime)

    def page(self, page, mime, status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; connect-src 'self' blob:; img-src 'self' blob:; style-src 'self' 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; object-src 'none'",
        )
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="IPv4 bind address. Use a trusted private network for HTTP.",
    )
    args = parser.parse_args()
    with ThreadingHTTPServer((args.host, args.port), Handler) as server:
        print(f"http://{args.host}:{server.server_port}/", flush=True)
        threading.Thread(target=feed.run, daemon=True).start()
        server.serve_forever()
