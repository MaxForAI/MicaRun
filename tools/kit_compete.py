"""Paired turn-order measurements with two application keys per isolated host."""
import argparse
import json
from pathlib import Path
import secrets
import statistics
import tempfile

from kit_bench import launch
from kit_delivery import Client, call
from kit_quota import backlog
from kit_smoke import ROOT, prompt
from kit_termination import PROMPTS


def measure(engine, home, lang, answers):
    with launch(engine,home) as (owner,_,_):
        ep=call(owner,"startAPI",port=0)["endpoint"]
        a,b=(Client(ep,secrets.token_hex(32)) for _ in range(2))
        short="你好！" if lang=="zh" else "Hello!"
        warm=call(owner,"chat",args=prompt(short,12))
        assert warm["model"]=="gemma3-270m-dwq" and warm["bits"]==4
        result=backlog(a,b,PROMPTS[lang],short=short,answers=answers)
        assert len(answers)==9 and not a.request()["data"] and not b.request()["data"]
        assert call(owner,"release")["state"]["workers"]==0
        return result


def run(reference, candidate, rounds):
    rows=[]
    for trial in range(rounds):
        for index, lang in enumerate(PROMPTS):
            engines=[("reference",reference),("candidate",candidate)]
            if (trial+index)%2:
                engines.reverse()
            row=dict(language=lang,trial=trial+1,first=engines[0][0])
            outputs={}
            for name,engine in engines:
                with tempfile.TemporaryDirectory(prefix="MicaRun-turns-") as folder:
                    outputs[name]=[]
                    row[name]=measure(engine,Path(folder)/"data",lang,outputs[name])
            assert outputs["reference"]==outputs["candidate"]
            row.update(matchedResults=9,workersAfterRelease=0)
            print(row,flush=True)
            rows.append(row)
    metrics=("observedMs","olderCompletedAtObservation","batchMs")
    summary={lang:{version:{key:statistics.median(row[version][key] for row in rows
                        if row["language"]==lang) for key in metrics}
                   for version in ("reference","candidate")} for lang in PROMPTS}
    return dict(model="gemma3-270m-dwq",bits=4,olderCount=8,olderMaxTokens=64,
                shortMaxTokens=12,pollIntervalMs=10,medians=summary,trials=rows)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--reference",required=True,type=Path)
    parser.add_argument("--engine",type=Path,default=ROOT/"dist/MicaRunKit-Text/engine")
    parser.add_argument("--rounds",type=int,default=3,choices=range(1,11))
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    result=run(args.reference.resolve(),args.engine.resolve(),args.rounds)
    print(json.dumps(result["medians"],indent=2))
    if args.output:
        args.output.write_text(json.dumps(result,indent=2)+"\n")
    for row in result["trials"]:
        assert row["reference"]["olderCompletedAtObservation"]==8
        b=row["candidate"]
        assert b["olderCompletedAtObservation"]<=b["olderCompletedBeforeSubmit"]+1,b
