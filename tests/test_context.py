import unittest
from unittest.mock import Mock
from test_core import Task
from micarun.context import limits, kv_bytes
from micarun.engines import Engines, RequestRejected, RunError


class InputLimits(unittest.TestCase):
    def test_exact_boundary_and_one_token_over(self):
        cfg = {"num_key_value_heads": 8, "num_hidden_layers": 28, "head_dim": 128}
        full = limits(2576,4096,1520,cfg)
        self.assertTrue(full["contextChecked"])
        self.assertNotIn("action", full)
        self.assertEqual(1520, full["maxOutputTokens"])
        self.assertEqual(448*1024**2, full["kvBytes"])
        self.assertEqual("reject", limits(2576,4096,1521,cfg)["action"])
        self.assertEqual(0, limits(4100,4096,1,cfg)["maxOutputTokens"])
        self.assertIsNone(kv_bytes({"linear_num_key_heads":8,**cfg},32))
        self.assertIsNone(kv_bytes({},32))

    def test_only_recognized_rejection_preserves_worker(self):
        task = Task("a","chat",{"model":"m"})
        engine = Mock()
        engine.weights.return_value = ({},None)
        for error in (RequestRejected(dict(reason="context_length",message="length")),
                      RunError("corrupt stream"), ValueError("bad metadata")):
            engine.chat.reset_mock()
            engine.chat.run.side_effect = error
            with self.assertRaises(type(error)):
                Engines.run(engine,task,lambda *_:None)
            self.assertEqual(engine.chat.unload.call_count, int(not isinstance(error,RequestRejected)))
