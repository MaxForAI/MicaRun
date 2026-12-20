"""Test previously downloaded catalog checkpoints. Use isolated homes, no downloads.

Each fixture directory is named like its pinned upstream MLX repository. All
source files are read-only. Imports are checked through the actual app bridge.
"""
import argparse
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import tempfile

from smoke import Bridge, ask, check_pid_gone
from api_smoke import check_closed

QUESTIONS = {
    "zh": ("你好！请用中文简单介绍一下你能做什么。", r"[\u3400-\u9fff]"),
    "en": ("Hello! In English, briefly describe what you can do.", r"[A-Za-z]{3}"),
}
CHAT = "/v1/chat/completions"


def check_api(b, name, bits):
    b.send("settings", routes={"api:chat":name})
    b.send("api", enabled=True, port=0)
    info = b.wait(lambda e:e["event"]=="api" and e["enabled"])
    port, key = info["port"], info.pop("key")

    def request(route, data=None, status=200):
        headers = {"Authorization":"Bearer " + key, "Content-Type":"application/json"}
        with closing(HTTPConnection("127.0.0.1", port, timeout=90)) as client:
            body = json.dumps(data).encode() if data else None
            client.request("POST" if data else "GET", route, body, headers)
            response = client.getresponse()
            raw = response.read()
            assert response.status == status, (response.status, route, raw[:120])
            if data and status == 200:
                assert response.getheader("X-MicaRun-Initial-Bits") == str(bits)
            if data and data.get("stream"):
                lines = [s[6:] for s in raw.decode().splitlines() if s.startswith("data: ")]
                assert lines.pop() == "[DONE]"
                packets = [json.loads(s) for s in lines]
                assert packets and all(p["model"]==name for p in packets)
                return "".join(p["choices"][0]["delta"].get("content","") for p in packets)
            return json.loads(raw)

    models = request("/v1/models")
    ids = [entry["id"] for entry in models["data"]]
    assert name in ids and models["defaults"]["chat"] == name
    schema = json.dumps(request("/v1/openapi.json"))
    assert name in schema
    args = dict(temperature=0, max_tokens=48, precision="source",
                messages=[dict(role="user",content="Please say hello in English.")])
    missing = next(item for item in ("qwen25-72b-4bit", "qwen25-72b-8bit") if item not in ids)
    assert missing not in schema
    request(CHAT, dict(args, model=missing), 404)
    result = request(CHAT, args)
    text = result["choices"][0]["message"]["content"]
    assert result["model"] == name and text.strip()
    stream = request(CHAT, dict(args, model=name, stream=True))
    assert stream == text, (stream, text)
    # An explicit Auto request must not pick the new manual-only model.
    automatic = request(CHAT, dict(args, model="auto"))["model"]
    assert automatic == "gemma3-270m-dwq"
    assert request("/v1/models")["defaults"]["chat"] == name
    b.send("api", enabled=False)
    b.wait(lambda e:e["event"]=="api" and not e["enabled"])
    check_closed(port)
    return dict(defaultAndExplicit=True, streamMatches=True, missingStatus=404, auto=automatic)


def exercise_precision(session, name):
    """Exercise a real low-bit copy, token replay and pressure changes across bridge exits."""
    long = "Print the integers 1 through 300 in order, separated by commas. Start with 1, 2, 3,"
    report = {}

    def restored(b, kind):
        jobs = b.wait(lambda e:e["event"]=="recovery")["items"]
        assert len(jobs)==1 and jobs[0]["kind"]==kind, jobs
        assert not b.state()["workers"]
        b.send("restoreTask", key=jobs[0]["key"])
        event = b.wait(lambda e:e["event"]=="restoring")
        assert event["cursor"] == jobs[0]["cursor"] > 0
        return event

    with session() as b:
        b.send("settings", deep=True, idle=120)
        ask(b, "stress", long, tokens=600, model=name)
        b.wait(lambda e:e.get("id")=="stress" and e["event"]=="delta")
        b.send("pressure", level="warning")
        b.wait(lambda e:e.get("id")=="stress" and e.get("precision",{}).get("level")==2, timeout=25)
        b.send("pressure", level="normal")
        shifted = b.done("stress")
        assert shifted["text"] == "".join(e["text"] for e in b.events
                                        if e.get("id")=="stress" and e["event"]=="delta")
        report["transitions"] = shifted["transitions"]
        assert report["transitions"]
        assert b.state()["precisionLibrary"][name]["calibration"]["cached"]

        ask(b, "control", long, tokens=360, model=name)
        control = b.done("control")
        ask(b, "replay", long, tokens=360, model=name)
        for _ in range(48):
            b.wait(lambda e:e.get("id")=="replay" and e["event"]=="delta",timeout=10)
    with session() as b:
        ev = restored(b, "chat")
        final = b.done("replay")
        all_text = ev["text"] + "".join(e["text"] for e in b.events
                                       if e.get("id")=="replay" and e["event"]=="delta")
        assert final["model"]==name and final["text"]==all_text and len(all_text)>len(ev["text"])
        report["chat"] = dict(retained=ev["cursor"], final=final["tokens"], streamMatches=True,
                              greedyMatches=all_text==control["text"])
        b.submit("pack", "quantize", model=name, bits=3)
        b.wait(lambda e:e.get("id")=="pack" and e.get("percent",0)>=23)
    with session() as b:
        ev = restored(b, "quantize")
        packed = b.done("pack")
        assert packed["reusedBytes"] > 0
        ask(b, "compact", "Hello! Tell me one short fact about cats.", tokens=48, model=name)
        reply = b.done("compact")
        assert reply["bits"]==3 and reply["model"]==name and reply["text"].strip()
        report["quantize"] = dict(percent=ev["cursor"], bytes=packed["bytes"], bits=reply["bits"],
                                  reusedBytes=packed["reusedBytes"], check=packed["check"])
        b.send("removePrecision", model=name, bits=3)
        b.wait(lambda e:e["event"]=="precisionRemoved")
    print("PASS", name, "precision, restart, 3-bit generation",report["chat"],flush=True)
    return report


