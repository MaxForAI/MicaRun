"""Text-to-speech protocols and worker lifecycle without a GPU or model downloads."""
import base64
from contextlib import nullcontext
import hashlib
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
import wave

from test_core import Machine, MODELS
from micarun.catalog import valid
from micarun.api_inputs import Problem
from micarun.api_server import Handler
from micarun.controller import Controller
from micarun.engines import Engines, RunError
from micarun.machine import GIB, MIB
from micarun.planner import Task, validate
from micarun.routing import VOX, FISH, SYSTEM
from micarun.speech import VoiceCheckpoint, audio_packets
from micarun.fish_decode import code_batches


def unpack(events):
    output = bytearray()
    for item in events:
        if item["event"] == "audio":
            assert item["offset"] == len(output)//2
            block = base64.b64decode(item["pcm"], validate=True)
            assert item["rate"] == 48000 and 0 < len(block) <= 49152 and len(block)%2 == 0
            output.extend(block)
    return bytes(output)


class Packets(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.cp = VoiceCheckpoint(root.name)
        self.addCleanup(self.cp.cleanup)
        self.src = Path(self.cp.name)/"0.pcm"
        self.job = Task("voice","tts",validate("tts",{"model":VOX,"text":"hi","stream":True}))
        self.events = []

    def emit(self, event, **item):
        self.events.append(dict(event=event, **item))

    def test_repeated_pressure_requires_continuous_capacity_only_when_stuck(self):
        self.cp.deferred(0)
        self.assertTrue(self.cp.may_resume(0, True))
        for interval in (2, 4, 8, 15, 15):
            self.cp.deferred(0)
            self.assertFalse(self.cp.may_resume(1, True))
            self.assertFalse(self.cp.may_resume(2, False))
            self.assertFalse(self.cp.may_resume(4, True))
            self.assertFalse(self.cp.may_resume(4+interval-0.01, True))
            self.assertTrue(self.cp.may_resume(4+interval, True))
        self.cp.offset += 24000
        self.cp.deferred(0)
        self.assertTrue(self.cp.may_resume(10, True))
        self.cp.deferred(0)
        self.assertFalse(self.cp.may_resume(11, True))
        self.cp.deferred(1)
        self.assertTrue(self.cp.may_resume(12, True))

    def test_fish_first_packet_does_not_pull_a_later_frame(self):
        frames = iter(range(41))
        batches = code_batches(frames)
        self.assertEqual(next(batches), list(range(6)))
        self.assertEqual(next(frames), 6)
        for size in (0,1,5,6,7,21,22,23,38,42,101):
            groups = list(code_batches(range(size)))
            self.assertEqual([x for g in groups for x in g], list(range(size)))
            self.assertTrue(all(0 < len(g) <= 16 for g in groups))
            if size > 6:
                self.assertEqual(len(groups[0]), 6)
            self.assertTrue(all(len(g)==16 for g in groups[1:-1]))

    def test_partial_replay_and_segment_gap_only_once(self):
        self.job.checkpoint = self.cp
        pcm = bytes(range(256))*1900
        self.src.write_bytes(pcm)
        self.cp.publish(self.job,self.emit,self.src,28000,48000,False)
        self.cp.publish(self.job,self.emit,self.src,3000,48000,True)
        self.assertEqual(self.job.view()["audioSeconds"],round(28000/48000,3))
        self.cp.publish(self.job,self.emit,self.src,46000,48000,True)
        self.cp.publish(self.job,self.emit,self.src,len(pcm)//2,48000,False)
        self.assertEqual(unpack(self.events),pcm)
        self.cp.commit()
        self.job.cursor = 1
        self.cp.publish(self.job,self.emit,self.src,15000,48000,False)
        self.cp.publish(self.job,self.emit,self.src,15000,48000,True)
        self.cp.publish(self.job,self.emit,self.src,31000,48000,False)
        self.assertEqual(unpack(self.events),pcm+bytes(2*6000)+pcm[:62000])

    def test_truncation_and_divergent_replay_stop_before_publication(self):
        self.src.write_bytes(b"ab"*10)
        self.cp.publish(self.job,self.emit,self.src,10,48000,False)
        with self.assertRaises(RunError):
            self.cp.publish(self.job,self.emit,self.src,11,48000,False)
        self.src.write_bytes(b"xy"*22)
        with self.assertRaises(RunError):
            self.cp.publish(self.job,self.emit,self.src,22,48000,True)
        self.assertEqual(unpack(self.events),b"ab"*10)

    def test_strict_switch_and_sized_packets(self):
        for value in (1, "true", None, [True]):
            with self.assertRaises(RunError):
                validate("tts",dict(model=VOX,text="hi",stream=value))
        self.assertFalse(validate("tts",dict(text="hi"))["stream"])
        self.assertEqual(audio_packets(self.emit,bytes(1000000),48000,0),500000)
        self.assertEqual(len(unpack(self.events)),1000000)


# Runs in its own child with the production framing, file contract and cancellation.
WORKER = """
import json,sys,time
from pathlib import Path
def emit(event,**item):
    print(json.dumps(dict(event=event,**item)),flush=True)
warm=False
for line in sys.stdin:
    request=json.loads(line)
    fish=request["model"]=="fish-s2-pro-8bit"
    rate=44100 if fish else 48000
    root=Path(request["checkpoint"])
    converting=fish and request["lightweight"] and not warm
    if converting:
        emit("converting")
    emit("ready",warm=warm,started=time.monotonic(),importsMs=0,weightsMs=0,
         conversionMs=50 if converting else 0)
    warm=True
    for index in range(request["cursor"],len(request["parts"])):
        emit("reading",index=index)
        path=root/f"{index}.pcm"
        with path.open("wb") as dst:
            for n in (1,2):
                dst.write(b"ab"*4800)
                dst.flush()
                if request["stream"]:
                    emit("chunk",index=index,rate=rate,samples=n*4800)
                if n==1 and request["parts"][index]=="interrupt":
                    time.sleep(.35)
        emit("saved",index=index,rate=rate,samples=9600,peak=1234567)
    emit("complete")
"""


class StreamWorker(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.tmp = Path(root.name)
        (self.tmp/"speech.py").write_text(WORKER)
        folder = self.tmp/"model"
        folder.mkdir()
        self.weight = folder/"dummy"
        self.weight.write_bytes(b"test")
        spec = dict(bytes=4, name="dummy", sha256=hashlib.sha256(b"test").hexdigest())
        models = {key:dict(MODELS[key],files=[spec]) for key in (VOX,FISH)}
        self.engine = Engines(self.tmp,self.tmp,models,{VOX:folder,FISH:folder})
        self.machine = Machine()
        self.machine.total = 36*GIB
        self.events = []
        def sink(item):
            self.events.append(item)
            if item["event"]=="audio":
                self.c.condition.notify_all()
        self.c = Controller(self.machine,self.engine,sink)
        self.addCleanup(self.c.close)

    def wait(self, predicate):
        with self.c.condition:
            ok = self.c.condition.wait_for(predicate,timeout=5)
        self.assertTrue(ok,[e["event"] for e in self.events])

    def event(self, name, kind="done"):
        get = lambda: next((e for e in self.events if e.get("id")==name and e["event"]==kind),None)
        self.wait(get)
        return get()

    def submit(self, name, *, stream=True, text="test"):
        return self.c.submit(name,"tts",dict(model=VOX,text=text,stream=stream))

    def test_lightweight_reloads_only_when_the_weights_change(self):
        self.machine.available = lambda: 14*GIB
        for key in (VOX, FISH):
            previous = None
            for i,light in enumerate((False,True,True,False)):
                name=f"{key}-{i}"
                self.c.submit(name,"tts",dict(model=key, text="hello",stream=True,lightweight=light))
                timing=self.event(name)["timing"]
                state=self.c.snapshot()
                pid=state["workers"]["tts"]
                reuse = i>0 and (key==VOX or i==2)
                self.assertEqual(timing["warm"],reuse)
                self.assertEqual(previous==pid,reuse)
                self.assertEqual(state["voiceLightweight"],light)
                self.assertEqual(timing["lightweight"],light)
                self.assertEqual(timing["verifiedCache"],i>0)
                self.assertEqual(timing["conversionMs"],50 if key==FISH and i==1 else 0)
                previous=pid

    def test_stream_then_reuse_then_wav_without_duplicate_memory_reservation(self):
        with patch("micarun.speech.valid", wraps=valid) as check:
            self.submit("one")
            first = self.event("one")
            pid = self.c.snapshot()["workers"]["tts"]
            self.assertFalse(first["timing"]["warm"])
            self.assertEqual(self.c.snapshot()["voiceIdle"],30)
            self.assertEqual(self.c.snapshot()["warmVoice"],VOX)
            self.machine.available = lambda:2*GIB
            self.machine.footprint = lambda _:3800*MIB
            self.submit("two")
            second = self.event("two")
            self.assertTrue(second["timing"]["warm"])
            self.assertEqual(pid,self.c.snapshot()["workers"]["tts"])
            self.submit("three",stream=False)
            self.event("three")
            self.assertEqual(check.call_count,1)
        self.assertFalse(self.c.snapshot()["workers"])
        self.assertFalse(any(e.get("id")=="three" and e["event"]=="audio" for e in self.events))
        with wave.open(first["path"],"rb") as f:
            self.assertEqual(unpack(e for e in self.events if e.get("id")=="one"),f.readframes(9600))

    def test_api_stream_skips_export_and_keeps_one_gap(self):
        self.c.submit("api-voice","tts",dict(model=VOX,text="你好。"*41,stream=True),
                      sink=self.events.append)
        result = self.event("api-voice")
        self.assertNotIn("path",result)
        self.assertFalse(list(self.tmp.glob("*.wav")))
        self.assertFalse(list(self.tmp.glob("voice-*")))
        self.assertEqual(result["segmentsCount"],2)
        self.assertEqual(unpack(self.events),b"ab"*9600+bytes(12000)+b"ab"*9600)
        self.assertEqual(result["duration"],.525)

    def test_change_requires_full_check_even_at_same_size(self):
        self.submit("first")
        self.event("first")
        self.weight.write_bytes(b"fake")
        self.submit("changed")
        self.assertIn("校验",self.event("changed","failed")["message"])
        self.assertNotIn(VOX,self.c.installed)
        self.assertFalse(self.c.snapshot()["workers"])

    def test_auto_yield_replays_uncommitted_prefix(self):
        self.submit("voice",text="interrupt")
        self.event("voice","audio")
        with self.c.condition:
            self.c.pressure_hint = "critical"
            self.c.condition.notify_all()
        self.wait(lambda: any(e.get("deferred") for e in self.events))
        self.assertFalse(self.engine.pids())
        with self.c.condition:
            pending = self.c.queue[0]
            self.assertGreater(pending.view()["audioSeconds"], 0)
            # Simulate a long pause without delaying or timing the test.
            initial = pending.checkpoint.timing["queueMs"]
            pending.requeued -= 10
            self.c.pressure_hint = "normal"
            self.c.condition.notify_all()
        done = self.event("voice")
        self.assertEqual(done["resumed"],1)
        self.assertGreaterEqual(done["timing"]["queueMs"], initial + 10000)
        self.assertEqual(unpack(self.events),b"ab"*9600)
        self.assertFalse(list(self.tmp.glob("voice-*")))

    def test_cancel_during_unstable_memory_wait_reclaims_partial_audio(self):
        self.submit("voice", text="interrupt")
        self.event("voice","audio")
        with self.c.condition:
            self.c.pressure_hint = "critical"
            self.c.condition.notify_all()
        self.wait(lambda: any(e.get("deferred") for e in self.events))
        with self.c.condition:
            # A second eviction at the same prefix needs continuous headroom.
            pending = self.c.queue[0]
            cp = pending.checkpoint
            cp.deferred(pending.cursor)
            self.c.pressure_hint = "normal"
            self.c._tick()
            self.assertEqual(pending.stage,"等待内存稳定")
            self.assertIsNotNone(cp.stable_since)
            self.machine.available = lambda: 2 * GIB
            self.c._tick()
            self.assertIsNone(cp.stable_since)
            self.machine.available = lambda: 12 * GIB
            self.c._tick()
            self.assertEqual(pending.stage,"等待内存稳定")
            self.assertTrue(self.c.cancel("voice"))
        self.event("voice","cancelled")
        self.assertFalse(self.engine.pids())
        self.assertFalse(Path(cp.name).exists())

    def test_pressure_switch_idle_and_pause_free_loaded_model(self):
        self.submit("one")
        self.event("one")
        self.c.settings({"routes":{"tts":SYSTEM}})
        self.assertFalse(self.engine.pids())
        self.submit("two")
        self.event("two")
        with self.c.condition:
            self.engine.voice.last -= 31
            self.c.condition.notify_all()
        self.wait(lambda: not self.engine.pids())
        self.assertEqual(self.c.snapshot()["receipt"]["cause"],"idle")
        self.submit("three")
        self.event("three")
        with self.c.condition:
            self.machine.reading="warning"
            self.c.condition.notify_all()
        self.wait(lambda: not self.engine.pids())
        self.assertEqual(self.c.snapshot()["receipt"]["cause"],"pressure")
        self.machine.reading="normal"
        self.submit("four")
        self.event("four")
        self.c.pause()
        self.wait(lambda: not self.c.releasing)
        self.assertEqual(self.c.snapshot()["receipt"]["exited"],1)

    def test_cancel_mid_chunk_and_disallow_late_samples(self):
        self.submit("voice",text="interrupt")
        self.event("voice","audio")
        self.c.cancel("voice")
        self.event("voice","cancelled")
        self.assertFalse(self.engine.pids())
        self.assertFalse((self.tmp/"voice.wav").exists())
        self.assertFalse(list(self.tmp.glob("voice-*")))
        self.assertEqual(unpack(self.events),b"ab"*4800)


class BinaryStream(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.handler = h = object.__new__(Handler)
        h.task_id = "voice"
        h.control = SimpleNamespace(engines=SimpleNamespace(temp=Path(root.name)))
        h.started = False
        h.streaming = False
        h.finished = False
        h.send = Mock()
        h.json = Mock()
        h.event = Mock()
        h.end = Mock()
        def begin(content):
            self.assertEqual(content,b"audio/pcm")
            h.started = True
        h.begin = begin
        self.item = dict(event="audio",offset=0,rate=48000,pcm="AQIDBA==")

    def process(self, items):
        h = self.handler
        h.events = lambda *args:nullcontext(iter(items))
        h.media("tts",dict(model=VOX,stream=True),".wav",b"audio/wav")

    def test_begin_on_first_packet_not_on_done(self):
        h = self.handler
        def events():
            yield self.item
            h.send.assert_called_once_with(bytes([1,2,3,4]))
            self.assertEqual((h.output_model,h.sample_rate),(VOX,48000))
            h.end.assert_not_called()
            yield dict(event="done",model=VOX)
        self.process(events())
        h.end.assert_called_once_with()

    def test_midstream_error_never_appends_json_or_success_marker(self):
        h = self.handler
        for event in (self.item,dict(self.item,offset=2,rate=44100),dict(self.item,offset=2,pcm="AA==")):
            with self.assertRaises(Problem) as failure:
                self.process([self.item,event,dict(event="done")])
            h.fail(failure.exception)
            h.json.assert_not_called()
            h.event.assert_not_called()
            h.end.assert_not_called()
            h.send.assert_called_once_with(bytes([1,2,3,4]))
            h.send.reset_mock()
            h.started = False

    def test_no_audio_is_a_normal_http_error(self):
        with self.assertRaises(Problem):
            self.process([dict(event="done")])
        self.assertFalse(self.handler.started)
        self.handler.send.assert_not_called()
