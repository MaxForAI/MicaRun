"""Regression coverage for UI/API model choice, per-worker cost and immutable tasks."""
import json
from contextlib import nullcontext
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from test_core import MODELS, Machine, Simulation, SimulatedController
from micarun.api_inputs import (Problem, audio_request, chat_request, generation_request,
                                speech_request, video_request)
from micarun.api_server import Handler
from micarun.engines import RunError
from micarun.machine import MIB, GIB
from micarun.motion_spec import charges, fastwan_name
from micarun.openapi import schema
from micarun.planner import Task, plan, validate
from micarun.precision import modes, targets
from micarun.routing import (FASTMETAL, FASTWAN, FISH, VOX, SYSTEM, VISION, VISION_V2,
                             WHISPER, api_defaults, available_models, updated_routes)
from micarun.speech import split_text
from micarun.voice_decode import fish_text
from micarun.store import Store

TINY = "whisper-tiny"
CTYPE = "multipart/form-data; boundary=media-1"


def upload(**fields):
    return b"".join(b'--media-1\r\nContent-Disposition: form-data; name="' + k.encode() +
                    b'"\r\n\r\n' + (v if isinstance(v, bytes) else v.encode()) + b'\r\n'
                    for k,v in fields.items()) + b"--media-1--\r\n"


