"""Voice permissions use opaque IDs and are independent of API model defaults."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_core import MODELS, RunError
from micarun.voices import Voices
from micarun.api_inputs import Problem, speech_request, voices_filter
from micarun.routing import available_models, api_defaults, SYSTEM, KOKORO, FISH, VOX, QWEN_TTS, QWEN_VOICES
from micarun.openapi import schema


class VoiceLibrary(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.v = Voices(self.folder)

    def create(self, *, shared=False, model=SYSTEM, **args):
        return self.v.update(dict(action="create", name="播客", shared=shared,
                                  params=dict(model=model, **args)))["selected"]

    def error(self, code, voice, installed=(), **extra):
        data = dict(input="hello", voice=voice, **extra)
        with self.assertRaises(Problem) as caught:
            speech_request(json.dumps(data).encode(), SYSTEM, self.v, installed)
        self.assertEqual(caught.exception.code, code)

    def test_system_voice_auto_uses_available_languages(self):
        self.assertEqual(self.v.automatic_system_voice("今天见。"), "auto")
        self.assertEqual(self.v.automatic_system_voice("Hello."), "auto")
        with self.assertRaises(RunError):
            self.v.automatic_system_voice("こんにちは。")
        for language, name in (("ja-JP", "Flo"), ("ja-JP", "Kyoko"), ("ko-KR", "Yuna")):
            key = "apple:" + name
            self.v.system[key] = dict(language=language, name=name, quality=1, voice=key)
        self.assertEqual(self.v.automatic_system_voice("今日は晴れです。"), "apple:Kyoko")
        self.assertEqual(self.v.automatic_system_voice("안녕하세요. 오늘 날씨는?"), "apple:Yuna")
        self.assertEqual(self.v.automatic_system_voice("今日は晴れ。 한국어로 답하세요."), "apple:Yuna")
        self.v.system["apple:Flo"]["quality"] = 2
        self.assertEqual(self.v.automatic_system_voice("こんにちは"), "apple:Flo")

    def test_private_by_default_and_no_manuscript(self):
        key = self.create(text="sensitive manuscript", voice="Tingting", rate=166)
        self.assertRegex(key, r"^preset_[0-9a-f]{16}$")
        self.assertNotIn("manuscript", self.v.path.read_text())
        self.assertEqual(self.v.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.v.public([]), [])
        self.error(404, key)
        self.v.update(dict(action="share", preset=key, shared=True))
        self.v.update(dict(action="rename", preset=key, name="人声"))
        self.v = Voices(self.folder)
        self.assertEqual(self.v.selected, key)
        self.assertEqual(self.v.public([]), [dict(id=key, model=SYSTEM, name="人声", available=True)])
        body = json.dumps(dict(input="hello", voice=key, response_format="pcm")).encode()
        params = speech_request(body, FISH, self.v)
        self.assertEqual((params["voice"], params["rate"], params["model"], params["stream"]),
                         ("Tingting", 166, SYSTEM, True))
        self.error(400, key, model=FISH)
        for extra in [dict(speed=1), dict(lightweight=False), dict(instructions="")]:
            self.error(400, key, **extra)
        self.v.update(dict(action="share", preset=key, shared=False))
        self.error(404, key)
        self.v.update(dict(action="remove", preset=key))
        self.assertFalse(Voices(self.folder).selected)
        self.error(404, key)

    def test_missing_model_and_filters(self):
        key = self.create(model=KOKORO, shared=True, voice="zf_xiaobei")
        self.create(model=VOX, shared=True, instructions="soft", lightweight=True)
        self.assertFalse(self.v.public([], KOKORO)[0]["available"])
        self.error(409, key)
        self.assertEqual(self.v.public([KOKORO], KOKORO)[0]["id"], key)
        self.assertNotIn("soft", str(self.v.public([VOX])))
        self.assertEqual(self.v.resolve(key, [KOKORO])["voice"], "zf_xiaobei")
        self.assertEqual(voices_filter(b"model=kokoro-82m"), KOKORO)
        for query in [b"model=../x", b"name=x", b"model=a&model=b", b"model=\xff"]:
            with self.assertRaises(Problem):
                voices_filter(query)

    def test_apple_requires_authorization_and_presence(self):
        voice = "apple:com.apple.voice.mock"
        self.error(400, voice)
        with self.assertRaises(RunError):
            self.create(voice=voice)
        self.v.system = {voice: {"voice":voice}}
        key = self.create(voice=voice, shared=True)
        self.assertEqual(self.v.resolve(key, [])["voice"], voice)
        self.v.system = {}
        self.error(409, key)

    def test_style_voices_do_not_leak_or_mutate(self):
        for model, speed in [(VOX,190),(FISH,215)]:
            key = self.create(model=model, shared=True, rate=speed,
                              instructions="private voice style", lightweight=True)
            library = Voices(self.folder)
            self.assertNotIn("private voice style", str(library.public([model])))
            data = json.dumps(dict(input="test",voice=key,response_format="pcm")).encode()
            speech = speech_request(data, SYSTEM, library, [model])
            self.assertEqual((speech["model"], speech["instructions"], speech["lightweight"],
                              speech["rate"], speech["stream"]),
                             (model, "private voice style", True, speed, True))
            self.error(409, key, [])
            self.error(400, key, [model], instructions="override")

    def test_custom_voice_limits_and_availability(self):
        self.assertEqual(len(QWEN_VOICES), 9)
        for v in QWEN_VOICES:
            data = json.dumps(dict(voice=v,input="你好",model=QWEN_TTS)).encode()
            self.assertEqual(speech_request(data)["voice"], v)
        for invalid in [dict(speed=1.2),dict(instructions="soft"),dict(lightweight=True)]:
            self.error(400,"vivian",model=QWEN_TTS,**invalid)
        self.error(400, "af_heart", model=QWEN_TTS)
        self.error(400, "vivian", model=KOKORO)
        key = self.create(model=QWEN_TTS, voice="eric", shared=True)
        self.error(409, key)
        self.assertEqual(self.v.resolve(key, [QWEN_TTS])["voice"], "eric")
        self.assertEqual(voices_filter(("model="+QWEN_TTS).encode()), QWEN_TTS)
        self.error(400, key, [QWEN_TTS], model=SYSTEM)
        ids = available_models(MODELS,[QWEN_TTS])
        doc = schema(ids, api_defaults({}), 9999, shared=True)
        self.assertIn("vivian", json.dumps(doc["paths"]["/v1/audio/speech"]))

    def test_schema_with_missing_default(self):
        ids = available_models(MODELS, [])
        paths = schema(ids, api_defaults({"api:tts":FISH}), 9999, shared=True)["paths"]
        speech = paths["/v1/audio/speech"]["post"]["requestBody"]["content"]["application/json"]["schema"]
        self.assertEqual(speech["required"], ["input"])
        self.assertEqual([item["required"] for item in speech["anyOf"]], [["model"], ["voice"]])
        self.assertIn("/v1/audio/voices", paths)

    def test_avoid_corrupting_or_replacing_user_files(self):
        for bad in ({"action":"create","name":"x"},
                    {"action":"create","params":{},"name":"\ud800"},
                    {"action":"share","preset":[],"shared":True}):
            with self.assertRaises(RunError):
                self.v.update(bad)
        self.v.path.write_text("broken")
        damaged = Voices(self.folder)
        with self.assertRaises(RunError):
            damaged.update(dict(action="create", params={}, name="x"))
        self.assertEqual(self.v.path.read_text(), "broken")
        self.v.path.unlink()
        self.v.path.symlink_to(self.folder / "missing")
        with self.assertRaises(RunError):
            self.create()

    def test_no_permission_change_on_failed_write(self):
        key = self.create()
        with patch.object(Path, "replace", side_effect=OSError("simulated")):
            with self.assertRaises(OSError):
                self.v.update(dict(action="share", preset=key, shared=True))
        self.assertIsNone(self.v.resolve(key, []))
        self.assertEqual(list(self.folder.iterdir()), [self.v.path])
