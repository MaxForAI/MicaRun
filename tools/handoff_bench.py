"""Compare an interruptible desktop generation with serial API work on the same Mac."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import statistics
import tempfile
from threading import Event
import time

from smoke import Bridge, check_pid_gone

TEXTS = {
    "zh": ("请写出一个包含1000个中国城市名称的清单，使用序号。", "请用中文打个招呼。"),
    "en": ("Write a numbered list from one to a hundred, one number followed by its name per line.",
           "Say hello to me in English."),
}


def elapsed(start):
    return round(1000 * (time.monotonic() - start), 2)


def streamed(api, prompt, tokens, first=None):
    with closing(HTTPConnection("127.0.0.1", api["port"], timeout=120)) as con:
        body = dict(model="auto", messages=[dict(role="user", content=prompt)], temperature=0,
                    stream=True, max_tokens=tokens, stream_options={"include_usage": True})
        start = time.monotonic()
        con.request("POST", "/v1/chat/completions", json.dumps(body).encode(),
                    {"Content-Type": "application/json", "Authorization": "Bearer " + api["key"]})
        resp = con.getresponse()
        assert resp.status == 200, resp.status
        out = {"timing": resp.getheader("Server-Timing"), "model": resp.getheader("X-MicaRun-Model")}
        for line in resp:
            if not line.startswith(b"data:"):
                continue
            if line.strip().endswith(b"[DONE]"):
                out["done"] = True
                continue
            packet = json.loads(line[5:])
            if packet.get("choices") and packet["choices"][0].get("delta", {}).get("content"):
                out.setdefault("firstMs", elapsed(start))
                if first:
                    first.set()
            if packet.get("usage"):
                out["tokens"] = packet["usage"]["completion_tokens"]
        assert out.get("done") and "firstMs" in out and out.get("tokens")
        return dict(out, totalMs=elapsed(start))


def pair(b, api, uid, mode, long_text, short_text, limit):
    if mode == "serial":
        with ThreadPoolExecutor(max_workers=1) as pool:
            flag = Event()
            long = pool.submit(streamed, api, long_text, limit, flag)
            assert flag.wait(timeout=30)
            time.sleep(.080)
            assert not long.done()
            short = streamed(api, short_text, 16)
            result = long.result()
            assert result["tokens"] == limit
            return dict(longMs=result["totalMs"], firstMs=short["firstMs"], shortMs=short["totalMs"])
    start = time.monotonic()
    b.submit(uid, messages=[dict(role="user", content=long_text)], model="auto", temperature=0, maxTokens=limit)
    b.wait(lambda e: e.get("id") == uid and e["event"] == "delta")
    pid = b.state()["workers"]["chat"]
    b.send("background", id=uid)
    time.sleep(.080)
    short = streamed(api, short_text, 16)
    result = b.done(uid)
    total = elapsed(start)
    states = b.state(tasks=[])
    pieces = "".join(e["text"] for e in b.events if e.get("id") == uid and e["event"] == "delta")
    points = [e["cursor"] for e in b.events if e.get("id") == uid and e.get("deferred")]
    assert result["tokens"] == limit and result["text"] == pieces and result["resumed"] == 1
    assert len(points) == 1 and 0 < points[0] < limit
    return dict(longMs=total, firstMs=short["firstMs"], shortMs=short["totalMs"], cursor=points[0],
                workerChanged=pid != states["workers"].get("chat"), streamOK=True, pressure=states["pressure"])


def durable_pair(b, api, client, long_text, short_text, limit):
    """An explicit background API job can yield to a normal HTTP request."""
    start = time.monotonic()
    jid = client.submit(dict(kind="chat",request=dict(model="auto",temperature=0,max_tokens=limit,
                          messages=[dict(role="user",content=long_text)])))
    event_start=len(b.events)
    before=client.wait(jid,goal=5)
    assert before["status"]=="running" and 0<before["cursor"]<limit, before
    pid=b.state()["workers"]["chat"]
    short=streamed(api,short_text,16)
    def job_event(e):
        if e["event"]=="apiJobs":
            return next((r for r in e["items"] if r["id"]==jid[1:]),{})
        return {}
    b.wait(lambda e:job_event(e).get("status") in ("completed","cancelled","failed"))
    total=elapsed(start)
    attempts=[job_event(e) for e in b.events[event_start:] if job_event(e).get("attempt")]
    result=client.result(jid)
    state=b.state(tasks=[])
    assert result["model"]==short["model"]==before["model"]
    assert attempts and all(item["attempt"]==1 for item in attempts)
    assert result["choices"][0]["message"]["content"] and result["usage"]["completion_tokens"]==limit
    assert any(e["event"]=="handoff" and e["cursor"]==attempts[0]["cursor"] for e in state["changes"])
    assert client("DELETE",jid)["deleted"]
    return dict(longMs=total,firstMs=short["firstMs"],shortMs=short["totalMs"],
                cursor=attempts[0]["cursor"],workerChanged=pid!=state["workers"].get("chat"),
                completedTokens=limit,deleted=True,pressure=state["pressure"])


def pressure_check(b, lang):
    uid = "pressure-" + lang
    b.submit(uid, messages=[dict(role="user", content=TEXTS[lang][0])], model="auto",
             temperature=0, maxTokens=300)
    b.wait(lambda e: e.get("id") == uid and e["event"] == "delta")
    pid = b.state()["workers"]["chat"]
    b.send("pressure", level="critical")
    point = b.wait(lambda e: e.get("id") == uid and e.get("deferred"))["cursor"]
    def body():
        return "".join(e["text"] for e in b.events if e.get("id") == uid and e["event"] == "delta")
    prefix = body()
    b.state(pressure="critical", workers={})
    check_pid_gone(pid)
    b.send("pressure", level="normal")
    result = b.done(uid)
    # maxTokens is a ceiling. Greedy decoding after a fresh prefill can stop
    # sooner. Require actual new output, the exact prefix and a valid finish.
    assert result["cold"] and result["resumed"] == 1 and 0 < point < result["tokens"] <= 300
    assert result["finish"] == ("length" if result["tokens"] == 300 else "stop")
    assert prefix and body() == result["text"] and body().startswith(prefix) and len(body()) > len(prefix)
    assert b.state(tasks=[])["workers"]["chat"] != pid
    return dict(cursor=point, tokens=result["tokens"], finish=result["finish"],
                workerExited=True, streamOK=True, suffixChars=len(body())-len(prefix))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--engine", type=Path, default=Path("dist/full/MicaRun.app/Contents/Resources/engine"))
    p.add_argument("--rounds", type=int, default=10)
    p.add_argument("--jobs",action="store_true",help="Also interrupt a submitted /v1/jobs task each round")
    p.add_argument("--tokens", type=int, default=512)
    p.add_argument("--output", type=Path, default=Path(".build/handoffs.json"))
    args = p.parse_args()
    root = args.engine.resolve()
    rows = []
    with tempfile.TemporaryDirectory(prefix="MicaRun-Handoff-") as tmp, closing(
            Bridge(root/"python/bin/python3.13", root, Path(tmp))) as b:
        state = b.state()
        report = dict(environment={k:state[k] for k in ("chip","total","cap","installed","pressure")}, rows=rows)
        from jobs_smoke import Client
        client=Client(b)
        api=dict(port=client.port,key=client.key)
        for texts in TEXTS.values():
            streamed(api, texts[1], 16)
        for i in range(args.rounds):
            for lang in (("zh","en") if i % 2 == 0 else ("en","zh")):
                alone = streamed(api, TEXTS[lang][1], 16)["firstMs"]
                for mode in (("serial","desktop") if i % 2 == 0 else ("desktop","serial")):
                    sample = pair(b, api, lang+"-"+str(i), mode, *TEXTS[lang], args.tokens)
                    rows.append(dict(lang=lang, trial=i+1, mode=mode, soloMs=alone, **sample))
                    print(rows[-1], flush=True)
                    args.output.write_text(json.dumps(report, indent=2))
                if args.jobs:
                    sample=durable_pair(b,api,client,*TEXTS[lang],args.tokens)
                    rows.append(dict(lang=lang,trial=i+1,mode="job",soloMs=alone,**sample))
                    print(rows[-1],flush=True)
                    args.output.write_text(json.dumps(report,indent=2))
        report["criticalExitAndResume"] = {k: pressure_check(b, k) for k in TEXTS}
        args.output.write_text(json.dumps(report, indent=2))
    for lang in TEXTS:
        for mode in (("desktop","serial","job") if args.jobs else ("desktop","serial")):
            subset = [r for r in rows if r["lang"] == lang and r["mode"] == mode]
            print(lang, mode, {k:statistics.median(r[k] for r in subset) for k in ("soloMs","firstMs","longMs")})
    assert not any(r.get("workerChanged") for r in rows), "unexpected reload"


if __name__ == "__main__":
    main()
