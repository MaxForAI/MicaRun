from pathlib import Path
import json
import tempfile
import time
import unittest

from test_core import Simulation, Machine, SimulatedController, PROMPT, MODELS
from micarun.engines import RunError, Yielded
from micarun.machine import MIB, GIB
from micarun.planner import plan, Task, validate
from micarun.subtitles import read_segments
from micarun.video import identify


class Media(unittest.TestCase):
    def test_inputs(self):
        self.assertTrue(validate("video",{"path":"/tmp/example.mov"})["audio"])
        for args in ({"path":"http://example.com"}, {"path":"bad.mp4"}, {"step":-2}, {"step":True},
                     {"audio":1}, {"step":32}):
            with self.assertRaises(RunError):
                validate("video",dict({"path":"/tmp/clip.mp4"},**args))

    def test_no_playlists_or_changed_sources(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d)/"clip.mp4"
            f.write_bytes(b"#EXTM3U\nhttp://example.invalid/a")
            with self.assertRaises(RunError):
                identify(f)
            f.write_bytes(b"\0\0\0\0ftyp0000")
            key = identify(f)
            f.write_bytes(f.read_bytes()+b"extra")
            self.assertNotEqual(key,identify(f))

    def test_segments_monotone_and_limited(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d)/"result.json"
            src.write_text(json.dumps({"transcription":[
                {"text":"hello \nthere","offsets":{"from":-1,"to":400}},
                {"text":"  ","offsets":{"from":10,"to":50}},
                {"text":"world","offsets":{"from":200,"to":2500}},
                {"text":"skip","offsets":{"from":4000,"to":5000}}]}))
            self.assertEqual(read_segments(src, 1.5, False),
                             [{"from":0,"to":400,"text":"hello there"},
                              {"from":400,"to":1500,"text":"world"}])
            src.write_text("not json")
            with self.assertRaises(RunError):
                read_segments(src,1.5,False)

    def test_auto_transcription_preserves_japanese_kanji(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "result.json"
            phrase = "東京駅です"
            data = dict(result={"language": "ja"},
                        transcription=[dict(text=phrase, offsets={"from": 0, "to": 500})])
            src.write_text(json.dumps(data))
            with patch("micarun.subtitles.simplify", return_value="converted") as convert:
                self.assertEqual(read_segments(src, 1, True)[0]["text"], phrase)
                convert.assert_not_called()
                data["result"]["language"] = "zh"
                src.write_text(json.dumps(data))
                self.assertEqual(read_segments(src, 1, True)[0]["text"], "converted")

    def test_admission_limits(self):
        video = Task("video","video",{})
        def eval_plan(**kwargs):
            args = dict(models=MODELS,installed=list(MODELS),preference="balanced",
                        cap=4*GIB,available=10*GIB,pressure="normal",busy={},warm="",footprints={})
            return plan(video,**dict(args,**kwargs))
        self.assertEqual(eval_plan().action,"run")
        self.assertEqual(eval_plan(cap=2*GIB).action,"reject")
        self.assertEqual(eval_plan(pressure="warning").action,"wait")
        self.assertEqual(eval_plan(available=1*GIB).action,"wait")
        self.assertEqual(eval_plan(available=1*GIB,warm="qwen3-06-4bit").action,"evict")


class Interruptible(Simulation):
    def run(self,task,emit):
        if task.kind!="video":
            return super().run(task,emit)
        if task.resumed:
            return {"cursor":task.cursor}
        task.cursor = 7
        emit("stage",label="分析中")
        until = time.monotonic()+3
        while time.monotonic()<until and not task.cancel.is_set():
            if task.yield_requested.wait(.01):
                raise Yielded
        return {}


class Scheduling(unittest.TestCase):
    def test_foreground_can_displace_video_only_if_needed(self):
        for cap,blocked in [(2800,True),(6000,False)]:
            events, engine=[],Interruptible()
            c = SimulatedController(Machine(), engine, events.append, wait_seconds=3)
            try:
                c.cap = cap*MIB
                c.settings({"idle":0})
                movie = c.submit("movie","video",{"path":"/test.mp4"})
                with c.condition:
                    self.assertTrue(c.condition.wait_for(lambda:movie.cursor==7, 2))
                c.submit("foreground","chat",PROMPT)
                with c.condition:
                    self.assertTrue(c.condition.wait_for(lambda:"chat" in c.busy, 2))
                    self.assertEqual(movie in c.queue,blocked)
                    self.assertEqual("video" in c.busy,not blocked)
                engine.allow.set()
                if blocked:
                    with c.condition:
                        self.assertTrue(c.condition.wait_for(lambda:not c.busy and not c.queue, 2))
                    complete = [e for e in events if e["event"]=="done"]
                    self.assertEqual([e["id"] for e in complete],["foreground","movie"])
                    self.assertEqual(complete[-1]["cursor"],7)
                else:
                    c.cancel("movie")
            finally:
                c.close()
