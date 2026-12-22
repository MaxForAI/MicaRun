"""Check planning versus execution on synthetic inputs using only a bundled text model."""
import json
from pathlib import Path
import queue
import subprocess
import argparse
import tempfile
import time

root = Path(__file__).resolve().parents[1]
from kit_smoke import attach
from kit_shared import close
from kit_smoke import Connection, engine_cmd, prompt

engine = root / "dist/MicaRunKit-Text/engine"
model = "gemma3-270m-dwq"


def starter(directory):
    return next(m for m in json.loads((directory / "catalog.json").read_bytes()) if m["id"] == model)


context = starter(engine)["context"]
texts = {"zh":("今天下雨。",640,"只回复一个字，好。"),"en":("The sky is blue. ",512,"Reply only with OK.")}

def sample(c, key, lang, kind, *, reference=False):
    phrase, count, task = texts[lang]
    repeats = {"short":0,"long":count,"outputLimit":count,"inputLimit":2*count,"greeting":0}[kind]
    if kind=="greeting":
        task = "用中文说一句早上好。" if lang=="zh" else "Say good morning in English."
    req = prompt(phrase*repeats+task, 2048 if kind=="outputLimit" else 16)
    row = dict(id=key, lang=lang, case=kind, maxTokens=req["maxTokens"])
    row["workersBeforePlan"] = c.call("before"+key,"status")["state"]["workers"]
    plan_start = time.monotonic()
    quote = c.call("plan"+key, "plan", kind="chat", args=req)["plan"]
    row["planMs"] = round((time.monotonic()-plan_start)*1000, 2)
    row["plan"] = quote
    overflow = kind in ("outputLimit", "inputLimit")
    assert quote["model"] == model and quote["bits"] == 4, quote
    if not reference:
        assert quote.get("contextChecked"), quote
        assert quote["action"] == ("reject" if overflow else "run"), quote
    row["workersAfterPlan"] = c.call("after"+key,"status")["state"]["workers"]
    t0 = c.send(key,"chat",args=req)
    stages = []
    limit = time.monotonic()+45
    while time.monotonic()<limit:
        try:
            t,event = c.inbox.get(timeout=max(.01,limit-time.monotonic()))
        except queue.Empty:
            break
        if event["event"] == "EOF":
            raise RuntimeError("unexpected EOF")
        if event.get("id") != key:
            continue
        at = round((t-t0)*1000,1)
        if event["event"] == "delta":
            row.setdefault("firstDeltaMs",at)
        elif event["event"] == "stage":
            stages.append(event.get("label"))
        elif event["event"] in ("done","failed","cancelled"):
            row.update({k:event[k] for k in ("event","code","message","model","cold","bits","tokens",
                                           "promptTokens","peakBytes","reusedTokens","waitMs") if k in event})
            row.update(elapsedMs=at,stages=stages)
            row["workersAfterChat"] = c.call("end"+key,"status")["state"]["workers"]
            assert row["event"] == ("failed" if overflow else "done"),row
            if reference and overflow:
                # v0.16 reported the limit in its error message only.
                assert str(context) in row["message"] and "token" in row["message"], row
            if not reference:
                assert row["promptTokens"]==quote["promptTokens"],row
                if overflow:
                    assert row["code"]=="contextLength",row
            return row
    raise RuntimeError("timeout")

def check(data, reference_engine=None):
    reference = reference_engine is not None
    if reference:
        old, new = starter(reference_engine), starter(engine)
        assert all(old[k] == new[k] for k in ("context", "revision", "bits", "files"))
    with subprocess.Popen(engine_cmd(reference_engine or engine,data)+["--shared"],stdin=subprocess.PIPE,stdout=subprocess.PIPE) as child:
        a = Connection(child.stdout,child.stdin)
        sock = None
        try:
            hello = a.wait(None,"ready",20)[1]
            assert hello["shared"] and hello["state"]["workers"] == 0
            if reference:
                assert hello["version"] == "0.16.0"
            sock, b = attach(a.call("new","invite",name="other",scopes=["chat","observe"],ttl=240)["invitation"])
            b.wait(None,"ready",10)
            rows = []
            for lang in ("zh","en"):
                for i in range(3):
                    # Within a pair the guest submits the same message with two distinct output limits.
                    conditions = ["long","outputLimit"]
                    if (i + int(lang=="en")) % 2:
                        conditions.reverse()
                    for condition in conditions:
                        key=lang+str(i)+condition
                        before = sample(a, "pre"+key, lang, "greeting", reference=reference)
                        guest = sample(b, "guest"+key, lang, condition, reference=reference)
                        after = sample(a, "post"+key, lang, "greeting", reference=reference)
                        assert after["firstDeltaMs"] >= 0 and after["model"] == model and after["bits"] == 4
                        assert guest["workersBeforePlan"] == 1
                        if not reference or condition == "long":
                            assert guest["workersAfterChat"] == 1 and after["cold"] is False
                        rows.append({"language":lang,"round":i+1,"condition":condition,
                                     "before":before,"guest":guest,"after":after})
            if not reference:
                for lang in ("zh","en"):
                    over=sample(b,lang+"oversize",lang,"inputLimit")
                    assert over["plan"]["maxOutputTokens"]==0 and over["workersAfterChat"]==1
            close(sock)
            sock = None
            freed = a.call("exitrelease","release")["state"]["workers"]
            return dict(version=hello["version"], model=model, context=context, pairs=rows, workersAfterRelease=freed)
        finally:
            if sock is not None:
                close(sock)
            child.stdin.close()
            child.wait(timeout=15)

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--reference", type=Path, help="Also run the same paired requests on a trusted v0.16.0 text engine")
    opts = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRun-Shared-Context-") as folder:
        if opts.reference:
            baseline = check(Path(folder)/"prior", opts.reference.resolve())
            assert baseline["workersAfterRelease"] == 0
        result = check(Path(folder)/"data")
        assert result["workersAfterRelease"] == 0
        if opts.reference:
            result["reference"] = baseline
    opts.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    print("PASS 12 paired chats and 2 oversized inputs, no cross-client reload, release confirmed")
