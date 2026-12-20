"""Foreground admissions must only keep a compatible, acknowledged worker."""
import time
import unittest
from test_core import DEFAULT_MODEL, PROMPT, Machine, SimulatedController, Simulation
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
