import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from test_core import DEFAULT_MODEL, PROMPT, Machine, Simulation, SimulatedController
from micarun.api_jobs import ApiJobs, JOBS, route, submission
from micarun.api_inputs import Problem,chat_request
from micarun.routing import DEFAULTS,available_models
from micarun.recovery import Recovery


def chat(text="private prompt"):
    return chat_request(json.dumps(dict(model=DEFAULT_MODEL,messages=[dict(role="user",content=text)])).encode())[0]


class ClientJobs(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)
        self.events=[]
        self.start()

    def start(self):
        self.control=SimulatedController(Machine(),Simulation(),self.events.append)
        self.control.engines.temp=self.path
        self.control.voices=None
        self.control.recovery=Recovery(self.path,self.control.engines.models,self.events.append)
        self.control.pressure_hint="critical"  # Keep the work queued until the test submits events.
        self.shelf=ApiJobs(self.control,self.path,self.events.append)

    def tearDown(self):
        self.control.close()

    def submit(self,kind="chat",args=None,*extra):
        row=self.shelf.submit(kind,args or chat(),*extra)
        self.assertEqual(row["status"],"queued")
        return row["id"][4:]

    def test_strict_route_and_body(self):
        self.assertEqual(route(JOBS,b"POST"),(True,False,"","submit"))
        self.assertIsNone(route(JOBS+b"/../models",b"DELETE"))
        base=JOBS+b"/job_"+b"a"*32
        self.assertEqual(route(base+b"/resume",b"POST")[3],"resume")
        with self.assertRaises(Problem):
            route(base+b"/resume",b"GET")
        ids=available_models(self.control.engines.models,self.control.installed)
        for payload in ({"kind":"quantize","request":{}},{"kind":"tts","request":{"stream":True,"input":"x"}},
                        {"kind":"chat","request":{"stream":True,**PROMPT}},
                        {"kind":"asr","request":{"path":"/tmp/x"}}):
            with self.assertRaises(Problem):
                submission(self.control,JOBS,"",json.dumps(payload).encode(),DEFAULTS,ids,self.control.installed)
        self.assertFalse(self.shelf.root.exists())

    def test_plain_http_stateless_durable_opt_in_independent_of_desktop(self):
        self.control.settings({"keepTasks":False})
        self.control.submit("normal","chat",PROMPT,sink=lambda ev:None)
        self.assertFalse(self.shelf.root.exists())
        key=self.submit()
        rec=self.shelf.find(key)
        self.assertEqual(rec.root.stat().st_mode&0o777,0o700)
        self.assertEqual(rec.manifest.stat().st_mode&0o777,0o600)
        self.assertNotIn("private prompt",str(self.shelf.listing()))
        self.assertNotIn("private prompt",str(self.events))
        self.assertFalse(self.control.recovery.pending)
        self.control.close()
        self.start()
        self.assertEqual(self.shelf.find(key).view()["status"],"paused")
        self.assertEqual(self.shelf.action(key,"cancel")["status"],"cancelled")
        self.assertFalse(rec.manifest.exists())
        self.assertTrue(self.shelf.action(key,"delete")["deleted"])
        self.assertFalse(rec.root.exists())

    def test_resource_failure_keeps_only_the_last_saved_boundary_for_retry(self):
        key=self.submit()
        item=self.shelf.find(key)
        job=item.job
        job.prefix=[7,11]
        job.cursor=2
        job.pieces=["ok"]
        item.save(job)
        job.cursor=3
        with self.control.condition:
            self.control.queue.remove(job)
            item.retry_later()
            job.discard()
            item.receive(dict(id=job.id,event="failed",message="local details hidden"))
        paused=item.view()
        self.assertEqual((paused["status"],paused["cursor"],paused["cursor_unit"]),("paused",2,"tokens"))
        self.assertEqual(paused["error"],"retry_available")
        self.assertFalse(self.control.recovery.pending)
        self.assertTrue(item.manifest.exists())
        self.assertNotIn("local details",str(self.events))
        self.control.close()
        self.start()
        retried=self.shelf.action(key,"resume")
        self.assertNotIn("error",retried)
        self.assertEqual(retried["cursor"],2)
        self.assertEqual(self.shelf.action(key,"cancel")["status"],"cancelled")
        self.assertFalse(item.manifest.exists())

    def test_tampered_job_metadata_has_no_visibility_or_authority(self):
        key=self.submit()
        self.control.close()
        item=self.shelf.find(key)
        metadata=json.loads(item.status.read_bytes())
        metadata.update(phase="generate",error="private text")
        item.status.write_text(json.dumps(metadata))
        self.start()
        visible=self.shelf.find(key).view()
        self.assertEqual(visible["error"],"invalid_journal")
        self.assertNotIn("private text",str(visible))
        self.assertTrue(self.shelf.action(key,"delete")["deleted"])

    def test_restore_exact_prefix_and_delete_result(self):
        key=self.submit()
        old=self.shelf.find(key)
        task=old.job
        task.cursor=2
        task.prefix=[42,43]
        task.pieces=["yes"]
        self.control.close()
        self.start()
        self.assertFalse(self.control.queue)
        self.assertEqual(self.shelf.action(key,"resume")["status"],"queued")
        item=self.shelf.find(key)
        job=item.job
        self.assertEqual(job.prefix,[42,43])
        self.assertEqual(job.cursor,2)
        self.assertNotEqual(job.id,task.id)
        self.assertEqual(job.pieces,["yes"])
        with self.assertRaises(Problem):
            self.shelf.action(key,"resume")
        with self.assertRaises(Problem):
            self.shelf.action(key,"delete")
        with self.control.condition:
            self.control.queue.remove(job)
            job.discard()
            item.receive(dict(event="done",id=job.id,finish="stop",text="yes!",model=DEFAULT_MODEL,
                              tokens=3,promptTokens=4))
        self.assertFalse(item.manifest.exists())
        self.control.close()
        self.start()
        file,size,mime=self.shelf.output(key)
        with file:
            data=json.loads(file.read())
            self.assertEqual(mime,"application/json")
            self.assertEqual(data["choices"][0]["message"]["content"],"yes!")
        self.assertNotIn("private prompt",str(data))
        self.assertEqual(self.shelf.action(key,"get")["status"],"completed")
        (item.root/"result.json").write_bytes(b"x"*size)
        with self.assertRaises(Problem):
            self.shelf.output(key)
        self.shelf.action(key,"delete")
        self.assertFalse(item.root.exists())

    def test_cancel_and_retention_never_touch_an_unowned_folder(self):
        key=self.submit()
        folder=self.shelf.find(key).root
        self.assertEqual(self.shelf.action(key,"cancel")["status"],"cancelled")
        self.assertFalse((folder/"task.json").exists())
        foreign=self.shelf.root/("b"*32)
        foreign.mkdir()
        mine=foreign/"keep"
        mine.write_bytes(b"mine")
        with patch("micarun.api_jobs.time.time",return_value=time.time()+8*86400):
            self.assertFalse(self.shelf.listing())
            self.assertFalse(folder.exists())
        self.assertEqual(mine.read_bytes(),b"mine")

    def test_input_ownership_and_integrity(self):
        key=self.submit("asr",dict(model="whisper-base",language="en",path="/input.wav"),(b"sample",".wav"))
        record=self.shelf.find(key)
        media=Path(record.job.args["path"])
        self.assertEqual(media.parent,record.root)
        self.control.close()
        media.write_bytes(b"replaced")
        self.start()
        with self.assertRaises(Problem):
            self.shelf.action(key,"resume")
        self.shelf.action(key,"delete")
        self.assertFalse(media.exists())

    def test_structured_contract_and_no_result_on_invalid_json(self):
        request=chat_request(json.dumps(dict(model=DEFAULT_MODEL,**PROMPT,response_format=dict(type="json_object"))).encode())[0]
        key=self.submit("chat",request)
        self.control.close()
        self.start()
        self.shelf.action(key,"resume")
        record=self.shelf.find(key)
        job=record.job
        self.assertEqual(job.args["contract"],request["contract"])
        with self.control.condition:
            self.control.queue.remove(job)
            job.discard()
            record.receive(dict(event="done",id=job.id,finish="length",text="{",tokens=1,
                                promptTokens=1,model=DEFAULT_MODEL))
        self.assertEqual(record.view()["error"],"schema_mismatch")
        with self.assertRaises(Problem):
            self.shelf.output(key)
