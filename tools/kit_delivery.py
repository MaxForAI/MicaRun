"""Local-only package checks with isolated job keys, optional ASR/TTS/video packs and no GUI."""
import argparse
import base64
from contextlib import closing
import hashlib
from http.client import HTTPConnection
import io
import itertools
import json
from pathlib import Path
import secrets
import statistics
import subprocess
import tempfile
import time
import wave

from check_movie import check as check_movie
from generation_smoke import COAST, MODEL, PROFILES
from kit_bench import launch
from kit_endpoint import http, RUNTIME
from kit_shared import close
from kit_smoke import ROOT, attach, prompt
from routing_smoke import form

SEQ = itertools.count()
KOKORO = "kokoro-82m"


def call(owner, op, **kw):
    return owner.call("check" + str(next(SEQ)), op, **kw)


def ms(start):
    return round(1000 * (time.monotonic() - start), 2)


def isolated(folder, *models):
    folder.mkdir(parents=True)
    (folder/".micarunkit").write_text("MicaRunKit-1\n")
    (folder/"models").mkdir()
    for path in models:
        assert path.is_dir() and not path.is_symlink()
        subprocess.run(["/bin/cp", "-cR", path, folder/"models"/path.name], check=True)


class Client:
    def __init__(self, ep, key):
        self.ep, self.key = ep, key

    def request(self, suffix="", method="GET", body=None, code=200):
        mime = "application/json"
        if isinstance(body, tuple):
            body, mime = body
        elif body is not None:
            body = json.dumps(body).encode()
        headers = {"Authorization":"Bearer " + self.ep["key"], "Content-Type":mime}
        if self.key is not None:
            headers["X-MicaRun-Job-Key"] = self.key
        with closing(HTTPConnection("127.0.0.1", self.ep["port"], timeout=90)) as con:
            con.request(method, "/v1/jobs"+suffix, body, headers)
            r = con.getresponse()
            raw = r.read()
            assert r.status == code, (suffix, r.status, raw[:200])
            if r.getheader("Content-Type") in ("audio/wav","video/mp4"):
                return raw
            assert self.ep["key"].encode() not in raw
            if self.key:
                assert self.key.encode() not in raw
            return json.loads(raw)

    def submit(self, body, suffix=""):
        return "/" + self.request(suffix, "POST", body, 202)["id"]

    def wait(self, path, check=lambda v:v["status"]=="completed", timeout=600):
        start = time.monotonic()
        previous = None
        while True:
            row = self.request(path)
            if check(row):
                return row
            marker = (row["kind"], row["status"], row.get("wait_code"), row.get("attempt"))
            if marker != previous:
                print("Job", *marker, "cursor", row.get("cursor"), flush=True)
                previous = marker
            assert row["status"] not in ("cancelled","failed","completed") and ms(start) < timeout*1000, row
            time.sleep(.2 if row["status"]=="queued" else .025)


def cli_submit(kit, tmp, ep, secret, *args):
    """Drive the shipped CLI with private, temporary credentials. Never pass keys in argv."""
    with tempfile.TemporaryDirectory(dir=tmp) as folder:
        lease, key = Path(folder)/"service.json", Path(folder)/"owner.key"
        lease.write_text(json.dumps(ep))
        key.write_text(secret)
        for path in (lease,key):
            path.chmod(0o600)
        result = subprocess.run([kit/"micactl","--connect",lease,"--job-key",key,
                                 "job","submit",*args,"--approve"],capture_output=True,text=True,timeout=45)
        assert all(value not in result.stdout+result.stderr for value in (secret,ep["key"]))
        assert result.returncode==0, result.stderr[:200]
        return "/"+json.loads(result.stdout)["id"]


