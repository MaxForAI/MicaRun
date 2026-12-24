"""Portable multimodal jobs share policy and storage, never caller credentials."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_core import DEFAULT_MODEL, Machine, PROMPT, SimulatedController, Simulation
from micarun.api_inputs import Problem
from micarun.api_jobs import ApiJobs, JOBS, route
from micarun.api_server import job_owner
from micarun.engines import Chat, RunError
from micarun.kit_config import PROFILES
from micarun.kit_jobs import movie_payload
from micarun.machine import GIB, MIB
from micarun.peers import Hub
from micarun.routing import SYSTEM, KOKORO, FASTMETAL
from micarun.session import Session
from micarun.task_plan import task_plan
from micarun.voices import Voices


class PortableKit(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        engine = Simulation()
        engine.temp = self.root
        engine.paths = {k:self.root/"models"/k for k in engine.models}
        self.c = SimulatedController(Machine(),engine,lambda _:None)
        self.addCleanup(self.c.close)
        self.c.condition.acquire()
        self.addCleanup(self.c.condition.release)
        self.c.voices = Voices(self.root)
        self.events = []
        self.hub = Hub(self.c,"host",self.events.append,shared=True,data=self.root)
        self.addCleanup(self.hub.library.store.stop,closing=True)
        self.addCleanup(self.hub.close)
        self.owner = self.hub.owner
        self.number = 0

    def send(self,session,op,**fields):
        self.number += 1
        key = "action"+str(self.number)
        session.handle(dict(id=key,op=op,**fields))
        return next(e for e in self.events if e.get("id")==key)

    def guest(self, scopes, voice_ids=()):
        peer = Session(self.c,"guest",self.events.append,scopes,self.hub)
        peer.voice_ids = frozenset(voice_ids)
        self.addCleanup(peer.close)
        return peer

    def plan(self,kind,**kwargs):
        return task_plan(self.c,dict(kind=kind,**kwargs),self.hub.components,storage=self.root)

    def test_worker_exit_during_handshake_or_cancel_is_reported(self):
        chat = Chat(None, None, lambda:None)
        chat.p = SimpleNamespace(stdin=SimpleNamespace(fileno=lambda:10))
        with patch("micarun.engines.os.write",side_effect=[BrokenPipeError(),ConnectionResetError(),0,2]):
            for packet in (b"verified\n", b'{"handoff":true}\n', b"hello"):
                with self.assertRaisesRegex(RunError,"提前退出"):
                    chat._write(packet)
            self.assertEqual(chat._write(b"hello"),2)

    def test_unsupported_missing_budget_and_disk_are_distinct(self):
        self.assertEqual(task_plan(self.c,dict(kind="video"),PROFILES["speech"])["code"],"unsupported")
        self.assertEqual(self.plan("generate")["code"],"missingModel")
        self.assertEqual(self.plan("tts",model=KOKORO)["code"],"missingModel")
        self.assertEqual(self.plan("video",audio=True,audioModel="missing")["code"],"missingModel")
        self.assertEqual(self.plan("video")["bytes"],1536*MIB)
        self.assertEqual(self.plan("chat")["bits"],4)
        with patch("micarun.task_plan.shutil.disk_usage",return_value=SimpleNamespace(free=256*MIB+10)):
            self.assertEqual(self.plan("tts",persistent=True,inputBytes=10)["code"],"insufficientSpace")
            self.assertEqual(self.plan("tts")["action"],"run")
        self.c.cap = 512*MIB
        self.assertEqual(self.plan("video")["code"],"budget")
        self.assertFalse(self.c.queue or self.c.busy or self.c.engines.calls)
        self.assertFalse((self.root/"api-jobs").exists())

    def test_preserves_explicit_precision_and_bounds_metadata(self):
        a=self.plan("chat",model=DEFAULT_MODEL,precision="source")
        self.assertEqual((a["model"],a["bits"]),(DEFAULT_MODEL,4))
        for kind, data in [("chat",{"precision":0}),("video",{"audioModel":[]}),
                           ("generate",{"profile":"nonsense"}),("tts",{"audio":True}),
                           ("chat",{"path":"x"}),("asr",{"inputBytes":-1}),("tts",{"persistent":1})]:
            with self.subTest(kind=kind, data=data), self.assertRaises(RunError):
                self.plan(kind,**data)
        self.assertFalse(self.c.queue)

    def test_preflight_uses_granted_components(self):
        peer=self.guest(["chat"])
        for kind,code,params in [("video","unsupported",{}),("tts","unsupported",{}),
                                 ("chat","forbidden",{"persistent":True})]:
            plan=self.send(peer,"taskPlan",args=dict(kind=kind,**params))["plan"]
            self.assertEqual(plan["code"],code)
        self.c.installed.append(FASTMETAL)
        self.assertEqual(self.plan("generate",profile="quick")["peakStageBytes"],2900*MIB)
        self.assertEqual(self.plan("generate",profile="native")["peakStageBytes"],6600*MIB)

    def test_admission_matches_media_transports_and_http_subtitle_default(self):
        from micarun.api_inputs import AUDIO_LIMIT, JSON_LIMIT
        from micarun.kit_audio import MAX_PCM
        from micarun.routing import WHISPER
        self.assertEqual(self.plan("video",persistent=True,inputBytes=AUDIO_LIMIT+1)["code"],"inputTooLarge")
        self.assertEqual(self.plan("video",persistent=True,inputBytes=AUDIO_LIMIT)["action"],"run")
        self.assertEqual(self.plan("video",inputBytes=AUDIO_LIMIT+1)["action"],"run")
        self.assertEqual(self.plan("asr",persistent=True,inputBytes=MAX_PCM+2)["code"],"inputTooLarge")
        self.assertEqual(self.plan("asr",persistent=True,inputBytes=3)["code"],"invalidInputSize")
        plan=self.plan("asr",persistent=True,inputBytes=MAX_PCM)
        self.assertEqual(plan["diskRequiredBytes"],MAX_PCM+44+256*MIB)
        def http(kind,**fields):
            return task_plan(self.c,dict(kind=kind,**fields),self.hub.components,http=True,storage=self.root)
        self.assertEqual(http("asr",inputBytes=AUDIO_LIMIT+1)["code"],"inputTooLarge")
        self.assertEqual(http("chat",inputBytes=JSON_LIMIT+1)["code"],"inputTooLarge")
        self.c.installed.remove(WHISPER)
        self.assertEqual(http("video")["code"],"missingModel")
        self.assertEqual(http("video",audio=False)["action"],"run")
        self.assertEqual(self.plan("video")["action"],"run")
        self.assertFalse(self.c.engines.calls or self.c.queue)

    def test_admission_tracks_live_queue_and_shelf_without_writing(self):
        def plan():
            return self.send(self.owner,"taskPlan",args=dict(kind="chat",persistent=True))["plan"]
        self.assertFalse(plan()["jobLimitChecked"])
        self.send(self.owner,"openJobs")
        self.assertTrue(plan()["jobLimitChecked"])
        entry=self.send(self.owner,"enqueue",kind="chat",args=PROMPT,approved=True)["job"]
        self.send(self.owner,"job",target=entry["id"],action="pause")
        with patch("micarun.api_jobs.MAX_JOBS",1):
            self.assertEqual(plan()["code"],"jobLimit")
            item=self.owner.shelf.jobs[entry["id"][4:]]
            item.meta["expires_at"]=1
            self.assertEqual(plan()["action"],"run")
            self.assertTrue(item.manifest.is_file())
        with patch.object(self.c,"MAX_QUEUE",1):
            current=self.c.submit("one","chat",PROMPT)
            self.assertEqual(plan()["code"],"queueFull")
            self.c.cancel(current.id)
        with patch.object(self.owner,"MAX_LIVE",0):
            self.assertEqual(self.send(self.owner,"taskPlan",args={"kind":"chat"})["plan"]["code"],"clientBusy")
            self.assertEqual(plan()["action"],"run")

    def test_transcription_policy_survives_saved_job_and_restart(self):
        from micarun.routing import WHISPER
        peer=self.guest(["asr","jobs"])
        self.send(peer,"openJobs",key="e"*64)
        def submit(mode):
            self.send(peer,"beginAudio",upload="clip",bytes=2)
            self.send(peer,"appendAudio",upload="clip",offset=0,data="AAA=")
            return self.send(peer,"enqueue",kind="asr",args=dict(model=WHISPER,upload="clip",
                             precision=mode),approved=True)
        for bad in (0,None,True):
            self.assertEqual(submit(bad)["event"],"failed")
        self.assertFalse(self.c.queue)
        key=submit("source")["job"]["id"]
        self.assertEqual(self.c.queue[0].precision_modes[WHISPER],"source")
        peer.close()
        other=self.guest(["asr","jobs"])
        self.send(other,"openJobs",key="e"*64)
        self.assertEqual(self.send(other,"job",target=key,action="resume")["job"]["status"],"queued")
        self.assertEqual(self.c.queue[0].precision_modes[WHISPER],"source")

    def test_plan_uses_only_granted_voice_without_private_fields(self):
        self.c.installed.append(KOKORO)
        preset=self.send(self.owner,"saveVoice",name="Private",approved=True,
                         args=dict(model=KOKORO,voice="zf_xiaobei",rate=179))["result"]
        peer=self.guest(["tts"],[preset])
        args=dict(kind="tts",model=KOKORO,voice=preset)
        plan=self.send(peer,"taskPlan",args=args)["plan"]
        self.assertEqual(plan["action"],"run")
        for private in (preset,"zf_xiaobei","Private","rate"):
            self.assertNotIn(private,str(plan))
        self.assertEqual(self.send(peer,"taskPlan",args=dict(kind="tts",model=KOKORO))["plan"]["code"],
                         "unsupported")
        self.assertEqual(self.send(self.guest(["tts"]),"taskPlan",args=args)["plan"]["code"],"voiceUnavailable")
        self.assertEqual(task_plan(self.c,args,self.hub.components,http=True)["code"],"voiceUnavailable")
        self.send(self.owner,"removeVoice",preset=preset,approved=True)
        self.assertEqual(self.send(peer,"taskPlan",args=args)["plan"]["code"],"voiceUnavailable")


    def test_task_plan_openapi_covers_both_accepted_and_denied_estimates(self):
        from micarun.task_plan import describe
        doc=describe(iter(["chat","asr"]))["post"]
        schema=doc["responses"]["200"]["content"]["application/json"]["schema"]
        self.assertEqual(doc["requestBody"]["content"]["application/json"]["schema"]
                         ["properties"]["kind"]["enum"],["chat","asr"])
        for row in (self.plan("chat"),self.plan("asr",model="unavailable")):
            self.assertTrue(set(schema["required"]) <= row.keys() <= schema["properties"].keys())
            self.assertIn(row["action"],schema["properties"]["action"]["enum"])
        for key in ("jobLimitChecked","inputLimitBytes","peakStageBytes","code"):
            self.assertIn(key,schema["properties"])

    def test_waiting_background_app_cannot_crowd_out_foreground(self):
        self.c.machine.reading="warning"
        peer=self.guest(["chat","jobs"])
        self.send(peer,"openJobs",key="c"*64)
        def enqueue():
            return self.send(peer,"enqueue",kind="chat",args=PROMPT,approved=True)
        # One guest cannot fill all 19 background slots. A second guest can
        # enter even when the first hits its limit, then the global rule wins.
        for _ in range(16):
            self.assertEqual(enqueue()["job"]["status"],"queued")
        self.assertEqual(enqueue()["code"],"busy")
        self.assertEqual(self.send(peer,"taskPlan",args=dict(kind="chat",persistent=True))["plan"]["code"],
                         "clientQueue")
        other=Session(self.c,"other",self.events.append,["chat","jobs"],self.hub)
        self.addCleanup(other.close)
        self.send(other,"openJobs",key="b"*64)
        for _ in range(self.c.MAX_QUEUE-1-16):
            self.assertEqual(self.send(other,"enqueue",kind="chat",args=PROMPT,approved=True)["job"]["status"],
                             "queued")
        self.c._tick()
        self.assertEqual({q.wait_code for q in self.c.queue},{"memoryPressure"})
        self.assertEqual(self.plan("chat",persistent=True)["code"],"queueFull")
        self.assertEqual(enqueue()["code"],"busy")
        self.assertEqual(len(peer.shelf.jobs),16)
        self.assertEqual(len(list(peer.shelf.root.iterdir())),16)
        self.assertEqual(self.plan("chat")["action"],"run")
        live=self.send(self.owner,"chat",args=PROMPT)
        self.assertEqual(live["event"],"queued")
        self.assertEqual(self.send(self.owner,"chat",args=PROMPT)["code"],"busy")
        self.assertEqual(self.plan("chat")["code"],"queueFull")
        self.c._tick()
        self.assertFalse(self.c.busy["chat"].background)
        self.assertEqual(len(self.c.queue),self.c.MAX_QUEUE-1)
        self.c.cancel(self.c.busy["chat"].id)

    def test_resume_while_queue_full_is_retryable_and_keeps_state(self):
        self.send(self.owner,"openJobs")
        key=self.send(self.owner,"enqueue",kind="chat",args=PROMPT,approved=True)["job"]["id"]
        self.send(self.owner,"job",target=key,action="pause")
        shelf=self.owner.shelf
        manifest=shelf.find(key[4:]).manifest
        before=manifest.read_bytes()
        with patch.object(self.c,"MAX_QUEUE",2):
            active=self.c.submit("backlog","chat",PROMPT,background=True)
            with self.assertRaises(Problem) as error:
                shelf.action(key[4:],"resume")
            self.assertEqual(error.exception.code,429)
            self.assertEqual(self.send(self.owner,"job",target=key,action="resume")["code"],"busy")
            self.assertEqual(manifest.read_bytes(),before)
            self.c.cancel(active.id)
        self.assertEqual(self.send(self.owner,"job",target=key,action="resume")["job"]["status"],"queued")

    def test_caption_transition_keeps_admission_and_live_slot(self):
        from micarun.routing import WHISPER
        clip=self.root/"sample.mov"
        clip.write_bytes(b"\x00\x00\x00\x18ftypmov"+bytes(64))
        self.send(self.owner,"openJobs")
        key=self.send(self.owner,"enqueue",kind="video",args=dict(path=str(clip),audio=True),
                      approved=True)["job"]["id"]
        task=self.c.queue.pop()
        task.record.remember_frame(task,dict(index=0,timeMs=0,text="first",tags=[]))
        task.cursor=1
        task.progress["total"]=1
        self.c._send(task,"videoInfo",duration=1,interval=1)
        (self.root/(task.id+".m4a")).write_bytes(b"caption fixture")
        with patch.object(self.c,"MAX_QUEUE",2):
            self.c.submit("background","chat",PROMPT,background=True)
            task.discard()
            self.c._send(task,"done",model="apple-vision",audio="ready")
            state=self.owner.shelf.find(key[4:]).view()
            self.assertEqual((state["phase"],state["phase_model"],state["model"]),("asr",WHISPER,"apple-vision"))
            self.assertNotIn("total",state)
            self.assertEqual(len(self.c.queue),2)
            self.assertEqual(self.plan("tts")["action"],"run")
            live=self.c.submit("live","tts",{"text":"hi"})
            self.assertEqual(self.plan("tts")["code"],"queueFull")
            self.c.cancel(live.id)
        self.send(self.owner,"job",target=key,action="cancel")
        self.c.cancel("background")


    def test_plan_and_job_report_background_pressure(self):
        self.c.machine.reading="warning"
        self.assertEqual(self.plan("tts")["action"],"run")
        self.assertEqual(self.plan("tts",persistent=True)["code"],"memoryPressure")
        self.send(self.owner,"openJobs")
        job=self.send(self.owner,"enqueue",kind="tts",args={"text":"private"},approved=True)["job"]
        self.c._tick()
        state=self.send(self.owner,"job",target=job["id"],action="get")["job"]
        self.assertEqual((state["wait_code"],state["status"]),("memoryPressure","queued"))
        self.assertNotIn("private",str(state))
        self.assertEqual(self.send(self.owner,"job",target=job["id"],action="pause")["job"]["wait_code"],
                         "resumeRequired")
        self.assertEqual(self.c.engines.calls,[])

    def test_pressure_recovery_does_not_loop_after_two_forced_exits(self):
        task=self.c.submit("paused","chat",PROMPT,True)
        task.pressure_yields=2
        self.c._tick()
        self.assertEqual(task.wait_code,"stabilizing")
        self.c.machine.reading="warning"
        self.c._tick()
        self.assertEqual(task.stable_since,0)
        self.c.machine.reading="normal"
        self.c._tick()
        self.assertEqual(task.wait_code,"stabilizing")
        self.assertFalse(self.c.engines.calls)
        self.c.cancel(task.id)

    def test_long_queue_retains_persistent_job_and_reports_why(self):
        self.c.machine.reading="warning"
        self.send(self.owner,"openJobs")
        item=self.send(self.owner,"enqueue",kind="chat",args=PROMPT,approved=True)["job"]
        task=self.c.queue[0]
        task.created-=self.c.wait_seconds*2
        self.c._tick()
        self.assertEqual(task.wait_code,"memoryPressure")
        self.assertEqual(self.send(self.owner,"job",target=item["id"],action="get")["job"]["status"],"queued")

    def running_guest_job(self):
        peer=self.guest(["chat","jobs"])
        self.send(peer,"openJobs",key="a"*64)
        # A second client opening a shelf while the first one is idle must
        # not hide a subsequent drain from reconnecting clients.
        self.send(self.owner,"openJobs")
        item=self.send(peer,"enqueue",kind="chat",args=PROMPT,approved=True)["job"]
        task=self.c.queue.pop()
        self.c.busy[task.kind]=task
        self.c._send(task,"started")
        self.addCleanup(self.finish_task,task)
        return peer,item["id"],task

    def finish_task(self,task):
        if self.c.busy.get(task.kind) is task:
            self.c.busy.pop(task.kind)
            task.discard()
            self.c._send(task,"cancelled")

    def test_acknowledged_cancel_survives_disconnect_and_drain(self):
        peer,key,task=self.running_guest_job()
        item=task.record
        for action in ("pause","cancel","cancel"):
            state=self.send(peer,"job",target=key,action=action)["job"]
            self.assertEqual(state["wait_code"],"saving" if action=="pause" else "cancelling")
        self.assertEqual(self.send(peer,"job",target=key,action="pause")["event"],"failed")
        peer.close()
        self.assertTrue(item.manifest.exists())  # The worker may still need it.
        self.c._send(task,"stage",deferred=True)
        self.finish_task(task)
        self.assertEqual(item.view()["status"],"cancelled")
        self.assertEqual({p.name for p in item.root.iterdir()},{".micarun-task","status.json"})
        with self.assertRaises(Problem):
            item.shelf.action(item.key,"resume")

    def test_reopening_shelf_waits_for_previous_worker(self):
        peer,key,task=self.running_guest_job()
        peer.close()
        other=self.guest(["chat","jobs"])
        self.assertEqual(self.send(other,"openJobs",key="a"*64)["code"],"busy")
        self.finish_task(task)
        self.assertEqual(self.send(other,"openJobs",key="a"*64)["event"],"done")
        self.assertEqual(self.send(other,"job",target=key,action="get")["job"]["status"],"paused")

    def test_cancelled_marker_survives_host_loss_before_callback(self):
        import shutil
        peer,key,task=self.running_guest_job()
        self.send(peer,"job",target=key,action="cancel")
        clone=self.root/"restarted"
        shutil.copytree(peer.shelf.root,clone/"api-jobs")
        recovered=ApiJobs(self.c,clone,lambda _:None)
        item=recovered.find(key[4:])
        self.assertEqual(item.view()["status"],"cancelled")
        self.assertFalse(item.manifest.exists() or item.work.exists())
        with self.assertRaises(Problem):
            recovered.action(item.key,"resume")


    def completed_speech(self,peer):
        self.send(peer,"openJobs",key="9"*64)
        key=self.send(peer,"enqueue",kind="tts",args={"text":"private"},approved=True)["job"]["id"]
        task=self.c.queue.pop()
        path=self.root/(task.id+".wav")
        path.write_bytes(b"test audio")
        task.discard()
        self.c._send(task,"done")
        self.assertEqual(peer.shelf.find(key[4:]).view()["status"],"completed")
        return key

    def test_media_commit_uses_only_matching_prepared_checksum(self):
        for replace in (False,True):
            peer=self.guest(["tts","jobs"])
            self.send(peer,"openJobs",key=("1" if replace else "2")*64)
            key=self.send(peer,"enqueue",kind="tts",args={"text":"private"},approved=True)["job"]["id"]
            task=self.c.queue.pop()
            path=self.root/(task.id+".wav")
            path.write_bytes(b"audio")
            task.record.prepare_result(task)
            if replace:
                path.write_bytes(b"longer audio")
            task.discard()
            from micarun.recovery import digest
            with patch("micarun.api_jobs.digest",wraps=digest) as recheck:
                self.c._send(task,"done")
                self.assertEqual(recheck.call_count,int(replace))
            stream,_,_=peer.shelf.output(key[4:])
            with stream:
                self.assertEqual(stream.read(),b"longer audio" if replace else b"audio")
            peer.close()

    def test_result_check_releases_scheduler_and_honors_revocation(self):
        import threading
        from micarun.recovery import stream_digest
        peer=self.guest(["tts","jobs"])
        key=self.completed_speech(peer)
        start=threading.Event()
        finish=threading.Event()
        def hold(source):
            start.set()
            if not finish.wait(3):
                raise TimeoutError("scheduler blocked behind verification")
            return stream_digest(source)
        packet=dict(op="readJob",id="one",target=key,offset=0)
        with patch("micarun.api_jobs.stream_digest",hold):
            thread=threading.Thread(target=peer.handle,args=(packet,))
            self.c.condition.release()
            try:
                thread.start()
                self.assertTrue(start.wait(2))
                self.assertTrue(self.c.condition.acquire(timeout=1))
                try:
                    peer.close()
                finally:
                    self.c.condition.release()
            finally:
                finish.set()
                thread.join(timeout=5)
                self.c.condition.acquire()
            self.assertFalse(thread.is_alive())
        self.assertFalse(peer.job_reader or any(e.get("id")=="one" for e in self.events))

    def test_expired_lease_or_replaced_file_during_verification_never_streams(self):
        from micarun.recovery import stream_digest
        peer=self.guest(["tts","jobs"])
        key=self.completed_speech(peer)
        packet=dict(op="readJob",id="expired",target=key,offset=0)
        allowed=[True]
        def expire(source):
            allowed.clear()
            return stream_digest(source)
        with patch("micarun.api_jobs.stream_digest",expire):
            self.assertFalse(peer.handle(packet,lease=lambda:bool(allowed)))
        self.assertFalse(peer.job_reader or any(e.get("id")=="expired" for e in self.events))
        def replace_file(source):
            path=peer.shelf.find(key[4:]).root/"result.wav"
            self.assertTrue(path.is_file())
            path.rename(path.with_suffix(".old"))
            path.write_bytes(b"other data")
            return stream_digest(source)
        with patch("micarun.api_jobs.stream_digest",replace_file):
            result=self.send(peer,"readJob",target=key,offset=0)
        self.assertEqual(result["code"],"integrity")
        self.assertFalse(peer.job_reader or "chunk" in result)


    def test_only_owner_can_request_persistent_adaptive_ssd(self):
        guest=self.guest(["chat"])
        request=dict(PROMPT,cache="adaptive-ssd")
        self.assertEqual(self.send(guest,"chat",args=request)["code"],"forbidden")
        self.assertFalse((self.root/"kv-cache").exists())

    def test_http_keys_are_optional_only_on_legacy_desktop(self):
        self.assertIsNone(job_owner({},False))
        for value in (None,b"A"*64,b"x"*64,b"1"*65,b"1"*63,b""):
            with self.assertRaises(Problem):
                job_owner({b"x-micarun-job-key":value},True)
        value=b"1"*64
        owner=job_owner({b"x-micarun-job-key":value},True)
        self.assertNotEqual(owner,value.decode())
        self.assertEqual(owner,job_owner({b"x-micarun-job-key":value},False))
        path=JOBS+b"/job_"+b"a"*32+b"/pause"
        self.assertEqual(route(path,b"POST")[-1],"pause")
        with self.assertRaises(Problem):
            route(path,b"GET")

    def test_http_key_rotation_and_restart_cannot_change_job_owner(self):
        shelf = ApiJobs(self.c,self.root,self.events.append)
        a = job_owner({b"x-micarun-job-key":b"1"*64},True)
        b = job_owner({b"x-micarun-job-key":b"2"*64},True)
        job = shelf.submit("chat",dict(PROMPT,model=DEFAULT_MODEL),owner=a)
        key = job["id"][4:]
        self.assertNotIn(a,str(job))
        self.assertNotIn("1"*64,(shelf.root/key/"status.json").read_text())
        self.assertFalse(shelf.listing() or shelf.listing(owner=b))
        for action in ("get","cancel","delete","resume","pause"):
            with self.assertRaises(Problem) as err:
                shelf.action(key,action,owner=b)
            self.assertEqual(err.exception.code,404)
        with self.assertRaises(Problem):
            shelf.output(key,owner=b)
        self.assertEqual(shelf.pause(key,owner=a)["status"],"paused")
        other = ApiJobs(self.c,self.root,self.events.append)
        self.assertFalse(other.listing(owner=b))
        self.assertEqual(other.listing(owner=a)[0]["status"],"paused")
        other.action(key,"resume",owner=a)
        other.action(key,"cancel",owner=a)
        other.action(key,"delete",owner=a)
        self.assertFalse((other.root/key).exists())

    def test_optional_key_limit_covers_running_and_paused_jobs_without_deletion(self):
        shelf=ApiJobs(self.c,self.root,lambda _:None)
        a,b="a"*64,"b"*64
        def plan(owner, cap=1):
            return task_plan(self.c,dict(kind="chat",persistent=True),self.hub.components,
                             http=True,storage=self.root,shelf=shelf,owner=owner,jobs_per_key=cap)
        job=shelf.submit("chat",dict(PROMPT,model=DEFAULT_MODEL),owner=a,jobs_per_key=1)
        key=job["id"][4:]
        self.assertEqual(plan(a)["code"],"keyJobLimit")
        self.assertTrue(plan(a)["keyJobLimitChecked"])
        self.assertEqual(plan(b)["code"],"ready")
        self.assertFalse(plan(None)["keyJobLimitChecked"])
        self.assertFalse(plan(a,None)["keyJobLimitChecked"])
        self.assertNotIn(a,str(plan(a)))
        self.assertEqual(shelf.pause(key,owner=a)["status"],"paused")
        with self.assertRaises(Problem) as err:
            shelf.submit("chat",dict(PROMPT,model=DEFAULT_MODEL),owner=a,jobs_per_key=1)
        self.assertEqual(err.exception.code,429)
        self.assertEqual(len(shelf.jobs),1)
        with patch("micarun.api_jobs.MAX_JOBS",1):
            self.assertEqual(plan(b)["code"],"jobLimit")
        self.assertEqual(shelf.action(key,"resume",owner=a)["status"],"queued")
        shelf.jobs[key].meta["expires_at"]=1
        self.assertEqual(plan(a)["code"],"keyJobLimit")
        shelf.action(key,"cancel",owner=a)
        shelf.jobs[key].meta["expires_at"]=1
        self.assertEqual(plan(a)["code"],"ready")
        self.assertTrue(shelf.jobs[key].root.exists())

    def test_only_the_kit_host_may_enable_key_limits(self):
        from micarun.api_server import API
        self.assertIn("jobsPerKey",self.owner.features())
        peer=self.guest(["chat","jobs"])
        self.assertNotIn("jobsPerKey",peer.features())
        self.assertEqual(self.send(peer,"startAPI",jobsPerKey=1)["code"],"forbidden")
        for value in (0,33,False,2.5,"3"):
            with self.assertRaises(RunError):
                API(self.c,self.hub).switch(True,0,jobs_per_key=value)
        with self.assertRaises(RunError):
            API(self.c).switch(True,0,jobs_per_key=1)

    def test_movie_input_is_private_and_validated_after_restart(self):
        clip=self.root/"sample.mov"
        clip.write_bytes(b"\x00\x00\x00\x18ftypmov"+bytes(64))
        alias=self.root/"alias.mov"
        alias.symlink_to(clip)
        with self.assertRaises(OSError):
            movie_payload(alias)
        payload=movie_payload(str(clip))
        self.assertEqual(payload[1],".mp4")
        self.send(self.owner,"openJobs")
        args=dict(path=str(clip),step=2,audio=False)
        self.assertEqual(self.send(self.owner,"enqueue",kind="video",args=args)["code"],"forbidden")
        item=self.send(self.owner,"enqueue",kind="video",args=args,approved=True)["job"]
        clip.unlink()
        self.send(self.owner,"job",target=item["id"],action="pause")
        reply=self.send(self.owner,"job",target=item["id"],action="resume")
        self.assertEqual(reply["job"]["phase"],"video",reply)
        self.assertNotIn("sample.mov",str(reply))
        self.send(self.owner,"job",target=item["id"],action="cancel")

    def test_guest_cannot_read_host_video(self):
        guest=self.guest(["chat","jobs"])
        self.send(guest,"openJobs",key="1"*64)
        with patch("micarun.kit_jobs.movie_payload",side_effect=AssertionError):
            self.assertEqual(self.send(guest,"enqueue",kind="video",args={"path":"/movie.mov"},
                                       approved=True)["code"],"forbidden")
        for scopes in (["video"],["generate"],["manage"],["jobs"]):
            self.assertEqual(self.send(self.owner,"invite",name="other",scopes=scopes)["event"],"failed")

    def test_voice_is_private_no_implicit_http_access_or_overrides(self):
        params=dict(model=SYSTEM,voice="Tingting",rate=167)
        self.assertEqual(self.send(self.owner,"saveVoice",name="My voice",args=params)["code"],"forbidden")
        preset=self.send(self.owner,"saveVoice",name="My voice",args=params,approved=True)["result"]
        self.assertFalse(self.c.voices.public(self.c.installed))
        unauthorized=self.guest(["tts"])
        self.assertNotIn(preset,str(self.send(unauthorized,"voices")))
        args=dict(model=SYSTEM,text="你好",voice=preset)
        self.assertEqual(self.send(unauthorized,"tts",args=args)["code"],"forbidden")
        peer=self.guest(["tts"],[preset])
        listing=self.send(peer,"voices")["voices"]
        row=next(e for e in listing if e["id"]==preset)
        self.assertEqual(set(row),{"id","name","model"})
        self.assertEqual(self.send(peer,"tts",args=dict(args,rate=200))["code"],"invalidRequest")
        self.send(peer,"tts",args=args)
        self.assertEqual(self.c.queue[-1].args["rate"],167)
        self.c.queue[-1].sink(dict(event="stage",voice="Tingting"))
        self.assertEqual(self.events[-1]["voice"],preset)
        self.send(self.owner,"removeVoice",preset=preset,approved=True)
        self.assertEqual(self.send(peer,"tts",args=args)["code"],"forbidden")

    def test_voice_grants_checked_again_for_saved_work(self):
        preset=self.send(self.owner,"saveVoice",name="Voice",args={"voice":"Daniel"},approved=True)["result"]
        def new_session(ids):
            peer=self.guest(["tts","jobs"],ids)
            self.send(peer,"openJobs",key="3"*64)
            return peer
        granted=new_session([preset])
        item=self.send(granted,"enqueue",kind="tts",args=dict(text="Hello",voice=preset),approved=True)["job"]
        granted.close()
        reduced=new_session([])
        self.assertEqual(self.send(reduced,"job",target=item["id"],action="resume")["event"],"failed")
        reduced.close()
        renewed=new_session([preset])
        self.assertEqual(self.send(renewed,"job",target=item["id"],action="resume")["job"]["status"],"queued")
        renewed.close()
        with self.assertRaises(RunError):
            self.hub.manage("invite",dict(name="guest",scopes=["tts"],voiceIDs=[preset]),issuer=object())

    def test_preheat_cannot_replace_another_voice_or_ignore_pressure(self):
        self.c.installed.append(KOKORO)
        self.c.engines.voice = SimpleNamespace(pid=1,model=SYSTEM,last=0,charge=192*MIB,unload=lambda:None)
        self.addCleanup(delattr,self.c.engines,"voice")
        args = dict(model=KOKORO,text="Hello")
        self.assertEqual(self.c.warm_advice(args,"auto",kind="tts"),"keepResident")
        self.c.engines.voice.model=KOKORO
        self.assertEqual(self.c.warm_advice(args,"auto",kind="tts"),"resident")
        self.c.machine.reading="warning"
        self.assertEqual(self.c.warm_advice(args,"auto",kind="tts"),"pressure")
        self.assertEqual(self.c.engines.calls,[])
