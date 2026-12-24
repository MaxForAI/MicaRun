import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

from test_core import DEFAULT_MODEL, MODELS, PROMPT, Machine, Simulation, SimulatedController
from micarun.engines import RunError
from micarun.generation import Checkpoint, packet
from micarun.motion_spec import MODEL, PROFILES, stage
from micarun.planner import Task, validate
from micarun.recovery import Recovery, Record
from micarun.routing import SYSTEM


class Restart(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data=Path(folder.name)
        self.temp=self.data/"cache"
        self.temp.mkdir()
        self.events=[]
        self.models={k:dict(v) for k,v in MODELS.items()}
        self.control=SimpleNamespace(installed=list(self.models),recent=[])
        self.shelf=self.open()

    def open(self):
        return Recovery(self.data,self.models,self.events.append,self.temp)

    def create(self,kind,**args):
        task=Task("synthetic",kind,validate(kind,args))
        self.shelf.begin(task)
        return task

    def restore(self):
        shelf=self.open()
        self.assertEqual(len(shelf.pending),1)
        def accept(name,kind,args,background,restore):
            r,state=restore
            self.job=Task(name,kind,args,background)
            r.populate(self.job,state)
            r.announce(self.job)
        self.control.submit=accept
        shelf.handle(self.control,next(iter(shelf.pending)))
        self.assertFalse(shelf.pending)
        return self.job

    def test_refined_copy_keeps_measurement_and_rejects_incompatible_source_group(self):
        model=next(k for k,m in self.models.items() if m["kind"]=="chat" and m["bits"]==8)
        task=self.create("quantize",model=model,bits=4,useAuto=True)
        task.cursor=task.percent=26
        task.bits=4
        task.progress=dict(refine=True,initialGroup=32,initialCheck=dict(automatic=False,kl=.3))
        task.record.save(task)
        with self.assertRaises(RunError):
            self.restore()
        task.progress["initialGroup"]=64
        task.record.save(task)
        job=self.restore()
        self.assertEqual(job.cursor,26)
        self.assertEqual(job.progress,task.progress)
        self.assertTrue(job.args["useAuto"])

    def test_atomically_snapshots_the_dispatched_window_for_a_live_prefix(self):
        name="qwen3-06-4bit"
        task=self.create("chat",model=name,overflow="compact",**PROMPT)
        task.window=dict(engine="mlx",context=8192,kvBits=8)
        task.bits=4
        task.cursor=2
        task.prefix=[125,11]
        task.pieces=["北","京"]
        task.record.save(task)
        self.assertNotIn("contextWindow",task.args)
        resume=self.restore()
        self.assertEqual(resume.args["contextWindow"],8192)
        self.assertEqual(resume.args["kvBits"],8)
        self.assertEqual(resume.args["overflow"],"compact")
        resume.discard()

    def test_kv_auto_and_change_survive_repeated_restores(self):
        job=self.create("chat",model="qwen3-06-4bit",kvBits=0,**PROMPT)
        job.window=dict(context=8192,kvBits=16)
        job.cursor,job.prefix,job.bits=2,[7,9],4
        job.record.save(job)
        saved=job.record.read()
        self.assertEqual(saved["args"]["kvBits"],16)
        self.assertTrue(saved["kvAuto"])
        restored=self.restore()
        self.assertEqual(restored.args["kvBits"],0)
        self.assertEqual(restored.window,dict(context=8192,kvBits=16))
        restored.window.update(kvBits=8)
        restored.kv_change=dict(kvBeforeBits=16,kvChangeToken=2,
                                kvChangeReason="resume",kvReservationDelta=10000)
        restored.record.save(restored)
        again=self.restore()
        self.assertEqual(again.args["kvBits"],8)
        self.assertNotIn("kvAuto",again.record.read())
        self.assertEqual(again.kv_change,restored.kv_change)
        again.record.save(again)
        self.assertEqual(again.record.read()["kvChange"],restored.kv_change)
        self.assertEqual(again.prefix,[7,9])
        again.discard()

    def test_legacy_and_fixed_kv_checkpoints_are_never_opted_into_changes(self):
        job=self.create("chat",model="qwen3-06-4bit",kvBits=16,**PROMPT)
        job.window=dict(context=8192,kvBits=16)
        job.cursor,job.prefix,job.bits=1,[7],4
        job.record.save(job)
        self.assertNotIn("kvAuto",job.record.read())
        restored=self.restore()
        self.assertEqual(restored.args["kvBits"],16)
        self.assertEqual(restored.window["kvBits"],16)
        restored.discard()

    def test_invalid_or_content_bearing_kv_records_are_rejected(self):
        job=self.create("chat",model="qwen3-06-4bit",kvBits=8,**PROMPT)
        job.window=dict(context=8192,kvBits=8)
        job.cursor,job.prefix,job.bits=1,[7],4
        job.record.save(job)
        state=job.record.read()
        with self.assertRaises(RunError):
            job.record.validate(dict(state,kvAuto=True),self.control)
        good=dict(kvBeforeBits=16,kvChangeToken=1,kvChangeReason="pressure",kvReservationDelta=2048)
        for patch in (dict(kvChangeToken=2),dict(kvChangeReason="raw input"),
                      dict(unwanted="not a metric"),dict(kvReservationDelta=True)):
            with self.assertRaises(RunError):
                job.record.validate(dict(state,kvChange={**good,**patch}),self.control)

    def test_private_no_startup_prompt_and_no_replay(self):
        task=self.create("chat",model=DEFAULT_MODEL,**PROMPT)
        task.cursor=2
        task.prefix=[125,11]
        task.pieces=["北","京"]
        task.record.save(task)
        self.assertFalse(task.record.manifest.stat().st_mode&0o077)
        self.assertFalse(task.record.root.stat().st_mode&0o077)
        self.open().publish()
        self.assertNotIn("北京",json.dumps(self.events,ensure_ascii=False))
        resume=self.restore()
        self.assertEqual(resume.prefix,[125,11])
        self.assertEqual(self.events[-2]["text"],"北京")
        resume.discard()
        self.assertFalse(self.open().pending)

    def test_retry_keeps_last_checkpoint_and_uses_unique_id(self):
        job=self.create("chat",model=DEFAULT_MODEL,**PROMPT)
        self.control.recent=[job.id]
        job.record.retry_later()
        job.discard()
        self.assertEqual(len(self.shelf.pending),1)
        self.assertNotEqual(self.restore().id,job.id)

    def test_closed_controller_preserves_pending_and_ignores_http_and_live(self):
        c=SimulatedController(Machine(),Simulation(),self.events.append)
        c.recovery=self.shelf
        try:
            with c.condition:
                c.pressure_hint="critical"
                desktop=c.submit("local","chat",PROMPT,persist=True)
                live=c.submit("turn","chat",dict(PROMPT,voiceTurn=True),persist=True)
                reply=c.submit("read","tts",dict(text="private",direct=True,stream=True),persist=True)
                api=c.submit("web","chat",PROMPT,sink=self.events.append,persist=True)
                self.assertTrue(desktop.record)
                self.assertIsNone(live.record)
                self.assertIsNone(reply.record)
                self.assertIsNone(api.record)
        finally:
            c.close()
        self.assertEqual(self.restore().id,"local")

    def test_fingerprint_and_edited_source_are_rejected(self):
        media=self.data/"fixture.wav"
        media.write_bytes(b"audio")
        self.create("asr",path=str(media),model="whisper-base")
        media.write_bytes(b"updated")
        with self.assertRaisesRegex(RunError,"原始媒体"):
            self.restore()
        self.assertTrue(self.open().pending)
        shelf=self.open()
        shelf.handle(self.control,next(iter(shelf.pending)),True)
        self.assertFalse(self.open().pending)
        self.assertEqual(media.read_bytes(),b"updated")

    def test_ephemeral_audio_survives_clean_shutdown(self):
        media=self.temp/"recording.wav"
        media.write_bytes(b"audio")
        job=self.create("asr",path=str(media),model="whisper-base")
        media.unlink()
        job.cursor=21000
        job.progress=dict(total=50000,samples=336000,segments=[{"from":0,"to":3000,"text":"Test"}])
        job.record.save(job)
        saved=self.restore()
        copy=Path(saved.args["path"])
        self.assertEqual(copy.read_bytes(),b"audio")
        self.assertEqual(saved.progress,job.progress)
        saved.discard()
        self.assertFalse(copy.exists())

    def test_asr_bad_offset(self):
        media=self.data/"fixture.wav"
        media.write_bytes(b"source")
        job=self.create("asr",path=str(media),model="whisper-base")
        job.progress={"samples":1_000_000}
        job.record.save(job)
        with self.assertRaises(RunError):
            self.restore()

    def test_missing_model_and_revision(self):
        self.create("chat",model=DEFAULT_MODEL,**PROMPT)
        self.control.installed.remove(DEFAULT_MODEL)
        with self.assertRaisesRegex(RunError,"模型版本"):
            self.restore()
        self.control.installed.append(DEFAULT_MODEL)
        self.models[DEFAULT_MODEL]["revision"]="new-revision"
        with self.assertRaisesRegex(RunError,"模型版本"):
            self.restore()

    def test_missing_precision(self):
        task=self.create("chat",model=DEFAULT_MODEL,**PROMPT)
        task.bits=3
        task.record.save(task)
        with self.assertRaisesRegex(RunError,"精度副本"):
            self.restore()

    def test_motion_all_stages_and_corruption(self):
        task=self.create("generate",prompt="clouds",model=MODEL,profile="quick")
        task.checkpoint=Checkpoint(None,task)
        task.final_bits=6
        task.transitions=[{"bits":6,"level":1}]
        task.adaptive=True
        w,h,n,_,_=PROFILES["quick"]
        for i in range(1,6):
            path=task.record.work/(f"state-{i}.safetensors" if i<5 else "frames.rgb")
            path.write_bytes(bytes([i])*(w*h*n*3 if i==5 else 44))
            if i==5:
                self.control.installed.remove(MODEL)
            packet(task,stage(task.cursor),dict(event="saved",cursor=i,digest=str(i),peak=10),lambda *a,**k:None)
            task.record.save(task)
            task=self.restore()
            self.assertEqual(task.cursor,i)
            self.assertEqual(task.final_bits,6)
            self.assertTrue(task.adaptive)
            self.assertEqual(task.transitions,[{"bits":6,"level":1}])
            self.assertEqual(task.checkpoint.path,path.parent)
        self.assertEqual(task.checkpoint.hashes[4],"4")
        path.write_bytes(b"corruption")
        with self.assertRaises(RunError):
            self.restore()
        task.record.seal("frames.rgb")
        task.record.save(task)
        with self.assertRaises(RunError):
            self.restore()

    def test_voice_integrity_and_no_playback(self):
        task=self.create("tts",model=SYSTEM,text="hello "*80,stream=True)
        path=task.record.work/"0.pcm"
        path.write_bytes(bytes(64))
        task.record.seal(path.name)
        task.pieces=[(24000,0)]
        task.cursor=1
        task.record.save(task)
        self.assertFalse(self.restore().args["stream"])
        path.write_bytes(bytes(62))
        with self.assertRaises(RunError):
            self.restore()

    def test_incomplete_save_visible_only_for_cleanup(self):
        task=self.create("chat",**PROMPT)
        task.record.manifest.write_text("incomplete")
        shelf=self.open()
        self.assertTrue(shelf.pending[task.record.key]["invalid"])
        with self.assertRaises(RunError):
            self.restore()
        with self.assertRaises(RunError):
            shelf.handle(self.control,"../other",True)
        shelf.handle(self.control,task.record.key,True)
        self.assertFalse(task.record.root.exists())

    def test_corrupted_marker_and_foreign_symlink(self):
        task=self.create("chat",**PROMPT)
        root=task.record.root
        marker=root/".micarun-task"
        marker.write_bytes(bytes([255])*32)
        task.discard()
        self.assertTrue(root.exists())
        self.assertFalse(self.open().pending)
        link=self.shelf.root/("a"*32)
        link.symlink_to(root)
        Record(self.shelf,link.name).discard()
        self.assertTrue(marker.is_file())

    def test_workspace_cannot_follow_links(self):
        task=self.create("chat",**PROMPT)
        external=self.data/"external"
        external.write_text("keep")
        (task.record.work/"sample.pcm").symlink_to(external)
        with self.assertRaises(RunError):
            self.restore()
        task.discard()
        self.assertEqual(external.read_text(),"keep")

    def test_wrong_token_count(self):
        task=self.create("chat",**PROMPT)
        task.prefix=[123]
        task.record.save(task)
        with self.assertRaises(RunError):
            self.restore()