def cli_jobs(kit, tmp, clip):
    engine, exe = kit/"engine", kit/"micactl"
    data, keyfile = tmp/"cli-home", tmp/"private.key"
    lease = tmp/"connection.json"

    def run(*args, ok=True):
        p = subprocess.run([exe,*args], text=True, capture_output=True, timeout=40)
        if keyfile.exists():
            assert keyfile.read_text() not in p.stdout + p.stderr
        assert (p.returncode == 0) == ok, (args[:1], p.stderr[:160])
        return p.stdout.strip()

    run("job-key", keyfile)
    run("job-key", keyfile, ok=False)
    assert keyfile.stat().st_mode & 0o777 == 0o600
    secret = keyfile.read_text()

    def invoke(*args, ok=True):
        result = run("--connect", lease, "--job-key", keyfile, "job", *args, ok=ok)
        if ok:
            return json.loads(result) if result != "OK" else result

    with launch(engine, data) as (owner, _, info):
        ep = call(owner, "startAPI", port=0)["endpoint"]
        lease.write_text(json.dumps(ep))
        lease.chmod(0o600)
        a, b = Client(ep, secret), Client(ep, secrets.token_hex(32))
        for bad in (None, "deadbeef", "F"*64):
            Client(ep,bad).request(code=403)
        assert invoke("list")["data"] == []
        plan = json.loads(run("--connect",lease,"plan","chat","--persistent","--input-bytes","27"))
        native = call(owner, "taskPlan", args=dict(kind="chat", persistent=True, inputBytes=27))["plan"]
        assert plan["modelReady"] and plan["action"] == "run" and plan["diskRequiredBytes"] == 256*2**20+27
        assert plan["jobLimitChecked"] and not native["jobLimitChecked"]
        large = json.loads(run("--connect",lease,"plan","video","--persistent","--input-bytes",str(26*2**20)))
        assert large["code"] == "inputTooLarge" and large["inputLimitBytes"] == 25*2**20,large
        assert http(ep,RUNTIME+"/estimate",dict(kind="video",persistent=True))["code"]=="missingModel"
        assert http(ep,RUNTIME+"/estimate",dict(kind="tts",voice="Tingting"))["action"]=="run"
        assert all(plan[k]==native[k] for k in ("action","model","bits","bytes","resumeUnit")), (native,plan)
        assert not call(owner,"status")["state"]["workers"]
        assert http(ep,RUNTIME+"/estimate",{"kind":"generate"})["code"] == "missingModel"
        http(ep,RUNTIME+"/estimate",{"kind":"generate","profile":"typo"},expected=400)
        invoke("submit","chat","hello",ok=False)
        assert invoke("list")["data"]==[]
        first = invoke("submit","chat","Count from 1 to 300. One integer per line.","--approve")
        key = first["id"]
        assert invoke("get",key)["id"]==key
        assert b.request()["data"]==[]
        for suffix, method in (("", "GET"), ("/pause","POST"), ("/cancel","POST"), ("","DELETE"), ("/result","GET")):
            b.request("/"+key+suffix,method,code=404)
        live = a.wait("/"+key,lambda row:row["status"]=="running" and row.get("cursor",0)>=3)
        invoke("pause",key)
        saved = a.wait("/"+key,lambda r:r["status"]=="paused")
        assert saved["cursor"]>=live["cursor"] and saved["cursor_unit"]=="tokens"
        a.request("/"+key+"/result",code=409)
        old = ep
    with launch(engine, data) as (owner, _, _):
        ep = call(owner,"startAPI",port=0)["endpoint"]
        lease.write_text(json.dumps(ep))
        a = Client(ep,secret)
        Client(dict(ep,key=old["key"]),secret).request(code=401)
        assert invoke("list")["data"][0]["status"]=="paused"
        assert not call(owner,"status")["state"]["workers"]
        invoke("resume",key,ok=False)
        invoke("resume",key,"--approve")
        row = a.wait("/"+key)
        result = invoke("result",key)
        assert result["choices"] and row["phase"]=="chat"
        assert row["phase_model"]==result["model"] and row["bits"]==4
        assert not Client(ep,b.key).request()["data"]
        Client(ep,b.key).request("/"+key+"/result",code=404)
        invoke("delete",key,"--approve")
        k = invoke("submit","tts","你好，今天是个好天气。","--approve")["id"]
        a.wait("/"+k)
        wav = tmp/"voice.wav"
        invoke("result",k,ok=False)
        invoke("result",k,"--output",wav)
        invoke("result",k,"--output",wav,ok=False)
        with wave.open(str(wav)) as f:
            samples = f.getnframes()
            assert samples>0 and f.getnchannels()==1
        invoke("delete",k,"--approve")
        k = invoke("submit","video",clip,"--step","1","--approve")["id"]
        a.wait("/"+k)
        frames = invoke("result",k)["frames"]
        assert [v["index"] for v in frames]==list(range(6)), len(frames)
        invoke("delete",k,"--approve")
        k = invoke("submit","tts","这是一个取消测试。"*140,"--approve")["id"]
        invoke("cancel",k)
        a.wait("/"+k,lambda r:r["status"]=="cancelled")
        invoke("delete",k,"--approve")
        assert not invoke("list")["data"] and not any((data/"api-jobs").iterdir())
    return dict(version=info["version"], restart=True, authorization=True, pausedAt=saved["cursor"],
                frames=len(frames), samples=samples, cancelled=True, isolated=True, cleaned=True)


