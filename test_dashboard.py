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
            self.assertIn("A (Dead)", data["queue"])
            self.assertNotIn("Unclaimed", data["queue"])
            self.assertEqual(swarm.presence()[0]["presence"], "dead")
            self.assertFalse(swarm.presence()[0]["stale"])
            sync = coordination.board_sync("B")
            self.assertEqual(sync["changed"][0]["work"][0]["presence"], "dead")
            self.assertEqual(swarm.presence()[0]["last_seen"],100000)
            coordination.board_sync("A")
            delta = coordination.board_sync("B",since=sync["revision"])
            self.assertEqual(delta["changed"][0]["work"][0]["presence"], "recent")
            self.assertEqual(swarm.presence()[0]["updated"],100000)
        with patch("time.time", return_value=107200):
            self.assertEqual(swarm.presence()[0]["presence"], "dead")
            with swarm.transaction() as c:
                c.execute("INSERT INTO events(ts,kind,agent,target,body) VALUES(datetime(107200,'unixepoch'),'message','A','','back')")
            self.assertIn("Working", dashboard.snapshot(swarm.DB)["people"])

    def test_escape_and_preserve_inbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = chat.state, swarm.DB
            try:
                chat.state = Path(tmp)
                chat.setup()
                swarm.task_create("A", "<unsafe>", "check")
                with closing(sqlite3.connect(swarm.DB)) as c:
                    c.execute("INSERT INTO events(kind,agent,target,body) VALUES('message','A','B','hidden body')")
                    c.commit()
                    html = dashboard.render(swarm.DB)
                    self.assertIn("&lt;unsafe&gt;", html)
                    self.assertNotIn("hidden body", html)
                    self.assertEqual(c.execute("SELECT count(*) FROM pending_direct").fetchone()[0], 1)
            finally:
                chat.state, swarm.DB = old
