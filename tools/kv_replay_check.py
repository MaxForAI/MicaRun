"""Offline Apple Silicon check for same-turn KV fallback; run with the staged Python."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time

QWEN="qwen3-06-4bit"
EXPECTED="ac2d97712095a558e31573f62f466a3f9d93990898b0ec79d7c974c1780d524a"
ASK={
    "zh":"请写一篇关于机器人在海边寻找灯塔的长篇故事。至少写五百字，直接开始。",
    "en":"Tell a 500-word story about a robot searching for a lighthouse at sea. Begin immediately."
}
MIB=1024**2


def request(key,lang,bits=0,limit=144,fill=0):
    return dict(model=key,maxTokens=limit,temperature=0,contextWindow=8192,kvBits=bits,
                messages=[dict(role="user",content=" x"*fill+"\n"+ASK[lang])])


class Probe:
    """Change only the isolated controller budget. Keep real workers and model files."""
    def __init__(self,engine,data):
        from micarun import host
        from micarun.recovery import Recovery
        from tokenizers import Tokenizer
        self.tokenizer=Tokenizer.from_file(str(data/"models"/QWEN/"tokenizer.json"))
        self.events=[]
        self.changed=threading.Event()
        def receive(packet):
            if packet.get("event")!="state":
                self.events.append(packet)
                self.changed.set()
        self.c,_=host.create(engine,data,data,receive,settings={"adaptive":False,"ssdCache":False})
        self.c.recovery=Recovery(data,self.c.engines.models,receive,data)
        self.normal=self.c.cap

    def close(self):
        self.c.close()
        assert not any(self.c.engines.pids().values())

    def wait(self,ident,match,timeout=90,*,allow_failure=False):
        end=time.monotonic()+timeout
        while True:
            self.changed.clear()
            rows=[r for r in self.events if r.get("id")==ident]
            if not allow_failure and any(r["event"] in ("failed","cancelled") for r in rows):
                raise AssertionError(rows[-1])
            if match(rows):
                return rows
            left=end-time.monotonic()
            if left<=0 or any(r["event"]=="done" for r in rows):
                raise TimeoutError((ident,[r["event"] for r in rows[-4:]],self.c.snapshot()["tasks"]))
            self.changed.wait(left)

    def terminal(self,ident,job=None):
        rows=self.wait(ident,lambda rows:any(r["event"]=="done" for r in rows))
        answer=next(r for r in rows if r["event"]=="done")
        stream="".join(r["text"] for r in rows if r["event"] in ("restoring","delta"))
        assert stream and stream==answer["text"],(len(stream),len(answer["text"]))
        if job is not None:
            full=self.tokenizer.decode(job.prefix,skip_special_tokens=False)
            if answer["finish"]=="length":
                full=full.rstrip("\ufffd")
            assert full==stream,(ident,len(full),len(stream))
        return answer

    def control(self,ident,key,example):
        """Replay the exact ceiling from a measured case on a previous build."""
        lang=example["language"]
        job=self.c.submit(ident,"chat",request(key,lang))
        self.wait(ident,lambda rows:job.cursor>=12 and any(r["event"]=="delta" for r in rows))
        with self.c.condition:
            assert job.charge==example["reservedBytes"]+example["kvReservationDelta"]
            assert job.window["context"]==8192 and job.window["kvBits"]==16
            cap=job.charge-example["kvReservationDelta"]//2
            self.c.cap=cap
            self.c.condition.notify_all()
        try:
            rows=self.wait(ident,lambda items:items and items[-1]["event"] in ("failed","cancelled","done"),
                           allow_failure=True)
            end=rows[-1]
            result=dict(engine=example["engine"],language=lang,capBytes=cap,afterTokens=job.cursor,
                        outcome=end["event"],reason=end.get("reason"))
            print("CONTROL",result,flush=True)
            return result
        finally:
            self.c.cap=self.normal

    def steady(self,ident,key,example):
        """Observe the same long prefix and output positions with FP16 KV throughout."""
        self.c.release_idle()
        job=self.c.submit(ident,"chat",request(key,"en",bits=16,fill=2300))
        self.wait(ident,lambda rows:job.cursor>=12)
        with self.c.condition:
            pid=self.c.engines.chat.pid
            before=self.c.machine.footprint(pid)
            start=job.cursor
        self.wait(ident,lambda rows:job.cursor>=example["kvChangeToken"]+48)
        with self.c.condition:
            after=self.c.machine.footprint(pid)
            end=job.cursor
        done=self.terminal(ident,job)
        assert pid==self.c.engines.chat.pid and done["kvBits"]==16 and not job.resumed
        assert done["promptTokens"]==example["promptTokens"] and done["tokens"]==example["outputTokens"]
        row=dict(engine=done["engine"],kvBits=16,promptTokens=done["promptTokens"],beforeToken=start,
                 afterToken=end,beforeFootprint=before,afterFootprint=after,decodedIdsMatch=True)
        print("STEADY",row,flush=True)
        return row

    def begin(self,ident,key,lang,persist=False,warning=False,fill=0):
        args=request(key,lang,limit=784 if warning else 144,fill=2300 if warning else fill)
        if warning:
            args["messages"][0]["content"]+=" Give the story 100 numbered chapters, each at least 100 words."
        job=self.c.submit(ident,"chat",args,persist=persist)
        self.wait(ident,lambda rows:job.cursor>=12 and any(r["event"]=="delta" for r in rows))
        with self.c.condition:
            assert job.window["kvBits"]==16 and job.window["kvReliefBytes"]>0,job.window
            return job,job.charge-job.window["kvReliefBytes"]//2

    def switch(self,ident,key,lang,warning=False,fill=0):
        if fill:
            self.c.release_idle()
        job,cap=self.begin(ident,key,lang,warning=warning,fill=fill)
        with self.c.condition:
            committed=job.prefix.copy()
            original_pid=self.c.engines.chat.pid
            before=self.c.machine.footprint(original_pid)
            start=time.monotonic()
            if warning:
                self.c.pressure_hint="warning"
            else:
                self.c.cap=cap
            self.c.condition.notify_all()
        self.wait(ident,lambda rows:any(r.get("resumed") and r.get("kvBits")==8 for r in rows))
        self.wait(ident,lambda rows:job.cursor>job.kv_change["kvChangeToken"])
        gap=round((time.monotonic()-start)*1000)
        with self.c.condition:
            self.c.cap=self.normal
            self.c.pressure_hint="unknown"
            self.c.condition.notify_all()
        self.wait(ident,lambda rows:job.cursor>=job.kv_change["kvChangeToken"]+48)
        after=self.c.machine.footprint(self.c.engines.chat.pid)
        done=self.terminal(ident,job)
        assert job.prefix[:len(committed)]==committed and len(committed)<len(job.prefix)
        assert done["tokens"] in (len(job.prefix),len(job.prefix)+1)
        entry=check(done,key,lang,"pressure" if warning else "budget",gap)
        entry["keptWeights"]=bool(original_pid and original_pid==self.c.engines.chat.pid)
        entry["retainedTokens"]=done.get("reusedTokens",0)
        entry["promptTokens"]=done["promptTokens"]
        entry["case"]=("oversize" if fill>4000 else "longPrefix") if fill else "warning" if warning else "budget"
        entry["beforeFootprint"]=before
        entry["afterFootprint"]=after
        entry["decodedIdsMatch"]=True
        if fill>4000:
            assert entry["retainedTokens"]==0
        elif key==QWEN and entry["keptWeights"]:
            assert entry["retainedTokens"]==done["promptTokens"]+entry["kvChangeToken"]-1,entry
        return entry

    def layers(self):
        # Independently fix KV and probe the MLX layer policy. The temporary
        # bank is the only place where the manual precision choice is saved.
        self.c.release_idle()
        self.c.settings(dict(adaptive=True,deep=True))
        args=request(QWEN,"en",bits=16,limit=1800,fill=2300)
        args["messages"][0]["content"]+=" Give the story 100 numbered chapters, each at least 100 words."
        ident="weight-auto"
        job=self.c.submit(ident,"chat",args)
        self.wait(ident,lambda rows:job.cursor>=12)
        report=self.c.engines.models[QWEN]["calibration"]
        print("CALIBRATION",report["status"],report["checked"],report.get("savings"),flush=True)
        assert report["status"] in ("calibrated","protected")
        result=dict(model=QWEN,status=report["status"],checked=report["checked"])
        if report["status"]=="calibrated":
            with self.c.condition:
                pid=self.c.engines.chat.pid
                original=job.charge
                self.c.pressure_hint="warning"
                self.c.condition.notify_all()
            self.wait(ident,lambda rows:any(item["level"] for item in job.transitions))
            with self.c.condition:
                low=job.transitions[0]
                reduced=job.charge
                assert low["level"]>0 and low["after"]<low["before"]
                assert original-reduced==report["savings"][low["level"]]//MIB*MIB
                self.c.pressure_hint="normal"
                self.c.condition.notify_all()
            try:
                self.wait(ident,lambda rows:len(job.transitions)>=2 and job.transitions[-1]["level"]==0)
            except TimeoutError:
                print("RESTORE",job.cursor,job.transitions,job.target,job.relaxed_since,
                      time.monotonic(),self.c._read()[2:],self.c.cap,flush=True)
                raise
            assert self.c.engines.chat.pid==pid and job.charge==original
            result.update(drop=low,restore=job.transitions[-1],sourceReservation=original,
                          reducedReservation=reduced,keptWeights=True)
        answer=self.terminal(ident,job)
        assert answer["kvBits"]==16 and not job.resumed
        if report["status"]=="calibrated":
            metrics=answer["diagnostics"]
            assert metrics["mlpRestored"] and metrics["mlpAdjustedLayers"]==len(low["layers"])
            assert metrics["mlpBaseBits"]==low["baseBits"] and metrics["mlpLowBits"]==low["bits"]
            # One request can need both policies. Keep the compressed context
            # during the later weight restore, even after pressure returns to normal.
            args["kvBits"]=0
            combined=self.c.submit("both-auto","chat",args)
            self.wait(combined.id,lambda rows:combined.cursor>=12)
            with self.c.condition:
                original_pid=self.c.engines.chat.pid
                self.c.pressure_hint="warning"
                self.c.condition.notify_all()
            self.wait(combined.id,lambda rows:bool(combined.kv_change) and
                      combined.cursor>combined.kv_change["kvChangeToken"])
            with self.c.condition:
                self.c.pressure_hint="normal"
                self.c.condition.notify_all()
            answer=self.terminal(combined.id,combined)
            details=answer["diagnostics"]
            assert details["mlpRestored"] and details["mlpAdjustedLayers"]>0,details
            assert details["kvBeforeBits"]==16 and details["kvBits"]==8 and details["resumes"]==1,details
            assert original_pid==self.c.engines.chat.pid
            result["combined"]={name:details[name] for name in ("mlpAdjustedLayers","mlpRestored",
                    "kvBeforeBits","kvBits","kvChangeToken","kvChangeReason","kvResumeMs","resumes")}
            result["combined"]["streamMatches"]=True
            result["combined"]["decodedIdsMatch"]=True
        self.c.bank.save(QWEN,"4")
        args["kvBits"]=16
        args["maxTokens"]=784
        task=self.c.submit("weight-fixed","chat",args)
        self.wait(task.id,lambda rows:task.cursor>=8)
        try:
            with self.c.condition:
                start=time.monotonic()
                self.c.pressure_hint="warning"
                self.c.condition.notify_all()
            answer=self.terminal(task.id,task)
            assert time.monotonic()-start>2
            assert not task.transitions and not task.reloads and not task.resumed
            assert answer["bits"]==4 and answer["kvBits"]==16
        finally:
            self.c.pressure_hint="unknown"
        result.update(manualFixed=True,streamMatches=True)
        print("PASS weights",result,flush=True)
        return result

    def http(self):
        """Exercise the packaged HTTP handler on an isolated loopback port."""
        from concurrent.futures import ThreadPoolExecutor
        from http.client import HTTPConnection
        from micarun.api_server import LocalServer,HOST
        server=LocalServer(0,self.c)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        def read(stream):
            conn=HTTPConnection(HOST,server.port,timeout=60)
            try:
                body=dict(model=QWEN,messages=request(QWEN,"zh")["messages"],max_tokens=144,
                          temperature=0,context_window=8192,kv_bits=0,stream=stream)
                if stream:
                    body["stream_options"]=dict(include_usage=True)
                conn.request("POST","/v1/chat/completions",json.dumps(body),
                             {"Authorization":"Bearer "+server.secret,"Content-Type":"application/json"})
                response=conn.getresponse()
                data=response.read()
                assert response.status==200,response.status
                headers=int(response.getheader("X-MicaRun-KV-Bits"))
                if stream:
                    lines=[line[6:] for line in data.splitlines() if line.startswith(b"data: ")]
                    assert lines.pop()==b"[DONE]"
                    packets=[json.loads(line) for line in lines]
                    last=packets.pop()
                    assert not last["choices"] and last["usage"]["completion_tokens"]>12
                    text="".join(packet["choices"][0]["delta"].get("content","") for packet in packets)
                else:
                    last=json.loads(data)
                    text=last["choices"][0]["message"]["content"]
                return headers,last["micarun"],text
            finally:
                conn.close()
        checks=[]
        try:
            with ThreadPoolExecutor(max_workers=1) as executor:
                for stream in (False,True):
                    reply=executor.submit(read,stream)
                    timeout=time.monotonic()+30
                    with self.c.condition:
                        while not reply.done() and time.monotonic()<timeout:
                            job=self.c.busy.get("chat")
                            if job and not job.maintenance and job.cursor>=12:
                                self.c.cap=job.charge-job.window["kvReliefBytes"]//2
                                self.c.condition.notify_all()
                                break
                            self.c.condition.wait(.01)
                    header,meta,body=reply.result(timeout=60)
                    self.c.cap=self.normal
                    d=meta["diagnostics"]
                    assert header==(16 if stream else 8) and meta["kvBits"]==d["kvBits"]==8
                    assert d["kvBeforeBits"]==16 and d["kvChangeReason"]=="budget"
                    assert body==self.tokenizer.decode(job.prefix,skip_special_tokens=False).rstrip("\ufffd")
                    checks.append(dict(stream=stream,headerBits=header,finalBits=meta["kvBits"],
                                       kvResumeMs=d["kvResumeMs"],decodedIdsMatch=True))
        finally:
            self.c.cap=self.normal
            server.stop()
            thread.join(timeout=2)
        print("PASS HTTP",checks,flush=True)
        return checks

    def fresh(self,ident,key,lang,bits=0):
        job=self.c.submit(ident,"chat",request(key,lang,bits=bits,limit=48))
        done=self.terminal(ident,job)
        assert done["kvBits"]==(bits or 16) and "kvBeforeBits" not in done["diagnostics"]
        assert done["context"]==8192 and done["model"]==key


def check(done,key,lang,reason,elapsed):
    d=done["diagnostics"]
    assert done["model"]==key and done["bits"]==4 and d["context"]==8192
    assert (d["kvBeforeBits"],d["kvBits"],d["resumes"])==(16,8,1),d
    assert 0<d["kvChangeToken"]<done["tokens"] and d["kvChangeReason"]==reason,d
    assert d["kvReservationDelta"]>0 and not done.get("reloads") and not done.get("prefixTokens")
    result={k:d[k] for k in ("engine","context","kvBeforeBits","kvBits","kvChangeToken","kvResumeMs",
                             "kvChangeReason","kvReservationDelta","reservedBytes","resumes","sampledPeakBytes")}
    result.update(language=lang,outputTokens=done["tokens"],weightBits=done["bits"],
                  observationMs=elapsed,streamMatches=True)
    print("PASS",result,flush=True)
    return result


def run(args):
    from micarun.native_chat import install
    from micarun.store import Store
    from micarun.recovery import Record
    with args.gguf.open("rb") as f:
        assert hashlib.file_digest(f,"sha256").hexdigest()==EXPECTED
    results=[]
    weights=None
    http=None
    sticky=[]
    comparison=args.control or args.steady
    reference=json.loads(comparison.read_text())["records"] if comparison else []
    with tempfile.TemporaryDirectory(prefix="mica-kv-replay-") as tmp:
        data=Path(tmp)
        shutil.copytree(args.mlx,data/"models"/QWEN)
        p=Probe(args.engine,data)
        try:
            store=Store(p.c)
            store.current={}
            install(store,args.gguf.resolve(),threading.Event())
            gg=next(name for name in p.c.installed if name.startswith("gguf-"))
            assert QWEN in p.c.installed and p.c._asr_budget()==0
            for key in [QWEN,gg] if args.rounds else []:
                if args.steady:
                    engine="mlx" if key==QWEN else "llama.cpp"
                    examples=[v for v in reference if v["case"]=="longPrefix" and v["engine"]==engine]
                    for i in range(args.rounds):
                        results.append(p.steady(f"steady-{key}-{i}",key,examples[i]))
                    continue
                if args.control:
                    engine="mlx" if key==QWEN else "llama.cpp"
                    for i in range(args.rounds):
                        for lang in ASK:
                            record=next(v for v in reference if v["case"]=="budget" and
                                        v["engine"]==engine and v["language"]==lang)
                            results.append(p.control(f"reference-{key}-{lang}-{i}",key,record))
                    continue
                for i in range(args.rounds):
                    for lang in ASK:
                        ident=f"{key}-{lang}-{i}"
                        results.append(p.switch(ident,key,lang))
                        p.fresh("next-"+ident,key,lang)
                if args.warning:
                    results.append(p.switch("warning-"+key,key,"en",warning=True))
                    for i in range(args.rounds):
                        results.append(p.switch(f"long-{key}-{i}",key,"en",fill=2300))
                    if key==QWEN:
                        results.append(p.switch("large-"+key,key,"en",fill=4600))
                for bits in [8,16]:
                    p.fresh("manual-"+key+str(bits),key,"zh",bits)
                ident="restart-"+key
                job,cap=p.begin(ident,key,"zh",persist=True)
                p.c.suspend()
                with p.c.condition:
                    assert p.c.condition.wait_for(lambda:job in p.c.queue,timeout=8)
                    prefix=list(job.prefix)
                p.close()
                p=Probe(args.engine,data)
                record_key,=p.c.recovery.pending
                saved=Record(p.c.recovery,record_key).read()
                assert saved["prefix"]==prefix and saved["kvAuto"] and saved["args"]["kvBits"]==16
                p.c.cap=cap
                start=time.monotonic()
                p.c.recovery.handle(p.c,record_key)
                done=p.terminal(ident)
                assert done["text"].startswith("".join(saved["pieces"]))
                results.append(check(done,key,"zh","resume",round((time.monotonic()-start)*1000)))
                results[-1]["case"]="restart"
                p.c.cap=p.normal
                assert not p.c.recovery.pending
                # Save after the switch, then reopen with a generous ceiling.
                # A previous auto downgrade remains 8-bit until the next turn.
                ident="sticky-"+key
                job,cap=p.begin(ident,key,"zh",persist=True)
                with p.c.condition:
                    p.c.cap=cap
                    p.c.condition.notify_all()
                p.wait(ident,lambda rows:job.kv_change and job.cursor>job.kv_change["kvChangeToken"]+8)
                p.c.suspend()
                with p.c.condition:
                    assert p.c.condition.wait_for(lambda:job in p.c.queue,timeout=8)
                    prefix=list(job.prefix)
                p.close()
                p=Probe(args.engine,data)
                record_key,=p.c.recovery.pending
                saved=Record(p.c.recovery,record_key).read()
                assert saved["prefix"]==prefix and saved["args"]["kvBits"]==8 and "kvAuto" not in saved
                assert saved["kvChange"]==job.kv_change
                p.c.recovery.handle(p.c,record_key)
                done=p.terminal(ident)
                assert done["text"].startswith("".join(saved["pieces"]))
                assert done["kvBits"]==8 and done["diagnostics"]["kvChangeToken"]==job.kv_change["kvChangeToken"]
                assert not p.c.recovery.pending
                p.fresh("fresh-"+key,key,"zh")
                sticky.append(dict(engine=done["engine"],restoredBits=8,nextBits=16,
                                   savedTokens=len(prefix),streamMatches=True))
                print("PASS restart after downgrade",sticky[-1],flush=True)
            if args.http:
                http=p.http()
            if args.layers:
                weights=p.layers()
        finally:
            p.close()
        assert not (data/"kv-cache").exists()
    if args.out:
        data=dict(rounds=args.rounds,records=results,weights=weights,http=http,afterDowngrade=sticky)
        args.out.write_text(json.dumps(data,indent=2)+"\n")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for option in ("--engine","--mlx","--gguf"):
        parser.add_argument(option,type=Path,required=True)
    parser.add_argument("--rounds",type=int,choices=range(0,11),default=3,
                        help="Use zero with --layers or --http to isolate those checks")
    parser.add_argument("--warning",action="store_true")
    parser.add_argument("--layers",action="store_true")
    parser.add_argument("--http",action="store_true")
    controls=parser.add_mutually_exclusive_group()
    controls.add_argument("--control",type=Path,help="Replay short-turn ceilings on a previous build")
    controls.add_argument("--steady",type=Path,help="Repeat the long cases without a change in precision")
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    if (args.control or args.steady) and (args.http or args.layers or args.warning):
        parser.error("Run the comparison separately")
    if args.rounds==0 and not (args.layers or args.http):
        parser.error("Select at least one check")
    args.engine=args.engine.resolve()
    sys.path.insert(0,str(args.engine))
    run(args)
