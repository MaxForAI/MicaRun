"""Check independent job visibility, host limits and lazy expiry in a temporary kit library."""
import argparse
import json
from pathlib import Path
import secrets
import tempfile
import time

from kit_bench import launch
from kit_delivery import Client, call
from kit_endpoint import http, RUNTIME
from kit_smoke import ROOT, prompt
from kit_termination import PROMPTS


def backlog(a,b,text,*,short="Hello!",answers=None):
    """Sample the first nonqueued state for a short job behind another key's jobs."""
    request={"kind":"chat","request":{"messages":[{"role":"user","content":text}],
                                      "max_tokens":64,"temperature":0}}
    batch=time.monotonic()
    older=[a.submit(request) for _ in range(8)]
    completed_at_submit=sum(r["status"]=="completed" for r in a.request()["data"])
    started=time.monotonic()
    path=b.submit({"kind":"chat","request":{"messages":[{"role":"user","content":short}],
                                            "max_tokens":12,"temperature":0}})
    first=b.request(path)
    state=first
    while state["status"]=="queued":
        assert time.monotonic()-started<90
        time.sleep(.01)
        state=b.request(path)
    elapsed=time.monotonic()-started
    assert state["status"] in ("running","completed"),state
    completed=sum(r["status"]=="completed" for r in a.request()["data"])
    b.wait(path, timeout=30)
    while not all(r["status"]=="completed" for r in a.request()["data"]):
        assert time.monotonic()-started<90
        time.sleep(.01)
    total=time.monotonic()-batch
    if answers is not None:
        for client,job in [(b,path)]+[(a,key) for key in older]:
            result=client.request(job+"/result")["choices"][0]["message"]["content"]
            assert result
            answers.append(result)
    b.request(path,"DELETE")
    for key in older:
        a.wait(key,timeout=30)
        a.request(key,"DELETE")
    return dict(older=len(older),firstState=first["status"],observedState=state["status"],
                olderCompletedBeforeSubmit=completed_at_submit,batchMs=round(total*1000,1),
                olderCompletedAtObservation=completed,observedMs=round(elapsed*1000,1))


def observe(engine, data):
    with launch(engine,data) as (owner,_,_):
        ep=call(owner,"startAPI",port=0)["endpoint"]
        a,b=(Client(ep,secrets.token_hex(32)) for _ in range(2))
        spec={"kind":"chat","request":{"messages":[{"role":"user","content":"Hello!"}],
                                       "max_tokens":4,"temperature":0}}
        paths=[]
        for _ in range(32):
            path=a.submit(spec)
            a.wait(path, timeout=30)
            paths.append(path)
        assert not b.request()["data"]
        b.request(paths[0],code=404)
        b.request(paths[0],"DELETE",code=404)
        quote=http(ep,RUNTIME+"/estimate",dict(kind="chat",persistent=True))
        assert quote["code"]=="jobLimit" and quote["jobLimitChecked"],quote
        b.request("", "POST", spec, code=429)
        assert len(a.request()["data"])==32 and not b.request()["data"]
        # A private native job uses another shelf. Live chat uses no storage slot.
        assert call(owner,"chat",args=prompt("Hello!",4))["text"]
        call(owner,"openJobs")
        job=call(owner,"enqueue",kind="chat",args=prompt("Hello!",4),approved=True)["job"]["id"]
        deadline=time.monotonic()+30
        while True:
            row=call(owner,"job",target=job,action="get")["job"]
            if row["status"]=="completed":
                break
            assert row["status"] in ("queued","running") and time.monotonic()<deadline,row
            time.sleep(.025)
        a.request(paths.pop(),"DELETE")
        accepted=b.submit(spec)
        b.wait(accepted,timeout=30)
        assert len(b.request()["data"])==1 and len(a.request()["data"])==31
        b.request(accepted,"DELETE")
        for path in paths:
            a.request(path,"DELETE")
        turns={lang:backlog(a,b,text) for lang,text in PROMPTS.items()}
        assert not a.request()["data"] and not b.request()["data"]
        assert call(owner,"release")["state"]["workers"]==0
    # Advance just one test journal's dates while closed. Never change the system clock.
    folder=next(data.glob("jobs-*/api-jobs/"+job[4:]))
    status=folder/"status.json"
    meta=json.loads(status.read_text())
    assert meta["status"]=="completed"
    expiry=meta["expires_at"]-meta["updated_at"]
    assert expiry==7*86400
    for key in ("created_at","updated_at","expires_at"):
        meta[key]-=expiry+60
    status.write_text(json.dumps(meta))
    with launch(engine,data) as (owner,_,_):
        still_here=status.is_file()
        call(owner,"openJobs")
        assert not call(owner,"jobs")["jobs"] and not folder.exists()
    return dict(backlog=turns,sharedHTTP=dict(clientAJobs=32,clientBVisible=0,clientBSubmitStatus=429,
                                foreignReadStatus=404,foreignDeleteStatus=404,estimate=quote["code"],
                                clientBAfterOneFree="completed",nativeJob="completed",liveChat=True),
                nativeExpiry=dict(simulatedAgeSeconds=expiry+60,retentionSeconds=expiry,
                                  presentOnHostRestart=still_here,removedAfterOpeningShelf=True))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--engine",type=Path,default=ROOT/"dist/MicaRunKit-Text/engine")
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRun-storage-") as temp:
        report=observe(args.engine.resolve(),Path(temp)/"home")
    print(json.dumps(report,indent=2))
    if args.output:
        args.output.write_text(json.dumps(report,indent=2)+"\n")
