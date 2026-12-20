"""Measure calibration gates and warm reuse with real weights in a disposable library."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import subprocess
import tempfile

from smoke import Bridge, ask

PROMPT="Print the integers from 1 to 500, separated by commas, starting with 1, 2, 3, 4,"
TEST="用一句中文说明周四下午三点开会，地点是 B2。"


def check(engine,model,source):
    engine=engine.resolve()
    with tempfile.TemporaryDirectory(prefix="MicaRun-Tiers-") as tmp:
        home=Path(tmp).resolve()
        folder=home/"support"/"models"
        folder.mkdir(parents=True,mode=0o700)
        subprocess.run(["/bin/cp","-cR",str(source.resolve()),str(folder/model)],check=True)
        def session():
            return closing(Bridge(engine/"python/bin/python3.13",engine,home))
        with session() as b:
            state=b.state()
            assert model in state["installed"] and state["pressure"]=="normal"
            print(model, state["chip"], state["available"], flush=True)
            b.send("settings",idle=120,deep=True)
            ask(b,"probe",TEST,model=model,tokens=44)
            probe=b.wait(lambda e:e.get("id")=="probe" and e["event"]=="done",timeout=320)
            assert probe["text"].strip()
            info=b.state()["precisionLibrary"][model]
            cal=info["calibration"]
            print("measured",cal,flush=True)
            assert cal["status"] in ("calibrated","protected") and not cal["cached"]
            assert len(cal["limits"])==2 and cal["quality"]
            result=dict(model=model,chip=state["chip"],source=probe["bits"],calibration=cal)
            if cal["status"]=="calibrated":
                for t,(limit,sample) in enumerate(zip(cal["limits"],cal["quality"]),start=1):
                    assert sample["kl"]<=limit[0] and sample["agreement"]>=limit[1]
                    assert 0<cal["counts"][t]<=cal["checked"] and cal["savings"][t]>0
                ask(b,"pressure",PROMPT,tokens=360,model=model)
                b.wait(lambda e:e["event"]=="delta" and e.get("id")=="pressure")
                b.send("pressure",level="warning")
                reduced=b.wait(lambda e:e.get("id")=="pressure" and e.get("precision",{}).get("level"),timeout=25)
                b.send("pressure",level="normal")
                out=b.done("pressure")
                assert out["text"]=="".join(e["text"] for e in b.events if e.get("id")=="pressure" and e["event"]=="delta")
                assert out["transitions"] and reduced["precision"]["level"] in (1,2)
                result.update(pressure="injected",transitions=out["transitions"],streamMatched=True)
                print("changes",out["transitions"],flush=True)
            else:
                assert cal["counts"]==[0,0,0] and cal["savings"]==[0,0,0]
            b.send("setPrecision",model=model,mode=str(probe["bits"]))
            b.wait(lambda e:e["event"]=="precisionSaved")
            ask(b,"locked",TEST,model=model,tokens=44)
            fixed=b.done("locked")
            assert fixed["precisionLevel"]==0 and not fixed["transitions"] and fixed["text"]==probe["text"]
            result["fixedMatched"]=True
            b.send("setPrecision",model=model,mode="auto")
            b.wait(lambda e:e["event"]=="precisionSaved")
        with session() as b:
            assert model in b.state()["installed"]
            ask(b,"again",TEST,model=model,tokens=44)
            assert b.done("again")["text"]==probe["text"]
            next_cal=b.state()["precisionLibrary"][model]["calibration"]
            assert next_cal["cached"] and next_cal["quality"]==cal["quality"]
            result["reused"]=True
        return result


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--engine",type=Path,required=True)
    p.add_argument("--model",required=True)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    args=p.parse_args()
    if not args.source.is_dir() or not args.model or Path(args.model).name!=args.model or args.model=="..":
        p.error("A single model ID and its installed directory are required.")
    result=check(args.engine,args.model,args.source)
    args.out.write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
    print(args.model,"PASS")
