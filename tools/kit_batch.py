"""Run real foreground chat and batch requests through one exported text kit."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import time

from kit_bench import LONG, launch
from kit_smoke import ROOT, attach, prompt
from kit_shared import close


def check(engine, exe, model, data):
    labels = ["Reply only with one word: apple.", "请只回答一个词：北京。",
              "Reply only with one word: mountain.", "请只回答一个词：茶。"]
    inputs = [prompt(t)["messages"] for t in labels]
    args = dict(inputs=inputs,model=model,maxTokens=16)
    report = dict(model=model)
    with launch(engine,data) as (c,_,hello):
        assert "batchChat" in hello["features"]
        done = c.call("items","batchChat",args=args)
        assert [r["index"] for r in done["batchResults"]] == [0,1,2,3]
        assert all(r["text"].strip() and 0 < r["tokens"] <= 16 for r in done["batchResults"])
        assert not c.packets("items","delta")
        report.update(ordered=True,short=[(r["promptTokens"],r["tokens"]) for r in done["batchResults"]])
        assert c.call("state","status")["state"]["workers"] == 1
        assert not (data/"kv-cache").exists()
        too_long = [inputs[1],prompt("今天天气很好。"*450)["messages"]]
        c.send("length","batchChat",args=dict(args,inputs=too_long))
        error = c.wait("length","failed")[1]
        assert error["code"]=="contextLength" and error["context"]==1024 and not c.packets("length","done")
        report.update(atomicLengthFailure=True)
        invitation = c.call("invite","invite",name="guest",scopes=["chat"],ttl=120)["invitation"]
        sock,guest = attach(invitation)
        try:
            assert "batchChat" not in guest.wait(None,"ready")[1]["features"]
            guest.send("foreign","batchChat",args=args)
            assert guest.wait("foreign","failed")[1]["code"]=="forbidden"
            args = dict(args,inputs=[prompt(LONG[k])["messages"] for k in ("zh","en","zh","en")],maxTokens=256)
            c.send("back","batchChat",args=args)
            c.wait("back","stage",predicate=lambda p:p.get("cold") is False)
            time.sleep(.09)
            start = guest.send("front","chat",args=prompt("Hello!",32,model))
            first,_ = guest.wait("front","delta")
            front = guest.wait("front")[1]
            assert not front["cold"]
            after = c.wait("back")[1]
            assert after["resumed"] >= 1 and len(after["batchResults"])==4
            assert len(c.packets("back","done"))==1 and not c.packets("back","delta")
            report.update(guestDenied=True,foregroundMs=round((first-start)*1000,2),resumes=after["resumed"],
                          backgroundTokens=after["tokens"],reusedWorker=not after["cold"],batchTps=after["tps"])
            c.send("drop","batchChat",args=args)
            c.wait("drop","stage",predicate=lambda p:p.get("cold") is False)
            time.sleep(.08)
            assert c.call("cancel","cancel",target="drop")["accepted"]
            c.wait("drop","cancelled")
            assert not c.packets("drop","done")
            report["afterCancelWarm"] = not guest.call("final","chat",args=prompt("Hello!",32,model))["cold"]
        finally:
            close(sock)
        assert c.call("release","release")["state"]["workers"]==0
    out = subprocess.run([exe,"--engine",engine,"--data",data,"--model",model,"batch",*labels[:2]],
                         capture_output=True,text=True,timeout=55)
    assert out.returncode==0,out.stderr[:200]
    assert [row["index"] for row in json.loads(out.stdout)] == [0,1]
    return dict(report,swiftCLI=True,released=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--engine",type=Path,default=ROOT/"dist/MicaRunKit-Text/engine")
    p.add_argument("--cli",type=Path,default=ROOT/"SDK/.build/release/micactl")
    p.add_argument("--model-dir",type=Path)
    p.add_argument("--output",type=Path,required=True)
    opts=p.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRunBatch-") as td:
        data=Path(td)/"kit"
        if opts.model_dir:
            (data/"models").mkdir(parents=True)
            (data/".micarunkit").write_text("MicaRunKit-1\n")
            subprocess.run(["cp","-cR",opts.model_dir,data/"models"],check=True)
        report=check(opts.engine.resolve(),opts.cli.resolve(),opts.model_dir.name if opts.model_dir else
                     "gemma3-270m-dwq",data)
    print("PASS",report)
    opts.output.write_text(json.dumps(report,indent=2)+"\n")
