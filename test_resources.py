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
        config.write_text(json.dumps({name: str(lock) for name in ("desk/npu", "otherhost/npu")}))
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

    def test_handoff(self):
        r.resource_register("A", self.a, "mac/ane", "neural")
        r.resource_register("B", self.b, "mac/ane", "neural")
        old = hw.gpu_reserve("A", self.w, "mac/ane", "bench", 4)["booking"]
        self.assertTrue(
            hw.gpu_finish("A", old, "valid", offer_to_work=self.v)["offered"]
        )
        new = hw.gpu_handoff("B", old, "accept", "bench", 3)
        self.assertTrue(new["granted"])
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
