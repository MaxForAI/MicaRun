"""Compare an interruptible desktop generation with serial API work on the same Mac."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, ExitStack
from http.client import HTTPConnection
import json
from pathlib import Path
import plistlib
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
            assert result["tokens"] == limit and result["model"] == short["model"]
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
    assert result["model"] == short["model"]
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


def compare_bundles(previous,current,rounds,tokens,output):
    """Alternate real versions on this Mac. Both controllers remain open but never decode concurrently."""
    from jobs_smoke import Client
    rows=[]
    report=dict(rounds=rounds,tokens=tokens,rows=rows,builds={})
    peers={}
    with ExitStack() as stack:
        for label,root in (("previous",previous),("current",current)):
            info=plistlib.loads((root.parent.parent/"Info.plist").read_bytes())
            catalog=json.loads((root/"catalog.json").read_bytes())
            bundled=[r for r in catalog if r.get("bundled") and r["kind"]=="chat"]
            assert len(bundled)==1
            m=bundled[0]
            home=Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="MicaRun-AB-")))
            b=stack.enter_context(closing(Bridge(root/"python/bin/python3.13",root,home)))
            state=b.state()
            assert state["installed"]==[m["id"]]
            identity=dict(chip=state["chip"],total=state["total"],cap=state["cap"],
                          model=m["id"],revision=m["revision"],bits=m["bits"])
            assert identity==report.setdefault("environment",identity)
            report["builds"][label]=dict(version=info["CFBundleShortVersionString"],build=info["CFBundleVersion"])
            c=Client(b)
            api=dict(port=c.port,key=c.key)
            peers[label]=(b,api)
            for texts in TEXTS.values():
                assert streamed(api,texts[1],16)["model"]==m["id"]
        assert report["builds"]["previous"]!=report["builds"]["current"]
        for i in range(rounds):
            for n,lang in enumerate(("en","zh") if i%2 else ("zh","en")):
                order=["previous","current"]
                if ((i//2)+n)%2:
                    order.reverse()
                for label in order:
                    b,api=peers[label]
                    alone=streamed(api,TEXTS[lang][1],16)
                    # Loopback requests can leave pre-launch state events in the
                    # desktop queue. Drain up to a confirmed warm, idle worker.
                    start=b.state(warm=m["id"],tasks=[])
                    worker=start["workers"]["chat"]
                    item=pair(b,api,lang+"-"+str(i),"desktop",*TEXTS[lang],tokens)
                    after=b.state(warm=m["id"],tasks=[])
                    assert (worker!=after["workers"]["chat"])==item["workerChanged"]
                    rows.append(dict(version=label,trial=i+1,lang=lang,soloMs=alone["firstMs"],
                                     startPressure=start["pressure"],**item))
                    print(rows[-1],flush=True)
                    output.write_text(json.dumps(report,indent=2)+"\n")
    for lang in TEXTS:
        for label in peers:
            block=[r for r in rows if r["lang"]==lang and r["version"]==label]
            print(lang,label,"reloads",sum(r["workerChanged"] for r in block),
                  {k:statistics.median(r[k] for r in block) for k in ("soloMs","firstMs","longMs")})
    assert not any(r["workerChanged"] for r in rows if r["version"]=="current"
                   and r["startPressure"]==r["pressure"]=="normal"), "unexpected reload"


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--engine", type=Path, default=Path("dist/full/MicaRun.app/Contents/Resources/engine"))
    p.add_argument("--rounds", type=int, default=10)
    p.add_argument("--previous",type=Path,help="Alternate desktop handoffs with this older engine directory")
    p.add_argument("--pack",type=Path,help="Also install this Auto-ready catalog model in the test library")
    p.add_argument("--jobs",action="store_true",help="Also interrupt a submitted /v1/jobs task each round")
    p.add_argument("--tokens", type=int, default=512)
    p.add_argument("--output", type=Path, default=Path(".build/handoffs.json"))
    args = p.parse_args()
    root = args.engine.resolve()
    if args.previous:
        if args.jobs or args.pack or args.rounds<1:
            p.error("Use --previous with positive desktop rounds and only bundled weights")
        return compare_bundles(args.previous.resolve(),root,args.rounds,args.tokens,args.output)
    rows = []
    with tempfile.TemporaryDirectory(prefix="MicaRun-Handoff-") as tmp, closing(
            Bridge(root/"python/bin/python3.13", root, Path(tmp))) as b:
        if args.pack:
            pack=args.pack.resolve(strict=True)
            b.send("importModel",model=pack.name,folder=str(pack))
            installed=b.wait(lambda e:e["event"]=="store" and "result" in e,timeout=180)
            assert installed["result"]=="installed",installed.get("message")
        state = b.state()
        report = dict(environment={k:state[k] for k in ("chip","total","cap","installed","pressure")}, rows=rows)
        from jobs_smoke import Client
        client=Client(b)
        api=dict(port=client.port,key=client.key)
        report.update(tokens=args.tokens,rounds=args.rounds)
        for texts in TEXTS.values():
            warm=streamed(api, texts[1], 16)
            assert warm["model"]==report["environment"].setdefault("model",warm["model"])
            if args.pack:
                assert warm["model"]==pack.name
        for i in range(args.rounds):
            for lang in (("zh","en") if i % 2 == 0 else ("en","zh")):
                warm=streamed(api, TEXTS[lang][1], 16)
                assert warm["model"]==report["environment"]["model"]
                alone=warm["firstMs"]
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
