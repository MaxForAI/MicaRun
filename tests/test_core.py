import hashlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "runtime"))
from micarun.catalog import matches, read_catalog
from micarun.controller import Controller
from micarun.engines import RunError
from micarun.machine import GIB, MIB
from micarun.planner import DEFAULT_MODEL, Task, budget, plan, validate

MODELS = read_catalog(BASE / "resources/catalog.json")
PROMPT = {"messages": [{"role": "user", "content": "北京是什么？"}]}


class Policy(unittest.TestCase):
    def decision(self, job=None, **overrides):
        kwargs = dict(models=MODELS, installed=list(MODELS), preference="balanced", cap=4*GIB,
                      available=6*GIB, pressure="normal", busy={}, warm="", footprints={})
        kwargs.update(overrides)
        return plan(job or Task("a", "chat", {"model": "auto"}), **kwargs)

    def test_reserve_for_asr(self):
        self.assertEqual(self.decision(cap=2*GIB).model, "qwen3-06-4bit")
        self.assertEqual(self.decision(cap=2*GIB,installed=[DEFAULT_MODEL]).model, DEFAULT_MODEL)
        self.assertEqual(self.decision(cap=3*GIB).model, "qwen3-06-8bit")
        self.assertEqual(self.decision(cap=8*GIB).model, "qwen3-4b-instruct")

    def test_warm_and_explicit(self):
        self.assertEqual(self.decision(warm=DEFAULT_MODEL,installed=[DEFAULT_MODEL]).model, DEFAULT_MODEL)
        self.assertEqual(self.decision(warm="qwen3-06-4bit").model, "qwen3-06-4bit")
        self.assertEqual(self.decision(warm=DEFAULT_MODEL).action, "evict")
        self.assertEqual(self.decision(warm=DEFAULT_MODEL, preference="quality").action, "evict")
        self.assertEqual(self.decision(preference="compact").model, DEFAULT_MODEL)
        locked = Task("a", "chat", {"model": "qwen3-4b-instruct"})
        self.assertEqual(self.decision(locked).action, "reject")
        self.assertEqual(self.decision(locked, installed=[DEFAULT_MODEL]).action, "reject")

    def test_estimate_pressure_no_fake_availability(self):
        self.assertEqual(self.decision(pressure="critical").action, "wait")
        self.assertEqual(self.decision(available=256*MIB).action, "wait")
        self.assertEqual(self.decision(available=None, cap=GIB).action, "reject")
        self.assertEqual(self.decision(available=None, cap=4*GIB).action, "run")
        self.assertEqual(budget(36*GIB), 24*GIB)

    def test_reservations_and_release(self):
        other = Task("a", "chat", {}, charge=3000*MIB)
        voice = Task("b", "asr", {})
        self.assertEqual(self.decision(voice, busy={"chat":other}, available=3*GIB).action, "wait")
        self.assertEqual(self.decision(voice, busy={"chat":other}, available=3*GIB,
                                       footprints={"chat":2900*MIB}).action, "run")
        self.assertEqual(self.decision(voice, warm=DEFAULT_MODEL, available=700*MIB).action, "evict")
        self.assertEqual(self.decision(voice, busy={"asr":voice}).action, "wait")

    def test_priority_and_aging(self):
        old = Task("a", "chat", {}, background=True, created=100)
        new = Task("b", "asr", {}, created=104)
        self.assertLess(new.rank(105), old.rank(105))
        self.assertLess(old.rank(135), new.rank(135))

    def test_validation(self):
        for x in (None, True, 0, -1, 2049, 2.3, "256"):
            with self.assertRaises(RunError):
                validate("chat", dict(PROMPT, maxTokens=x))
        for field, value in [("messages", []), ("model", "/tmp"), ("temperature", float("nan"))]:
            with self.assertRaises(RunError):
                validate("chat", dict(PROMPT, **{field:value}))
        for kind, args in [("tts", {"text":""}), ("tts",{"text":"hi","voice":"-f"}),
                           ("asr",{"path":"file.txt"}), ("unrecognized",{})]:
            with self.assertRaises(RunError):
                validate(kind, args)
        self.assertEqual(validate("tts", {"text":"  --help  "})["text"], "--help")

    def test_hash_and_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "weight"
            f.write_bytes(b"abc")
            spec = dict(bytes=3, sha256=hashlib.sha256(b"abc").hexdigest())
            self.assertTrue(matches(f, spec))
            link = f.with_name("link")
            link.symlink_to(f)
            self.assertFalse(matches(link, spec))
            f.write_bytes(b"def")
            self.assertFalse(matches(f, spec))

    def test_manifest_child_traversal(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "models"
            row = json.loads((BASE / "resources/catalog.json").read_text())[0]
            row["files"][0]["name"] = "../malicious"
            f.write_text(json.dumps([row]))
            with self.assertRaises(ValueError):
                read_catalog(f)


class Machine:
    total = 16*GIB
    chip = "test"
    reading = "normal"
    def pressure(self): return self.reading
    def available(self): return 8*GIB
    def footprint(self, pid): return 300*MIB


class Simulation:
    models = MODELS
    def __init__(self):
        self.chat = self
        self.pid = None
        self.model = ""
        self.active_bytes = 0
        self.last = 0
        self.allow = threading.Event()
        self.calls = []

    def pids(self): return {"chat": self.pid} if self.pid else {}
    def unload(self):
        self.model, self.pid, self.active_bytes = "", None, 0

    def run(self, task, emit):
        self.calls.append(task.id)
        if task.kind == "chat":
            self.pid, self.model = 900, task.args["model"]
        emit("stage", label="running")
        if task.id == "throw":
            raise RuntimeError("private simulated content")
        while not self.allow.wait(.01):
            if task.cancel.is_set():
                break
        self.last = time.monotonic()
        return {"text":"ok"}


class SimulatedController(Controller):
    def discover(self):
        return [DEFAULT_MODEL, "whisper-base"]


class Scheduling(unittest.TestCase):
    def setUp(self):
        self.messages, self.backend = [], Simulation()
        self.c = SimulatedController(Machine(), self.backend, self.messages.append, wait_seconds=.6)
        self.addCleanup(self.c.close)

    def until(self, event, id=None):
        end = time.monotonic()+3
        while time.monotonic() < end:
            for m in self.messages:
                if m["event"] == event and m.get("id") == id:
                    return m
            time.sleep(.01)
        self.fail(str(self.messages[-5:]))

    def test_short_worker_visible_without_stage_change(self):
        appeared = threading.Event()
        original_emit = self.c.emit

        def observe(event):
            original_emit(event)
            if event.get("workers",{}).get("asr") == 902:
                appeared.set()

        self.c.emit = observe
        running = threading.Event()
        self.backend.pids = lambda: {"asr":902} if running.is_set() else {}

        def run(task, emit):
            emit("stage",label="recognizing")
            if not self.backend.allow.wait(2):
                raise AssertionError("never admitted")
            running.set()
            self.backend.changed()
            seen = appeared.wait(.30)
            running.clear()
            self.backend.changed()
            return {"seen":seen}

        self.backend.run = run
        self.c.submit("short","asr",{"path":"/test.wav"})
        self.until("stage","short")
        # Force the same stage to have been reported once without a process.
        deadline=time.monotonic()+2
        while not any(e.get("tasks") and e["tasks"][0]["stage"]=="recognizing" for e in self.messages):
            self.assertLess(time.monotonic(),deadline)
            time.sleep(.005)
        self.backend.allow.set()
        self.assertTrue(self.until("done","short")["seen"])

    def test_order_cancel_and_double_pause(self):
        self.c.submit("one", "chat", PROMPT)
        self.until("stage", "one")
        self.c.submit("two", "chat", PROMPT)
        self.c.submit("voice", "tts", {"text":"hello"})
        self.until("stage", "voice")
        self.assertNotIn("two", self.backend.calls)
        self.assertTrue(self.c.cancel("two"))
        self.assertFalse(self.c.cancel("two"))
        self.c.pause()
        self.c.pause()
        self.assertEqual(self.until("released")["exited"], 1)
        self.assertEqual(self.c.snapshot()["workers"], {})
        for id in ["one","two","voice"]:
            self.assertEqual(len([m for m in self.messages if m["event"]=="cancelled" and m["id"]==id]),1)
        with self.assertRaises(RunError):
            self.c.submit("three", "chat", PROMPT)
        self.c.resume()
        self.backend.allow.set()
        self.c.submit("four", "chat", PROMPT)
        self.until("done", "four")

    def test_invalid_id_settings_and_duplicates(self):
        with self.assertRaises(RunError):
            self.c.settings({"idle":-5})
        with self.assertRaises(RunError):
            self.c.submit("../evil", "tts", {"text":"ok"})
        self.c.submit("one", "chat", PROMPT)
        with self.assertRaises(RunError):
            self.c.submit("one", "chat", PROMPT)

    def test_immediate_idle_and_engine_failure(self):
        self.backend.allow.set()
        self.c.settings({"idle":0})
        self.c.submit("throw", "chat", PROMPT)
        self.assertNotIn("private", self.until("failed","throw")["message"])
        self.c.submit("ok", "chat", PROMPT)
        self.until("done", "ok")
        self.assertFalse(self.c.snapshot()["workers"])

    def test_background_is_not_started_under_warning(self):
        self.backend.allow.set()
        with self.c.condition:
            self.c.machine.reading="warning"
            job=self.c.submit("later","tts",{"text":"queued"},background=True)
            self.c._tick()
            self.assertIn(job,self.c.queue)
            self.assertFalse(self.c.busy)
            self.assertEqual(job.stage,"等待内存恢复")
            self.c.machine.reading="normal"
            self.c.condition.notify_all()
        self.until("done","later")
        self.assertEqual(self.backend.calls,["later"])

    def test_pressure_and_timeout(self):
        self.backend.allow.set()
        self.c.submit("one", "chat", PROMPT)
        self.until("done", "one")
        self.c.machine.reading = "critical"
        self.c.submit("two", "chat", PROMPT)
        self.assertIn("超时", self.until("failed", "two")["message"])
        self.assertFalse(self.c.snapshot()["workers"])

    def test_low_headroom_guard_and_release_receipt(self):
        self.backend.allow.set()
        self.c.submit("warm","chat",PROMPT)
        self.until("done","warm")
        with self.c.condition:
            self.c.machine.available=lambda: 600*MIB
            self.c.condition.notify_all()
            self.assertTrue(self.c.condition.wait_for(lambda:self.c.last_release is not None,2))
            state=self.c.snapshot()
            self.assertEqual(state["receipt"]["cause"],"pressure")
            self.assertEqual(state["receipt"]["before"]["chat"],300*MIB)
            self.assertFalse(state["workers"])
            self.assertEqual(state["pressure"],"warning")
            self.c.machine.available=lambda: 350*MIB
            self.assertEqual(self.c.snapshot()["pressure"],"critical")
            self.c.machine.available=lambda: None
            self.assertEqual(self.c.snapshot()["pressure"],"normal")

    def test_shutdown_reaps_active(self):
        self.c.submit("one", "chat", PROMPT)
        self.until("stage", "one")
        self.c.close()
        self.assertFalse(self.c.thread.is_alive())
        self.assertFalse(self.c.snapshot()["workers"])
