"""Use the built Swift CLI, an isolated kit, and two disposable loopback clients."""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import tempfile

from kit_delivery import Client
from kit_endpoint import http, RUNTIME
from kit_shared import command
from kit_smoke import ROOT
from kit_termination import PROMPTS


@contextmanager
def serving(cli,engine,base,limit):
    lease=base/"service"
    args=[cli,"--engine",engine,"--data",base/"kit","serve","--connection",lease,"--jobs-per-key",str(limit)]
    p=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE)
    try:
        hello=command(p)
        ep=json.loads(lease.read_text())
        assert ep["key"] not in hello
        info=http(ep,RUNTIME)
        assert info["jobsPerKey"]==limit and info["jobLimit"]==32
        yield ep,lease
    finally:
        if p.poll() is None:
            p.stdin.write(b"stop\n")
            p.stdin.flush()
            try:
                assert p.wait(timeout=20)==0
            except subprocess.TimeoutExpired:
                p.terminate()
                p.wait(timeout=10)
                raise
        p.stdin.close()
        p.stdout.close()
    assert not lease.exists()


def exercise(cli,engine,base):
    keys=[base/"first.key",base/"second.key"]
    for key in keys:
        subprocess.run([cli,"job-key",key],check=True,capture_output=True)
        assert key.stat().st_mode & 0o777 == 0o600
    for limit in ("0","33","-2","cat"):
        bad=base/"bad"
        r=subprocess.run([cli,"--engine",engine,"--data",base/"kit","serve","--connection",bad,
                          "--jobs-per-key",limit],input=b"stop\n",capture_output=True,timeout=30)
        assert r.returncode and not bad.exists()

    def plan(lease,key=None):
        flag=["--job-key",key] if key else []
        result=subprocess.run([cli,"--connect",lease,*flag,"plan","chat","--persistent"],
                              capture_output=True,timeout=30)
        assert all(k.read_bytes() not in result.stdout+result.stderr for k in keys)
        assert result.returncode==0,result.stderr[:120]
        return json.loads(result.stdout)

    def body(limit):
        content=PROMPTS["en"] if limit>4 else "Hello!"
        return dict(kind="chat",request=dict(temperature=0,max_tokens=limit,
                       messages=[dict(role="user",content=content)]))

    def pair(endpoint):
        return tuple(Client(endpoint,k.read_text()) for k in keys)

    with serving(cli,engine,base,2) as (ep,lease):
        a,b=pair(ep)
        saved=a.submit(body(4))
        a.wait(saved,timeout=45)
        active=a.submit(body(256))
        a.wait(active,lambda row:row["status"]=="running" and row["cursor"]>=3,timeout=45)
        a.request(active+"/pause","POST")
        paused=a.wait(active,lambda row:row["status"]=="paused",timeout=30)
        assert 3<=paused["cursor"]<256
        q=plan(lease,keys[0])
        assert q["keyJobLimitChecked"] and q["code"]=="keyJobLimit",q
        assert plan(lease,keys[1])["code"]=="ready"
        no_key=plan(lease)
        assert no_key["jobLimitChecked"] and not no_key["keyJobLimitChecked"]
        a.request("", "POST",body(4),code=429)
        assert len(a.request()["data"])==2 and not b.request()["data"]
        own=b.submit(body(4))
        b.wait(own,timeout=30)
        b.request(saved,code=404)
        b.request(saved,"DELETE",code=404)
        b.request(own,"DELETE")
    # Lower the cap. Do not strand a paused job or evict either stored result.
    with serving(cli,engine,base,1) as (ep,lease):
        a,b=pair(ep)
        assert a.request(active)["cursor"]==paused["cursor"]
        assert a.request(saved+"/result")["choices"]
        assert plan(lease,keys[0])["code"]=="keyJobLimit"
        a.request(active+"/resume","POST")
        final=a.wait(active,timeout=60)
        assert final["cursor"]>paused["cursor"] and a.request(active+"/result")["choices"]
        a.request(saved,"DELETE")
        a.request("","POST",body(4),code=429)
        a.request(active,"DELETE")
        assert plan(lease,keys[0])["code"]=="ready"
        again=a.submit(body(4))
        a.wait(again,timeout=20)
        a.request(again,"DELETE")
        assert not a.request()["data"] and not b.request()["data"]
    return dict(maxShared=32,firstLimit=2,secondLimit=1,extraSubmit=429,otherKey="completed",
                siblingAccess=404,paused=paused["cursor"],resumed=final["cursor"],
                readsPreserved=True,slotReturned=True,separateEstimates=True,invalidLimitsRejected=4)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--engine",type=Path,default=ROOT/"dist/MicaRunKit-Text/engine")
    p.add_argument("--cli",type=Path,default=ROOT/"SDK/.build/release/micactl")
    p.add_argument("--output",type=Path)
    args=p.parse_args()
    with tempfile.TemporaryDirectory(prefix="Capacity-") as root:
        result=exercise(args.cli.resolve(),args.engine.resolve(),Path(root))
    print(result)
    if args.output:
        args.output.write_text(json.dumps(result,indent=2)+"\n")
