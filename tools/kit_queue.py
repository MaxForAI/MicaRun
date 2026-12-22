"""Fill the real HTTP job queue while a second, invited SDK client starts a chat."""
import argparse
import json
from pathlib import Path
import secrets
import subprocess
import tempfile

from kit_bench import launch
from kit_delivery import Client, call
from kit_shared import close
from kit_smoke import ROOT, attach, prompt
from kit_termination import PROMPTS


def trial(engine, data, language, baseline):
    with launch(engine, data) as (owner, _, _):
        ep = call(owner, "startAPI", port=0)["endpoint"]
        jobs = Client(ep, secrets.token_hex(32))
        invitation = call(owner, "invite", name="live", scopes=["chat"], ttl=180)["invitation"]
        sock, peer = attach(invitation)
        try:
            peer.wait(None, "ready")
            body = {"kind":"chat", "request":{
                "model":"gemma3-270m-dwq", "max_tokens":1024, "temperature":0,
                "messages":[{"role":"user", "content":PROMPTS[language]}]}}
            first = jobs.submit(body)
            jobs.wait(first, lambda r:r["status"]=="running", timeout=30)
            waiting = 20 if baseline else 19
            paths = [first] + [jobs.submit(body) for _ in range(waiting)]
            # Check the overflowing submission cannot leave an orphan journal.
            if not baseline:
                error = jobs.request("", "POST", body, code=429)
                assert error["error"]["type"]=="rate_limit_error",error
                plan = call(owner, "taskPlan", args={"kind":"chat","persistent":True})["plan"]
                assert plan["code"]=="queueFull",plan
                assert call(peer, "taskPlan", args={"kind":"chat"})["plan"]["code"]!="queueFull"
            progress = jobs.wait(first, lambda r:r["status"]=="running" and r.get("cursor",0)>=3, timeout=60)
            rows = jobs.request()["data"]
            assert len(rows)==len(paths) and sum(r["status"]=="queued" for r in rows)==waiting,rows
            peer.send("turn", "chat", args=prompt("你好" if language=="zh" else "Hello!",16))
            _, answer = peer.wait("turn", "failed" if baseline else "done")
            if baseline:
                assert "队列" in str(answer), answer
            else:
                assert answer["text"] and answer["text"]=="".join(
                    p["text"] for p in peer.packets("turn","delta"))
            for path in reversed(paths):
                if jobs.request(path)["status"] in ("running","paused","queued"):
                    jobs.request(path+"/cancel","POST")
                jobs.wait(path,lambda r:r["status"] in ("cancelled","completed"),timeout=30)
                jobs.request(path,"DELETE")
            assert not jobs.request()["data"]
            assert call(owner,"release")["state"]["workers"]==0
            return dict(language=language,waitingBackground=waiting,activeCursor=progress["cursor"],
                        foreground=answer["event"],overflowHTTP=None if baseline else 429,
                        jobsAfterCleanup=0,workersAfterRelease=0)
        finally:
            close(sock)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--engine",type=Path,default=ROOT/"dist/MicaRunKit-Text/engine")
    parser.add_argument("--archive",type=Path)
    parser.add_argument("--baseline",action="store_true")
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRun-queue-") as tmp:
        root=Path(tmp)
        engine=args.engine.resolve()
        if args.archive:
            subprocess.run(["/usr/bin/ditto","-x","-k",args.archive.resolve(),root],check=True)
            engine=root/"MicaRunKit-Text/engine"
        result=[trial(engine,root/lang,lang,args.baseline) for lang in PROMPTS]
    print(json.dumps(result,indent=2))
    if args.output:
        args.output.write_text(json.dumps(result,indent=2)+"\n")


if __name__=="__main__":
    main()
