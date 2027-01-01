import json
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import chat
import coordination
import dashboard
import hardware as hw
import observe
import resources as r
import swarm as s


class ResourceTest(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(chat, "state", Path(tmp)))
        self.enterContext(patch.object(s, "DB", Path(tmp) / "board.sqlite"))
        chat.setup()
        self.a = s.task_create("A", "one", "check")["task"]
        self.b = s.task_create("B", "two", "check")["task"]
        self.child = s.task_create("A", "child", "check", parent=self.a)["task"]
        self.w = s.task_claim("A", self.child, "first")["work"]
        self.v = s.task_claim("B", self.b, "second")["work"]

    def test_host_queue_separate_from_bookings(self):
        folder = s.DB.parent
        lock = folder / "queue.lock"
        lock.touch()
        st = lock.stat()
        key = f"{os.major(st.st_dev):x}:{os.minor(st.st_dev):x}:{st.st_ino}"
        table = folder / "locks"
        config = folder / "locks.json"
        config.write_text(
            json.dumps({name: str(lock) for name in ("desk/npu", "otherhost/npu")})
        )
        self.enterContext(patch.object(r, "LOCK_CONFIG", config))
        self.enterContext(patch.object(r, "LOCK_TABLE", table))
        self.enterContext(patch.object(r.socket, "gethostname", return_value="desk"))
        for host in ("desk", "otherhost"):
            r.resource_register("A", self.a, "npu", "npu", host=host)

        def snapshot():
            frame = dashboard.snapshot(s.DB)
            self.assertNotIn(str(lock), json.dumps(frame))
            return frame["details"]["devices"][0]

        self.assertEqual(snapshot()["status"], "Lock unknown")
        table.write_text(
            f"7: FLOCK ADVISORY WRITE 31 {key} 0 EOF\n"
            f"7: -> FLOCK ADVISORY WRITE 32 {key} 0 EOF\n"
            f"7:  -> FLOCK ADVISORY WRITE 33 {key} 0 EOF\n"
            f"9: -> FLOCK ADVISORY WRITE 34 ff:ff:{st.st_ino} 0 EOF\n"
        )
        view = r.resource_status(self.child)["resources"]
        self.assertNotIn("lock", view["otherhost/npu"])
        self.assertEqual(view["desk/npu"]["lock"], {"held": True, "waiting": 2})
        device = snapshot()
        self.assertTrue(device["busy"])
        self.assertEqual(device["bookings"], [])
        self.assertEqual(device["status"], "Locked · 2 waiting")
        hw.gpu_reserve("A", self.w, "desk/npu", "test", 2)
        self.assertEqual(len(snapshot()["bookings"]), 1)
        table.write_text("")
        self.assertEqual(snapshot()["status"], "1/1")
        lock.unlink()
        self.assertIsNone(snapshot()["lock"]["held"])
        self.assertFalse(lock.exists())

    @unittest.skipUnless(sys.platform == "linux", "Linux flock reporting")
    def test_actual_lock_lifetime(self):
        import fcntl

        config = s.DB.parent / "locks.json"
        config.write_text(json.dumps({"desk/bench": str(s.DB.parent / "bench.lock")}))
        self.enterContext(patch.object(r, "LOCK_CONFIG", config))
        self.enterContext(patch.object(r.socket, "gethostname", return_value="desk"))
        r.resource_register("A", self.a, "desk/bench", "simulator")

        def held():
            return r.resource_status(self.a)["resources"]["desk/bench"]["lock"]["held"]

        with (s.DB.parent / "bench.lock").open("w") as stream:
            self.assertIs(held(), False)
            fcntl.flock(stream, fcntl.LOCK_EX)
            self.assertIs(held(), True)
        self.assertIs(held(), False)

    def test_remote_labels(self):
        with patch("resources.socket.gethostname", return_value="desk.local"):
            for name in ("desk", "remote-mac"):
                item = r.resource_register("A", self.a, "accel0", "npu", host=name)
                self.assertEqual(item["device"], name + "/accel0")
                self.assertTrue(
                    hw.gpu_reserve("A", self.w, item["device"], "run", 2)["granted"]
                )
            view = r.resource_status(self.child)["resources"]
            self.assertEqual(view["desk/accel0"]["location"], "local")
            self.assertEqual(view["remote-mac/accel0"]["location"], "remote")
            with self.assertRaises(ValueError):
                r.resource_register("A", self.a, "desk/accel0", "npu", host="other")

    def test_scoped(self):
        with self.assertRaises(ValueError):
            r.resource_register("B", self.a, "lab/npu", "npu")
        before = coordination.board_sync("A")
        r.resource_register("A", self.child, "Lab/NPU", "npu")
        self.assertIn("lab/npu", r.resource_status(self.a)["resources"])
        self.assertFalse(r.resource_status(self.b)["resources"])
        self.assertEqual(
            len(coordination.board_sync("A", since=before["revision"])["changed"]), 2
        )
        with self.assertRaises(ValueError):
            hw.gpu_reserve("B", self.v, "lab/npu", "calc", 4)
        with self.assertRaises(ValueError):
            r.resource_register("B", self.b, "lab/npu", "npu", 3)
        r.resource_register("B", self.b, "lab/npu", "npu")
        with ThreadPoolExecutor(2) as pool:
            result = list(
                pool.map(
                    lambda p: hw.gpu_reserve(*p, "lab/npu", "run", 2),
                    [("A", self.w), ("B", self.v)],
                )
            )
        self.assertEqual(sum(row["granted"] for row in result), 1)
        with self.assertRaises(ValueError):
            r.resource_register("A", self.a, "lab/npu", "npu", remove=True)

    def test_offline_owner_and_load_are_independent(self):
        now = int(s.time.time())
        key = "studio/npu"
        r.resource_register("A", self.a, key, "npu")
        s.task_deadline("A", self.a, s.utc(now + 7200))
        booking = hw.gpu_reserve("A", self.w, key, "trial", 100)["booking"]

        def device():
            return dashboard.snapshot(s.DB)["details"]["devices"][0]

        self.assertEqual(device()["signal"], "reserved")
        self.assertFalse(device()["busy"])
        with s.transaction() as c:
            c.executemany("INSERT INTO gpu_samples VALUES(?,?,?,?,?,?,?)", [
                (key, now, None, None, 0, 0, 0),
                (key, now + 3700, None, None, 99, 1, 0),
            ])
        self.assertIn("low load", device()["display"])
        with patch("time.time", return_value=now + 3700):
            frame = dashboard.snapshot(s.DB)
            self.assertFalse(frame["scene"]["agents"])
            self.assertEqual(device()["signal"], "loaded")
            self.assertTrue(device()["bookings"][0]["offline"])
            self.assertEqual(next(c["lane"] for c in frame["scene"]["cards"] if c["id"] == self.child), "Offline")
            hw.gpu_finish("A", booking, "valid")
            self.assertEqual(device()["signal"], "unowned")
        with patch("time.time", return_value=now + 3900):
            self.assertEqual(device()["signal"], "unknown")
        with patch("time.time", return_value=now + 7201):
            frame = dashboard.snapshot(s.DB)
            self.assertEqual(next(c["lane"] for c in frame["scene"]["cards"] if c["id"] == self.child), "Expired")

    def test_handoff(self):
        r.resource_register("A", self.a, "mac/ane", "neural")
        r.resource_register("B", self.b, "mac/ane", "neural")
        old = hw.gpu_reserve("A", self.w, "mac/ane", "bench", 4)["booking"]
        self.assertFalse(hw.gpu_reserve("B", self.v, "mac/ane", "batch", 10)["granted"])
        def device():
            return r.resource_status(self.a)["resources"]["mac/ane"]
        self.assertEqual(device()["recent_requests"][0]["work"], self.v)
        with patch("time.time", return_value=int(s.time.time()) + 121):
            self.assertNotIn("recent_requests", device())
        self.assertTrue(
            hw.gpu_finish("A", old, "valid", offer_to_work=self.v)["offered"]
        )
        new = hw.gpu_handoff("B", old, "accept", "bench", 3)
        self.assertTrue(new["granted"])
        frame = dashboard.snapshot(s.DB)
        self.assertEqual(frame["details"]["devices"][0]["transfer"], {"sender":"A", "recipient":"B"})
        self.assertFalse(any(a["chatting"] for a in frame["scene"]["agents"]))
        self.assertNotIn("recent_requests", device())
        with patch("time.time", return_value=int(s.time.time()) + 11):
            self.assertIsNone(dashboard.snapshot(s.DB)["details"]["devices"][0]["transfer"])
        hw.gpu_finish("B", new["booking"], "valid")
        r.resource_register("B", self.b, "mac/ane", "neural", remove=True)
        self.assertFalse(r.resource_status(self.b)["resources"])

    def test_probes_are_opt_in(self):
        r.resource_register("A", self.a, "lab/npu", "npu")
        with (
            patch.object(observe, "HOSTS", {"gpu-test": {"host": "local"}}),
            patch.object(observe, "sample") as sample,
        ):
            observe.collect()
            sample.assert_not_called()
            r.resource_register("A", self.a, "gpu-test", "gpu")
            sample.return_value = ("gpu-test", 123, 1200, 2400, 0, 0, None)
            observe.collect()
            sample.assert_called_once_with("gpu-test")

    def test_pool_and_legacy_booking_share_status(self):
        config = s.DB.parent / "pools.json"
        config.write_text(
            json.dumps({"render": {"station/card": "gpu", "test-gpu": "gpu"}})
        )
        self.enterContext(patch.object(r, "POOL_CONFIG", config))
        self.enterContext(patch.object(hw, "CAPACITY", {"test-gpu": 2}))
        self.enterContext(patch.object(hw, "DEVICES", ("test-gpu",)))
        t = s.task_create("C", "scene", "compare", pool="render")["task"]
        self.assertEqual(r.resource_status(t)["resources"]["test-gpu"]["capacity"], 2)
        with self.assertRaises(ValueError):
            s.task_create("C", "rejected", "check", pool="invalid")
        self.assertFalse(any(row["goal"] == "rejected" for row in s.task_list()))
        booking = hw.gpu_reserve("A", self.w, "test-gpu", "scene", 5, True)["booking"]
        self.assertIn("test-gpu", r.resource_status(self.a)["resources"])
        # Simulate a pre-upgrade client which did not register its card.
        with s.transaction() as c:
            c.execute("DELETE FROM task_resources WHERE root=?", (self.a,))
        for view in (
            r.resource_status(self.a),
            r.resource_status(t),
            coordination.board_sync("A"),
        ):
            self.assertEqual(
                view["resources"]["test-gpu"]["reservations"][0]["id"], booking
            )
        self.assertFalse(hw.gpu_reserve("B", self.v, "test-gpu", "probe", 1)["granted"])
        hw.gpu_finish("A", booking, "valid", offer_to_work=self.v)
        self.assertEqual(
            r.resource_status(self.b)["resources"]["test-gpu"]["offers"][0]["booking"],
            booking,
        )
        self.assertTrue(hw.gpu_handoff("B", booking, "accept", "scene", 4)["granted"])

    def test_open_budget_and_capped_child(self):
        cap = s.task_create("A", "small", "verify", parent=self.a, budget_minutes=20)[
            "task"
        ]
        self.assertIsNone(s.task_list(task=self.child)[0]["remaining_seconds"])
        end = s.utc(int(s.time.time()) + 600)
        s.task_deadline("A", self.a, end)
        self.assertEqual(s.task_list(task=self.child)[0]["deadline"], end)
        self.assertEqual(s.task_deadline("A", cap, None)["deadline"], end)
        s.task_deadline("A", cap, s.utc(int(s.time.time()) + 1200))
        with self.assertRaises(ValueError):
            s.task_deadline("B", self.a, None)
        self.assertIsNone(s.task_deadline("A", self.a, None)["deadline"])
        self.assertGreater(s.task_list(task=cap)[0]["remaining_seconds"], 1150)
        self.assertIsNone(s.task_list(task=self.child)[0]["remaining_seconds"])
        self.assertEqual(s.remind(), 0)

    def test_preparation_does_not_hold_a_slot(self):
        import runner

        r.resource_register("A", self.a, "lab/npu", "npu")

        def stage(cmd):
            current = r.resource_status(self.a)["resources"]["lab/npu"]["reservations"]
            self.assertEqual(len(current), int(cmd == ["test"]))
            return 0

        args = ("A", self.w, "lab/npu", "check", 3, ["build"], ["test"])
        with patch.object(runner, "execute", side_effect=stage):
            self.assertEqual(runner.run(*args), 0)
        with patch.object(runner, "execute", return_value=2) as launch:
            self.assertEqual(runner.run(*args), 2)
            launch.assert_called_once_with(["build"])
        with patch.object(runner, "execute", side_effect=[0, OSError()]):
            with self.assertRaises(OSError):
                runner.run(*args)
        with s.transaction(False) as c:
            self.assertEqual(
                [
                    x[0]
                    for x in c.execute("SELECT outcome FROM gpu_bookings ORDER BY id")
                ],
                ["valid", "cancelled"],
            )
        hw.gpu_reserve("A", self.w, "lab/npu", "check", 3, True)
        with patch.object(runner, "execute", return_value=0) as launch:
            with self.assertRaises(ValueError):
                runner.run(*args)
            launch.assert_called_once_with(["build"])
        self.assertEqual(
            len(r.resource_status(self.a)["resources"]["lab/npu"]["reservations"]), 1
        )

    def test_amd_probe_and_unknown_process_count(self):
        from device_probe import amd

        base = s.DB.parent / "pci"
        path = base / "0000:01:00.0"
        path.mkdir(parents=True)
        for key, value in {
            "gpu_busy_percent": 45,
            "vendor": "0x1002",
            "device": "0x1234",
        }.items():
            (path / key).write_text(str(value))
        self.assertEqual(amd("0x1234", base), ["0x1234", None, None, 45, None])
        with self.assertRaises(ValueError):
            amd("0x1235", base)
        self.assertEqual(observe.probe_command("local"), [sys.executable, "-"])
        with patch.object(observe, "SSH_DIR", base / "ssh"):
            self.assertIn("-oControlMaster=auto", observe.probe_command("desk"))