class Routing(unittest.TestCase):
    def test_final_kv_is_reported_even_after_sse_headers_were_sent(self):
        for stream in (False,True):
            handler=object.__new__(Handler)
            handler.chat_headers={b"kv-bits":16}
            handler.task_id="switch"
            handler.started=False
            handler.begin=Mock()
            handler.finish_stream=Mock()
            handler.event=Mock()
            handler.json=Mock()
            metrics=dict(kvBeforeBits=16,kvBits=8,kvChangeReason="budget",kvChangeToken=5,kvResumeMs=22)
            handler.events=lambda *args:nullcontext([
                dict(event="started",model="test",bits=4,kvBits=16),
                dict(event="stage",resumed=1,kvBits=8),
                dict(event="done",text="ok",tokens=10,promptTokens=4,finish="stop",kvBits=8,
                     diagnostics=metrics)])
            handler.chat({},stream,True)
            payload=(handler.event if stream else handler.json).call_args.args[0]
            self.assertEqual(handler.chat_headers[b"kv-bits"],16 if stream else 8)
            self.assertEqual(payload["micarun"],dict(kvBits=8,diagnostics=metrics))

    def test_independent_preferences(self):
        chosen = updated_routes(MODELS, {}, {"asr": TINY, "api:tts": FISH, "video": VISION_V2,
                                            "videoAsr":WHISPER, "tts":VOX})
        updated = updated_routes(MODELS, chosen, {"tts":SYSTEM, "api:videoAsr": TINY})
        self.assertEqual(chosen["tts"], VOX)
        self.assertEqual(updated["tts"], SYSTEM)
        self.assertEqual(api_defaults(updated)["tts"], FISH)
        self.assertEqual(api_defaults(updated)["videoAsr"], TINY)
        self.assertEqual(api_defaults(updated)["video"], VISION)
        self.assertEqual(api_defaults(updated)["asr"], WHISPER)
        self.assertEqual(updated["videoAsr"], WHISPER)

    def test_reject_invalid_routes(self):
        for prefs in (None, [], {"unknown": "auto"}, {"chat":WHISPER}, {"video":VOX},
                      {"videoAsr":SYSTEM}, {"api:asr":False}, {"api:tts":["other"]},
                      {"tts":"https://remote"}, {"api:secret":"key"}, {"generate":VOX}):
            with self.subTest(prefs=prefs),self.assertRaises(ValueError):
                updated_routes(MODELS, {}, prefs)

    def test_openapi_after_default_is_removed(self):
        ids = available_models(MODELS, [WHISPER, VOX, "qwen3-06-4bit"])
        spec = schema(ids, api_defaults({"api:tts":FISH}), 12345)
        paths = spec["paths"]
        content = paths["/v1/audio/speech"]["post"]["requestBody"]["content"]
        args = content["application/json"]["schema"]
        self.assertIn("model", args["required"])
        self.assertNotIn("default", args["properties"]["model"])
        self.assertNotIn(FISH, json.dumps(spec))
        outputs = {path:op["responses"]["200"]["content"]
                   for path,methods in paths.items() for op in methods.values() if "200" in op["responses"]}
        self.assertIn("202",paths["/v1/jobs"]["post"]["responses"])
        self.assertIn("202",paths["/v1/jobs/audio/transcriptions"]["post"]["responses"])
        self.assertIn("audio/wav",outputs["/v1/jobs/{job_id}/result"])
        fields = outputs["/v1/models"]["application/json"]["schema"]["properties"]
        self.assertIn("videoAsr", fields["defaults"]["properties"])
        self.assertIn("kind", fields["data"]["items"]["properties"])
        video = outputs["/v1/videos/analysis"]["application/json"]["schema"]
        self.assertIn("audio_model",video["properties"])
        self.assertNotIn("audio_model",video["required"])
        self.assertIn("audio/wav", outputs["/v1/audio/speech"])
        self.assertIn("video/mp4", outputs["/v1/videos/generations"])

    def test_schema_exposes_only_ready_models(self):
        ids = available_models(MODELS, [WHISPER, TINY, VOX, "qwen3-06-4bit"])
        self.assertEqual(ids["tts"], [SYSTEM, VOX])
        self.assertEqual(ids["video"], [VISION,VISION_V2])
        self.assertEqual(ids["chat"], ["auto","qwen3-06-4bit"])
        defaults = api_defaults({"api:tts": VOX,"api:videoAsr":TINY})
        spec = schema(ids, defaults, 12345)
        self.assertEqual(spec["servers"][0]["url"],"http://127.0.0.1:12345")
        paths = spec["paths"]
        body = paths["/v1/audio/speech"]["post"]["requestBody"]["content"]
        field = body["application/json"]["schema"]["properties"]["model"]
        self.assertEqual(field["default"], VOX)
        self.assertEqual(field["enum"], [SYSTEM, VOX])
        self.assertFalse(paths["/v1/videos/generations"]["post"]["x-micarun-ready"])
        self.assertNotIn(FISH, json.dumps(spec))
        self.assertEqual(spec["security"],[{"session":[]}])

    def test_default_is_overridden_per_request(self):
        q = b'{"messages":[{"role":"user","content":"hi"}]}'
        self.assertEqual(chat_request(q,"qwen3-06-8bit")[0]["model"],"qwen3-06-8bit")
        self.assertEqual(speech_request(b'{"input":"hi"}', VOX)["model"], VOX)
        args = speech_request(json.dumps({"input":" 你好 ", "instructions":"自然", "model":FISH,
                                         "speed":1.1}).encode(), VOX)
        self.assertEqual((args["model"],args["text"],args["instructions"],args["rate"]),
                         (FISH,"你好","自然",209))
        self.assertEqual(speech_request(b'{"model":"macos-speech","input":"hello"}',FISH)["model"],SYSTEM)
        self.assertEqual(audio_request(CTYPE,upload(file=b'RIFF0000WAVE'), TINY)[3], TINY)
        self.assertEqual(audio_request(CTYPE,upload(file=b'RIFF0000WAVE',model=WHISPER), TINY)[3], WHISPER)

    def test_schema_follows_default_options_and_removed_subtitles(self):
        for installed in ([VOX, FISH, WHISPER, FASTWAN], [VOX, FISH]):
            ids = available_models(MODELS, installed)
            defaults = api_defaults({"api:tts":VOX, "api:videoAsr":TINY})
            paths = schema(ids, defaults, 12345)["paths"]
            def body(path):
                content = paths["/v1/" + path]["post"]["requestBody"]["content"]
                return next(iter(content.values()))["schema"]
            rules = body("audio/speech")["allOf"]
            by_id = {row["if"]["properties"]["model"]["const"]:row for row in rules}
            self.assertNotIn("required",by_id[VOX]["if"])
            self.assertEqual(by_id[VOX]["then"]["properties"]["speed"],{"const":1})
            self.assertEqual(by_id[FISH]["if"]["required"],["model"])
            self.assertNotIn("speed",by_id[FISH]["then"]["properties"])
            alternatives = body("videos/analysis")["anyOf"]
            self.assertEqual(alternatives[0]["properties"]["audio"],{"const":False})
            self.assertEqual({"required":["audio_model"]} in alternatives, WHISPER in installed)
            self.assertEqual("allOf" in body("videos/generations"), FASTWAN in installed)

    def test_no_unsupported_voice_or_file_input(self):
        for extra in ({"model":FISH,"voice":"Tingting"},{"model":VOX,"speed":1.1},
                      {"model":SYSTEM,"instructions":"Happy"},{"model":"invalid"},
                      {"model":VOX,"instructions":"句"*201},{"model":FISH,"ref_audio":"/tmp/secret"},
                      {"model":FISH,"instructions":None},{"input":"hi\0"}):
            with self.subTest(extra=extra),self.assertRaises(Problem):
                speech_request(json.dumps({"input":"hello",**extra}).encode())

    def test_video_api(self):
        clip = b"\0\0\0\0ftypqt  "
        data,args = video_request(CTYPE, upload(file=clip, model=VISION_V2, audio_model=TINY, step="1"))
        self.assertEqual(data,clip)
        self.assertEqual(args,dict(model=VISION_V2, audio=True, audioModel=TINY, step=1))
        for extra in ({"file":"http://localhost"}, {"path":"/tmp/file"}, {"audio":"yes"}, {"step":"0"}):
            with self.assertRaises(Problem):
                video_request(CTYPE, upload(**{"file":clip,**extra}))
        self.assertFalse(generation_request(b'{"prompt":"lake"}',FASTWAN,[FASTWAN])["adaptive"])
        with self.assertRaises(Problem) as error:
            generation_request(b'{"prompt":"lake"}', FASTMETAL, [FASTWAN])
        self.assertEqual(error.exception.code,404)

    def test_fish_places_cues_inline_without_reading_the_instruction_label(self):
        text = "今天[laugh]出去散步。"
        self.assertEqual(fish_text(text,"  "), text)
        self.assertEqual(fish_text(text,"温柔\n自然"), "[温柔 自然]"+text)
        self.assertEqual(fish_text(text,"[pause][calm]"), "[pause][calm]"+text)
        self.assertEqual(fish_text(text,"A calm [clear] voice"), "[A calm （clear） voice]"+text)

    def test_queue_timeout_is_temporary_and_never_switches_model(self):
        machine, engines = Machine(), Simulation()
        machine.reading = "warning"
        controller = SimulatedController(machine, engines, lambda e: None, wait_seconds=.1)
        self.addCleanup(controller.close)
        self.addCleanup(engines.allow.set)
        controller.installed.append(VOX)
        handler = object.__new__(Handler)
        handler.available, handler.task_id, handler.request = {"tts":[VOX]}, "api-voice", object()
        handler.server = SimpleNamespace(lock=threading.Lock(), closing=threading.Event(), jobs=set())
        handler.control = controller
        handler.authorized = handler.server.secret = "current"
        with patch("micarun.api_server.select.select", return_value=([],[],[])), \
                handler.events("tts", {"model":VOX, "text":"test"}) as items:
            with self.assertRaises(Problem) as error:
                list(items)
        self.assertEqual(error.exception.code, 503)
        self.assertIn("排队超时", str(error.exception))
        self.assertFalse(engines.calls)
        self.assertFalse(handler.server.jobs)

    def test_api_rotation_closes_admission_before_enqueue(self):
        handler = object.__new__(Handler)
        handler.available, handler.task_id = {"chat":["test"]}, "cancelled"
        handler.control = Mock(condition=threading.Condition())
        handler.authorized = "previous"
        handler.server = SimpleNamespace(lock=threading.Lock(), closing=threading.Event(), jobs=set(), secret="current")
        with self.assertRaises(Problem) as error:
            with handler.events("chat", {"model":"test"}):
                self.fail("Old key admitted")
        self.assertEqual(error.exception.code, 401)
        handler.control.submit.assert_not_called()

    def test_api_wait_adds_caption_queue_without_counting_reloads(self):
        handler = object.__new__(Handler)
        handler.available, handler.request = {"video":[VISION], "asr":[WHISPER]}, object()
        handler.server = SimpleNamespace(lock=threading.Lock(), closing=threading.Event(), jobs=set())
        handler.control, handler.queue_ms = Mock(condition=threading.Condition()), 0
        handler.authorized = handler.server.secret = "current"
        def submit(job, kind, args, sink, *, account):
            self.assertEqual(account,("http","anonymous"))
            sink(dict(event="started", waitMs=17 if kind == "video" else 14))
            sink(dict(event="stage", resumed=1))
            sink(dict(event="done"))
        handler.control.submit.side_effect = submit
        with patch("micarun.api_server.select.select", return_value=([],[],[])):
            for kind, model in (("video", VISION), ("asr", WHISPER)):
                handler.task_id = kind
                with handler.events(kind, {"model":model}) as items:
                    self.assertEqual(list(items)[-1]["event"], "done")
        self.assertEqual(handler.queue_ms, 31)

    def test_speech_timeout_only_renews_for_a_new_segment(self):
        handler = object.__new__(Handler)
        handler.available, handler.task_id, handler.request = {"tts":[FISH]}, "speech", object()
        handler.server = SimpleNamespace(lock=threading.Lock(), closing=threading.Event(), jobs=set())
        handler.control = Mock(condition=threading.Condition())
        handler.authorized = handler.server.secret = "current"
        for second in (1, 2):
            def submit(job, kind, args, sink, *, account):
                self.assertEqual(account,("http","anonymous"))
                sink(dict(event="stage", current=1))
                sink(dict(event="stage", current=second))
                sink(dict(event="done"))
            handler.control.submit.side_effect = submit
            with patch("micarun.api_server.time.monotonic", side_effect=[0,1000,2000,3000]), \
                    patch("micarun.api_server.select.select", return_value=([],[],[])), \
                    handler.events("tts", {"model":FISH}) as items:
                if second == 1:
                    with self.assertRaises(Problem) as error:
                        list(items)
                    self.assertEqual(error.exception.code, 504)
                else:
                    self.assertEqual(list(items)[-1]["event"], "done")
            self.assertFalse(handler.server.jobs)

    def test_sentence_limits_and_tags(self):
        text = "清晨我们一起出发，后来在山下喝了一杯咖啡。"*36
        parts = split_text(text)
        self.assertGreater(len(parts),1)
        self.assertEqual("".join(parts),text)
        self.assertTrue(all(0 < len(p) <= 120 for p in parts))
        text = "x"*217+"[laugh]"+"hello "*22
        self.assertTrue(any("[laugh]" in part for part in split_text(text)))
        self.assertEqual(split_text("  Just one.  "), ["Just one."])
        self.assertTrue(all(0 < len(p) <= 220 for p in split_text("A"*5000)))


