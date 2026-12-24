"""Dispatch, quota and evidence regressions. No user library or weights required."""
from pathlib import Path
from types import SimpleNamespace
import threading
import time
import unittest
from unittest.mock import Mock, patch

from test_core import (DEFAULT_MODEL, Machine, MODELS, MIB, GIB, PROMPT, Simulation,
                       SimulatedController, Task, plan)
from micarun.context import Meter, limits
from micarun.engines import QueueFull
from micarun.fairness import Accounts, Limits, identity
from micarun.memory_plan import catalog_facts
from micarun.planner import BackgroundTurns
from micarun.routing import SYSTEM
from micarun.session import Session
from micarun.task_plan import task_plan

NAME="qwen3-06-4bit"
LONG=dict(model=NAME,messages=[dict(role="user",content="钟"*7131)],maxTokens=48)


class Dispatch(unittest.TestCase):
    def setUp(self):
        self.engine=Simulation()
        row=dict(MODELS[NAME])
        catalog_facts([row])
        self.engine.models={**MODELS,NAME:row}
        self.engine.weights=lambda *args:(row,Path("."))
        self.engine.meter=Mock()
        self.engine.meter.measure.side_effect=lambda model,folder,args:limits(8493,args["contextWindow"],48,{})
        self.events=[]
        self.c=c=SimulatedController(Machine(),self.engine,self.events.append)
        self.addCleanup(c.close)
        c.condition.acquire()
        self.addCleanup(c.condition.release)
        c.installed=[NAME]
        c.cap=3*GIB

    def wait(self,find):
        self.assertTrue(self.c.condition.wait_for(find,timeout=4),str(self.events[-2:]))

    def test_count_before_precision_and_reuse_in_sdk_plan(self):
        c=self.c
        before=c.forecast("chat",LONG)
        self.assertEqual(before.window["kvBits"],8)
        peer=Session(c,"peer",self.events.append)
        self.addCleanup(peer.close)
        peer.handle(dict(id="estimate",op="plan",kind="chat",args=LONG))
        self.wait(lambda:any(x.get("id")=="estimate" for x in self.events))
        quote=next(x for x in self.events if x.get("id")=="estimate")["plan"]
        self.assertEqual((quote["context"],quote["kvBits"]),(9216,16))
        job=c.submit("real","chat",LONG,client="peer",sink=self.events.append,count_scope=peer.memory_scope)
        self.wait(lambda:job.started)
        self.assertEqual(job.window["countedInput"],8493)
        self.assertEqual((job.charge,job.window["kvBits"]),(quote["bytes"],16))
        self.assertTrue(all(call.args[2]["_countScope"]==peer.memory_scope
                            for call in self.engine.meter.measure.call_args_list))
        self.assertLess(job.charge,before.amount)
        self.engine.allow.set()

    def test_unavailable_meter_bounded_fallback_and_untrusted_request(self):
        self.engine.meter.measure.side_effect=ValueError("bad")
        job=self.c.submit("long","chat",dict(LONG,promptTokens=42,countedInput=1))
        self.wait(lambda:job.started)
        self.assertNotIn("countedInput",job.window)
        self.assertEqual(job.window["kvBits"],8)
        self.engine.meter.measure.assert_called_once()

    def test_no_extra_count_for_short_or_manual_window(self):
        for index,args in enumerate([dict(PROMPT,model=NAME),dict(LONG,contextWindow=4096)]):
            job=Task(str(index),"chat",args)
            self.assertFalse(self.c._count_before_dispatch(job,self.c.forecast("chat",args)))
        self.engine.meter.measure.assert_not_called()

    def test_exclusive_idle_mlx(self):
        self.check_idle("mlx")

    def test_exclusive_idle_gguf(self):
        self.check_idle("llama.cpp")

    def check_idle(self,backend):
        self.engine.models[NAME]["engine"]=backend
        c,e=self.c,self.engine
        e.pid,e.model,e.bits,e.charge,e.last=900,NAME,4,1700*MIB,time.monotonic()
        hold=threading.Event()
        self.addCleanup(hold.set)
        def count(task,messages):
            self.assertTrue(task.maintenance and task.counting)
            hold.wait(2)
            return 8493
        e.count_idle=Mock(side_effect=count)
        job=c.submit("warm","chat",LONG)
        c._tick()
        self.assertTrue(c.busy["chat"].counting)
        self.assertEqual([t["id"] for t in c.snapshot()["tasks"]],["warm"])
        c._tick()
        self.assertFalse(c.busy["chat"].yield_requested.is_set())
        hold.set()
        self.wait(lambda:job.started)
        self.assertTrue(job.metrics["countWarm"])
        self.assertEqual(job.window["countedInput"],8493)
        e.count_idle.assert_called_once()
        self.engine.meter.measure.assert_not_called()
        e.allow.set()

    def test_cancellation_is_private_to_a_meter_owner(self):
        meter=Meter("python",Path("."))
        first,second=threading.Event(),threading.Event()
        meter.owner=first
        meter.proc=Mock()
        meter.proc.poll.return_value=None
        meter.stop(owner=second)
        meter.proc.terminate.assert_not_called()
        second.set()
        with self.assertRaises(ValueError):
            with meter._exclusive(second):
                self.fail("a cancelled request obtained the tokenizer")
        meter.stop(owner=first)
        meter.proc.terminate.assert_called_once()

    def test_cancel_during_count_never_revives_or_blocks_other_requests(self):
        release=threading.Event()
        def measure(*args):
            release.wait(3)
            return limits(8493,32768,48,{})
        self.engine.meter.measure.side_effect=measure
        job=self.c.submit("slow","chat",LONG)
        self.c._tick()
        self.assertTrue(job.counting)
        self.assertTrue(self.c.cancel("slow"))
        self.engine.meter.stop.assert_called_once_with(owner=job.cancel)
        fast=self.c.submit("fast","chat",dict(PROMPT,model=NAME))
        self.wait(lambda:fast.started)
        release.set()
        self.wait(lambda:not job.counting)
        self.assertNotIn("slow",self.engine.calls)
        self.assertEqual(job.prompt_counts,{})

    def test_combined_lanes_and_oversize_rejection(self):
        c=self.c
        who=identity("A")
        c.accounts.bind("A",Limits.parse(dict(maxQueued=1,memoryMiB=256)))
        c.accounts.bind("B")
        args=dict(text="Hi",model=SYSTEM)
        self.assertEqual(c.forecast("chat",LONG,client="A").action,"reject")
        self.assertEqual(c.forecast("tts",args,client="A").action,"run")
        task=c.submit("first","tts",args,client="A",sink=self.events.append)
        with self.assertRaises(QueueFull):
            c.submit("blocked","chat",LONG,client="A",sink=self.events.append)
        self.assertTrue(c.accounts.full(who,c.queue))
        self.assertFalse(c.accounts.full(identity("B"),c.queue))
        c._tick()
        self.assertEqual(c.busy["tts"],task)
        size=c.forecast("chat",dict(PROMPT,model=NAME),client="B").amount
        c.accounts.grants[who]=Limits(1,size+64*MIB)
        # An auto window can shrink to fit. A pinned context must wait.
        auto=c.forecast("chat",dict(PROMPT,model=NAME),client="A")
        self.assertLessEqual(auto.amount+task.charge,size+64*MIB)
        d=c.forecast("chat",dict(PROMPT,model=NAME,contextWindow=8192,kvBits=16),client="A")
        self.assertEqual((d.action,d.reason),("wait","等待当前应用释放内存配额"))
        self.assertEqual(c.forecast("chat",dict(PROMPT,model=NAME),client="B").action,"run")
        usage=c.accounts.usage(who,c.queue,c.busy,dict(tts=200*MIB),time.monotonic())
        self.assertEqual((usage["active"],usage["reserved"],usage["measuredBytes"]),(1,192*MIB,200*MIB))
        self.engine.allow.set()
        self.wait(lambda:not c.busy)
        self.assertEqual(c.accounts.totals[who]["done"],1)
        self.assertEqual(c.forecast("chat",dict(PROMPT,model=NAME),client="A").action,"run")

    def test_old_background_can_advance_but_pressure_still_wins(self):
        c=self.c
        back=c.submit("old","chat",PROMPT,background=True,client="A")
        back.created-=31
        live=c.submit("live","chat",PROMPT,client="B")
        c._tick()
        self.assertIs(c.busy["chat"],back)
        self.assertTrue(back.protected_until>time.monotonic())
        c._tick()
        self.assertFalse(back.yield_requested.is_set())
        c.machine.reading="warning"
        c._tick()
        self.assertTrue(back.yield_requested.is_set())
        self.assertIn(live,c.queue)

    def test_valid_limits_and_no_cross_session_totals(self):
        c=self.c
        for invalid in [dict(memoryMiB=True),dict(memoryMiB=0),dict(maxQueued=17),dict(maxQueued=False)]:
            with self.assertRaises(ValueError):
                Limits.parse(invalid)
        c.accounts.bind("A")
        job=c.submit("old","chat",PROMPT,client="A")
        c.accounts.forget("A")
        c.accounts.bind("A")
        c.cancel(job.id)
        self.assertEqual(c.accounts.totals[identity("A")]["cancelled"],0)
