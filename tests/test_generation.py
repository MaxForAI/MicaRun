import tempfile
import threading
import time
import unittest
from pathlib import Path

from test_core import GIB, MIB, MODELS, Machine, SimulatedController, Simulation, Task, plan, validate
from micarun.engines import Advance, RunError, TaskInterrupt, Yielded
from micarun.generation import Checkpoint, packet, signature
from micarun.motion_spec import MODEL, PROFILES, charges, stage, final_precision


class VideoPlan(unittest.TestCase):
    def decision(self, cursor=0, profile="standard", **values):
        job=Task("m","generate",validate("generate",{"prompt":"wave","profile":profile}), True)
        job.cursor=cursor
        kwargs=dict(models=MODELS, installed=list(MODELS), preference="balanced", cap=8*GIB,
                    available=9*GIB, pressure="normal", busy={}, warm="", footprints={})
        return plan(job, **dict(kwargs, **values))

    def test_fixed_profiles_budget_and_voice_reserve(self):
        for name,(w,h,n,_,_) in PROFILES.items():
            self.assertEqual((w%16,h%16,n%4),(0,0,1))
            for cursor in range(6):
                choice=self.decision(cursor,name)
                self.assertEqual(choice.amount, charges(name)[stage(cursor)])
        self.assertEqual(self.decision(2,installed=[]).action,"reject")
        self.assertEqual(self.decision(0,"native",cap=5*GIB).action,"reject")
        self.assertEqual(self.decision(0,"quick",cap=5*GIB).action,"run")
        self.assertEqual(self.decision(0,pressure="warning").action,"wait")
        self.assertEqual(self.decision(0,available=2304*MIB).action,"wait")
        self.assertEqual(self.decision(1,warm="qwen3-4b-instruct",cap=5*GIB).action,"evict")

    def test_reject_unbounded_and_untrusted_input(self):
        for patch in ({"seed":True},{"seed":2**32},{"profile":[]},{"profile":"8K"},
                      {"prompt":" "},{"prompt":"x"*1201},{"model":"/tmp/other"}):
            with self.assertRaises(RunError):
                validate("generate",dict({"prompt":"wave"},**patch))
        self.assertNotIn("path",validate("generate",dict(prompt="wave",path="input")))

    def test_video_last_step_precision(self):
        self.assertEqual(final_precision(True,"normal",4*GIB,2*GIB),8)
        self.assertEqual(final_precision(True,"normal",4*GIB,GIB),6)
        self.assertEqual(final_precision(True,"normal",2*GIB,4*GIB),6)
        self.assertEqual(final_precision(True,"normal",512*MIB,GIB),8)
        self.assertEqual(final_precision(False,"normal",GIB,GIB),8)
        self.assertEqual(final_precision(True,"unknown",GIB,GIB),8)
        self.assertEqual(final_precision(True,"normal",None,GIB),8)
        with self.assertRaises(RunError):
            validate("generate",dict(prompt="a",adaptive=1))

    def test_ack_and_integrity(self):
        job=Task("motion","generate",{})
        with tempfile.TemporaryDirectory() as temp:
            cp=job.checkpoint=Checkpoint(temp)
            p=cp.path/"state-1.safetensors"
            ack=dict(event="saved", cursor=1, peak=700,digest="digest")
            emit=lambda *a, **kw:None
            with self.assertRaises(RunError):
                packet(job,0,ack,emit)
            self.assertEqual(job.cursor,0)
            p.write_bytes(b"one")
            row=dict(files=[dict(name=p.name)])
            before=signature(row,cp.path)
            packet(job,0,ack,emit)
            self.assertEqual(job.cursor,1)
            with self.assertRaises(RunError):
                packet(job,0,ack,emit)
            p.write_bytes(b"edited")
            self.assertNotEqual(signature(row,cp.path),before)
            job.discard()
            self.assertFalse(cp.path.exists())

    def test_preempt_during_weight_verification(self):
        job=Task("motion","generate",{})
        watch=TaskInterrupt(job)
        self.assertFalse(watch.is_set())
        job.yield_requested.set()
        with self.assertRaises(Yielded):
            watch.is_set()
        job.cancel.set()
        self.assertTrue(watch.is_set())


class MotionSimulation(Simulation):
    def __init__(self,temp):
        super().__init__()
        self.temp=Path(temp)
        self.second=threading.Event()

    def run(self, task, emit):
        if task.kind != "generate":
            return super().run(task,emit)
        self.calls.append((task.cursor,task.charge))
        if task.cursor==0:
            task.checkpoint=Checkpoint(self.temp)
            self.path=task.checkpoint.path
            task.cursor=1
            raise Advance
        if task.cursor==1:
            self.second.set()
            task.cursor=2
            while not task.cancel.wait(.005):
                if task.yield_requested.is_set():
                    raise Yielded
        if task.cursor==2:
            task.cursor=4
            raise Advance
        if task.cursor==4:
            task.cursor=5
            raise Advance
        return dict(resumed=task.resumed)


class Scheduler(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.events=[]
        self.engine=MotionSimulation(folder.name)
        self.control=SimulatedController(Machine(),self.engine,self.events.append,wait_seconds=2)
        self.addCleanup(self.control.close)
        self.control.installed.append(MODEL)
        self.job=self.control.submit("movie","generate",dict(prompt="clouds"))
        self.assertTrue(self.engine.second.wait(3))
        self.pressure("warning")
        self.until(lambda e:e.get("deferred"))
        self.assertTrue(self.engine.path.exists())

    def pressure(self, level):
        with self.control.condition:
            self.control.pressure_hint=level
            self.control.condition.notify_all()

    def until(self, check):
        end=time.monotonic()+3
        while time.monotonic()<end:
            if any(check(e) for e in list(self.events)):
                return
            time.sleep(.01)
        self.fail(str(self.events[-4:]))

    def test_restore_from_step_and_charge_per_stage(self):
        self.pressure("normal")
        self.until(lambda e:e["event"]=="done")
        self.assertFalse(self.engine.path.exists())
        self.assertEqual([e[0] for e in self.engine.calls],[0,1,2,4,5])
        for cursor,cost in self.engine.calls:
            self.assertEqual(charges("standard")[stage(cursor)],cost)
        self.assertEqual(sum(e["event"]=="started" for e in self.events),1)
        self.assertEqual(sum(e["event"]=="stage" and bool(e.get("resumed")) for e in self.events),1)
        self.assertEqual(self.job.resumed,1)

    def test_user_stop_removes_deferred_checkpoint(self):
        self.control.pause()
        self.until(lambda e:e["event"]=="released")
        self.assertFalse(self.engine.path.exists())
        self.assertEqual(self.control.snapshot()["tasks"],[])
