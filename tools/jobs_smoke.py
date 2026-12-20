"""Real loopback submissions, process restarts, checkpoint and artifact checks."""
import argparse
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import time

from smoke import Bridge
from routing_smoke import form
from video_smoke import generate

MODEL="qwen3-06-4bit"
LONG=dict(kind="chat",request=dict(model=MODEL,max_tokens=740,temperature=0,
    messages=[dict(role="user",content="Count from 1 to 1000. Print every integer, one per line.")]))


class Client:
    def __init__(self,b):
        b.send("api",enabled=True,port=0)
        state=b.wait(lambda e:e["event"]=="api" and e.get("enabled"))
        self.port,self.key=state["port"],state["key"]

    def __call__(self,method,suffix="",data=None,expected=200,token=None):
        body,ctype=None,"application/json"
        if isinstance(data,tuple):
            body,ctype=data
        elif data is not None:
            body=json.dumps(data,ensure_ascii=False).encode()
        with closing(HTTPConnection("127.0.0.1",self.port,timeout=90)) as con:
            con.request(method,"/v1/jobs"+suffix,body,headers={
                "Authorization":"Bearer "+(token or self.key),"Content-Type":ctype})
            r=con.getresponse()
            mime=r.getheader("Content-Type") or ""
            raw=r.read()
            assert r.status==expected,(r.status,raw[:175])
            if mime in ("audio/wav","video/mp4"):
                return raw
            value=json.loads(raw)
            assert "/Users/" not in str(value) and "/var/folders" not in str(value)
            return value

    def submit(self,data,suffix=""):
        return "/"+self("POST",suffix,data,202)["id"]

    def wait(self,jid,goal=0,deadline=160):
        end=time.monotonic()+deadline
        while time.monotonic()<end:
            row=self("GET",jid)
            if row["status"] in ("completed","cancelled","failed","paused"):
                return row
            if goal and row.get("cursor",0)>=goal:
                return row
            time.sleep(.07 if goal else .18)
        raise AssertionError("Job timeout")

    def result(self,jid):
        row=self.wait(jid)
        assert row["status"]=="completed",row
        return self("GET",jid+"/result")


def check(engine,home,source,video):
    def new():
        return Bridge(engine/"python/bin/python3.13",engine,home)
    report={}
    data=home/"support"
    with closing(new()) as b:
        b.send("importLegacy",folder=str(source))
        row=b.wait(lambda e:e.get("name")=="legacy-app" and "result" in e)
        assert row["result"]=="installed",row.get("message")
        b.send("settings",keepTasks=False)
        b.state(keepTasks=False)
        c=Client(b)
        assert c("GET")["data"]==[]
        c("GET",token="wrong",expected=401)
        c("GET","/../settings.json",expected=404)
        c("POST",data=dict(kind="chat",request=dict(**LONG["request"],stream=True)),expected=400)
        assert not (data/"api-jobs").exists()
        long=c.submit(LONG)
        running=c.wait(long,goal=20)
        assert running["phase"]=="chat" and running["cursor_unit"]=="tokens" and "total" not in running
        report["beforeQuit"]=running["cursor"]
        assert report["beforeQuit"]>=20
        c("GET",long+"/result",expected=409)
        c("DELETE",long,expected=409)
        token=c.key
    print("Quit with live HTTP job",report,flush=True)
    with closing(new()) as b:
        assert not b.state()["tasks"]
        c=Client(b)
        c("GET",long,token=token,expected=401)
        row=c("GET",long)
        assert row["status"]=="paused" and row["cursor"]>=report["beforeQuit"],row
        report["saved"]=row["cursor"]
        path=data/"api-jobs"/long.removeprefix("/job_")
        prefix="".join(json.loads((path/"task.json").read_text())["task"]["pieces"])
        assert prefix.strip()
        c("POST",long+"/resume")
        c("POST",long+"/resume",expected=409)
        out=c.result(long)
        answer=out["choices"][0]["message"]["content"]
        assert answer.startswith(prefix) and len(answer)>len(prefix)
        report["resumedTokens"]=out["usage"]["completion_tokens"]
        assert not (path/"task.json").exists() and not (path/"work").exists()
        cancelled=c.submit(LONG)
        c.wait(cancelled,goal=2)
        c("POST",cancelled+"/cancel")
        assert c.wait(cancelled)["status"]=="cancelled"
        c("GET",cancelled+"/result",expected=409)
        c("DELETE",cancelled)
        print("Resume and cancellation",report,flush=True)
        speech=c.submit(dict(kind="tts",request=dict(input="This is a test of local speech recognition. "
            "We will meet at the library tomorrow.",voice="Samantha")))
        wav=c.result(speech)
        assert wav[:4]==b"RIFF"
        report["speechBytes"]=len(wav)
        sub=c.submit(form(file=wav,language="en"),"/audio/transcriptions")
        speech_text=c.result(sub)
        assert speech_text["segments"] and "library" in speech_text["text"].lower(),speech_text["text"]
        report["asrSegments"]=len(speech_text["segments"])
        if video:
            media=home/"clips"
            media.mkdir()
            generate(media)
            film=c.submit(form(file=(media/"演示 01.mov").read_bytes(),step="1",audio="true"),
                          "/videos/analysis")
            movie=c.result(film)
            assert len(movie["frames"])==6 and movie["segments"] and movie["audio"]=="ready"
            report["videoFrames"]=len(movie["frames"])
            report["captions"]=len(movie["segments"])
        print("Media",report,flush=True)
    with closing(new()) as b:
        c=Client(b)
        assert c.result(long)==out and c.result(speech)==wav
        assert c.result(sub)==speech_text
        if video:
            assert c.result(film)==movie
        for entry in c("GET")["data"]:
            key="/"+entry["id"]
            c("DELETE",key)
            c("GET",key,expected=404)
        assert not c("GET")["data"] and not list((data/"api-jobs").iterdir())
        assert not (data/"unfinished").exists()
        report.update(newSessionKey=True,retainedAfterRestart=True,deleted=True)
    return report


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--engine",type=Path,required=True)
    parser.add_argument("--source",type=Path,required=True)
    parser.add_argument("--out",type=Path)
    parser.add_argument("--video",action="store_true")
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRun-Jobs-") as tmp:
        summary=check(args.engine.resolve(),Path(tmp),args.source.resolve(),args.video)
    print(json.dumps(summary),flush=True)
    if args.out:
        args.out.write_text(json.dumps(summary,indent=2)+"\n")
