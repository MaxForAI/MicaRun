"""Run the release CLI through pipes with no access to an existing app library."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

from kit_prefix import PROMPTS
from kit_smoke import ROOT


def trial(cli,engine,data,model,lang,prompt,repeat):
    data.mkdir()
    if model:
        (data/"models").mkdir()
        (data/".micarunkit").write_text("MicaRunKit-1\n")
        subprocess.run(["/bin/cp","-cR",model,data/"models"/model.name],check=True)
    cmd=[cli,"--data",data,"--engine",engine,"--model",model.name if model else "auto","--precision","source",
         "ask","--jsonl","--cache","adaptive-ssd"]
    line=json.dumps(dict(text=prompt,maxTokens=16,temperature=0),ensure_ascii=False)+"\n"
    def invoke(count):
        p=subprocess.run(cmd,input=line*count,text=True,capture_output=True,timeout=180)
        if p.returncode:
            raise RuntimeError(p.stderr[:240])
        results=[json.loads(r) for r in p.stdout.splitlines()]
        assert [v["index"] for v in results]==list(range(1,count+1))
        return results
    first,second=invoke(2)
    assert first["diskDecision"]=="firstUse" and not first["diskSaved"] and first["cacheSource"]=="none"
    assert not second["cold"] and second["cacheSource"]=="memory" and second["prefixTokens"]>=512
    assert second["diskDecision"] in ("stored","cheapPrefill")
    stored=second["diskDecision"]=="stored"
    assert second["diskSaved"]==stored
    third=invoke(1)[0]
    assert third["cold"] and third["cacheSource"]==("ssd" if stored else "none")
    assert first["text"]==second["text"]==third["text"] and first["text"]
    for result in (first,second,third):
        result.pop("text")
    print(first["model"],lang,repeat,first["diskDecision"],second["diskDecision"],third["cacheSource"],flush=True)
    return dict(language=lang,trial=repeat,matched=True,first=first,second=second,restart=third)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--cli",type=Path,default=ROOT/"dist/MicaRunKit/micactl")
    p.add_argument("--engine",type=Path,default=ROOT/"dist/MicaRunKit/engine")
    p.add_argument("--model-dir",type=Path)
    p.add_argument("--rounds",type=int,default=1,choices=range(1,11))
    p.add_argument("--output",type=Path)
    args=p.parse_args()
    rows=[]
    for model in ([None,args.model_dir.resolve()] if args.model_dir else [None]):
        for lang,prompt,_ in PROMPTS:
            for n in range(1,args.rounds+1):
                with tempfile.TemporaryDirectory(prefix="MicaRun-lines-") as root:
                    rows.append(trial(args.cli.resolve(),args.engine.resolve(),Path(root)/"kit",model,lang,prompt,n))
    if args.output:
        args.output.write_text(json.dumps(rows,indent=2)+"\n")


if __name__=="__main__":
    main()
