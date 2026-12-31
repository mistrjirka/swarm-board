import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing

import chat
import dashboard
import swarm


class DashboardTest(unittest.TestCase):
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
