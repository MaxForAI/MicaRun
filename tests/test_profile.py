import tempfile
from pathlib import Path
import unittest
import json
from unittest.mock import patch
from types import SimpleNamespace

from test_core import MODELS, Machine, Simulation, SimulatedController
from micarun.machine import GIB
from micarun.planner import DEFAULT_MODEL
from micarun.profile import rank,Profile


class Hardware(unittest.TestCase):
    def decide(self, rate=180, ram=36, available=16, pressure="normal", disk=32, installed=()):
        state=dict(installed=installed,total=ram*GIB,cap=ram*GIB*2//3,pressure=pressure,
                   available=None if available is None else available*GIB)
        return rank(MODELS,state,{"tps":rate},disk*GIB)

    def test_models_filter_disk_capacity_and_performance(self):
        a=self.decide()
        self.assertEqual(a["recommended"],"qwen3-4b-instruct")
        self.assertEqual(a["alternatives"],["qwen3-8b-4bit","qwen35-9b-8bit","qwen3-14b-4bit"])
        self.assertEqual(self.decide(ram=8)["recommended"],"qwen3-06-8bit")
        self.assertEqual(self.decide(available=3)["recommended"],"qwen3-06-8bit")
        self.assertEqual(self.decide(rate=34)["recommended"],"qwen3-06-8bit")
        self.assertEqual(self.decide(rate=20)["recommended"],DEFAULT_MODEL)
        self.assertEqual(self.decide(disk=1)["recommended"],DEFAULT_MODEL)
        self.assertEqual(self.decide(disk=1,installed=["qwen3-4b-instruct"])["recommended"],
                         "qwen3-4b-instruct")
        for p in ("warning","critical","unknown"):
            self.assertEqual(self.decide(pressure=p)["recommended"],DEFAULT_MODEL)
            self.assertEqual(self.decide(pressure=p)["alternatives"],[])
        self.assertEqual(self.decide(available=None)["recommended"],DEFAULT_MODEL)

    def test_only_local_metrics_retained_and_reused(self):
        notes=[]
        with tempfile.TemporaryDirectory() as folder:
            c=SimulatedController(Machine(),Simulation(),notes.append)
            try:
                p=Profile(c,folder)
                p.current="benchmark"
                p.receive(dict(id=p.current,event="done",tps=58,tokens=40,visibleMs=1020,
                               peakBytes=1234,text="never store this",messages=["not saved"]))
                p.finished_first()
                text=p.path.read_text()
                self.assertNotIn("never store",text)
                self.assertNotIn("not saved",text)
                p=Profile(c,folder)
                p.start()
                self.assertFalse(p.first)
                self.assertEqual(p.sample["tps"],58)
                self.assertFalse(c.busy or c.queue)
                c.machine.chip="different Mac"
                self.assertFalse(Profile(c,folder).sample)
                Path(p.path).write_text("[]")
                self.assertFalse(Profile(c,folder).sample)
            finally:
                c.close()

    def test_pending_recovery_prevents_automatic_launch_probe(self):
        with tempfile.TemporaryDirectory() as folder:
            c=SimulatedController(Machine(),Simulation(),lambda e:None)
            try:
                c.recovery=SimpleNamespace(pending={"task":{}})
                with patch.object(c,"submit") as submit:
                    probe=Profile(c,folder)
                    probe.start()
                    submit.assert_not_called()
                    self.assertFalse(probe.current)
                    probe.start(force=True)
                    submit.assert_called_once()
            finally:
                c.close()

    def test_slow_launch_measurement_is_temporary(self):
        self.assertTrue(self.decide(rate=20)["provisional"])
        self.assertTrue(self.decide(rate=47)["provisional"])
        self.assertFalse(self.decide(rate=48)["provisional"])
        self.assertFalse(self.decide(rate=38,ram=8)["provisional"])
        notes = []
        with tempfile.TemporaryDirectory() as folder:
            c=SimulatedController(Machine(),Simulation(),notes.append)
            try:
                p=Profile(c,folder)
                p.sample=dict(tps=19.89,tokens=40,ms=2729,peak=538739084,time=1000)
                p.first=False
                p.save()
                with patch.object(c, "submit") as submit:
                    with patch("micarun.profile.time.time", return_value=1599):
                        Profile(c,folder).start()
                        submit.assert_not_called()
                        self.assertTrue(notes[-1]["provisional"])
                    with patch("micarun.profile.time.time", return_value=1600):
                        previous=Profile(c,folder)
                        previous.start()
                        previous.start()
                        submit.assert_called_once()
                        self.assertFalse(previous.first)
                        self.assertEqual(submit.call_args.args[2]["maxTokens"],40)
                    submit.reset_mock()
                    c.machine.reading="warning"
                    Profile(c,folder).start()
                    submit.assert_not_called()
            finally:
                c.close()

    def test_no_probe_under_pressure(self):
        notes=[]
        with tempfile.TemporaryDirectory() as folder:
            c=SimulatedController(Machine(),Simulation(),notes.append)
            try:
                c.machine.reading="warning"
                Profile(c,folder).start()
                self.assertFalse(c.busy or c.queue)
                report=next(m for m in notes if m["event"]=="profile")
                self.assertFalse(report["current"])
                self.assertTrue(report["message"])
            finally:
                c.close()
