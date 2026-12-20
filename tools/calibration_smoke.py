"""Exercise both the welcome model and a model outside the catalog in a disposable, offline library."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import tempfile

from smoke import Bridge, ask


def main():
    p=argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    p.add_argument("fixture",type=Path,help="A compatible local MLX folder for testing, never modified")
    p.add_argument("--expect-rejected-four",action="store_true",
                   help="Check automatic rejection on a source known to drift at both 4-bit group sizes")
    args=p.parse_args()
    root=args.root.resolve()
    result={}
    def session():
        return closing(Bridge(root/"python/bin/python3.13",root,home))

    with tempfile.TemporaryDirectory(prefix="MicaRun Calibration ") as path:
        home=Path(path)
        with session() as b:
            starter=b.state()["installed"][0]
            ask(b,"hello","こんにちは。",model=starter)
            assert b.done("hello")["text"]
            info=b.state()["precisionLibrary"][starter]
            result["starter"]=info["calibration"]
            print("starter",info["inspection"],result["starter"],flush=True)
            b.send("importMLX",folder=str(args.fixture.resolve()))
            e=b.wait(lambda e:e["event"]=="store" and "result" in e)
            assert e["result"]=="installed",e
            model=e["name"]
            assert model.startswith("mlx-")
            b.send("settings",idle=120,deep=True)
            ask(b,"first","你好，请用中文问好。",model=model)
            assert b.done("first")["text"]
            info=b.state()["precisionLibrary"][model]
            original=max(int(x) for x in info["choices"] if x.isdigit())
            copy=8 if original==16 else min(4,original-1)
            result["architecture"]=info["inspection"]["architecture"]
            result["original"]=original
            result["copyBits"]=copy
            result["unknown"]=info["calibration"]
            print("unlisted model",model,info["inspection"],result["unknown"],flush=True)
            assert result["unknown"]["status"]=="calibrated"
            text="Print the integers 1 through 300 in order, separated by commas. Start with 1, 2, 3,"
            ask(b,"long",text,tokens=600,model=model)
            b.wait(lambda e:e["event"]=="delta" and e["id"]=="long")
            b.send("pressure",level="warning")
            b.wait(lambda e:e.get("id")=="long" and e.get("precision",{}).get("level")==2,timeout=20)
            b.send("pressure",level="normal")
            done=b.done("long")
            assert done["text"]=="".join(e["text"] for e in b.events if e["event"]=="delta" and e["id"]=="long")
            result["shift"]=done["transitions"]
            print("shift",result["shift"],flush=True)
            b.send("setPrecision",model=model,mode=str(original))
            b.wait(lambda e:e["event"]=="precisionSaved")
            ask(b,"original",text,tokens=48,model=model)
            fixed=b.done("original")
            assert fixed["precisionLevel"]==0
            b.send("setPrecision",model=model,mode="auto")
            b.wait(lambda e:e["event"]=="precisionSaved")
        with session() as b:
            assert model in b.state()["installed"]
            ask(b,"cache",text,tokens=48,model=model)
            assert b.done("cache")["text"]==fixed["text"]
            result["cache"]=b.state()["precisionLibrary"][model]["calibration"]["cached"]
            assert result["cache"]
            if args.expect_rejected_four:
                b.submit("reject","quantize",model=model,bits=4,useAuto=True)
                outcome=b.wait(lambda e:e.get("id")=="reject" and e["event"] in ("done","failed"))
                assert outcome.get("message")=="低精度副本未通过自动校准，已保留原精度。"
                assert any(e.get("id")=="reject" and e.get("label")=="正在用更小的分组重新校准 4 位副本"
                           for e in b.events)
                library=b.state()["precisionLibrary"][model]
                assert "4" not in library["versions"] and library["mode"]=="auto"
                assert not list((home/"support/unfinished").glob("*/task.json"))
                ask(b,"after-rejection",text,tokens=48,model=model)
                assert b.done("after-rejection")["text"]==fixed["text"]
                result["rejectedFour"]=dict(regrouped=True,noCopy=True,originalPreserved=True)
            b.submit("pack","quantize",model=model,bits=copy)
            packed=b.done("pack")
            result["packedBytes"]=packed["bytes"]
            result["checks"]=packed["check"]
            ask(b,"packed","Hello!",model=model)
            reply=b.done("packed")
            assert reply["bits"]==copy and reply["text"]
            b.send("removePrecision",model=model,bits=copy)
            b.wait(lambda e:e["event"]=="precisionRemoved")
            b.send("removeModel",model=model)
            b.wait(lambda e:e["event"]=="store" and e.get("result")=="removed")
            assert model not in b.state()["installed"]
    print(json.dumps(result,ensure_ascii=False))

if __name__=="__main__":
    main()