def generation(kit, tmp, pack):
    data = tmp/"video"
    isolated(data, pack)
    secret = secrets.token_hex(32)
    template = dict(kind="generate",request=dict(model=MODEL,profile="quick",seed=42,prompt=COAST))
    engine = kit/"engine"
    start = time.monotonic()
    with launch(engine,data) as (owner, _, _):
        ep = call(owner,"startAPI",port=0)["endpoint"]
        a = Client(ep,secret)
        check = http(ep,RUNTIME+"/estimate",dict(kind="generate",profile="quick",persistent=True))
        assert check["modelReady"] and check["action"] == "run" and check["peakStageBytes"] == 2900*2**20, check
        path = cli_submit(kit,tmp,ep,secret,"generate",COAST,"--profile","quick","--seed","42","--model",MODEL)
        before = a.wait(path,lambda r:r.get("cursor",0)>=2,timeout=420)
        assert before["phase"]=="generate" and before["status"]=="running",before
        print("Interrupted automatic host exit",before["cursor"],flush=True)
    with launch(engine,data) as (owner, _, _):
        ep = call(owner,"startAPI",port=0)["endpoint"]
        a = Client(ep,secret)
        saved = a.request(path)
        assert saved["status"]=="paused" and 2<=saved["cursor"]<5, saved
        assert not http(ep,RUNTIME)["workers"]
        resumed = time.monotonic()
        a.request(path+"/resume","POST")
        row = a.wait(path,timeout=480)
        resume_ms = ms(resumed)
        assert row["cursor"]==row["total"]==5,row
        output = tmp/"resumed.mp4"
        output.write_bytes(a.request(path+"/result"))
        a.request(path,"DELETE")
        # A separate SDK shelf exercises both transports against the same worker.
        call(owner,"openJobs")
        baseline = time.monotonic()
        item = call(owner,"enqueue",kind="generate",args=template["request"],approved=True)["job"]
        while True:
            row = call(owner,"job",target=item["id"],action="get")["job"]
            if row["status"]=="completed":
                break
            assert row["status"] in ("queued","running") and ms(baseline)<480000,row
            time.sleep(.25)
        plain_ms = ms(baseline)
        ref = tmp/"direct.mp4"
        with ref.open("wb") as f:
            while f.tell()<row["size"]:
                part = call(owner,"readJob",target=item["id"],offset=f.tell())
                f.write(base64.b64decode(part["chunk"],validate=True))
        call(owner,"job",target=item["id"],action="delete")
        assert not call(owner,"jobs")["jobs"]
    params = PROFILES["quick"][:3]
    actual, expected = check_movie(output,*params), check_movie(ref,*params)
    assert actual["rgbSHA256"] == expected["rgbSHA256"], (actual,expected)
    return dict(decoded=actual, sameFrames=True, cliToHTTP=True, saved=saved["cursor"], before=before["cursor"],
                after=5, resumedMs=resume_ms, directMs=plain_ms, elapsedMs=ms(start))


def denied(peer, op, **kw):
    key = "denied" + str(next(SEQ))
    peer.send(key, op, **kw)
    return peer.wait(key, "failed")[1]


def say(peer, args):
    key = "say" + str(next(SEQ))
    start = peer.send(key, "tts", args=args)
    first, _ = peer.wait(key, "audio")
    peer.wait(key)
    audio = bytearray()
    for block in peer.packets(key,"audio"):
        assert len(audio)==2*block["offset"] and block["rate"]==24000
        audio.extend(base64.b64decode(block["pcm"], validate=True))
    assert len(audio)>2048
    return round((first-start)*1000,2), hashlib.sha256(audio).hexdigest()


