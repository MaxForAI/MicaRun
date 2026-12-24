"""Headless contracts. Tests use the same scheduler as the console."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from test_core import DEFAULT_MODEL, Machine, PROMPT, SimulatedController, Simulation
from micarun.engines import RunError
from micarun.handoff import Checkpoint, MAX_BYTES
from micarun.host import library
from micarun.peers import Hub
from micarun.planner import Task, validate
from micarun.session import Session, lines, MAX_LINE
from micarun.machine import MIB


class Layer:
    def __init__(self, n, size=64, trimmable=True):
        self.offset, self.nbytes, self.valid = n, size, trimmable

    def is_trimmable(self):
        return self.valid

    def trim(self, n):
        self.offset -= n
        return n


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.cache = Checkpoint()
        self.tokens = [44, 55, 66, 77]

    def test_prefill_is_one_shot_and_private(self):
        layers = [Layer(2), Layer(2)]
        self.assertEqual(2, self.cache.save("A", self.tokens, 1, layers, 128))
        self.assertEqual((None, 0), self.cache.take("B", self.tokens, 1))
        self.assertEqual((layers, 2), self.cache.take("A", self.tokens, 1))
        self.assertEqual((None, 0), self.cache.take("A", self.tokens, 1))

    def test_decode_trims_lookahead(self):
        layers = [Layer(4), Layer(4)]
        self.assertEqual(3, self.cache.save("A", self.tokens, 0, layers, 256))
        self.assertTrue(all(c.offset == 3 for c in layers))
        self.assertEqual((layers, 3), self.cache.take("A", self.tokens, 0))

    def test_compact_kv_is_private_single_use_and_bound_to_its_layout(self):
        layers=[Layer(2),Layer(2)]
        self.assertEqual(2,self.cache.save("A",self.tokens,1,layers,128,bits=8))
        self.assertEqual((None,0),self.cache.take("B",self.tokens,1,bits=8))
        self.assertEqual((layers,2),self.cache.take("A",self.tokens,1,bits=8))
        self.assertEqual((None,0),self.cache.take("A",self.tokens,1,bits=8))
        for source,target in ((16,8),(8,16)):
            self.assertEqual(2,self.cache.save("A",self.tokens,1,layers,128,bits=source))
            self.assertEqual((None,0),self.cache.take("A",self.tokens,1,bits=target))
            self.assertIsNone(self.cache.layers)
        self.assertFalse(self.cache.save("A",self.tokens,1,layers,128,bits=4))
        self.assertFalse(self.cache.save("A",self.tokens,1,layers,127,bits=8))

    def test_mismatch_is_never_replayed(self):
        for ids,level in ((self.tokens, 1), ([0, 55, 66, 77], 0), ([44, 55], 0)):
            self.cache.save("x", self.tokens, 0, [Layer(2)], 64)
            self.assertEqual((None, 0), self.cache.take("x", ids, level))
            self.assertIsNone(self.cache.owner)

    def test_fallback_on_unsupported_structure_or_low_headroom(self):
        for layers,limit in (([Layer(2), Layer(3)], 128), ([Layer(4, trimmable=False)], 128),
                             ([object()], 128), ([Layer(2)], 63), ([Layer(5)], 256),
                             ([Layer(4, MAX_BYTES+1)], MAX_BYTES+1), ([Layer(2,0)], 64)):
            self.assertEqual(0, self.cache.save("A", self.tokens, 0, layers, limit))
            self.assertIsNone(self.cache.layers)

    def test_expiration(self):
        self.cache.save("x", self.tokens, 0, [Layer(3)], 64)
        with patch("micarun.handoff.time.monotonic", return_value=time.monotonic()+33):
            self.assertEqual((None,0), self.cache.take("x", self.tokens, 0))

    def test_unique_invocation_not_client_supplied(self):
        a,b = Task("a","chat",{}),Task("a","chat",{})
        self.assertNotEqual(a.resume_key,b.resume_key)
        self.assertNotIn(a.resume_key,str(a.view()))

    def test_exclusive_library(self):
        with tempfile.TemporaryDirectory() as path:
            data = Path(path)/"models"
            alias = Path(path)/"alias"
            with library(data):
                alias.symlink_to(data)
                with self.assertRaises(RunError), library(alias):
                    self.fail("two owners")
            with library(data):
                self.assertEqual(list(data.iterdir()),[])

    def test_desktop_reports_library_busy_before_opening_user_files(self):
        launch = Path(__file__).resolve().parents[1] / "runtime" / "launch.py"
        with tempfile.TemporaryDirectory() as path:
            data = Path(path) / "preview"
            with library(data):
                result = subprocess.run(
                    [sys.executable, "-I", "-B", str(launch), "--data", str(data)],
                    capture_output=True, text=True, input="", timeout=15)
                self.assertEqual(result.returncode, os.EX_TEMPFAIL, result.stderr)
                event = json.loads(result.stdout)
                self.assertEqual((event["event"], event["code"]), ("error", "libraryBusy"))
                self.assertEqual(list(data.iterdir()), [])
            with library(data):
                self.assertEqual(list(data.iterdir()), [])

    def test_frame_limits(self):
        for raw in (b'{"a":"\\uD800"}\n', b'[]\n', b'{bad}', b'{"a":NaN}\n',
                    b'{}\x00\n', b'{}', b'x'*MAX_LINE+b'\n', b'\xff\n'):
            with self.assertRaises(RunError):
                list(lines(io.BytesIO(raw)))


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.engine = Simulation()
        self.c = SimulatedController(Machine(),self.engine,lambda _:None)
        self.addCleanup(self.c.close)
        self.c.condition.acquire()
        self.addCleanup(self.c.condition.release)
        self.events, self.other = [], []
        self.owner = Session(self.c, "owner", self.events.append)
        self.guest = Session(self.c, "guest", self.other.append, ["chat"])
        self.addCleanup(self.owner.close)
        self.addCleanup(self.guest.close)

    def test_optional_slow_voice_retry_only_accepts_explicit_true(self):
        for i,value in enumerate((True,False,1,"yes")):
            self.owner.handle(dict(op="tts", id=f"say{i}",args=dict(text="早安",retrySlowVoice=value)))
            task = self.c.queue[-1]
            self.assertTrue(task.args["direct"])
            self.assertEqual(task.args.get("retrySlowVoice",False), value is True)
        self.owner.handle(dict(op="tts",id="plain",args=dict(text="Test")))
        self.assertNotIn("retrySlowVoice",self.c.queue[-1].args)

    def test_unprivileged_fields_removed(self):
        raw = dict(PROMPT, embedding=True, voiceTurn=True, contract={"bad":True}, persist=True,
                   client="injected", resumeKey="user-supplied", precision="source")
        self.guest.handle(dict(op="chat",id="a",args=raw,background=True))
        task = self.c.queue[0]
        self.assertTrue(task.background)
        self.assertFalse(task.interactive or task.adaptive)
        self.assertEqual(task.client, "guest")
        self.assertNotEqual(task.id,"a")
        self.assertNotEqual(task.resume_key,"user-supplied")
        self.assertNotIn("embedding",task.args)
        self.assertNotIn("contract",task.args)
        self.assertIsNone(task.record)
        self.assertEqual(self.other[-1]["id"], "a")

    def test_scoped_grant(self):
        for i,op in enumerate(("asr","tts","settings","api","notes","pause","release","invite",
                               "revoke","download","quantize","setPrecision","importMLX","plan")):
            self.guest.handle(dict(op=op,id=str(i),kind="asr",args={"path":"/tmp/secret"}))
            self.assertEqual(self.other[-1]["event"],"failed",op)
        self.assertEqual(self.c.queue,[])
        self.guest.ready()
        self.assertEqual(set(m["kind"] for m in self.other[-1]["models"]),{"chat"})
        self.assertIsNone(self.other[-1]["state"]["available"])

    def test_duplicate_and_cross_session_cancel(self):
        self.owner.handle(dict(op="chat",id="X",args=PROMPT))
        self.owner.handle(dict(op="chat",id="X",args=PROMPT))
        self.assertIsNone(self.events[-1]["id"])
        self.guest.handle(dict(op="cancel",id="other",target="X"))
        self.assertFalse(self.other[-1]["accepted"])
        self.guest.handle(dict(op="chat",id="X",args=PROMPT))
        self.assertEqual(len(self.c.queue),2)
        self.guest.close()
        self.assertEqual([j.client for j in self.c.queue],["owner"])
        self.assertEqual(self.events[0]["event"],"queued")
        self.owner.handle(dict(op="cancel",id="cancel",target="X"))
        self.assertTrue(self.events[-1]["accepted"])
        self.assertEqual(self.c.queue,[])

    def test_observer_cannot_read_content_or_submit(self):
        observer = Session(self.c, "monitor", self.other.append, {"observe"})
        self.owner.handle(dict(op="chat",id="private",args=PROMPT))
        observer.ready()
        hello = self.other[-1]
        self.assertEqual(hello["models"],[])
        self.assertEqual(hello["state"]["tasks"],0)
        self.assertEqual(hello["state"]["active"],1)
        self.assertNotIn("private", str(hello))
        observer.handle(dict(op="chat",id="new",args=PROMPT))
        self.assertEqual(self.other[-1]["event"],"failed")

    def test_forecast_and_exact_precision(self):
        self.owner.handle(dict(op="plan",kind="chat",id="p",args=PROMPT))
        self.assertEqual(self.events[-1]["plan"]["model"],DEFAULT_MODEL)
        self.assertEqual(self.c.queue,[])
        self.assertFalse(self.engine.calls)
        for n,bits in enumerate([1, 12, "4", True, None]):
            self.owner.handle(dict(op="chat",id="b"+str(n),args=dict(PROMPT,model=DEFAULT_MODEL,precision=bits)))
            self.assertEqual(self.events[-1]["event"],"failed")
        self.owner.handle(dict(op="chat",id="fixed",args=dict(PROMPT,model=DEFAULT_MODEL,precision=4)))
        self.assertFalse(self.c.queue[0].adaptive)
        self.assertEqual(self.c.queue[0].precision_modes[DEFAULT_MODEL],"4")

    def test_batch_owner_only_validates_every_row_before_queue(self):
        args = dict(model=DEFAULT_MODEL,inputs=[PROMPT["messages"]]*2)
        self.guest.handle(dict(op="batchChat",id="guest",args=args))
        self.assertEqual("forbidden",self.other[-1]["code"])
        for index,bad in enumerate((dict(args,model="auto"),dict(args,maxTokens=257),
                                    dict(args,inputs=[PROMPT["messages"],[]]),
                                    dict(args,inputs=args["inputs"]*3),dict(args,cache="ssd"))):
            self.owner.handle(dict(op="batchChat",id="bad"+str(index),args=bad))
            self.assertEqual("invalidRequest",self.events[-1]["code"])
        self.assertFalse(self.c.queue)

    def test_preparation_advice_skips_busy_or_constrained_service(self):
        self.c.machine.reading = "warning"
        self.owner.handle(dict(op="prepareChat",id="pressure"))
        self.assertEqual(self.events[-1]["result"],"pressure")
        self.c.machine.reading = "normal"
        self.c.conserve = True
        self.owner.handle(dict(op="prepareChat",id="disabled"))
        self.assertEqual(self.events[-1]["result"],"disabled")
        self.c.conserve = False
        self.owner.handle(dict(op="prepareChat",id="first"))
        self.assertTrue(self.c.queue[0].preparing)
        self.owner.handle(dict(op="prepareChat",id="second"))
        self.assertEqual(self.events[-1]["result"],"busy")
        self.owner.handle(dict(op="cancel",id="discard",target="first"))
        self.owner.handle(dict(op="prepareChat",id="again"))
        self.assertEqual(self.events[-1]["result"],"cooldown")
        self.assertFalse(self.c.queue)

    def test_prewarm_respects_task_and_pressure(self):
        self.c.machine.reading = "warning"
        self.owner.handle(dict(op="warm",id="warning"))
        self.assertEqual(self.events[-1]["event"],"failed")
        self.c.machine.reading = "normal"
        self.owner.handle(dict(op="warm",id="first"))
        self.owner.handle(dict(op="warm",id="second"))
        self.assertEqual(self.events[-1]["event"],"failed")
        self.assertTrue(self.c.queue[0].preparing)
        self.assertFalse(self.c.queue[0].interactive)
        self.assertIsNone(self.c.queue[0].record)

    def test_cache_allowance_requires_confirmed_prefill(self):
        args = validate("chat", dict(PROMPT,model=DEFAULT_MODEL))
        job = Task("bg", "chat", args, True)
        fg = Task("fg", "chat", args.copy())
        job.bits = self.engine.bits = 4
        self.engine.model, self.engine.pid = DEFAULT_MODEL, 17
        job.started = now = time.monotonic()
        self.c._preempt(fg,job,8000*MIB,"normal",{},now)
        self.assertFalse(job.interrupted)
        job.prefilling = True
        self.c._preempt(fg,job,8000*MIB,"normal",{},now)
        self.assertTrue(job.interrupted)
        self.assertEqual(job.cache_limit, MAX_BYTES)

    def test_cancel_sdk_turn_stops_at_active_boundary_without_new_cache(self):
        self.owner.handle(dict(op="chat", id="turn", args=PROMPT))
        job = self.c.queue.pop()
        job.cursor = 1
        self.c.busy["chat"] = job
        try:
            self.assertTrue(self.c.cancel(job.id))
            self.assertTrue(job.stop_at_boundary and job.interrupted and job.yield_requested.is_set())
            self.assertFalse(job.cancel.is_set())
            self.assertEqual(job.cache_limit, 0)
        finally:
            self.c.busy.clear()

    def test_cancel_keeps_only_healthy_decoder_across_transports(self):
        for i, sink in enumerate((None, self.events.append)):
            for phase in ("prefill", "decode", "pressure", "embedding"):
                name = "stop-" + str(i) + phase
                task = self.c.submit(name, "chat", PROMPT, sink=sink)
                self.c.queue.remove(task)
                self.c.busy["chat"] = task
                try:
                    task.prefilling = phase == "prefill"
                    task.cursor = int(not task.prefilling)
                    if phase == "embedding":
                        task.args["embedding"] = True
                    self.c.pressure_hint = "warning" if phase == "pressure" else "normal"
                    self.assertTrue(self.c.cancel(name))
                    soft = phase in ("prefill", "decode")
                    self.assertEqual(task.stop_at_boundary, soft)
                    self.assertEqual(task.cancel.is_set(), not soft)
                    self.assertEqual(task.cache_limit, 0)
                    self.assertFalse(task.client)
                    self.c.cancel(name)
                    self.assertEqual(task.cancel.is_set(), not soft)
                    self.c.paused = True
                    self.c.cancel(name)
                    self.assertTrue(task.cancel.is_set())
                finally:
                    self.c.paused = False
                    self.c.pressure_hint = "normal"
                    self.c.busy.clear()

    def test_no_soft_stop_for_loading_background_or_immediate_release(self):
        for index, (started, background, idle) in enumerate([(False, False, 30), (True, True, 30), (True, False, 0)]):
            self.c.idle = idle
            self.owner.handle(dict(op="chat",id=str(index),args=PROMPT,background=background))
            job = self.c.queue.pop()
            job.cursor = int(started)
            self.c.busy["chat"] = job
            try:
                self.assertTrue(self.c.cancel(job.id))
                self.assertTrue(job.cancel.is_set())
                self.assertFalse(job.stop_at_boundary)
            finally:
                self.c.busy.clear()

    def test_no_default_listener(self):
        hub = Hub(self.c, "owner", self.events.append)
        self.assertIsNone(hub.listener)
        with self.assertRaises(RunError):
            hub.manage("invite",dict(name="x",scopes=["manage"]))
        with self.assertRaises(RunError):
            hub.manage("invite",dict(name="x",scopes=["chat"],ttl=0))
        self.assertIsNone(hub.listener)
        hub.close()
