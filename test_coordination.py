import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import chat
import coordination as co
import hardware as hw
import observe
import swarm as s


class TestCoordination(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        import json
        fixture = json.loads(Path(__file__).with_name("devices.example.json").read_text())
        for obj, attr, value in [(hw, "CAPACITY", {k:v["capacity"] for k,v in fixture.items()}),
                                (hw,"DEVICES",tuple(fixture)), (observe,"HOSTS",fixture)]:
            self.enterContext(patch.object(obj,attr,value))
        self.old = chat.state, s.DB
        chat.state = Path(tmp.name)
        chat.setup()
        self.clock = patch("swarm.time.time", return_value=100000)
        self.now = self.clock.start()
        self.task = s.task_create(
            "Astra",
            "Water flicker",
            "Do not shift the edge",
            parallel=True,
            budget_minutes=120,
        )["task"]
        self.w = s.task_claim("Astra", self.task, "track edge")["work"]

    def tearDown(self):
        self.clock.stop()
        chat.state, s.DB = self.old

    def fail_probe(self, method):
        return s.task_update(
            "astra",
            self.w,
            "progress",
            "reduced flicker, edge too wide",
            phase="exploration",
            criterion="tip width",
            mechanism=method,
        )

    def test_independent_opinion(self):
        self.assertEqual(self.fail_probe("averaging")["phase"], "exploration")
        self.assertEqual(self.fail_probe("AVERAGING")["phase"], "exploration")
        self.assertEqual(self.fail_probe("hit gating")["phase"], "stagnation")
        self.fail_probe("edge filter")
        self.assertEqual(
            len(
                [
                    m
                    for m in chat.messages("Neon", 0)
                    if "independent diagnosis" in m["body"]
                ]
            ),
            1,
        )
        self.assertEqual(co.board_sync("Neon")["needs_peer"], [self.w])
        with ThreadPoolExecutor(2) as pool:
            result = list(
                pool.map(lambda a: co.diagnosis(a, self.w, "take"), ["Neon", "Claude"])
            )
        self.assertEqual(sum(r["granted"] for r in result), 1)
        owner = ["Neon", "Claude"][
            result.index(next(x for x in result if x["granted"]))
        ]
        self.assertEqual(co.board_sync(owner)["diagnoses"], [self.w])
        with self.assertRaises(ValueError):
            co.diagnosis("Astra", self.w, "take")
        co.diagnosis(owner, self.w, "release")
        co.diagnosis("Claude", self.w, "take")
        co.diagnosis("Claude", self.w, "answer", "Test phase against cached frames")
        self.assertIn(
            "cached", co.board_sync("astra")["changed"][0]["work"][0]["answer"]
        )
        self.assertEqual(len(s.presence()), 1)
        s.task_update("Astra", self.w, "progress", "width OK", phase="progress")
        self.assertEqual(co.board_sync("Neon")["needs_peer"], [])
        self.assertEqual(self.fail_probe("averaging")["phase"], "exploration")

    def test_identity_filters_and_delta(self):
        co.role("Astra", "water")
        self.assertEqual(co.role("Another", "WATER")["active_work"][0]["id"], self.w)
        chat.post("Neon", "case", target="ASTRA")
        self.assertEqual(chat.messages("astra", 0, True)[0]["body"], "case")
        self.assertEqual(chat.messages("NEON", 0, True), [])
        chat.post("astra", "self")
        self.assertFalse(any(m["body"] == "self" for m in chat.messages("Astra", 0)))
        v = co.board_sync("Neon")
        self.now.return_value += 1
        self.assertEqual(co.board_sync("Neon", v["revision"])["changed"], [])
        self.assertTrue(co.board_sync("Claude", v["revision"])["full"])
        self.fail_probe("taps")
        self.assertEqual(len(co.board_sync("Neon", v["revision"])["changed"]), 1)
        s.task_update("Astra", self.w, "done", "reported")
        s.task_close("Astra", self.task, "verified", "met", "paired comparison")
        self.assertEqual(co.board_sync("Neon", v["revision"])["removed"], [self.task])

    def test_time_and_release(self):
        snap = co.board_sync("Astra")
        self.now.return_value += 6600
        self.assertEqual(
            co.board_sync("Astra", snap["revision"])["changed"][0]["phase"], "wrap"
        )
        self.assertFalse(
            hw.gpu_reserve("Astra", self.w, "gpu-a", "dock", 11)["granted"]
        )
        hw.gpu_reserve("Astra", self.w, "gpu-a", "dock", 5)
        s.task_update("Astra", self.w, "release", "handoff")
        self.assertEqual(hw.gpu_status()["devices"]["gpu-a"]["reservations"], [])

    def test_cooperative_reservations(self):
        d = "gpu-a"
        b = s.task_claim("Neon", self.task, "independent")["work"]
        a = hw.gpu_reserve("Astra", self.w, d, "dry_dock", 3, True)
        self.assertFalse(hw.gpu_reserve("Neon", b, d, "other", 1)["granted"])
        with self.assertRaises(ValueError):
            hw.gpu_finish("Neon", a["booking"], "valid")
        with self.assertRaises(ValueError):
            hw.gpu_reserve("Neon", self.w, d, "dry_dock", 3)
        hw.gpu_reserve("Astra", self.w, d, "dry_dock", 4, True, a["booking"])
        self.now.return_value += 241
        self.assertTrue(hw.gpu_reserve("Neon", b, d, "other", 1)["granted"])
        with self.assertRaises(ValueError):
            hw.gpu_reserve("Astra", self.w, d, "dry_dock", 1, True, a["booking"])
        with self.assertRaises(ValueError):
            hw.gpu_reserve("Astra", self.w, "unknown", "test", 1)

    def test_optional_probe_lock(self):
        import fcntl
        import io
        import json
        from contextlib import redirect_stdout

        xml = b"<root><gpu><product_name>Test</product_name></gpu></root>"
        def run(path):
            out = io.StringIO()
            with patch.object(observe.subprocess, "check_output", return_value=xml) as cmd, redirect_stdout(out):
                exec(observe.probe_script(2, path), {})
            self.assertEqual(cmd.call_args.args[0][2], "2")
            return json.loads(out.getvalue())[-1]

        self.assertIsNone(run(""))
        if not Path("/proc/locks").exists():
            return
        with tempfile.NamedTemporaryFile() as lock:
            self.assertIs(run(lock.name), False)
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertIs(run(lock.name), True)

    def test_advice_only(self):
        d = "gpu-a"
        with patch.object(
            observe,
            "sample",
            side_effect=lambda dev: (dev, 100000, 12000, 24576, 0, 0, 0),
        ):
            observe.collect(force=True)

        def info():
            return hw.gpu_status("dry_dock", 10000, compatible=[d], transfer_s={d: 2})

        self.assertIsNone(info()["fastest_measured_option"])
        b = s.task_claim("Neon", self.task, "desk")["work"]
        for runtime in [49, 50, 51]:
            a = hw.gpu_reserve("Astra", self.w, d, "dry_dock", 5)
            hw.gpu_finish("Astra", a["booking"], "valid", runtime, 0, 2)
        self.assertEqual(info()["fastest_measured_option"], d)
        for runtime in [460, 212]:
            a = hw.gpu_reserve("Astra", self.w, d, "dry_dock", 5)
            n = hw.gpu_reserve("Neon", b, d, "dry_dock", 5)
            hw.gpu_finish("Astra", a["booking"], "valid", runtime)
            hw.gpu_finish("Neon", n["booking"], "invalid", runtime)
        self.assertEqual(info()["devices"][d]["suggested_limit"], 1)
        self.assertIsNone(
            hw.gpu_status("dry_dock", 16000, compatible=[d], transfer_s={d: 2})[
                "fastest_measured_option"
            ]
        )
        self.now.return_value += 151
        self.assertIsNone(info()["fastest_measured_option"])
        with patch.object(
            observe.subprocess, "check_output", side_effect=TimeoutError()
        ):
            self.assertIsNone(observe.sample(d)[2])

    def test_single_workload_does_not_compare_other_jobs(self):
        d = "gpu-a"
        for runtime in [49, 50, 51]:
            a = hw.gpu_reserve("Astra", self.w, d, "dry_dock", 5)
            hw.gpu_finish("Astra", a["booking"], "valid", runtime)
        with patch.object(
            observe,
            "sample",
            side_effect=lambda dev: (dev, 100000, 12000, 24576, 0, 1, 1),
        ):
            observe.collect(force=True)
        state = hw.gpu_status("dry_dock", 8000, compatible=[d], transfer_s={d: 0})
        self.assertIsNone(state["fastest_measured_option"])
        self.assertEqual(state["devices"][d]["last_hour"]["quiet_samples"], 0)
        self.assertEqual(hw.gpu_status("other")["devices"][d]["history"]["valid"], 0)

    def test_no_idle_probes(self):
        s.task_update("Astra", self.w, "done", "checked")
        with patch.object(observe, "sample") as sample:
            observe.collect()
            sample.assert_not_called()

    def test_direct_mentions_warn_only_sender_and_cover_old_clients(self):
        co.role("agent-blue", "neon")
        co.role("agent-blue-2", "neon2")
        co.role("A.B", "dot")
        co.role("Claude", "lead")
        with s.transaction() as c:
            mid = c.execute("""INSERT INTO events(kind,agent,target,body) VALUES(
              'message','Claude','Astra','T52 is yours. GPU: @AGY-neon please yield. @agent-blue, @A.B.')""").lastrowid
        self.assertEqual(chat.messages("agent-blue", mid - 1), [])
        self.assertEqual(len(chat.messages("Astra", mid - 1)), 1)
        notices = chat.messages("Claude", mid - 1, True)
        self.assertEqual(len(notices), 1)
        self.assertIn(f"#{mid}", notices[0]["body"])
        self.assertIn("agent-blue", notices[0]["body"])
        self.assertIn("A.B", notices[0]["body"])
        self.assertNotIn("agent-blue-2", notices[0]["body"])
        self.assertNotIn("T52", notices[0]["body"])
        self.assertEqual(co.board_sync("Claude")["unread_direct"]["count"], 1)
        start = notices[0]["id"]
        chat.post(
            "Claude",
            "@astra @Claude user@agent-blue @agent-blue-extra @agent-blue.example",
            target="Astra",
        )
        chat.post("Claude", "@agent-blue", target="all")
        chat.post("Claude", "@agent-blue", target="Astra", reply=mid)
        self.assertEqual(len(chat.messages("Claude", start, True)), 1)
        chat.post("Astra", "@agent-blue hello", reply=mid)
        self.assertIn("agent-blue", chat.messages("Astra", start, True)[-1]["body"])

    def offer(self, device="gpu-a"):
        work = s.task_claim("Neon", self.task, "switches")["work"]
        old = hw.gpu_reserve("Astra", self.w, device, "probe", 10)["booking"]
        result = hw.gpu_finish("Astra", old, "valid", runtime_s=30, offer_to_work=work)
        self.assertTrue(result["released"] and result["offered"])
        return old, work

    def test_gpu_offer_requires_acceptance(self):
        device = "gpu-a"
        rev = co.board_sync("Neon")["revision"]
        old, work = self.offer()
        snap = co.board_sync("Neon", rev)
        self.assertEqual(snap["gpu_handoffs"][0]["booking"], old)
        self.assertEqual(co.board_sync("Peer")["gpu_handoffs"], [])
        self.assertEqual(hw.gpu_status()["devices"][device]["reservations"], [])
        self.assertFalse(hw.gpu_reserve("Neon", work, device, "test", 5)["granted"])
        self.assertIn("Resource offer", chat.messages("Neon", 0, True)[-1]["body"])
        for agent, action in (
            ("Astra", "accept"),
            ("Peer", "decline"),
            ("Neon", "cancel"),
        ):
            with self.assertRaises(ValueError):
                hw.gpu_handoff(agent, old, action, "test", 5)
        self.assertFalse(hw.gpu_handoff("Neon", old, "accept", "test", 125)["granted"])
        self.assertEqual(
            len(co.board_sync("Neon", snap["revision"])["gpu_handoffs"]), 1
        )

        def accept(_):
            try:
                return hw.gpu_handoff("Neon", old, "accept", "test", 5)["granted"]
            except ValueError:
                return False

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(accept, range(2))), 1)
        d = hw.gpu_status()["devices"][device]
        self.assertEqual(d["handoffs"], [])
        self.assertEqual(len(d["reservations"]), 1)
        self.assertEqual(d["reservations"][0]["work"], work)
        self.assertNotEqual(d["reservations"][0]["id"], old)
        self.assertIn("accepted", chat.messages("Astra", 0, True)[-1]["body"])

    def test_decline_cancel_expiry_and_stale_claim(self):
        device = "gpu-b"
        old, work = self.offer(device)
        self.assertFalse(hw.gpu_reserve("Astra", self.w, device, "other", 2)["granted"])
        self.assertEqual(hw.gpu_handoff("Neon", old, "decline")["state"], "declined")
        old, work = self.offer(device)
        self.assertEqual(hw.gpu_handoff("Astra", old, "cancel")["state"], "cancelled")
        old, work = self.offer(device)
        self.now.return_value += 300
        with self.assertRaises(ValueError):
            hw.gpu_handoff("Neon", old, "accept", "test", 1)
        old, work = self.offer(device)
        s.task_update("Neon", work, "release", "no longer running")
        with self.assertRaises(ValueError):
            hw.gpu_handoff("Neon", old, "accept", "test", 1)
        self.assertFalse(hw.gpu_status()["devices"][device]["handoffs"])
        old = hw.gpu_reserve("Astra", self.w, device, "test", 3)["booking"]
        r = hw.gpu_finish("Astra", old, "cancelled", offer_to_work=work)
        self.assertTrue(r["released"] and not r["offered"])
