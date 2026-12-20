"""Crash only a disposable child controller, then verify real API checkpoint recovery."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import tempfile
import time

from handoff_bench import TEXTS
from jobs_smoke import Client
from smoke import Bridge, check_pid_gone


def stop_child(b,worker):
    # Only this subprocess launched below is interrupted. Its model worker
    # must notice the broken pipe and exit by itself.
    b.p.kill()
    assert b.p.wait(timeout=10)!=0
    b.p.stdin.close()
    b.p.stdout.close()
    end=time.monotonic()+12
    while time.monotonic()<end:
        try:
            check_pid_gone(worker)
            return
        except AssertionError:
            time.sleep(.05)
    check_pid_gone(worker)


def run(engine,home,structured):
    def new():
        return Bridge(engine/"python/bin/python3.13",engine,home)
    body=dict(model="auto",temperature=0,max_tokens=720,
              messages=[dict(role="user",content=TEXTS["en"][0])])
    if structured:
        expected={"field_"+str(n):"room-"+str(n)+"-confirmed" for n in range(24)}
        schema=dict(type="object",properties={k:dict(type="string",enum=[v]) for k,v in expected.items()},
                    required=list(expected),additionalProperties=False)
        body["response_format"]=dict(type="json_schema",json_schema=dict(name="form",strict=True,schema=schema))
        body["messages"][0]["content"]="Return the exact required JSON object. No commentary."
    b=new()
    try:
        c=Client(b)
        secret=c.key
        key=c.submit(dict(kind="chat",request=body))
        folder=home/"support"/"api-jobs"/key.removeprefix("/job_")
        manifest=folder/"task.json"
        running=c.wait(key,goal=5)
        assert running["status"]=="running"
        worker=b.state(warm=running["model"])["workers"]["chat"]
        deadline=time.monotonic()+45
        while True:
            if not manifest.exists() or time.monotonic()>deadline:
                raise AssertionError("No nonempty checkpoint while the request was running")
            saved=json.loads(manifest.read_bytes())["task"]
            if saved["cursor"]>=10 and "".join(saved["pieces"]).strip():
                break
            time.sleep(.012)
        assert c("GET",key)["status"]=="running"
        stop_child(b,worker)
    finally:
        if b.p.poll() is None:
            b.close()
    last=json.loads(manifest.read_bytes())["task"]
    prefix="".join(last["pieces"])
    assert last["cursor"]>=saved["cursor"] and prefix.startswith("".join(saved["pieces"]))
    with closing(new()) as b:
        c=Client(b)
        c("GET",key,token=secret,expected=401)
        state=c("GET",key)
        assert state["status"]=="paused" and state["cursor"]==last["cursor"]
        assert b.state()["tasks"]==[]
        c("POST",key+"/resume")
        result=c.result(key)
        n=result["usage"]["completion_tokens"]
        value=result["choices"][0]["message"]["content"]
        assert n>last["cursor"] and value.startswith(prefix) and len(value)>len(prefix)
        if structured:
            assert json.loads(value)==expected
        assert not manifest.exists()
    with closing(new()) as b:
        c=Client(b)
        assert c.result(key)==result
        assert c("DELETE",key)["deleted"] and not folder.exists()
    return dict(cursor=last["cursor"],tokens=n,prefixChars=len(prefix),prefixMatched=True,
                oldKeyRevoked=True,workerExited=True,verifiedAfterRestart=True,deleted=True,
                checkedFields=len(expected) if structured else 0)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--engine",type=Path,default=Path("dist/full/MicaRun.app/Contents/Resources/engine"))
    p.add_argument("--out",type=Path)
    a=p.parse_args()
    results={}
    for label in ("plain","structured"):
        with tempfile.TemporaryDirectory(prefix="MicaRun-Crash-") as tmp:
            results[label]=run(a.engine.resolve(),Path(tmp).resolve(),label=="structured")
            print(label,results[label],flush=True)
    if a.out:
        a.out.write_text(json.dumps(results,indent=2)+"\n")