def voice(kit,tmp,pack):
    data = tmp/"voice-home"
    isolated(data,pack)
    records = {}
    for lang, phrase, choice in (("zh","你好，今天是个好天气。","zf_xiaobei"),
                                  ("en","Hello, how are you today?","af_heart")):
        args = dict(model=KOKORO, voice=choice, text=phrase)
        cold, warm, prepared, prep, sizes = [], [], [], [], []
        for n in range(3):
            with launch(kit/"engine",data,cap=2400) as (owner, _, _):
                cold_ms, reference = say(owner,args)
                hot_ms, again = say(owner,args)
                assert reference==again
                cold.append(cold_ms)
                warm.append(hot_ms)
                assert call(owner,"release")["state"]["workers"]==0
                start = time.monotonic()
                p = call(owner, "prepareSpeech", args=dict(language=lang,model=KOKORO))
                assert p["result"]=="prepared" and not owner.packets(p["id"],"audio"), p
                prep.append(ms(start))
                state=call(owner,"status")["state"]
                assert state["workers"]==1, state
                sizes.append(state["footprint"])
                assert call(owner,"prepareSpeech",args=dict(language=lang,model=KOKORO))["result"]=="resident"
                assert call(owner,"prepareSpeech",args={})["result"]=="keepResident"
                first, actual = say(owner,args)
                assert actual==reference
                prepared.append(first)
                assert call(owner,"release")["state"]["workers"]==0
        records[lang] = dict(coldMs=cold, hotMs=warm, preparationMs=prep, preparedMs=prepared,
                             medianColdMs=statistics.median(cold), medianPreparedMs=statistics.median(prepared),
                             residentBytes=max(sizes), samePCM=True)
        print("Voice",lang,records[lang],flush=True)
    key = secrets.token_hex(32)
    with launch(kit/"engine",data) as (owner, _, _):
        ep = call(owner,"startAPI",port=0)["endpoint"]
        params = dict(model=KOKORO,voice="af_heart",rate=182)
        denied(owner,"saveVoice",args=params,name="Private",approved=False)
        preset = call(owner,"saveVoice",args=params,name="Private",approved=True)["result"]
        assert preset.startswith("preset_")
        assert preset not in str(http(ep,"/v1/audio/voices"))
        assert preset not in str(http(ep,"/v1/openapi.json"))
        denied(owner,"invite",name="caller",scopes=["chat"],voiceIDs=[preset])
        request = dict(text="Hello there. How are you?", model=KOKORO,voice=preset)
        def caller(allowed):
            grant=call(owner,"invite",name="caller",scopes=["tts","jobs"],ttl=900,voiceIDs=[preset] if allowed else [])["invitation"]
            sock,peer=attach(grant)
            peer.wait(None,"ready")
            guest_list = call(peer,"voices")["voices"]
            assert (preset in str(guest_list)) == allowed and "af_heart" not in str(guest_list)
            peer.writer.write(json.dumps(dict(id="grantkey",op="openJobs",key=key)).encode()+b"\n")
            peer.writer.flush()
            peer.wait("grantkey")
            return sock,peer
        def revoke(sock,peer):
            assert call(owner,"revoke",name="caller")["accepted"]
            peer.wait(None,"EOF")
            close(sock)
        sock,peer = caller(True)
        denied(peer,"tts",args=dict(request,rate=240))
        denied(peer,"tts",args=dict(request,voice="af_heart"))
        say(peer,request)
        job = call(peer,"enqueue",kind="tts",args=dict(request,text=request["text"]*15),approved=True)["job"]
        target=job["id"]
        call(peer,"job",target=target,action="pause")
        until=time.monotonic()+30
        while call(peer,"job",target=target,action="get")["job"]["status"]!="paused":
            assert time.monotonic()<until
            time.sleep(.05)
        revoke(sock,peer)
        sock,peer=caller(False)
        denied(peer,"tts",args=request)
        denied(peer,"job",target=target,action="resume")
        revoke(sock,peer)
        sock,peer=caller(True)
        call(peer,"job",target=target,action="resume")
        until=time.monotonic()+600
        while True:
            result=call(peer,"job",target=target,action="get")["job"]
            if result["status"]=="completed":
                break
            assert result["status"] in ("queued","running") and time.monotonic()<until,result
            time.sleep(.1)
        call(peer,"job",target=target,action="delete")
        call(owner,"removeVoice",preset=preset,approved=True)
        denied(peer,"tts",args=request)
        revoke(sock,peer)
        assert not json.loads((data/"voices.json").read_text())["voices"]
        records.update(privateByDefault=True, revocation=True, resumeReauthorized=True)
    return records

