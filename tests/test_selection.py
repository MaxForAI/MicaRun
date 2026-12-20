"""Per-device estimates and explicit routing must not override pinned models."""
from pathlib import Path
import json
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock

from test_core import MODELS, Machine, Simulation, SimulatedController, RunError, Task
from micarun.selection import profile, select, Timings
from micarun.api_inputs import Problem, chat_request

SMALL = "qwen3-06-4bit"
MEDIUM = "qwen3-06-8bit"
BIGGER = "qwen3-4b-instruct"


def request(text):
    return {"messages": [{"role":"user","content":text}]}


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.options = [(SMALL,4,0,1050,True),(MEDIUM,8,0,1300,False),(BIGGER,4,0,3800,False)]

    def choose(self, text, mode, **kw):
        return select(self.options, request(text), mode, MODELS, **kw)[0][0]

    def test_preferences_and_task_classes(self):
        self.assertEqual(self.choose("你好", "balanced"), SMALL)
        self.assertEqual(self.choose("你好", "quality"), BIGGER)
        self.assertEqual(self.choose("只输出 JSON", "balanced"), BIGGER)
        self.assertEqual(self.choose("short", "compact"), SMALL)
        self.assertEqual(self.choose("a detailed article", "speed"), SMALL)
        self.assertEqual(profile(request("Write a notice"))[:2], ("en","writing"))
        self.assertEqual(profile(request("写一篇中文文案"))[:2], ("zh","writing"))
        self.assertEqual(profile(request("编程代码"))[:2], ("zh","code"))
        self.assertEqual(profile(request("Return only JSON"))[:2], ("en","instruction"))
        self.assertEqual(profile(dict(messages=request("Hello")["messages"]*3))[1], "follow")
        self.assertGreater(profile(request("写一篇长文"))[2],profile(request("你好"))[2])

    def test_speed_length_and_local_statistics(self):
        timings = Mock()
        def synthetic(m, *args):
            return {SMALL:(5,100),MEDIUM:(3500,100),BIGGER:(1800,400)}[m]
        timings.read.side_effect = synthetic
        self.assertEqual(self.choose("short", "speed", timings=timings), SMALL)
        self.assertEqual(self.choose("essay", "speed", timings=timings), BIGGER)
        # The admissible list, built by the memory planner, is a hard limit.
        only = [self.options[1]]
        self.assertEqual(select(only, request("你好"), "speed", MODELS)[0], only[0])

    def test_timings_private_and_bounded(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            timings = Timings(folder,Machine(),MODELS)
            job = SimpleNamespace(bits=4,resumed=0,transitions=[],args=request("私人草稿"))
            for n in range(9):
                timings.record(job,dict(model=SMALL,tokens=50,tps=210+n,visibleMs=10+n,cold=False))
            stored = timings.path.read_text()
            self.assertNotIn("私人草稿",stored)
            self.assertEqual(timings.path.stat().st_mode & 0o777,0o600)
            original = Timings(folder, Machine(), MODELS)
            self.assertEqual(original.read(SMALL,4,"zh","s",True), (16,216))
            self.assertIsNone(original.read(SMALL,4,"en","s",True))
            self.assertIsNone(original.read(SMALL,4,"zh","s",False))
            machine = Machine()
            machine.chip = "changed"
            self.assertFalse(Timings(folder,machine,MODELS).samples)
            job.resumed = 1
            timings.record(job,dict(model=SMALL,tokens=50,tps=100,visibleMs=999))
            self.assertEqual(timings.path.read_text(),stored)

    def test_legacy_and_follow(self):
        c = SimulatedController(Machine(),Simulation(),lambda e:None,
                                {"preference":"compact","routes":{"api:chat":SMALL}})
        self.addCleanup(c.close)
        snap = c.snapshot()
        self.assertTrue(snap["conserve"])
        self.assertEqual(snap["preference"],"balanced")
        self.assertFalse(snap["followPrecision"])
        with self.assertRaises(RunError):
            c.settings({"followPrecision":1})
        c.settings({"followPrecision":True,"preference":"speed","conserve":False})
        self.assertEqual(c.snapshot()["routes"]["api:chat"],SMALL)
        from micarun.precision import ON_DEMAND
        bank = SimpleNamespace(available=lambda:{(SMALL,3):270000000},versions={(SMALL,3):{}},selected={SMALL:ON_DEMAND},information=lambda:{})
        with c.condition:
            c.bank = bank
            for policy in ["desktop","source",None]:
                args = dict(model=SMALL,**request("hello"))
                if policy:
                    args["precision"]=policy
                task = Task("probe","chat",args,False,lambda e:None)
                c._configure(task)
                self.assertFalse(task.on_demand)
                if policy=="source":
                    self.assertFalse(task.adaptive)
                    self.assertFalse(task.variants)
                else:
                    self.assertIn((SMALL,3),task.variants)
            c.bank = None

    def test_api_declares_its_policy(self):
        for policy in ["desktop","source"]:
            value = json.dumps(dict(precision=policy,**request("Hi"))).encode()
            self.assertEqual(chat_request(value)[0]["precision"],policy)
        with self.assertRaises(Problem):
            chat_request(json.dumps(dict(precision="auto4",**request("Hi"))).encode())