class ModelBudget(unittest.TestCase):
    def decision(self, kind, name, **overrides):
        args = dict(model=name)
        if kind == "generate":
            args["profile"]="quick"
        job = Task("test",kind,args)
        kw = dict(models=MODELS, installed=list(MODELS), preference="balanced", cap=16*GIB,
                  available=16*GIB, pressure="normal", busy={}, warm="", footprints={})
        return plan(job, **{**kw,**overrides})

    def test_speech_charge_by_model(self):
        self.assertEqual(self.decision("tts",SYSTEM).amount,192*MIB)
        for kind,key in (("asr",TINY),("tts",VOX),("tts",FISH)):
            choice=self.decision(kind,key)
            self.assertEqual(choice.model,key)
            self.assertEqual(choice.bits, MODELS[key]["bits"])
            self.assertEqual(choice.amount, MODELS[key]["estimateMiB"]*MIB)
            self.assertEqual(self.decision(kind,key,installed=[WHISPER]).action,"reject")
        self.assertEqual(self.decision("tts",FISH,cap=6*GIB).action,"reject")
        self.assertEqual(self.decision("tts",VOX,available=3*GIB).action,"wait")
        self.assertEqual(self.decision("tts",VOX,pressure="warning").action,"wait")
        self.assertEqual(self.decision("tts",SYSTEM,pressure="warning").action,"run")
        self.assertEqual(self.decision("asr",FISH).action,"reject")
        self.assertEqual(self.decision("tts",TINY).action,"reject")

    def test_fastwan_self_and_cross_attention_stay_distinct(self):
        for old, new in [
            ("attn1.to_q.weight", "to_q.weight"),
            ("attn2.to_q.weight", "attn2.to_q.weight"),
            ("attn1.to_out.0.bias", "to_out.bias"),
            ("attn2.to_out.0.weight", "attn2.to_out.weight"),
            ("ffn.net.0.proj.weight", "ffn.fc_in.weight"),
            ("ffn.net.2.bias", "ffn.fc_out.bias"),
            ("norm2.weight", "self_attn_residual_norm.norm.weight")]:
            self.assertEqual(fastwan_name("blocks.12."+old), "blocks.12."+new)
        self.assertIsNone(fastwan_name("blocks.2.to_gate_compress.weight"))
        self.assertIsNone(fastwan_name("__metadata__"))

    def test_video_independent_cost_and_precision(self):
        self.assertGreater(charges("quick",FASTWAN)[1],charges("quick",FASTMETAL)[1])
        self.assertEqual(self.decision("generate",FASTMETAL,cap=4*GIB).action,"run")
        self.assertEqual(self.decision("generate",FASTWAN,cap=4*GIB).action,"reject")
        self.assertEqual(modes(MODELS[FASTWAN]),("16",))
        self.assertEqual(modes(MODELS[VOX]),("4",))
        self.assertEqual(modes(MODELS[FISH]),("8",))
        self.assertEqual(targets(MODELS[TINY]),(8,5))
        self.assertEqual(targets(MODELS[WHISPER]),(8,5))
        with self.assertRaises(RunError):
            validate("generate",dict(model=FASTWAN, prompt="clip",adaptive=True))

    def test_reserve_tracks_installed_transcription_defaults(self):
        c=SimulatedController(Machine(),Simulation(),lambda e:None)
        self.addCleanup(c.close)
        c.settings({"routes":{"asr":"whisper-small"}})
        self.assertEqual(c.snapshot()["asrReserve"],MODELS[WHISPER]["estimateMiB"]*MIB)
        with c.condition:
            c.installed.append("whisper-small")
        self.assertEqual(c.snapshot()["asrReserve"],MODELS["whisper-small"]["estimateMiB"]*MIB)
        c.settings({"routes":{"api:asr":"whisper-small", "asr":WHISPER}})
        self.assertEqual(c.snapshot()["asrReserve"],MODELS["whisper-small"]["estimateMiB"]*MIB)

    def test_job_capture_and_removal_guard(self):
        engine = Simulation()
        c=SimulatedController(Machine(),engine,lambda e:None)
        self.addCleanup(c.close)
        self.addCleanup(engine.allow.set)
        c.installed.extend([VOX,TINY])
        with c.condition:
            store=Store(c)
            previous=c.settings({"routes":{"tts": VOX,"api:tts":SYSTEM}})
            t=c.submit("s","tts",dict(model=VOX,text="hello"))
            a=c.submit("a","asr",dict(model=TINY,path="/tmp/test.wav"))
            v=c.submit("v","video",dict(model=VISION_V2,audioModel=WHISPER,path="/tmp/test.mov"))
            c.settings({"routes":{"tts": SYSTEM,"videoAsr": TINY}})
            self.assertEqual(previous["routes"]["tts"],VOX)
            self.assertEqual((t.args["model"],a.args["model"],v.args["audioModel"]), (VOX,TINY,WHISPER))
            self.assertTrue(all(store._busy(key) for key in [VOX,TINY,WHISPER]))
            self.assertFalse(store._busy(FISH))
            self.assertEqual(c.settings({"idle":30})["routes"]["tts"],SYSTEM)
            with self.assertRaises(RunError):
                c.settings({"routes":{"tts":WHISPER}})
            self.assertEqual(c.snapshot()["routes"]["tts"],SYSTEM)
