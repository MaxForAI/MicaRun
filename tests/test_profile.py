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

    def test_language_task_and_precision_scope_recommendations(self):
        def grade(score,*passed):
            return dict(eligible=score>=2,passed=list(passed),score=score)
        first="qwen3-4b-instruct"
        second="qwen3-8b-4bit"
        models=dict(MODELS)
        models[first]=dict(models[first],autoCandidate=True,_requiresProbe=True,
            _probes={"4":dict(languages=dict(zh=grade(4,"writing"),en=grade(1),ko=grade(1))),
                     "3":dict(languages=dict(zh=grade(2,"code"),ko=grade(4,"writing")))})
        models[second]=dict(models[second],autoCandidate=True,_requiresProbe=True,
            _probes={"4":dict(languages=dict(zh=grade(3,"code"),ko=grade(0),en=grade(5,"writing")))})
        state=dict(installed=[first,second],total=36*GIB,cap=24*GIB,pressure="normal",
                   available=16*GIB,precisionLibrary={first:dict(mode="4",versions={"3":1})})
        def choose(lang,purpose):
            return rank(models,state,{"tps":100},0,lang,purpose)
        self.assertEqual(choose("zh","all")["recommended"],first)
        self.assertEqual(choose("zh","code")["recommended"],second)
        self.assertEqual(choose("en","writing")["recommended"],second)
        self.assertEqual(choose("ko","writing")["recommended"],DEFAULT_MODEL)
        state["precisionLibrary"][first]["mode"]="3"
        picked=choose("ko","writing")
        self.assertEqual((picked["recommended"],picked["recommendedBits"],picked["passed"]),(first,3,4))
        state["precisionLibrary"][first].update(mode="auto",manualCopies=["3"])
        self.assertEqual(choose("ko","writing")["recommended"],DEFAULT_MODEL)
        models[first]["autoCandidate"]=False
        self.assertEqual(choose("zh","all")["recommended"],second)

    def test_coding_download_is_a_suggestion_only(self):
        from micarun.selection import member
        state=dict(installed=[DEFAULT_MODEL],total=36*GIB,cap=24*GIB,pressure="normal",available=16*GIB)
        choice=rank(MODELS,state,{"tps":100},32*GIB,"ja","code")
        row=MODELS[choice["recommended"]]
        self.assertEqual(row.get("specialty"),"code")
        self.assertFalse(member(row))
        self.assertIsNone(choice["passed"])
        self.assertEqual(choice["language"],"ja")
        self.assertEqual(choice["purpose"],"code")
        self.assertEqual(rank(MODELS,state,{"tps":100},0,"ja","code")["recommended"],DEFAULT_MODEL)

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
