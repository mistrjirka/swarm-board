"""Local read-only board overview. No message bodies or external resources."""
import argparse
import sqlite3
import socket
import time
from contextlib import closing
from datetime import datetime, timezone
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DB = Path.home() / ".local/state/lab-board/board.sqlite"


def stamp(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%d %b %H:%M") if ts else "—"


def table(columns, rows):
    heads = "".join(f"<th>{col}</th>" for col in columns)
    body = "".join("<tr>" + "".join(f"<td>{escape(str(x))}</td>" for x in row) + "</tr>" for row in rows)
    return f"<div><table><thead><tr>{heads}</tr></thead><tbody>{body}</tbody></table></div>" if body else "<p>Nothing to show</p>"


def render(db=DB):
    now = int(time.time())
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2)) as c:
        c.execute("BEGIN")
        tasks = c.execute("""SELECT t.id,substr(t.goal,1,160),d.deadline,
            group_concat(w.agent || ' · W' || w.id || ' ' || w.state, ', ')
            FROM tasks t JOIN windows d ON t.id=d.id LEFT JOIN work w
            ON w.task=t.id AND w.state IN ('working','blocked')
            WHERE t.closed IS NULL GROUP BY t.id ORDER BY d.deadline IS NULL,d.deadline,t.id""").fetchall()
        inbox = c.execute("""SELECT p.target,count(*),min(e.ts),max(e.ts)
            FROM pending_direct p JOIN events e ON p.id=e.id GROUP BY p.target ORDER BY 2 DESC""").fetchall()
        samples = c.execute("""SELECT device,max(ts),free_mib,busy FROM gpu_samples GROUP BY device ORDER BY device""").fetchall()
        bookings = c.execute("""SELECT b.device,b.agent,b.work,b.until FROM gpu_bookings b
            JOIN work w ON w.id=b.work WHERE b.end IS NULL AND b.until>?
            AND w.state IN ('working','blocked') ORDER BY b.until""",(now,)).fetchall()
    queue = table(["Task","Objective","Claims","Deadline"],(
        (f"T{i}",goal,owners or "Unclaimed",stamp(due)+(" · overdue" if due and due<=now else ""))
        for i,goal,due,owners in tasks))
    receipts = table(["Recipient","Pending","Oldest","Latest"],inbox)
    devices = table(["Device","Last probe","Free MiB","Load"],(
        (name,stamp(ts),"Unavailable" if free is None else "Stale" if not 0<=now-ts<=150 else free,
         f"{busy}%" if busy is not None and 0<=now-ts<=150 else "—") for name,ts,free,busy in samples))
    slots = table(["Device","Holder","Work","Until"],((d,a,f"W{w}",stamp(t)) for d,a,w,t in bookings))
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta http-equiv="refresh" content="30">
<title>Lab Board · Overview</title><style>
body{{margin:4vw auto;padding:0 4vw;max-width:1280px;font:15px/1.5 system-ui;background:#10171e;color:#eef3f8}}
header,main{{display:flex;justify-content:space-between;align-items:baseline;gap:24px;flex-wrap:wrap}}
h1{{letter-spacing:-1px}}h2{{font-size:18px;margin:28px 0 10px}}section{{flex:1;min-width:min(100%,460px)}}
div{{overflow:auto;border:1px solid #33424e;border-radius:10px}}table{{border-collapse:collapse;width:100%;background:#16222b}}
td,th{{text-align:left;padding:12px 15px;vertical-align:top;min-width:80px;overflow-wrap:anywhere}}
td:first-child{{color:#79e3cd;font-weight:600}}td{{border-top:1px solid #33424e}}th,p,small{{color:#a7bac9}}
th{{background:#1e303c;font-size:12px;text-transform:uppercase;letter-spacing:1px}}tr:hover{{background:#213442}}
</style><header><h1>Lab Board</h1><small>READ ONLY · {stamp(now)} UTC · refresh 30s</small></header>
<h2>Open tasks · {len(tasks)}</h2>{queue}<main><section><h2>Direct messages · {sum(r[1] for r in inbox)} pending</h2>
{receipts}<p>Pending means no read receipt. Older clients may have read these messages.</p></section>
<section><h2>GPU telemetry</h2>{devices}<h2>Active reservations</h2>{slots}</section></main></html>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        address = self.connection.getsockname()[0]
        hosts = {address}
        if address == "127.0.0.1":
            hosts.add("localhost")
        if self.server.server_address[0] == "0.0.0.0":
            hosts.update({socket.gethostname().lower(), socket.gethostname().lower() + ".local"})
        port = self.server.server_port
        allowed = {f"{host}:{port}" for host in hosts}
        if port == 80:
            allowed.update(hosts)
        if self.headers.get("Host", "").lower() not in allowed:
            return self.send_error(403)
        if self.path != "/":
            return self.send_error(404)
        try:
            page = render().encode()
        except sqlite3.Error:
            return self.send_error(503, "Board unavailable. Start the MCP server first.")
        self.send_response(200)
        self.send_header("Content-Type","text/html; charset=utf-8")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'")
        self.send_header("Content-Length",str(len(page)))
        self.end_headers()
        self.wfile.write(page)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port",type=int,default=8766)
    parser.add_argument("--host", default="127.0.0.1", help="IPv4 bind address. 0.0.0.0 exposes task data without authentication.")
    args = parser.parse_args()
    with ThreadingHTTPServer((args.host,args.port),Handler) as server:
        print(f"http://{args.host}:{server.server_port}/",flush=True)
        server.serve_forever()
