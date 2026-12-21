"""Foreground admissions must only keep a compatible, acknowledged worker."""
import time
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
from test_core import DEFAULT_MODEL, PROMPT, Machine, SimulatedController, Simulation
from micarun.routing import SYSTEM
from micarun.planner import Task, validate, chat_charge
from micarun.machine import GIB


class HandoffPolicy(unittest.TestCase):
    def setUp(self):
        self.engine = engine = Simulation()
        self.c = c = SimulatedController(Machine(), engine, lambda x: None)
        self.addCleanup(c.close)
        self.c.condition.acquire()
        self.addCleanup(c.condition.release)
        c.installed.append("qwen3-06-4bit")
        self.old = bg = Task("bg", "chat", validate("chat", dict(PROMPT, model=DEFAULT_MODEL)), True)
        bg.started = engine.last = self.now = time.monotonic()
        bg.charge = chat_charge(engine.models, DEFAULT_MODEL, 0)
        bg.bits = engine.bits = engine.models[DEFAULT_MODEL]["bits"]
        engine.model, engine.pid = DEFAULT_MODEL, 33
        bg.cursor = 7
        self.job = Task("fg", "chat", validate("chat", dict(PROMPT, model=DEFAULT_MODEL)))

    def preempt(self, pressure="normal", free=8*GIB):
        self.c._preempt(self.job, self.old, free, pressure, {"chat": self.old.charge}, self.now)
        return self.old.interrupted, self.old.yield_requested.is_set()

    def test_chat_browser_and_ordinary_api(self):
        for source in (None, lambda event: None):
            self.old.yield_requested.clear()
            self.job.sink = source
            self.assertEqual(self.preempt(), (True, True))

    def test_auto_uses_real_admission_including_preferred_model(self):
        self.job.args["model"] = "auto"
        self.assertEqual(self.preempt(), (False, True))  # regular model ranks above the starter
        self.old.yield_requested.clear()
        self.c.installed.remove("qwen3-06-4bit")
        self.assertEqual(self.preempt(), (True, True))

    def test_voice_can_borrow_a_meeting_slot_without_changing_priorities(self):
        self.job = Task("question", "asr", {}, interactive=True)
        self.old = Task("meeting", "asr", {"noteTitle":"sample.wav"})
        self.assertEqual(self.preempt(), (False, True))
        self.assertFalse(self.old.background)
        self.old.yield_requested.clear()
        self.job.interactive = False
        self.assertEqual(self.preempt(), (False, False))
        self.job.interactive = True
        self.old.sink = lambda e: None
        self.assertEqual(self.preempt(), (False, False))
        self.old.sink = None
        self.old.interactive = True
        self.assertEqual(self.preempt(), (False, False))
        self.old.interactive = False
        self.old.args = {}
        self.assertEqual(self.preempt(), (False, False))

    def test_automatic_probe_uses_only_an_idle_warm_worker(self):
        self.engine.charge = self.old.charge
        self.engine.saved_key = ""
        self.c.idle = 30
        self.c.idle_probe = (self.engine.pid, DEFAULT_MODEL, self.engine.bits, {"key":"plan"}, GIB)
        with patch("micarun.controller.threading.Thread") as worker:
            def check(after, free=8*GIB, pressure="normal"):
                self.c._calibrate_if_idle(self.now+after, free, pressure, {})
            check(1)
            check(28)
            check(3, 128*1024**2)
            check(3, pressure="warning")
            self.engine.saved_key = "paused"
            check(3)
            self.engine.saved_key = ""
            self.c.queue.append(self.job)
            check(3)
            self.c.queue.clear()
            worker.assert_not_called()
            check(3)
            worker.return_value.start.assert_called_once()
            probe = self.c.busy["chat"]
            try:
                self.assertTrue(probe.maintenance and probe.background)
                self.assertEqual(probe.charge, self.engine.charge + GIB)
                self.assertEqual(probe.args["messages"], [])
                self.assertFalse(probe.calibration["deferProbe"])
                self.assertEqual(self.c.forecast("chat",dict(PROMPT,model=DEFAULT_MODEL)).action,"run")
                self.c.queue.append(self.job)
                self.c._tick()
                self.assertTrue(probe.interrupted and probe.yield_requested.is_set())
                self.c.machine.reading="critical"
                self.c._tick()
                self.assertTrue(probe.cancel.is_set())
            finally:
                self.c.idle_probe = None
                self.c.busy.clear()
                self.c.queue.clear()

    def test_automatic_probe_never_reloads_previous_weights(self):
        self.c.idle_probe = (self.engine.pid + 1, DEFAULT_MODEL, self.engine.bits, {}, GIB)
        with patch("micarun.controller.threading.Thread") as worker:
            self.c._calibrate_if_idle(self.now+3,8*GIB,"normal",{})
            worker.assert_not_called()
        self.assertIsNone(self.c.idle_probe)

    def test_waiting_on_text_does_not_evict_system_speech(self):
        helper = SimpleNamespace(model=SYSTEM, pid=1001, charge=192*1024**2, last=self.now, unload=Mock())
        self.engine.voice = helper
        self.job.client = "user"
        self.c.queue.append(self.job)
        self.c.busy["chat"] = self.old
        try:
            self.c._tick()
            self.assertTrue(self.old.interrupted)
            helper.unload.assert_not_called()
            self.c.machine.reading="critical"
            self.c._tick()
            helper.unload.assert_called()
        finally:
            self.c.busy.clear()
            self.c.queue.clear()
            self.engine.voice = None

    def test_different_model_and_mismatched_bits(self):
        self.job.args["model"] = "qwen3-06-4bit"
        self.assertEqual(self.preempt(), (False, True))
        self.old.yield_requested.clear()
        self.job.args["model"] = DEFAULT_MODEL
        self.engine.bits = 8
        self.assertEqual(self.preempt(), (False, True))

    def test_do_not_keep_when_memory_sample_is_unknown_or_tight(self):
        for pressure, free in [("critical", 8*GIB), ("warning", 8*GIB), ("normal", None)]:
            self.old.yield_requested.clear()
            self.assertEqual(self.preempt(pressure, free), (False, True))
        self.old.yield_requested.clear()
        self.assertEqual(self.preempt("normal", 0), (False, False))

    def test_no_race_with_prefill_cancel_switch_or_idle_off(self):
        self.old.cursor = 0
        self.assertEqual(self.preempt(), (False, False))
        self.old.cursor = 3
        self.old.cancel.set()
        self.assertEqual(self.preempt(), (False, False))
        self.old.cancel.clear()
        self.old.next_bits = 3
        self.assertEqual(self.preempt(), (False, True))
        self.old.yield_requested.clear()
        self.old.next_bits = 0
        self.c.idle = 0
        self.assertEqual(self.preempt(), (False, True))
