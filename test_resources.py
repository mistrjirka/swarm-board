import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import chat
import coordination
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
