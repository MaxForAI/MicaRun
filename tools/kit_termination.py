"""Stop a running MLX job, close the host immediately, then inspect the same private shelf."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import time
from kit_bench import launch
from kit_smoke import ROOT, prompt

PROMPTS = {"zh":"请从一数到三百，每行一个数字，每个数字后面写上汉字。",
           "en":"Count from 1 to 300. One integer per line."}


def trial(engine,data,text,action):
    with launch(engine,data) as (client,_,_):
        client.call("open","openJobs")
        args=prompt(text,512,"gemma3-270m-dwq")
        job=client.call("submit","enqueue",kind="chat",args=args,approved=True)["job"]["id"]
        started=time.monotonic()
        for i in range(5000):
            row=client.call("state"+str(i),"job",target=job,action="get")["job"]
            if row.get("cursor",0)>=3 and row["status"]=="running":
                break
            assert row["status"] in ("queued","running") and time.monotonic()-started<90,row
            time.sleep(.01)
        else:
            raise AssertionError("No live checkpoint")
        if action!="disconnect":
            ack=client.call("request","job",target=job,action=action)["job"]
    # Inspect only the test shelf. The host has exited, including its workers.
    folder=next(data.glob("jobs-*/api-jobs/"+job[4:]))
    retained=(folder/"task.json").exists()
    with launch(engine,data) as (client,_,_):
        client.call("open","openJobs")
        status=client.call("state","job",target=job,action="get")["job"]
        assert not client.call("inspect","status")["state"]["workers"]
        if status["status"]=="paused":
            assert retained and status["cursor"]>=row["cursor"]
        elif status["status"]=="cancelled":
            assert not retained and {p.name for p in folder.iterdir()}=={".micarun-task","status.json"}
            client.send("resume","job",target=job,action="resume")
            client.wait("resume","failed")
        client.call("delete","job",target=job,action="delete")
        assert not folder.exists()
    return dict(action=action,activeCursor=row["cursor"],ack=None if action=="disconnect" else
                ack.get("wait_code",ack["status"]),afterRestart=status["status"],retainedInput=retained)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--engine",type=Path,default=ROOT/"dist/MicaRunKit-Text/engine")
    p.add_argument("--archive",type=Path,help="Isolated unpack of a reference text ZIP")
    p.add_argument("--baseline",action="store_true")
    p.add_argument("--rounds",type=int,default=3,choices=range(1,11))
    p.add_argument("--output",type=Path)
    args=p.parse_args()
    rows=[]
    with tempfile.TemporaryDirectory(prefix="MicaRun-cancel-") as temp:
        root=Path(temp)
        engine=args.engine.resolve()
        if args.archive:
            subprocess.run(["/usr/bin/ditto","-x","-k",args.archive.resolve(),root],check=True)
            engine=root/"MicaRunKit-Text/engine"
        for language,text in PROMPTS.items():
            for n,action in enumerate(["cancel"]*args.rounds+["pause","disconnect"]):
                row=trial(engine,root/(language+str(n)),text,action)
                row.update(language=language)
                print(row,flush=True)
                rows.append(row)
    if args.output:
        args.output.write_text(json.dumps(rows,indent=2)+"\n")
    if not args.baseline:
        for row in rows:
            cancel=row["action"]=="cancel"
            assert row["afterRestart"]==("cancelled" if cancel else "paused"),row
            assert row["retainedInput"]!=cancel,row


if __name__=="__main__":
    main()
