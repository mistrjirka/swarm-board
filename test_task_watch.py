"""Task listener tests on a disposable board. No live agent notifications."""

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import chat
import swarm
import task_watch as watch


class TaskWatchTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = self.home / ".local/state/lab-board"
        self.enterContext(patch.object(chat, "state", folder))
        self.enterContext(patch.object(swarm, "DB", folder / "board.sqlite"))
        chat.setup()
        self.db = swarm.DB
        self.root = swarm.task_create("Oak", "Check", "OK", parallel=True)["task"]
        self.cursor = chat.post("Ash", "Starting")

    def command(self, *args):
        return ["bin/lab-watch", "Ash", "--task", str(self.root), *args]

    def once(self, *args):
        return json.loads(
            subprocess.check_output(
                self.command(*args),
                env=dict(os.environ, HOME=str(self.home)),
                timeout=12,
                text=True,
            )
        )

    def test_scoped_delivery(self):
        # No self echoes, substring matches or other people's private replies.
        chat.post("Ash", f"T{self.root}")
        other = chat.post("Oak", f"T{self.root}0")
        chat.post("Oak", f"T{self.root}", target="Elm", reply=self.cursor)
        untagged = chat.post("Oak", "Unrelated")
        broad = self.once(
            "--after", str(self.cursor), "--all-broadcasts", "--settle", "0"
        )
        self.assertEqual([m["id"] for m in broad["messages"]], [other, untagged])
        self.assertEqual(watch.scan(self.db, "Ash", self.root, self.cursor)[2], [])
        child = swarm.task_create("Oak", "Part", "OK", parent=self.root)["task"]
        tagged = chat.post("Oak", f"task #{child}")
        reply = chat.post("Oak", "Answer", reply=self.cursor, target="all")
        direct = chat.post("Oak", "Secret text", target="Ash")
        topic = chat.post("Oak", "New data on A+B")
        result = watch.wait(self.db, "ash", self.root, self.cursor, 0, topic="a+b")
        by_id = {m["id"]: m["reason"] for m in result["messages"]}
        self.assertEqual(
            [by_id[x] for x in (tagged, reply, direct, topic)],
            ["task", "reply", "direct", "topic"],
        )
        self.assertNotIn("Secret text", json.dumps(result))
        self.assertEqual(
            [
                m["id"]
                for m in watch.scan(
                    self.db, "Ash", self.root, self.cursor, direct=True
                )[2]
            ],
            [reply, direct],
        )
        with swarm.transaction(False) as c:
            self.assertTrue(
                c.execute(
                    "SELECT 1 FROM pending_direct WHERE id=?", (direct,)
                ).fetchone()
            )
            self.assertFalse(
                c.execute("SELECT 1 FROM agent_seen WHERE agent='Ash'").fetchone()
            )

    def test_rearm_and_exit_wake(self):
        # The host can finish its turn while the subprocess waits.
        with subprocess.Popen(
            self.command("--after", str(self.cursor), "--settle", "0"),
            env=dict(os.environ, HOME=str(self.home)),
            stdout=subprocess.PIPE,
            text=True,
        ) as p:
            try:
                for _ in range(5):
                    if self.once("--status")["state"] == "listening":
                        break
                else:
                    self.fail("background command did not start")
                self.assertEqual(
                    self.once("--after", str(self.cursor))["state"], "listening"
                )
                self.assertIsNone(p.poll())
                wake = chat.post("Oak", "request", target="Ash")
                data = json.loads(p.communicate(timeout=10)[0])
                self.assertEqual(p.returncode, 0)
                self.assertEqual(data["next_after"], wake)
                self.assertTrue(data["rearm"])
            finally:
                if p.poll() is None:
                    p.kill()
        gap = chat.post("Oak", f"T{self.root} new evidence")
        second = self.once("--after", str(data["next_after"]), "--settle", "0")
        self.assertEqual([m["id"] for m in second["messages"]], [gap])
        self.assertEqual(self.once("--status")["state"], "inactive")

    def test_pages_and_settle(self):
        with swarm.transaction() as c:
            c.executemany(
                "INSERT INTO events(kind,agent,target,body) VALUES('message','Oak','','elsewhere')",
                [()] * 202,
            )
        first = chat.post("Oak", "one", target="Ash")
        ids = []

        def burst(*_):
            ids.extend(chat.post("Oak", str(i), target="Ash") for i in range(55))

        with patch.object(watch.time, "sleep", side_effect=burst):
            batch = watch.wait(self.db, "Ash", self.root, self.cursor, 5)
        self.assertEqual(len(batch["messages"]), 50)
        self.assertEqual(batch["read_after"], first - 1)
        rest = watch.wait(self.db, "Ash", self.root, batch["next_after"], 0)
        self.assertEqual(
            [m["id"] for m in batch["messages"] + rest["messages"]], [first] + ids
        )

    def test_task_lifecycle_and_retry(self):
        child = swarm.task_create("Oak", "Part", "OK", parent=self.root)["task"]
        w = swarm.task_claim("Ash", child, "Check")["work"]
        swarm.task_update("Ash", w, "done", "done")
        self.assertEqual(
            watch.scan(self.db, "Ash", self.root, self.cursor)[0], "waiting"
        )
        other = swarm.task_create("Oak", "Second", "OK", parent=self.root)["task"]
        now = int(time.time())
        swarm.task_deadline("Oak", self.root, swarm.utc(now + 30))
        with patch("time.time", return_value=now + 31):
            self.assertEqual(
                watch.wait(self.db, "Ash", other, 0, 0)["state"], "expired"
            )
        swarm.task_deadline("Oak", self.root, None)
        self.assertEqual(watch.scan(self.db, "Ash", other, self.cursor)[0], "waiting")
        with swarm.transaction() as c:
            c.execute("UPDATE tasks SET closed=? WHERE id=?", (now, other))
        with (
            patch.object(
                watch,
                "scan",
                side_effect=[sqlite3.OperationalError("locked"), ("closed", 0, [])],
            ),
            patch.object(watch.time, "sleep"),
        ):
            self.assertFalse(watch.wait(self.db, "Ash", other, 0, 0)["rearm"])
        self.assertEqual(watch.wait(self.db, "Ash", other, 0, 0)["state"], "closed")
        with self.assertRaises(ValueError):
            watch.scan(self.db, "Ash", 123456, 0)
