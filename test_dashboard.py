import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from contextlib import closing

import chat
import coordination
import dashboard
import swarm


class DashboardTest(unittest.TestCase):
    def test_stale_desks_keep_claims_and_return_on_post(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(chat, "state", Path(tmp)))
        self.enterContext(patch.object(swarm, "DB", Path(tmp) / "board.sqlite"))
        chat.setup()
        with patch("time.time", return_value=100000):
            task = swarm.task_create("A", "Work", "verify")["task"]
            swarm.task_claim("A", task, "trial")
            with swarm.transaction() as c:
                c.execute("UPDATE events SET ts=datetime(100000,'unixepoch')")
        with patch("time.time", return_value=103599):
            self.assertIn("Quiet", dashboard.snapshot(swarm.DB)["people"])
        with patch("time.time", return_value=103600):
            data = dashboard.snapshot(swarm.DB)
            self.assertEqual(data["scene"]["agents"], [])
            self.assertIn("A (Offline)", data["queue"])
            self.assertNotIn("Unclaimed", data["queue"])
            self.assertEqual(swarm.presence()[0]["presence"], "dead")
            self.assertFalse(swarm.presence()[0]["stale"])
            sync = coordination.board_sync("B")
            self.assertEqual(sync["changed"][0]["work"][0]["presence"], "dead")
            self.assertEqual(swarm.presence()[0]["last_seen"], 100000)
            coordination.board_sync("A")
            delta = coordination.board_sync("B", since=sync["revision"])
            self.assertEqual(delta["changed"][0]["work"][0]["presence"], "recent")
            self.assertEqual(swarm.presence()[0]["updated"], 100000)
        with patch("time.time", return_value=107200):
            self.assertEqual(swarm.presence()[0]["presence"], "dead")
            with swarm.transaction() as c:
                c.execute(
                    "INSERT INTO events(ts,kind,agent,target,body) VALUES(datetime(107200,'unixepoch'),'message','A','','back')"
                )
            self.assertIn("Working", dashboard.snapshot(swarm.DB)["people"])

    def test_conversation_window(self):
        with closing(sqlite3.connect(":memory:")) as c:
            c.execute("CREATE TABLE events(ts,kind,agent,target,id INTEGER PRIMARY KEY,body TEXT DEFAULT 'test')")

            c.execute("CREATE TABLE board_notices(event INTEGER PRIMARY KEY)")
            def send(t, a, b):
                c.execute(
                    "INSERT INTO events(ts,kind,agent,target) VALUES(datetime(?, 'unixepoch'),'message',?,?)",
                    (t, a, b),
                )

            send(990, "A", "B")
            send(991, "A", "B")
            send(992, "B", "")
            send(993, "A", "A")
            send(994, "lab-board-clock", "A")
            send(995, "A", "lab-board-clock")
            self.assertEqual(dashboard.conversations(c, 1000), {})
            send(1000, "b", "a")
            self.assertEqual(set(dashboard.conversations(c, 1000)), {"a", "b"})
            self.assertEqual(
                dashboard.conversations(c, 991 + dashboard.CHAT_WINDOW), {}
            )

    def test_kanban(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(chat, "state", Path(tmp)))
        self.enterContext(patch.object(swarm, "DB", Path(tmp) / "board.sqlite"))
        chat.setup()

        def card():
            return dashboard.snapshot(swarm.DB)["scene"]["cards"][0]

        task = swarm.task_create("A", "Test", "check")["task"]
        self.assertEqual(card()["lane"], "Ready")
        w = swarm.task_claim("B", task, "check")["work"]
        self.assertEqual(card(), dict(id=task, agent="B", lane="Doing"))
        swarm.task_update("B", w, "blocked", "wait")
        self.assertEqual(card()["lane"], "Blocked")
        swarm.task_update("B", w, "done", "verified")
        self.assertEqual(card()["lane"], "Closed")
        with swarm.transaction() as c:
            c.execute("UPDATE tasks SET closed=unixepoch()-3601")
        self.assertFalse(dashboard.snapshot(swarm.DB)["scene"]["cards"])

    def test_escape_and_preserve_inbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = chat.state, swarm.DB
            try:
                chat.state = Path(tmp)
                chat.setup()
                swarm.task_create("A", "<unsafe>", "check")
                with closing(sqlite3.connect(swarm.DB)) as c:
                    c.execute(
                        "INSERT INTO events(kind,agent,target,body) VALUES('message','A','B','hidden body')"
                    )
                    c.commit()
                    html = dashboard.render(swarm.DB)
                    self.assertIn("&lt;unsafe&gt;", html)
                    self.assertNotIn("hidden body", html)
                    self.assertEqual(
                        c.execute("SELECT count(*) FROM pending_direct").fetchone()[0],
                        1,
                    )
            finally:
                chat.state, swarm.DB = old


class SessionTest(unittest.TestCase):
    def test_password_rotation_and_expiry(self):
        import dashboard_auth as auth

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = root / "dashboard.scrypt"
        self.enterContext(patch.object(auth, "PASSWORD", path))
        sessions = auth.Sessions()
        self.assertIsNone(sessions.login("example-password", "local"))
        auth.save("example-password")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(b"example-password", path.read_bytes())
        self.assertIsNone(sessions.login("wrong", "local"))
        token = sessions.login("example-password", "local")
        self.assertTrue(sessions.valid(token))
        sessions.logout(token)
        self.assertFalse(sessions.valid(token))
        with patch.object(auth.time, "time", return_value=100):
            token = sessions.login("example-password", "local")
        with patch.object(auth.time, "time", return_value=100 + auth.TTL):
            self.assertFalse(sessions.valid(token))
        token = sessions.login("example-password", "local")
        auth.save("different-password")
        self.assertFalse(sessions.valid(token))

    def test_week_across_restarts_and_independent_logout(self):
        import dashboard_auth as auth

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(auth, "PASSWORD", root / "dashboard.scrypt"))
        auth.save("example")
        start = 1_800_000_000
        with patch.object(auth.time, "time", return_value=start):
            sessions = auth.Sessions()
            desktop = sessions.login("example", "local")
            phone = sessions.login("example", "local")
        self.assertEqual(sessions.store.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(desktop.encode(), sessions.store.read_bytes())
        self.assertNotIn(auth.version()[16:], sessions.store.read_bytes())
        self.assertEqual(auth.TTL, 7 * 86400)
        with patch.object(auth.time, "time", return_value=start + 7 * 86400 - 1):
            restarted = auth.Sessions()
            self.assertTrue(restarted.valid(desktop))
            restarted.logout(desktop)
            self.assertFalse(sessions.valid(desktop))
            self.assertTrue(restarted.valid(phone))
        with patch.object(auth.time, "time", return_value=start + 7 * 86400):
            self.assertFalse(auth.Sessions().valid(phone))
            new = restarted.login("example", "local")
            with closing(sqlite3.connect(restarted.store)) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 1)
            auth.save("example")
            self.assertFalse(auth.Sessions().valid(new))

    def test_explicit_blank_is_distinct_from_unconfigured(self):
        import dashboard_auth as auth

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(auth, "PASSWORD", root / "dashboard.scrypt"))
        sessions = auth.Sessions()
        self.assertIsNone(sessions.login("", "local"))
        for password in ("", "a", "x" * 300):
            auth.save(password)
            self.assertTrue(sessions.valid(sessions.login(password, "local")))
