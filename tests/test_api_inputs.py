import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))
from micarun.api_inputs import Problem, audio_request, chat_request, speech_request


class Requests(unittest.TestCase):
    def test_chat_matches_desktop(self):
        msg = [{"role":"user", "content":"<b>我</b> & \n \"two\""}]
        args, stream, usage = chat_request(json.dumps(dict(messages=msg, stream=True,
            max_completion_tokens=17, stream_options={"include_usage":True})).encode())
        self.assertEqual(args["messages"], msg)
        self.assertEqual(args["maxTokens"], 17)
        self.assertEqual(args["model"], "auto")
        self.assertTrue(stream and usage)

    def test_invalid_or_unsupported_chat(self):
        base = {"messages":[{"role":"user","content":"hello"}]}
        for edits in ({"n":2}, {"max_tokens":True}, {"messages":[]}, {"tools":[{}]},
                      {"model":"/tmp/file"}, {"messages":[{"role":"tool", "content":"h"}]},
                      {"messages":[{"role":"user","content":[{"type":"image_url","url":"file:///x"}]}]},
                      {"stream":"true"}, {"stream_options":{"include_usage":True}},
                      {"max_tokens":5, "max_completion_tokens":4}, {"temperature":float("nan")}):
            with self.assertRaises(Problem):
                chat_request(json.dumps(dict(base, **edits)).encode())
        for raw in (b"123", b"null", b"\xff", b"{", b"["*20000,
                    b'{"messages":[{"role":"user","content":"\\ud800"}]}'):
            with self.assertRaises(Problem):
                chat_request(raw)

    def test_speech_format_voice_and_speed(self):
        ok = speech_request(b'{"input":" --help ","response_format":"wav","speed":1.1}')
        self.assertEqual(ok, {"text":"--help","rate":209,"voice":"auto",
                              "model":"macos-speech","instructions":"","stream":False,"lightweight":False})
        for name in ("fish-s2-pro-8bit","voxcpm2-4bit"):
            req = dict(input="hi",model=name,lightweight=True,response_format="pcm")
            args = speech_request(json.dumps(req).encode())
            self.assertTrue(args["lightweight"] and args["stream"])
            with self.assertRaises(Problem):
                speech_request(json.dumps(dict(req,lightweight=1)).encode())
        for extra in ({"response_format":"pcm"}, {"stream":True}, {"stream":True,"response_format":"pcm"}):
            self.assertTrue(speech_request(json.dumps(dict(input="hi",**extra)).encode())["stream"])
        for args in ({"input":""}, {"model":"missing"}, {"voice":"-h"}, {"response_format":"mp3"},
                     {"lightweight":True}, {"lightweight":"false"},
                     {"stream":1}, {"stream":"true"}, {"stream":True, "response_format":"wav"},
                     {"stream":False, "response_format":"pcm"},
                     {"speed":False}, {"speed":100}, {"speed":float("inf")}):
            with self.assertRaises(Problem):
                speech_request(json.dumps(dict({"input":"hello"}, **args)).encode())

    def test_binary_multipart_ignores_paths(self):
        audio = b"RIFF0000WAVE\x00\r\n\xff"
        raw = (b'--test\r\nContent-Disposition: form-data; name="file"; filename="../../other.wav"\r\n'
               b'Content-Type: audio/wav\r\n\r\n'+audio+
               b'\r\n--test\r\nContent-Disposition: form-data; name="language"\r\n\r\nzh\r\n--test--\r\n')
        self.assertEqual(audio_request('multipart/form-data; boundary="test"',raw), (audio,".wav","zh","whisper-base"))
        for malformed in (raw[:-6], raw.replace(b"language", b"file"), raw.replace(b"language", b"path"),
                          raw.replace(audio,b"http://example.invalid/"), raw.replace(audio,b""), b""):
            with self.assertRaises(Problem):
                audio_request("multipart/form-data; boundary=test",malformed)

    def test_no_untrusted_boundaries(self):
        for ctype in ("", "text/plain", "multipart/form-data; boundary="+("a"*71),
                      "multipart/form-data; boundary=\n\n", "multipart/form-data; boundary=foo"):
            with self.assertRaises(Problem):
                audio_request(ctype,b"")
