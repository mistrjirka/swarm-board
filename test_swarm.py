import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import chat
import swarm as s


class TestQueue(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.old = chat.state, s.DB
        chat.state = Path(tmp.name)
        chat.setup()
        self.clock = patch("swarm.time.time", return_value=100000)
        self.now = self.clock.start()
        self.t = s.task_create("A", "Reduce blur", "Matched scenes")["task"]

    def tearDown(self):
        self.clock.stop()
        chat.state, s.DB = self.old

    def test_request_history_and_sync(self):
        import coordination
        child = s.task_create("A", "Part", "check", parent=self.t)["task"]
        leaf = s.task_create("B", "Detail", "check", parent=child)["task"]
        before = coordination.board_sync("B")
        self.assertEqual(s.task_list(task=leaf)[0]["user_requests"], [])
        text = "Původní zadání  \n" + "abc" * 5000
        first = s.task_request("A", self.t, text)
        self.assertFalse(s.task_request("A", child, text)["created"])
        update = s.task_request("B", leaf, "Add costs")
        self.assertGreater(update["request_id"], first["request_id"])
        delta = coordination.board_sync("B", since=before["revision"])
        self.assertEqual({t["task"] for t in delta["changed"]}, {self.t, child, leaf})
        self.assertNotIn(text, str(delta))
        self.assertTrue(all(t["request_id"] == update["request_id"] for t in delta["changed"]))
        self.assertNotIn("user_requests", s.task_list()[0])
        for task in (self.t, child, leaf):
            detail = s.task_list(task=task)[0]
            self.assertEqual(detail["root"], self.t)
            self.assertEqual([x["text"] for x in detail["user_requests"]], [text, "Add costs"])
        with self.assertRaises(ValueError):
            s.task_create("A", "Bad", "check", parent=leaf, original_request=text)

    def test_work_across_independent_objectives(self):
        # A previous contribution and a quiet inbox must not hide a team effort.
        paper = s.task_create("A", "Paper", "verify", budget_minutes=120)["task"]
        w = s.task_claim("A", paper, "write")["work"]
        for n in range(26):
            s.task_create("B", f"backlog {n}", "check", priority=2)
        root = s.task_create(
            "B", "Denoiser", "noise", parallel=True, budget_minutes=60
        )["task"]
        team = s.task_create("B", "Gold", "test", parent=root, parallel=True)["task"]
        s.task_claim("B", team, "history")
        old = s.task_claim("A", team, "inspect")["work"]
        s.task_update("A", old, "done", "reviewed")
        s.task_claim("C", team, "samples")
        last = chat.messages("A", 0)[-1]["id"]
        result = s.task_update("A", w, "done", "verified")
        self.assertEqual(chat.messages("A", last), [])
        closed = s.task_close("A", paper, "finished", "met", "verified")
        for reply in [result, closed]:
            work = reply["team_work"]
            self.assertEqual(len(work["available"]), 3)
            self.assertEqual([x["task"] for x in work["joinable"]], [team])
            item = work["joinable"][0]
            self.assertEqual(item["peers"], ["B", "C"])
            self.assertEqual(item["parent"], root)
            self.assertEqual(item["deadline"], s.utc(103600))
        self.assertTrue(s.task_claim("A", team, "diagnose residual")["granted"])

    def test_only_eligible_work(self):
        s.task_claim("B", self.t, "exclusive")
        held = s.task_create("A", "Held", "check", parallel=True)["task"]
        s.task_claim("A", held, "mine")
        expired = s.task_create(
            "B", "Expired", "score", budget_minutes=1, parallel=True
        )["task"]
        s.task_claim("B", expired, "old")
        free = s.task_create("C", "Free", "verify")["task"]
        w = s.task_claim("A", free, "try")["work"]
        self.now.return_value += 61
        for action in ["blocked", "release"]:
            result = s.task_update("A", w, action, "paused")
            self.assertFalse(result["team_work"]["joinable"])
            self.assertFalse(result["team_work"]["available"])
        timed = s.task_create("A", "Timed", "verify", budget_minutes=5)["task"]
        self.assertNotIn(
            "team_work", s.task_close("A", timed, "cancelled", "user_stopped")
        )
        self.assertNotIn(
            "team_work",
            s.task_close("A", timed, "cancelled", "user_stopped", "user stop"),
        )
        other = s.task_create("A", "Quick", "verify")["task"]
        w = s.task_claim("A", other, "try")["work"]
        result = s.task_update("A", w, "done", "done")
        self.assertTrue(result["closed"])
        self.assertEqual([x["task"] for x in result["team_work"]["available"]], [free])

    def test_race(self):
        with ThreadPoolExecutor(12) as pool:
            results = list(
                pool.map(
                    lambda i: s.task_claim("worker" + str(i), self.t, "baseline"),
                    range(12),
                )
            )
        self.assertEqual(sum(r["granted"] for r in results), 1)
        row = s.presence()[0]
        self.assertTrue(s.task_claim(row["agent"], self.t, "baseline")["existing"])
        with self.assertRaises(ValueError):
            s.task_update("other", row["work"], "done", "bad")
        s.task_update(row["agent"], row["work"], "release", "handoff")
        self.assertTrue(s.task_claim("other", self.t, "baseline")["granted"])

    def test_parallel(self):
        t = s.task_create("A", "Research", "Held out error", parallel=True)["task"]
        x = s.task_claim("A", t, "temporal")["work"]
        self.assertFalse(s.task_claim("B", t, "Temporal")["granted"])
        y = s.task_claim("B", t, "spatial")["work"]
        self.assertFalse(s.task_update("A", x, "done", "tested")["closed"])
        with self.assertRaises(ValueError):
            s.task_close("A", t, "early")
        s.task_update("B", y, "done", "negative")
        s.task_close("B", t, "choose temporal")
        self.assertEqual(len(s.task_list(task=t)[0]["work"]), 2)
        with self.assertRaises(ValueError):
            s.task_claim("C", t, "more")

    def test_help(self):
        x = s.task_claim("A", self.t, "test", "gpu-a/0")["work"]
        s.task_update("A", x, "blocked", "needs review", resource="")
        child = s.task_create(
            "A", "Try independent approach", "Measure", parent=self.t, invite="B"
        )["task"]
        self.assertIn("independent", chat.messages("B", 0, True)[0]["body"])
        self.assertEqual(s.presence()[0]["resource"], "")
        self.assertFalse(s.task_update("A", x, "done", "pilot")["closed"])
        with self.assertRaises(ValueError):
            s.task_close("A", self.t, "nothing")
        y = s.task_claim("B", child, "second opinion")["work"]
        s.task_update("B", y, "done", "artifact")
        s.task_close("A", self.t, "decision")
        self.assertFalse(s.task_list())

    def test_review(self):
        x = s.task_claim("A", self.t, "one")["work"]
        t = s.task_create("A", "Check", "Score")["task"]
        y = s.task_claim("A", t, "two")["work"]
        self.now.return_value += 7199
        self.assertEqual(s.remind(), 0)
        self.now.return_value += 1
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(lambda _: s.remind(), range(4))), 1)
        self.assertEqual(len(chat.messages("A", 0, True)), 1)
        self.assertFalse(chat.messages("B", 0, True))
        s.task_update("A", x, "progress", "measured")
        s.review("A", "Still useful")
        self.now.return_value += 7200
        self.assertEqual(s.remind(), 1)
        s.task_update("A", x, "done", "tested")
        s.task_update("A", y, "release", "free")
        self.now.return_value += 7200
        self.assertEqual(s.remind(), 0)

    def test_stale(self):
        x = s.task_claim("A", self.t, "one")["work"]
        with self.assertRaises(ValueError):
            s.task_claim("B", self.t, "two", recover=x)
        self.now.return_value += 8100
        self.assertTrue(s.presence()[0]["stale"])
        self.assertFalse(s.task_claim("B", self.t, "two")["granted"])
        y = s.task_claim("B", self.t, "two", recover=x)["work"]
        with self.assertRaises(ValueError):
            s.task_update("A", x, "done", "stale")
        self.assertEqual(s.presence()[0]["work"], y)

    def test_duplicate(self):
        self.assertFalse(s.task_create("B", " reduce BLUR ", "test")["created"])
        with self.assertRaises(ValueError):
            s.task_create("all", "x", "test")
        s.setup(s.DB)
        self.assertEqual(len(s.task_list()), 1)
        with closing(sqlite3.connect(s.DB)) as c:
            self.assertEqual(c.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_early_close(self):
        top = s.task_create("A", "study", "shimmer <= RR", budget_minutes=180)["task"]
        child = s.task_create("B", "trial", "error <= 4", parent=top)["task"]
        w = s.task_claim("C", child, "control")["work"]
        result = s.task_update("C", w, "done", "5.21 vs 3.98")
        self.assertFalse(result["closed"])
        self.assertEqual(result["parent"], top)
        self.assertEqual(result["check_result"], "error <= 4")
        for kwargs in [
            {},
            dict(outcome="partial", evidence="partial"),
            dict(outcome="met", evidence=" "),
            dict(outcome="blocked", evidence="GPU busy"),
        ]:
            failed = s.task_close("C", child, "finished trial", **kwargs)
            self.assertFalse(failed["closed"])
            self.assertEqual(failed["remaining_seconds"], 10800)
        self.assertEqual(s.task_list(task=top)[0]["open_children"], [child])
        w = s.task_claim("D", child, "different approach")["work"]
        s.task_update("D", w, "done", "3.9")
        closed = s.task_close("D", child, "passed", "met", "3.9 <= 4")
        self.assertEqual(closed["parent_check"], "shimmer <= RR")
        self.assertEqual(closed["parent_remaining_seconds"], 10800)
        self.assertIn(
            "3.9 <= 4", s.task_list(task=top)[0]["child_results"][0]["conclusion"]
        )
        self.assertTrue(
            s.task_close(
                "A",
                top,
                "missing reference",
                "blocked",
                "source unavailable",
                "both hosts checked, no cached frames",
            )["closed"]
        )

    def test_wrap_and_user_stop(self):
        t = s.task_create("A", "study", "score", budget_minutes=60, parallel=True)[
            "task"
        ]
        self.now.return_value += 3599
        self.assertFalse(s.task_close("A", t, "nearly done")["closed"])
        self.assertTrue(
            s.task_close("A", t, "halt", "user_stopped", "user cancelled")["closed"]
        )

    def test_deadlines(self):
        top = s.task_create("A", "study", "compare", budget_minutes=120)
        self.now.return_value += 1800
        child = s.task_create("B", "trial", "error", parent=top["task"])
        nested = s.task_create(
            "C", "sample", "noise", parent=child["task"], budget_minutes=180
        )
        early = s.task_create(
            "B", "report", "file", parent=top["task"], budget_minutes=20
        )
        self.assertEqual(nested["remaining_seconds"], 5400)
        self.assertEqual(child["deadline"], top["deadline"])
        self.assertEqual(early["remaining_seconds"], 1200)
        self.assertEqual(
            s.task_create("A", "study", "compare", budget_minutes=500)[
                "remaining_seconds"
            ],
            5400,
        )
        with self.assertRaises(ValueError):
            s.task_deadline("B", top["task"], top["deadline"])
        s.task_deadline("A", top["task"], s.utc(int(s.time.time()) + 600))
        self.assertEqual(s.task_list(nested["task"])[0]["remaining_seconds"], 600)
        s.task_deadline("A", top["task"], s.utc(int(s.time.time()) + 9000))
        self.assertEqual(s.task_list(nested["task"])[0]["remaining_seconds"], 9000)
        self.assertEqual(s.task_list(early["task"])[0]["remaining_seconds"], 1200)

    def test_direct_deadline_changes(self):
        child = s.task_create("B", "trial", "error", parent=self.t)["task"]
        nested = s.task_create("C", "sample", "noise", parent=child)["task"]
        early = s.task_create("D", "short", "score", parent=self.t, budget_minutes=5)[
            "task"
        ]
        s.task_claim("B", self.t, "study")
        s.task_claim("B", child, "test")
        work = s.task_claim("C", nested, "verify")["work"]
        s.task_update("C", work, "blocked", "needs input")
        s.task_claim("D", early, "quick")
        end = s.utc(100600)
        update = s.task_deadline("A", self.t, end)
        self.assertEqual(update["notified"], ["B", "C"])
        msgs = chat.messages("B", 0, True)
        self.assertEqual(len(msgs), 1)
        for t in (self.t, child):
            self.assertIn(f"T{t} due {end}", msgs[0]["body"])
        self.assertIn(f"T{nested} due {end}", chat.messages("C", 0, True)[0]["body"])
        self.now.return_value += 30
        retry = s.task_deadline("A", self.t, end)
        self.assertEqual(retry["notified"], [])
        self.assertEqual(retry["wrap_at"], update["wrap_at"])
        self.assertEqual(len(chat.messages("B", 0, True)), 1)
        self.assertEqual(
            s.task_deadline("A", self.t, s.utc(101200))["notified"], ["B", "C"]
        )
        self.assertEqual(chat.messages("D", 0, True), [])
        self.assertEqual(
            s.task_deadline("A", self.t, s.utc(100200))["notified"], ["B", "C", "D"]
        )

    def test_child_history(self):
        first = s.task_create("B", "pilot", "compare", parent=self.t)["task"]
        second = s.task_create("C", "repeat", "compare", parent=self.t, parallel=True)[
            "task"
        ]
        w = s.task_claim("B", first, "test")["work"]
        s.task_update("B", w, "done", "no improvement")
        row = next(t for t in s.task_list() if t["id"] == self.t)
        self.assertEqual(row["children"], [first, second])
        self.assertEqual(row["open_children"], [second])
        self.assertEqual(row["closed_children"], [first])
        self.assertNotIn("child_results", row)
        self.assertEqual(
            s.task_list(self.t)[0]["child_results"][0]["conclusion"], "no improvement"
        )
        with self.assertRaises(ValueError):
            s.task_close("A", self.t, "premature")
        s.task_close("C", second, "reproduced")
        s.task_close("A", self.t, "keep baseline")
        row = s.task_list(self.t)[0]
        self.assertEqual(row["open_children"], [])
        self.assertEqual(row["closed_children"], [first, second])
        self.assertEqual(
            [(r["id"], r["conclusion"]) for r in row["child_results"]],
            [(first, "no improvement"), (second, "reproduced")],
        )

    def test_expiry(self):
        t = s.task_create("A", "time test", "score", budget_minutes=60, parallel=True)[
            "task"
        ]
        self.assertFalse(s.task_claim("A", t, "test", estimate_minutes=61)["granted"])
        w = s.task_claim("A", t, "test", estimate_minutes=50)["work"]
        self.now.return_value += 3240
        self.assertEqual(s.remind(), 1)
        self.assertEqual(s.remind(), 0)
        self.assertEqual(s.presence()[0]["remaining_seconds"], 360)
        self.now.return_value += 360
        self.assertEqual(s.remind(), 1)
        self.assertFalse(s.task_list(t)[0]["accepting"])
        self.assertFalse(s.task_claim("B", t, "other")["granted"])
        with self.assertRaises(ValueError):
            s.task_create("B", "too late", "x", parent=t)
        with self.assertRaises(ValueError):
            s.task_update("A", w, "progress", "more")
        self.now.return_value += 7200
        self.assertEqual(s.remind(), 0)
        self.assertTrue(s.task_update("A", w, "done", "partial")["expired"])
        self.assertTrue(s.task_close("A", t, "report")["closed"])

    def test_iso(self):
        for args in [
            dict(deadline="2026-01-01T12:00"),
            dict(budget_minutes=0),
            dict(budget_minutes=1, deadline=s.utc(100060)),
        ]:
            with self.assertRaises(ValueError):
                s.task_create("B", "invalid", "x", **args)
        self.assertEqual(len(s.task_list()), 1)
        t = s.task_create("B", "ISO", "x", deadline="1970-01-02T05:00:00+01:00")
        self.assertEqual(t["remaining_seconds"], 800)
        self.assertEqual(t["deadline"], "1970-01-02T04:00:00+00:00")


if __name__ == "__main__":
    unittest.main()
