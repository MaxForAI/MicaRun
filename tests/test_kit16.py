"""Service, privacy, job isolation and owner-only model operations."""
import base64
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from test_core import DEFAULT_MODEL, MODELS, Machine, PROMPT, SimulatedController, Simulation
from test_store import LARGE, SAMPLE, WEIGHT, fetch
from micarun.catalog import Cancelled
from micarun.elastic import policy
from micarun.handoff import replay_plan
from micarun.planner import Task
from micarun.kit_audio import Upload, MAX_PCM, CHUNK
from micarun.kit_config import RequestError, manifest, load
from micarun.machine import MIB
from micarun.peers import Hub, lease_seconds
from micarun.session import Session


class KitService(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.events, self.replies = [], []
        self.engine = Simulation()
        self.engine.temp = self.base
        self.engine.models = {k:dict(v) for k,v in MODELS.items()}
        self.engine.models[LARGE] = dict(SAMPLE)
        self.engine.paths = {k:self.base/"models"/k for k in MODELS}
        self.c = SimulatedController(Machine(), self.engine, lambda _:None)
        self.addCleanup(self.c.close)
        with self.c.condition:
            self.hub = Hub(self.c, "host", self.events.append, shared=True, data=self.base)
            self.owner = self.hub.owner
            self.c.emit = self.hub.update
        self.addCleanup(self.hub.library.store.stop, closing=True)
        self.addCleanup(self.hub.close)
        self.guest = self.client(["chat", "asr", "tts"])
        self.index = 0

    def client(self, scopes, label="client"):
        client = Session(self.c, label, self.replies.append, scopes, self.hub)
        self.addCleanup(client.close)
        return client

    def call(self, session, op, **args):
        self.index += 1
        key = "request" + str(self.index)
        self.assertTrue(session.handle(dict(id=key, op=op, **args)))
        events = self.events if "manage" in session.scopes else self.replies
        return next(e for e in events if e.get("id") == key)

    def owner_call(self, op, **args):
        return self.call(self.owner, op, **args)

    def test_replay_prompt_and_answer_keep_their_original_boundaries(self):
        ids = list(range(9))
        for offset in range(9):
            with self.subTest(offset=offset):
                inputs, committed = replay_plan(ids, 5, offset)
                self.assertTrue(inputs)
                self.assertEqual(inputs + committed, ids[offset:])
                self.assertEqual(len(inputs), max(1, 5-offset))
                self.assertEqual(committed, ids[max(5, offset+1):])

    def test_advice_respects_live_reservations_without_running(self):
        self.c.cap = 1030*MIB
        with self.c.condition:
            self.c.installed[:] = [DEFAULT_MODEL]
            self.assertEqual(self.owner_call("recommend")["recommendation"]["ready"], DEFAULT_MODEL)
            self.c.installed.append("whisper-base")
            self.assertIsNone(self.owner_call("recommend")["recommendation"]["ready"])
        self.assertFalse(self.c.queue or self.engine.calls)

    def test_advice_uses_the_requested_language_and_purpose(self):
        a,b = "qwen3-06-4bit", "qwen3-06-8bit"
        with self.c.condition:
            self.c.installed[:] = [DEFAULT_MODEL, a, b]
            self.c.preference = "quality"
            for key, bits, purpose in ((a,4,"code"), (b,8,"writing")):
                self.engine.models[key]["_probes"] = {str(bits): dict(languages={
                    "ja": dict(eligible=True, score=3, tested=["code","writing"], passed=[purpose]),
                    "ko": dict(eligible=False, score=1, tested=["code","writing"], passed=[])})}
            advice = self.owner_call("recommend",language="ja",purpose="code")["recommendation"]
            self.assertEqual((advice["ready"],advice["readyBits"]), (a,4))
            self.assertEqual(advice["evidence"]["passed"], ["code"])
            self.assertEqual(self.owner_call("recommend",language="ja",purpose="writing")[
                "recommendation"]["ready"],b)
            self.assertEqual(self.owner_call("recommend",language="ko")["recommendation"]["ready"],DEFAULT_MODEL)
        self.assertFalse(self.c.queue or self.engine.calls)

    def test_assessments_are_explicit_and_never_return_an_older_grade_as_new(self):
        self.assertEqual(self.owner_call("evaluate",model=DEFAULT_MODEL)["code"],"forbidden")
        self.assertEqual(self.owner_call("evaluate",model="whisper-base",approved=True)["code"],"unavailable")
        lib = self.hub.library
        old = {"bits":4}
        lib.evaluation = ("assess", DEFAULT_MODEL, 4, old)
        self.assertTrue(lib.pending("assess"))
        lib.update(dict(event="quality",current=None,items={
            DEFAULT_MODEL:dict(reports={"4":old},problem="not updated")}))
        self.assertEqual(self.events[-1]["event"], "failed")
        self.assertIsNone(lib.evaluation)
        self.assertNotIn("assessment",self.events[-1])

    def test_batch_charges_each_sequence_and_rejects_unmeasured_layout(self):
        config = self.engine.paths[DEFAULT_MODEL]/"config.json"
        config.parent.mkdir(parents=True,exist_ok=True)
        args = dict(model=DEFAULT_MODEL,inputs=[PROMPT["messages"]]*4)
        config.write_text('{"linear_num_key_heads":8}')
        self.assertEqual(self.owner_call("batchChat",**{"args":args})["code"],"unsupported")
        config.write_text('{"num_key_value_heads":4,"num_hidden_layers":16,"head_dim":128}')
        with self.c.condition:
            self.owner.handle(dict(op="batchChat",id="accepted",args=args))
            job = self.c.queue[-1]
            self.assertEqual(job.batch_reserve,4*192*MIB)
            self.assertTrue(job.background)
            self.assertFalse(job.adaptive or job.prefix_config)
            self.assertEqual("source",job.precision_modes[DEFAULT_MODEL])

    def test_late_library_replies_never_reach_a_rejoining_client(self):
        lib = self.hub.library
        with self.c.condition:
            lib.transfer, lib.probe = "oldTransfer", "oldProbe"
            self.owner.close()
            self.hub.owner = self.client(["chat"],"host")
            lib.update(dict(event="progress", name=DEFAULT_MODEL, bytes=1, total=2, pausable=False))
            lib.update(dict(event="profile",current=None, message="old error"))
            lib.update(dict(event="store",name=DEFAULT_MODEL,result="cancelled",message="old transfer"))
            self.assertEqual(self.replies,[])
            self.assertFalse(lib.retired)

    def test_sleep_and_wall_clock_rollback_never_extend_an_invitation(self):
        grant = dict(expires=150,expiresWall=1050)
        for mono,wall,remaining in ((115,1015,35),(116,1250,-200),(165,940,-15)):
            with patch("micarun.peers.time.monotonic",return_value=mono), patch(
                    "micarun.peers.time.time",return_value=wall):
                self.assertEqual(remaining,lease_seconds(grant))

    def test_expired_lease_callback_cannot_remove_a_new_invitation(self):
        new = dict(key="new", scopes={"chat"}, expires=1e12)
        with self.c.condition:
            self.hub.claims["guest"] = new
            self.hub._expire("guest", dict(new))
            self.assertIs(self.hub.claims["guest"],new)
            self.hub._expire("guest",new)
            self.assertNotIn("guest",self.hub.claims)

    def test_small_host_limit_does_not_trigger_an_infinite_reload_loop(self):
        job = Task("narrow","chat",dict(model=DEFAULT_MODEL),adaptive=True)
        for tick in (1,2,4,8,60):
            policy(job,"normal",8000*MIB,tick,budget_room=204*MIB, current=1)
            self.assertEqual(job.target,1)
            self.assertFalse(job.yield_requested.is_set() or job.budget_exhausted)
        policy(job,"warning",190*MIB,61,budget_room=204*MIB)
        self.assertTrue(job.yield_requested.is_set())
        self.assertFalse(job.budget_exhausted)

    def test_healthy_mac_keeps_admitted_precision_at_intermediate_cap(self):
        # 2150 MiB cap minus a 1050 MiB charge used to trigger a layer
        # downgrade only once calibration finished during a background job.
        for room in (511, 512, 640, 1100, 1399, 1400):
            job = Task("fit","chat",dict(model=DEFAULT_MODEL),adaptive=True)
            for tick in (1, 3, 10):
                policy(job,"normal",8000*MIB,tick,budget_room=room*MIB)
                self.assertEqual(job.target,0)
                self.assertFalse(job.yield_requested.is_set())
        policy(job,"normal",1100*MIB,11,budget_room=1100*MIB)
        self.assertEqual(job.target,1)
        policy(job,"warning",8000*MIB,12,budget_room=220*MIB, current=1)
        self.assertTrue(job.yield_requested.is_set())

    def test_restore_requires_stable_system_and_local_scratch_space(self):
        job = Task("restore","chat",dict(model=DEFAULT_MODEL),adaptive=True)
        job.target, job.restore_bytes, job.swap_bytes = 1, 500*MIB, 600*MIB
        for tick in (1,8):
            policy(job,"normal",8000*MIB,tick,budget_room=1000*MIB, current=1)
            self.assertEqual(job.target,1)
        policy(job,"normal",8000*MIB,9,budget_room=1200*MIB,current=1)
        self.assertEqual(job.target,1)
        policy(job,"normal",8000*MIB,14,budget_room=1200*MIB,current=1)
        self.assertEqual(job.target,0)

    def test_actual_overrun_stops_repeated_admission(self):
        job = Task("excess","chat",dict(model=DEFAULT_MODEL),adaptive=True)
        policy(job,"normal",8000*MIB,1,budget_room=-1)
        self.assertTrue(job.yield_requested.is_set() and job.budget_exhausted)

    def test_advice_has_no_implicit_benchmark_or_network(self):
        with patch("micarun.kit_library.shutil.disk_usage") as usage:
            usage.return_value.free = 8*1024*MIB
            advice = self.owner_call("recommend", language="en", purpose="writing")["recommendation"]
            self.assertEqual(advice["ready"], DEFAULT_MODEL)
            self.assertIsNotNone(advice["suggested"])
            self.assertIsNone(advice["measuredTps"])
            self.c.cap=700*MIB
            self.assertIsNone(self.owner_call("recommend")["recommendation"]["ready"])
            self.assertIsNone(self.owner_call("recommend")["recommendation"]["suggested"])
            self.c.cap=8*1024*MIB
            self.c.machine.reading="critical"
            self.assertIsNone(self.owner_call("recommend")["recommendation"]["suggested"])
        self.assertIsNone(self.hub.library.store.thread)
        self.assertFalse(self.c.queue or self.engine.calls)

    def test_unknown_language_and_unavailable_features(self):
        for key, value in (("kind","video"), ("purpose","custom"), ("language","de")):
            self.assertEqual(self.owner_call("recommend",**{key:value})["event"],"failed")
        text = Hub(self.c,"text",self.events.append,data=self.base,profile="text")
        self.addCleanup(text.close)
        text.owner.ready()
        self.assertEqual(self.events[-1]["profile"],"text")
        self.assertEqual(self.events[-1]["capabilities"], ["chat","jobs","manage","observe"])
        self.assertEqual(self.call(text.owner,"tts",args={"text":"Hi"})["event"],"failed")
        with self.assertRaises(RequestError):
            text.manage("invite",dict(name="speech",scopes=["asr"]))
        with self.assertRaises(RequestError):
            text.manage("invite",dict(name="no-compute",scopes=["jobs"]))

    def test_manifest_rejects_partial_and_mismatched_bundles(self):
        target = self.base/"kit.json"
        target.write_text(json.dumps(manifest("text")))
        with self.assertRaises(RequestError):
            load(self.base)
        for name in ("worker.py","catalog.json"):
            (self.base/name).touch()
        self.assertEqual(load(self.base),"text")
        target.write_text(json.dumps(dict(manifest("text"),protocol=8)))
        with self.assertRaises(RequestError):
            load(self.base)
        target.unlink()
        with self.assertRaises(RequestError):
            load(self.base)

    def test_management_never_inherited(self):
        for op in ("catalog","benchmark","evaluate","recommend","install","remove","discard","openJobs","jobs","job"):
            self.assertEqual(self.call(self.guest,op,model=LARGE,method="download",approved=True)["code"],
                             "forbidden",op)
        self.assertIsNone(self.hub.library.store.thread)

    def test_confirm_and_reuse(self):
        store = self.hub.library.store
        store.fetch = fetch
        self.assertEqual(self.owner_call("install",model=LARGE,method="download")["code"],"forbidden")
        self.assertEqual(self.owner_call("install",model=LARGE,method="local",approved=True)["code"],
                         "invalidRequest")
        self.assertIsNone(store.thread)
        start = self.owner_call("install",model=LARGE,method="download",approved=True)
        self.assertEqual(start["event"],"queued")
        store.thread.join(3)
        final = [e for e in self.events if e.get("id")==start["id"]][-1]
        self.assertEqual(final["result"],"installed")
        self.assertIn(LARGE,self.c.installed)
        self.assertEqual(self.owner_call("install",model=LARGE)["result"],"available")
        self.assertEqual(self.owner_call("remove",model=LARGE)["event"],"failed")
        self.assertEqual(self.owner_call("remove",model=LARGE,approved=True)["result"],"removed")
        self.assertNotIn(LARGE,self.c.installed)
        self.assertIn(DEFAULT_MODEL,self.c.installed)

    def test_local_scan_declines_links_and_verifies_digest(self):
        source = self.base/"origin"
        pack = source/LARGE
        pack.mkdir(parents=True)
        (pack/WEIGHT).write_bytes(b"evil")
        rows = self.owner_call("catalog",directory=str(source))["catalog"]
        self.assertTrue(next(m for m in rows if m["id"]==LARGE)["reusable"])
        key = self.owner_call("install",method="local",model=LARGE,approved=True,directory=str(pack))["id"]
        self.hub.library.store.thread.join(5)
        self.assertEqual([e for e in self.events if e.get("id")==key][-1]["code"],"integrity")
        self.assertEqual((pack/WEIGHT).read_bytes(),b"evil")
        self.assertNotIn(LARGE,self.c.installed)
        alias = self.base/"link"
        alias.symlink_to(source)
        self.assertEqual(self.owner_call("catalog",directory=str(alias))["event"],"failed")

    def test_cancel_only_by_issuer_and_no_target(self):
        started = threading.Event()
        def block(model, folder, progress, cancel):
            started.set()
            cancel.wait(3)
            raise Cancelled
        store = self.hub.library.store
        store.fetch = block
        req = self.owner_call("install",model=LARGE,method="download",approved=True)
        self.assertTrue(started.wait(2))
        self.assertFalse(self.call(self.guest,"cancel",target=req["id"])["accepted"])
        self.assertTrue(self.owner_call("cancel",target=req["id"])["accepted"])
        store.thread.join(4)
        self.assertIsNone(store.current)
        self.assertFalse(self.engine.paths[LARGE].exists())
        self.assertNotIn(LARGE,self.c.installed)

    def test_scoped_asr_never_opens_paths(self):
        self.assertEqual(self.call(self.guest,"asr",args={"path":"/tmp/host-file"})["code"],"forbidden")
        self.assertEqual(self.call(self.guest,"beginAudio",upload="chunk",bytes=4)["event"],"done")
        self.assertEqual(self.call(self.guest,"appendAudio",upload="chunk",offset=2,data="AAAA")["event"],"failed")
        self.assertEqual(self.call(self.guest,"appendAudio",upload="chunk",offset=0,data="%%%")["event"],"failed")
        self.assertEqual(self.call(self.guest,"asr",args={"upload":"chunk"})["event"],"failed")
        self.call(self.guest,"appendAudio",upload="chunk",offset=0,data=base64.b64encode(b"1234").decode())
        another = self.client(["asr"], "different")
        self.assertEqual(self.call(another,"asr",args={"upload":"chunk"})["event"],"failed")
        self.assertEqual(self.call(self.guest,"asr",args={"upload":"chunk","path":"/tmp/other"})["event"],"failed")
        with self.c.condition:
            queued = self.call(self.guest,"asr",args={"upload":"chunk"})
            self.assertEqual(queued["event"],"queued")
            path = Path(self.c.queue[-1].args["path"])
            self.assertTrue(path.is_relative_to(self.base))
            self.assertEqual(path.read_bytes()[-4:], b"1234")
            self.assertTrue(self.call(self.guest,"cancel",target=queued["id"])["accepted"])
            self.assertFalse(path.exists())

    def test_audio_limits_and_cleanup(self):
        for length in (True, -4, 0, 3, MAX_PCM+2):
            with self.assertRaises(RequestError):
                Upload(self.base,"one",length)
        self.call(self.guest,"beginAudio",upload="a",bytes=MAX_PCM)
        self.assertEqual(self.call(self.guest,"beginAudio",upload="b",bytes=4)["code"],"busy")
        self.assertEqual(self.call(self.guest,"appendAudio",upload="a",offset=0,
                                   data="A"*(CHUNK*4//3+4))["event"],"failed")
        path = self.guest.upload.path
        self.guest.close()
        self.assertFalse(path.exists())

    def test_job_keys_separate_same_label_and_reduced_grant(self):
        with self.c.condition:
            first = self.client(["chat","jobs"], "editor")
            self.assertEqual(self.call(first,"openJobs")["event"],"failed")
            self.call(first,"openJobs",key="1"*64)
            self.assertEqual(self.call(first,"enqueue",kind="chat",args=PROMPT)["code"],"forbidden")
            job = self.call(first,"enqueue",kind="chat",args=PROMPT,approved=True)["job"]
            self.assertNotIn(PROMPT["messages"][0]["content"],str(job))
            first.close()
            second = self.client(["chat","jobs"],"editor")
            self.call(second,"openJobs",key="2"*64)
            self.assertEqual(self.call(second,"jobs")["jobs"],[])
            self.assertEqual(self.call(second,"job",target=job["id"],action="cancel")["code"],"unavailable")
            self.assertEqual(self.call(second,"openJobs",key="1"*64)["code"],"forbidden")
            reduced = self.client(["asr","jobs"], "editor")
            self.call(reduced,"openJobs",key="1"*64)
            self.assertEqual(self.call(reduced,"jobs")["jobs"],[])
            self.assertEqual(self.call(reduced,"job",target=job["id"],action="get")["code"],"forbidden")
            original = self.client(["chat","jobs"], "editor")
            self.call(original,"openJobs",key="1"*64)
            self.assertEqual(self.call(original,"jobs")["jobs"][0]["status"],"paused")
            self.call(original,"job",target=job["id"],action="cancel")
            self.call(original,"job",target=job["id"],action="delete")
            self.assertEqual(self.call(original,"jobs")["jobs"],[])

    def test_live_task_list_excludes_other_sessions_and_inputs(self):
        with self.c.condition:
            item = self.call(self.guest,"chat",args=PROMPT)
            own = self.call(self.guest,"tasks")["tasks"]
            self.assertEqual([j["id"] for j in own],[item["id"]])
            self.assertNotIn("messages",str(own))
            self.assertFalse(self.owner_call("tasks")["tasks"])
            self.assertFalse(self.owner_call("cancel",target=item["id"])["accepted"])