def mixed(kit,tmp,pack):
    """A video submitter and an invited voice client share one budget, with and without contention."""
    media=tmp/"media"
    media.mkdir()
    # Keep the vision phase active across a cold ASR -> chat -> TTS turn.
    repeats=16
    subprocess.run([ROOT/".build/make-clip",media,str(repeats)],check=True)
    pcmfile=media/"mono.wav"
    subprocess.run(["/usr/bin/afconvert","-f","WAVE","-d","LEI16@16000","-c","1",
                    media/"voice.aiff",pcmfile],check=True)
    with wave.open(str(pcmfile)) as wav:
        pcm=wav.readframes(wav.getnframes())
        assert wav.getnchannels()==1 and wav.getframerate()==16000
    clip=media/"演示 01.mov"
    data=tmp/"mixed"
    isolated(data,pack)
    engine=kit/"engine"
    summary={}
    with launch(engine,data) as (owner,_,_):
        ep = call(owner,"startAPI",port=0)["endpoint"]
        token = secrets.token_hex(32)
        client = Client(ep,token)
        job = cli_submit(kit,tmp,ep,token,"asr",pcmfile,"--model",pack.name,"--language","zh")
        transcription = client.wait(job)
        assert transcription["cursor_unit"]=="milliseconds"
        assert client.request(job+"/result")["text"].strip()
        client.request(job,"DELETE")
        assert not client.request()["data"]
        summary["cliASR"]=True
    for cap, limited in [(6000,False),(2800,True)]:
        client_key=secrets.token_hex(32)
        with launch(engine,data,cap=cap) as (owner,_,hello):
            assert hello["state"]["cap"]==cap*2**20
            ep=call(owner,"startAPI",port=0)["endpoint"]
            a=Client(ep,client_key)
            plan=http(ep,RUNTIME+"/estimate",dict(kind="video",audio=True,persistent=True,inputBytes=clip.stat().st_size))
            assert plan["modelReady"] and plan["action"]=="run",plan
            grant=call(owner,"invite",name="assistant",scopes=["chat","asr","tts"],ttl=600)["invitation"]
            sock,peer=attach(grant)
            try:
                peer.wait(None,"ready")
                call(peer,"beginAudio",upload="audio",bytes=len(pcm))
                for offset in range(0,len(pcm),96000):
                    call(peer,"appendAudio",upload="audio",offset=offset,
                         data=base64.b64encode(pcm[offset:offset+96000]).decode())
                path=a.submit(form(file=clip.read_bytes(),audio="true",step=1),"/videos/analysis")
                running=a.wait(path,lambda r:r["status"]=="running" and r.get("cursor",0)>=1)
                assert running["phase"]=="video" and running["total"]==6*repeats,running
                observed=[call(owner,"status")["state"]["footprint"]]
                stage=running["cursor"]
                audio_start=time.monotonic()
                words=call(peer,"asr",args=dict(upload="audio",model=pack.name,language="zh"))
                asr_ms=ms(audio_start)
                assert words["text"]
                before=a.request(path)
                assert before["phase"]=="video" and before["status"]=="running",before
                requested=peer.send("chat","chat",args=prompt("用一句中文回复这句话。"+words["text"],32))
                first,_=peer.wait("chat","delta")
                during=a.request(path)
                observed.append(call(owner,"status")["state"]["footprint"])
                _,answer=peer.wait("chat")
                assert answer["text"]
                audio_ms,_=say(peer,dict(text="收到。今天天气很好。"))
                after=a.wait(path,lambda r:r["status"]=="running" and r.get("cursor",0)>before["cursor"])
                assert after["phase"]=="video",after
                if limited:
                    assert after["attempt"]>before["attempt"],(before,during,after)
                else:
                    assert after["attempt"]==before["attempt"]==0,(before,during,after)
                assert not call(peer,"tasks")["tasks"]
                detail=dict(capMiB=cap,startedAt=stage,before=before["cursor"],during=during["status"],
                            after=after["cursor"],resumes=after["attempt"],asrMs=asr_ms,
                            firstTextMs=round((first-requested)*1000,2),firstAudioMs=audio_ms,
                            throughResumeMs=ms(requested))
                print("Shared media",detail,flush=True)
                if limited:
                    a.request(path+"/pause","POST")
                    saved=a.wait(path,lambda r:r["status"]=="paused")
                    assert saved["phase"]=="video" and 0<saved["cursor"]<6*repeats,saved
                    detail["checkpoint"]=saved["cursor"]
                    folder=data/"api-jobs"/path[5:]
                    prefix=[json.loads((folder/"work"/f"frame-{n}.json").read_text()) for n in range(saved["cursor"])]
                else:
                    row=a.wait(path)
                    result=a.request(path+"/result")
                    assert row["phase"]=="asr" and result["segments"]
                    a.request(path,"DELETE")
                # Drain the status stream at the owner. Guest calls alone do
                # not transfer the host's pending telemetry into owner.events.
                observed.append(call(owner,"status")["state"]["footprint"])
                observed.extend(e["state"]["footprint"] for _,e in owner.events if e["event"]=="state")
                detail["maxObservedWorkerBytes"]=max(n or 0 for n in observed)
                assert detail["maxObservedWorkerBytes"]>0
            finally:
                close(sock)
        if limited:
            with launch(engine,data,cap=cap) as (owner,_,_):
                ep=call(owner,"startAPI",port=0)["endpoint"]
                a=Client(ep,client_key)
                assert a.request(path)["status"]=="paused" and not http(ep,RUNTIME)["workers"]
                tick=time.monotonic()
                a.request(path+"/resume","POST")
                row=a.wait(path)
                detail["restartToDoneMs"]=ms(tick)
                result=a.request(path+"/result")
                assert row["phase"]=="asr" and row["cursor"]==row["total"] and result["segments"],row
                for n, old in enumerate(prefix):
                    assert all(old[k]==result["frames"][n][k] for k in ("index","timeMs","text","tags"))
                a.request(path,"DELETE")
                assert not folder.exists()
                until=time.monotonic()+46
                while http(ep,RUNTIME)["workers"]:
                    assert time.monotonic()<until
                    time.sleep(.2)
                detail["workersAfterIdle"]=0
        assert row["model"]=="apple-vision" and row["phase_model"]==pack.name and row["bits"]>0,row
        detail.update(captionModel=row["phase_model"],captionBits=row["bits"])
        assert [v["index"] for v in result["frames"]]==list(range(6*repeats))
        assert len({v["timeMs"] for v in result["frames"]})==6*repeats
        assert result["audio"]=="ready" and result["text"]
        detail.update(frames=len(result["frames"]),captions=len(result["segments"]))
        summary["constrained" if limited else "ample"]=detail
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--kit", type=Path, default=ROOT/"dist/MicaRunKit")
    p.add_argument("--clip", type=Path)
    p.add_argument("--generation", type=Path)
    p.add_argument("--voice",type=Path)
    p.add_argument("--whisper",type=Path)
    p.add_argument("--output",type=Path)
    args = p.parse_args()
    kit = args.kit.resolve()
    with tempfile.TemporaryDirectory(prefix="MicaRunKit 交付 ") as root:
        tmp, summary = Path(root), {}
        if args.clip:
            summary["cli"] = cli_jobs(kit,tmp,args.clip.resolve())
        if args.generation:
            summary["generation"] = generation(kit,tmp,args.generation.resolve())
        if args.voice:
            summary["voice"] = voice(kit,tmp,args.voice.resolve())
        if args.whisper:
            summary["mixed"] = mixed(kit,tmp,args.whisper.resolve())
        assert summary
        if args.output:
            args.output.write_text(json.dumps(summary,indent=2)+"\n")
        print("PASS",summary,flush=True)


if __name__=="__main__":
    main()
