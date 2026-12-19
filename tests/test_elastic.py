import time
import unittest
from test_core import Simulation, Machine, SimulatedController, PROMPT, MODELS
from micarun.elastic import ELASTIC_ID, protected_order, policy
from micarun.engines import RunError, Yielded
from micarun.machine import GIB, MIB
from micarun.p14 import descriptor
from micarun.planner import Task, plan


class Reclaimable(Simulation):
    def run(self, task, emit):
        self.calls.append(task.kind)
        if task.kind=="chat":
            self.pid, self.model = 921, task.args["model"]
        if task.resumed:
            return {"ok":True,"saved":task.cursor}
        task.cursor=8
        emit("stage",label="running")
        until=time.monotonic()+4
        while not self.allow.wait(.01) and not task.cancel.is_set():
            if task.yield_requested.is_set():
                if task.kind=="chat":
                    self.unload()
                raise Yielded
            if time.monotonic()>until:
                raise AssertionError("hang")
        return {"ok":True}


class Precision(unittest.TestCase):
    def test_hysteresis_and_explicit_fixed(self):
        order=protected_order(36)
        self.assertEqual(set(order[:18]),set(range(9,27)))
        self.assertEqual(len(set(order)),34)
        a=Task("test","chat",dict(model="qwen3-4b-instruct"))
        policy(a,"warning",900*MIB,1)
        self.assertEqual(a.target,0)
        a.adaptive=True
        policy(a,"warning",2*GIB,2)
        self.assertEqual(a.target,1)
        policy(a,"normal",5*GIB,3)
        policy(a,"normal",5*GIB,5)
        self.assertEqual(a.target,1)
        a.deep=True
        policy(a,"warning",900*MIB,6)
        self.assertEqual(a.target,2)
        policy(a,"normal",8*GIB,7)
        policy(a,"normal",8*GIB,12)
        self.assertEqual(a.target,0)
        policy(a,"warning",200*MIB,13)
        self.assertTrue(a.yield_requested.is_set())

    def test_bank_identity_and_explicit_only(self):
        row=descriptor()
        models=dict(MODELS, **{ELASTIC_ID:row})
        args=dict(models=models,installed=list(models),preference="balanced",
                  cap=24*GIB,available=24*GIB,pressure="normal",busy={},warm="",footprints={})
        self.assertEqual(len(row["files"]),289)
        self.assertEqual(row["bytes"],14002976115)
        self.assertNotEqual(plan(Task("x","chat",{"model":"auto"}),**args).model,ELASTIC_ID)
        self.assertEqual(plan(Task("x","chat",{"model":ELASTIC_ID}),**args).model,ELASTIC_ID)
        args["available"]=15700*MIB
        self.assertEqual(plan(Task("x","chat",{"model":ELASTIC_ID},adaptive=True),**args).level,1)
        args["available"]=15100*MIB
        self.assertEqual(plan(Task("x","chat",{"model":ELASTIC_ID},adaptive=True),**args).level,2)
        self.assertEqual(plan(Task("x","chat",{"model":ELASTIC_ID}),**args).action,"wait")
        args["available"]=6*GIB
        self.assertEqual(plan(Task("x","chat",{"model":ELASTIC_ID}),**args).action,"wait")


class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.events=[]
        self.engine=Reclaimable()
        self.c=SimulatedController(Machine(),self.engine,self.events.append,wait_seconds=4)
        self.addCleanup(self.c.close)

    def until(self, f):
        with self.c.condition:
            self.assertTrue(self.c.condition.wait_for(f,2),self.events[-3:])

    def pressure(self, level):
        with self.c.condition:
            self.c.pressure_hint=level
            self.c.condition.notify_all()

    def test_critical_preserves_all_active_jobs(self):
        jobs=[self.c.submit("a","chat",PROMPT),
              self.c.submit("b","tts",{"text":"hello"}),
              self.c.submit("c","asr",{"path":"/example.wav"})]
        self.until(lambda:all(j.cursor for j in jobs))
        self.pressure("critical")
        self.until(lambda:len(self.c.queue)==3 and not self.c.busy)
        self.assertFalse(self.c.snapshot()["workers"])
        self.pressure("normal")
        self.until(lambda:not self.c.queue and not self.c.busy)
        done=[e for e in self.events if e["event"]=="done"]
        self.assertEqual(len(done),3)
        self.assertTrue(all(e["saved"]==8 for e in done))
        self.assertEqual(sum(e["event"]=="started" for e in self.events),3)
        self.assertTrue(all(j.resumed==1 for j in jobs))

    def test_user_pause_cancels_deferred_work(self):
        job=self.c.submit("a","chat",PROMPT)
        self.until(lambda:job.cursor==8)
        self.pressure("critical")
        self.until(lambda:job in self.c.queue)
        self.c.pause()
        self.until(lambda:not self.c.releasing)
        self.pressure("normal")
        self.c.resume()
        self.assertFalse(self.c.queue or self.c.busy)
        self.assertEqual(sum(e["event"]=="cancelled" for e in self.events),1)
        self.assertFalse(any(e["event"]=="done" for e in self.events))

    def test_lock_and_preference(self):
        with self.assertRaises(RunError):
            self.c.settings({"adaptive":1})
        a=self.c.submit("fixed","chat",dict(PROMPT,model="qwen3-06-4bit"))
        self.assertFalse(a.adaptive)
        self.c.settings({"adaptive":False})
        b=self.c.submit("auto","chat",PROMPT)
        self.assertFalse(b.adaptive)