def run(engine, home, row, source, exercise=False):
    name, bits = row["id"], row["bits"]
    assert source.is_dir(), source.name

    def session():
        return closing(Bridge(engine/"python/bin/python3.13", engine, home))

    with session() as b:
        before = b.state()
        assert name not in before["installed"]
        mode = str(bits) if row.get("sourceOnly") else "auto"
        if row["sizeB"] <= 0.5:
            b.send("importMLX", folder=str(source))
        else:
            b.send("importModel", model=name, folder=str(source), precision={"mode":mode})
        installed = b.wait(lambda e:e["event"]=="store" and "result" in e, timeout=300)
        assert installed["result"] == "installed" and installed["name"] == name, installed
        b.send("settings", idle=120, routes={"chat":name})
        state = b.state()
        assert name in state["installed"] and state["routes"]["chat"] == name
        samples = []
        for i in range(3):
            for lang, (question, script) in QUESTIONS.items():
                task = f"test-{lang}-{i}"
                ask(b, task, question, tokens=72, model=name)
                reply = b.done(task)
                assert reply["model"] == name and reply["bits"] == bits
                chunks = "".join(e["text"] for e in b.events if e.get("id")==task and e["event"]=="delta")
                assert chunks == reply["text"] and re.search(script, chunks), (name, lang, chunks)
                assert not re.search(r"<(?:end_of_turn|\|im_end\||\|eot_id\||\|channel\|)>", chunks), chunks
                samples.append(dict(language=lang, trial=i+1, cold=reply["cold"], tokens=reply["tokens"],
                                    visibleMs=reply["visibleMs"], tps=reply["tps"], peakBytes=reply["peakBytes"]))
                print(name, lang, i+1, reply["visibleMs"], reply["tps"], repr(chunks[:42]), flush=True)
        loaded = b.state(warm=name)
        inspection = loaded["precisionLibrary"][name]
        assert inspection["inspection"]["architecture"] == row["architecture"]
        pid = loaded["workers"]["chat"]
        b.send("pause")
        b.state(paused=True, workers={})
        check_pid_gone(pid)
        b.send("resume")
        b.state(paused=False)
        api = check_api(b, name, bits)
    recovery = exercise_precision(session, name) if exercise else None
    with session() as reopened:
        saved = reopened.state()
        assert name in saved["installed"] and saved["routes"]["chat"] == saved["routes"]["api:chat"] == name
        assert not saved["workers"]
        reopened.send("removeModel", model=name)
        removed = reopened.wait(lambda e:e["event"]=="store" and "result" in e)
        assert removed["result"]=="removed" and name not in reopened.state()["installed"], removed
        assert (source/"config.json").is_file()
    print("PASS", name, "desktop, pause, API/SSE, relaunch and removal", flush=True)
    return dict(id=name, revision=row["revision"], bits=bits, chip=before["chip"], total=before["total"],
                calibration=(inspection.get("calibration") or {}).get("status"), samples=samples, api=api,
                **({"recovery":recovery} if recovery else {}))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--app", type=Path, default=Path("dist/preview/MicaRun Preview.app"))
    p.add_argument("--fixtures", type=Path, required=True)
    p.add_argument("--output", type=Path)
    p.add_argument("--exercise-precision", metavar="ID", help="Also test 4→3 bit conversion and restart")
    p.add_argument("ids", nargs="+")
    args = p.parse_args()
    engine = args.app.resolve()/"Contents/Resources/engine"
    models = {row["id"]:row for row in json.loads((engine/"catalog.json").read_bytes()) if row.get("upstream")}
    if args.exercise_precision and (args.exercise_precision not in args.ids or
                                    models[args.exercise_precision]["bits"]!=4):
        p.error("--exercise-precision requires a selected 4-bit checkpoint")
    results = []
    for name in args.ids:
        row = models[name]
        source = args.fixtures.resolve()/row["repository"].split("/")[1]
        with tempfile.TemporaryDirectory(prefix="MicaRun catalog ") as tmp:
            results.append(run(engine, Path(tmp), row, source, name==args.exercise_precision))
    if args.output:
        args.output.write_text(json.dumps(results, indent=2)+"\n")


if __name__ == "__main__":
    main()
