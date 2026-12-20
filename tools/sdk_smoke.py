# /// script
# requires-python = ">=3.10"
# dependencies = ["openai==2.54.0","openapi-spec-validator==0.7.2"]
# ///
"""Development-only SDK and OpenAPI checks against an isolated instance."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import io
from pathlib import Path
import tempfile
import wave

import httpx
from jsonschema import Draft202012Validator
import openai
from openapi_spec_validator import validate

from routing_smoke import ROOT, CN, Client, check_words, form, install, pcm, remove
from smoke import Bridge
from video_smoke import generate
from micarun.catalog import read_catalog
from micarun.openapi import schema
from micarun.planner import DEFAULT_MODEL
from micarun.routing import FASTMETAL, FASTWAN, SYSTEM, VOX, FISH, WHISPER, api_defaults, available_models


def validate_selections():
    """Check defaults, overrides and removed models even without large test packs."""
    models = read_catalog(ROOT/"resources/catalog.json")
    cases = ([], list(models), [WHISPER], [FASTWAN, FISH, WHISPER], [FASTMETAL, VOX, "whisper-tiny"])
    voices = (VOX, FISH, SYSTEM)
    count = 0
    for installed in cases:
        ids = available_models(models, installed)
        for voice in voices:
            defaults = api_defaults({"api:tts":voice, "api:videoAsr":WHISPER, "api:generate":FASTWAN})
            spec = schema(ids, defaults, 11439)
            validate(spec)

            def accepts(path, **body):
                content = spec["paths"]["/v1/"+path]["post"]["requestBody"]["content"]
                return Draft202012Validator(next(iter(content.values()))["schema"]).is_valid(body)

            if DEFAULT_MODEL in installed:
                question=[dict(role="user",content=[dict(type="input_text",text="Hello")])]
                assert accepts("responses",input=question,store=False,model="auto")
                assert accepts("responses",input="Hi",text={"format":{"type":"json_schema",
                                "name":"sample","schema":{"type":"object"}}})
                assert accepts("embeddings",input=["Hello","你好"],encoding_format="float")
                assert not accepts("responses",input=question,previous_response_id="test")
                assert not accepts("responses",input=question,background=True)
                assert not accepts("responses",input=question,store=True)
                assert not accepts("responses",input=[dict(role="user",content=[
                            dict(type="output_text",text="wrong role")])])
                assert not accepts("embeddings",input=[[1,2]])
                assert not accepts("embeddings",input=["x"]*17)
                assert not accepts("embeddings",input="x",dimensions=100)
                validate_output(spec,"embeddings",dict(model=DEFAULT_MODEL,object="list",
                                data=[dict(index=0,object="embedding",embedding=[.0,1.])],
                                usage=dict(prompt_tokens=2,total_tokens=2)))
                validate_output(spec,"responses",dict(id="resp_1",model=DEFAULT_MODEL,store=False,
                                object="response",status="completed",usage={},output=[
                                    dict(id="msg_1",type="message",role="assistant",status="completed",
                                        content=[dict(type="output_text",annotations=[],logprobs=[],text="Hi")])]))
            for model in (*voices, None):
                active = model or voice
                fields = dict(input="hi")
                if model:
                    fields["model"] = model
                options = [(dict(speed=1.3), active != VOX), (dict(voice="Daniel"), active == SYSTEM),
                           (dict(instructions="calm"), active != SYSTEM), (dict(voice="auto"), True),
                           (dict(lightweight=True), active != SYSTEM), (dict(lightweight=1), False),
                           (dict(response_format="pcm"), True), (dict(stream=True), True),
                           (dict(stream=False,response_format="wav"), True),
                           (dict(stream=True,response_format="pcm"), True),
                           (dict(stream=True,response_format="wav"), False),
                           (dict(stream=False,response_format="pcm"), False),
                           (dict(stream=1), False), (dict(response_format="mp3"), False)]
                for params, valid in options:
                    assert accepts("audio/speech", **fields, **params) == (valid and active in ids["tts"])
                    count += 1
            assert accepts("videos/analysis", file="MOV", audio=False)
            assert accepts("videos/analysis", file="MOV") == (WHISPER in installed)
            for name in ids["asr"]:
                assert accepts("videos/analysis", file="MOV", audio_model=name)
            if FASTWAN in installed:
                assert accepts("videos/generations", prompt="lake")
                assert not accepts("videos/generations", prompt="lake", adaptive=True)
    print("PASS", len(cases)*len(voices), "OpenAPI 3.1 documents and", count, "speech options", flush=True)


def validate_output(spec, path, response):
    op = "get" if path == "models" else "post"
    ok = spec["paths"]["/v1/" + path][op]["responses"]["200"]
    Draft202012Validator(ok["content"]["application/json"]["schema"]).validate(response)


def queued_switch(c, model, *, full=False):
    """Switch defaults while one request is running and another is queued."""
    c.defaults(tts=model)
    def two_tts(event):
        tasks = [job for job in event.get("tasks", []) if job["kind"] == "tts" and job["model"] == model]
        return len(tasks) == 2 and sum(job["running"] for job in tasks) == 1
    with ThreadPoolExecutor(max_workers=3) as pool:
        # Hold both jobs across a change of default, but avoid relying on two
        # full Fish renders fitting inside the third job's 60 s queue budget.
        # The WAV/PCM and transcription checks still use the full sentence.
        prompt = CN if full else "今天天气好。"
        durations, following = [{}, {}], {}
        pending = [pool.submit(c.request, "audio/speech", {"input": prompt}, expected=model, timing=d)
                   for d in durations]
        c.b.wait(two_tts, timeout=45)
        c.defaults(tts=SYSTEM)
        third = pool.submit(c.request, "audio/speech", {"input": CN}, expected=SYSTEM, timing=following)
        for future in pending:
            assert pcm(future.result())["sampleRate"] == (48000 if model == VOX else 44100)
        assert max(d["queueMs"] for d in durations) > 0
        assert pcm(third.result())["sampleRate"] == 24000
    assert c.request("models")["defaults"]["tts"] == SYSTEM
    print("PASS active and queued speech retained", model, "next request used", SYSTEM,
          "queue ms", sorted(d["queueMs"] for d in durations), following["queueMs"], flush=True)


def verify(c, home, wait_memory=0, full_queue=False):
    # Never forward the disposable key or test media to a proxy or a cloud endpoint.
    with openai.OpenAI(base_url=f"http://127.0.0.1:{c.port}/v1", api_key=c.key, max_retries=0,
                       http_client=httpx.Client(trust_env=False, follow_redirects=False), timeout=360) as sdk:
        c.b.send("settings", idle=0)
        spec = c.request("openapi.json")
        validate(spec)
        registry = c.request("models")
        validate_output(spec, "models", registry)
        ids = {m["id"] for m in registry["data"]}
        assert ids == {row.id for row in sdk.models.list().data}
        args = dict(model="qwen3-06-4bit", messages=[{"role":"user", "content":"中国的首都是哪里？"}],
                    max_tokens=24, temperature=0)
        plain = sdk.chat.completions.create(**args)
        assert plain.model == args["model"] and plain.choices[0].message.content
        validate_output(spec, "chat/completions", plain.model_dump(exclude_unset=True))
        with sdk.chat.completions.create(**args, stream=True, stream_options={"include_usage":True}) as stream:
            chunks = list(stream)
        assert all(row.model == args["model"] for row in chunks)
        assert chunks[-1].usage.total_tokens == plain.usage.total_tokens
        print("PASS Python SDK", openai.__version__, "discovery, chat and streaming", flush=True)
        for name, rate in ((SYSTEM, 24000), (VOX, 48000), (FISH, 44100)):
            if name not in ids:
                continue
            c.wait_memory(name, wait_memory)
            with sdk.audio.speech.with_streaming_response.create(
                    model=name, input=CN, voice="auto", response_format="wav") as out:
                assert out.headers["X-MicaRun-Model"] == name
                assert out.headers["Server-Timing"].startswith("queue;dur=")
                wav = out.read()
            assert pcm(wav)["sampleRate"] == rate
            c.wait_memory(name, wait_memory)
            with sdk.audio.speech.with_streaming_response.create(
                    model=name, input=CN, voice="auto", response_format="pcm") as out:
                assert out.headers["X-MicaRun-Model"] == name
                assert out.headers["X-MicaRun-Sample-Rate"] == str(rate)
                assert out.headers["Content-Type"] == "audio/pcm"
                chunks = list(out.iter_bytes())
                raw = b"".join(chunks)
                assert len(chunks)>1 and raw[:4] != b"RIFF" and len(raw)%2 == 0 and len(raw)>rate
                print("PASS SDK streaming PCM", name, rate, len(chunks), flush=True)
            if name != SYSTEM:
                with wave.open(io.BytesIO(wav),"rb") as file:
                    assert raw == file.readframes(file.getnframes())
                c.wait_memory(name, wait_memory)
                with sdk.audio.speech.with_streaming_response.create(
                        model=name, input=CN, voice="auto", response_format="pcm",
                        extra_body={"lightweight":True}) as out:
                    assert out.headers["X-MicaRun-Sample-Rate"] == str(rate)
                    light = b"".join(out.iter_bytes())
                    assert len(light)>rate and len(light)%2==0 and raw!=light
                print("PASS matching WAV and live samples, optional lightweight PCM", name, flush=True)
            response = sdk.audio.transcriptions.create(model=WHISPER, file=("test.wav",wav,"audio/wav"),
                                                        language="zh", response_format="json")
            assert response.text and response.model == WHISPER
            check_words(response.text, "zh")
            validate_output(spec, "audio/transcriptions", response.model_dump(exclude_unset=True))
            print("PASS SDK speech to transcription", name, response.text, flush=True)
            if name == FISH:
                c.wait_memory(name, wait_memory)
                with sdk.audio.speech.with_streaming_response.create(
                        model=name, input=CN, voice="auto", speed=1.25, response_format="wav") as out:
                    faster = pcm(out.read())
                ratio = pcm(wav)["duration"] / faster["duration"]
                assert faster["sampleRate"] == rate and abs(ratio-1.25) < .01, ratio
                print("PASS Fish speed, measured duration ratio", round(ratio,3), flush=True)
            if name != SYSTEM:
                c.wait_memory(name, wait_memory)
                queued_switch(c, name, full=full_queue)
        movie = (home/"演示 01.mov").read_bytes()
        for audio in ("false", "true"):
            result = c.request("videos/analysis", form(file=movie, audio=audio))
            validate_output(spec, "videos/analysis", result)
        print("PASS OpenAPI 3.1 and JSON responses", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", type=Path, default=ROOT/"dist/full/MicaRun.app")
    parser.add_argument("--pack", type=Path, action="append", default=[])
    parser.add_argument("--wait-memory", type=int, default=0,
                        help="Seconds to wait for normal pressure before each MLX speech test")
    parser.add_argument("--full-queue", action="store_true",
                        help="Stress the 60 s queue deadline with two full sentences before switching")
    args = parser.parse_args()
    validate_selections()
    engine = args.app.resolve()/"Contents/Resources/engine"
    with tempfile.TemporaryDirectory(prefix="MicaRun SDK ") as tmp:
        home = Path(tmp)
        generate(home)
        b = Bridge(engine/"python/bin/python3.13", engine, home)
        try:
            client = Client(b)
            for pack in args.pack:
                install(client, pack)
            verify(client, home, args.wait_memory, args.full_queue)
            for pack in args.pack:
                remove(client, pack)
            assert not client.snapshot()["workers"]
        finally:
            b.close()
