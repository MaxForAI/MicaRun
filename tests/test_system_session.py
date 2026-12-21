"""Native streaming system speech with and without memory pressure."""
import base64
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_core import Machine, PROMPT, Simulation, SimulatedController
from micarun.engines import RunError, Yielded, messages
from micarun.machine import MIB
from micarun.planner import Task
from micarun.routing import SYSTEM
from micarun.speech import VoiceCheckpoint
from micarun.system_voice import consume, stream


def audio(raw, count):
    return dict(id="request", event="chunk", samples=count, pcm=base64.b64encode(raw).decode())


def end(count):
    return dict(id="request", event="end", samples=count)


class LocalAudio(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.job = Task("s", "tts", dict(model=SYSTEM, rate=190, direct=True, stream=True))
        self.cp = self.job.checkpoint = VoiceCheckpoint(Path(d.name))
        self.addCleanup(self.cp.cleanup)
        self.heard = bytearray()

    def emit(self, event, **values):
        if event == "audio":
            self.assertEqual(values["offset"]*2, len(self.heard))
            self.assertEqual(values["rate"], 24000)
            self.heard.extend(base64.b64decode(values["pcm"]))

    def feed(self, events):
        consume(events, "request", self.job, self.emit)

    def test_replayed_prefix_with_different_buffer_sizes(self):
        def partial():
            yield audio(b"abcdef", 3)
            raise Yielded
        with self.assertRaises(Yielded):
            self.feed(partial())
        self.assertEqual(self.cp.delivered, 3)
        self.feed([audio(b"ab", 1), audio(b"cdefgh", 4), audio(b"ij", 5), end(5)])
        self.assertEqual(self.cp.delivered, 0)
        self.assertEqual(self.heard, b"abcdefghij")
        self.job.cursor = 1
        self.feed([audio(b"kl", 1), end(1)])
        self.assertEqual(self.heard, b"abcdefghij"+bytes(6000)+b"kl")

    def test_changed_partial_frame_never_reaches_client(self):
        with self.assertRaises(RunError):
            self.feed([audio(b"abcd",2)])
        with self.assertRaises(RunError):
            self.feed([audio(b"abzzef",3),end(3)])
        self.assertEqual(self.heard,b"abcd")

    def test_cross_turn_lost_or_unaligned_packet(self):
        for unexpected in [dict(audio(b"ab",1), id="old"), audio(b"abc",1), audio(b"ab",2),
                           end(1), dict(end(2),event="wrong"), dict(audio(b"ab",1),samples=True)]:
            with self.assertRaises(RunError):
                self.feed([unexpected])
        self.assertEqual(self.heard, b"")

    def test_deadline_applies_to_first_packet_only(self):
        read, write = os.pipe()
        with os.fdopen(read, "rb") as source, os.fdopen(write, "wb", buffering=0) as output:
            proc = SimpleNamespace(stdout=source)
            output.write(b'{"event":"chunk"}\n{"event":"end"}\n')
            clock = SimpleNamespace(monotonic=lambda:0.)
            with patch("micarun.engines.time",clock):
                events = messages(proc, self.job, timeout=100, first_timeout=1.6)
                self.assertEqual("chunk", next(events)["event"])
                clock.monotonic = lambda: 3.
                self.assertEqual("end", next(events)["event"])
                clock.monotonic = lambda: 101.
                with self.assertRaises(RunError):
                    next(events)

    def test_retry_for_slow_named_voice_is_opt_in(self):
        clock = SimpleNamespace(monotonic=lambda:0.)
        worker = SimpleNamespace(model=SYSTEM, pid=1, proc=SimpleNamespace(stdout=None),
                                 write=lambda *a:None, unload=lambda:None)
        engine = SimpleNamespace(voice=worker)
        def stall(*_):
            self.assertEqual(0.,clock.monotonic())
            clock.monotonic = lambda:2.
            return [], [], []
        self.job.args["retrySlowVoice"] = True
        with patch("micarun.engines.time",clock), patch("micarun.engines.select.select",side_effect=stall):
            self.assertIsNone(stream(engine,self.job,self.emit,"Tingting",["你好。"]))
        self.assertFalse(self.heard)
        for retry, name in ((False,"Tingting"), (True,"apple:com.example.voice")):
            self.job.args["retrySlowVoice"] = retry
            with patch("micarun.system_voice.messages",return_value=[]) as receive:
                self.assertIsNone(stream(engine,self.job,self.emit,name,["你好。"]))
                self.assertIsNone(receive.call_args.kwargs["first_timeout"])

    def test_native_fallback_only_before_first_output(self):
        class Helper:
            model, pid, proc = SYSTEM, 1, None
            def write(self, task, request):
                self.key = request["id"]
            def unload(self):
                self.pid = None

        helper = Helper()
        engine = SimpleNamespace(voice=helper)
        with patch("micarun.system_voice.messages", return_value=[]):
            self.assertIsNone(stream(engine,self.job,self.emit,"Tingting",["你好。"]))
            self.assertIsNone(helper.pid)
        helper.pid = 2
        self.job.args["retrySlowVoice"] = True

        def partial(*args, **kwargs):
            yield dict(audio(b"abcd",2), id=helper.key)

        with patch("micarun.system_voice.messages", side_effect=partial), self.assertRaises(RunError):
            stream(engine,self.job,self.emit,"Tingting",["你好。"])
        self.assertEqual(self.heard,b"abcd")
        self.assertIsNone(helper.pid)


class VoiceReservation(unittest.TestCase):
    def setUp(self):
        self.e = Simulation()
        self.c = SimulatedController(Machine(), self.e, lambda _:None)
        self.addCleanup(self.c.close)
        self.c.condition.acquire()
        self.addCleanup(self.c.condition.release)
        class Cached:
            charge, model, pid = 192*MIB, SYSTEM, 21
            last = time.monotonic()
            lightweight = False
            def unload(self):
                self.model, self.pid = "", None
        self.e.voice = self.voice = Cached()
        self.addCleanup(self.e.allow.set)
        self.c.submit("ask", "chat", PROMPT, client="test", sink=lambda _:None)

    def test_retained_only_when_admission_matches(self):
        self.assertEqual(self.c._idle_speech_bytes({"tts":300*MIB}),300*MIB)
        self.c._tick()
        self.assertEqual(self.voice.pid, 21)
        self.assertIn("chat", self.c.busy)

    def test_pressure_releases_cached_voice(self):
        self.c.machine.reading = "warning"
        self.c._tick()
        self.assertIsNone(self.voice.pid)

    def test_tight_budget_releases_before_admission(self):
        job = self.c.queue[0]
        amount = self.c._plan(job, 8*1024*MIB, "normal", {}, time.monotonic()).amount
        self.c.cap = amount+self.c._asr_budget()+32*MIB
        self.c._tick()
        self.assertIsNone(self.voice.pid)
        self.assertFalse(self.c.busy)
        self.c._tick()
        self.assertIn("chat", self.c.busy)
