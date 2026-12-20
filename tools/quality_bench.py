"""Exercise native model checks in an isolated library, with no exposure to user prompts."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import subprocess
import tempfile
from smoke import Bridge


def run_quality(engine, model, source, output, *, parent=None, prepare=None):
    engine = Path(engine).resolve()
    with tempfile.TemporaryDirectory(prefix="MicaRun-Quality-",dir=parent) as tmp:
        home = Path(tmp).resolve()
        if source:
            managed = home / "support" / "models"
            managed.mkdir(parents=True, mode=0o700)
            subprocess.run(["/bin/cp", "-cR", str(source), str(managed/model)], check=True)
        if prepare:
            prepare(home / "support" / "models" / model)
        def bridge():
            return Bridge(engine/"python/bin/python3.13", engine, home)
        with closing(bridge()) as b:
            state = b.state()
            assert model in state["installed"]
            print(model, state["chip"], state["total"], state["available"], state["pressure"], flush=True)
            q = b.wait(lambda e:e["event"]=="quality")
            if q["items"][model]["enabled"]:
                b.send("checkQuality", model=model)
            else:
                b.send("autoCandidate", model=model, enabled=True)
            started = False
            while True:
                e = b.wait(lambda e:e["event"]=="quality",timeout=720)
                if e["current"]:
                    started = True
                    print(e["current"],flush=True)
                elif started:
                    result = e["items"][model]
                    break
            assert result["reports"], result["problem"]
            report = next(iter(result["reports"].values()))
            assert set(report["languages"]) == {"zh","en","ja","ko"}
            assert all(len(x["tested"])==5 and x["peak"]>0 for x in report["languages"].values())
            assert result["enabled"] == any(x["eligible"] for x in report["languages"].values())
            b.send("pause")
            b.wait(lambda e:e["event"]=="released")
            b.state(paused=True, workers={})
        with closing(bridge()) as b:
            quality = b.wait(lambda e:e["event"]=="quality")
            restored = quality["items"][model]
            assert restored["enabled"] == result["enabled"] and restored["reports"] == result["reports"]
            b.send("autoCandidate",model=model,enabled=False)
            b.wait(lambda e:e["event"]=="quality" and not e["items"][model]["enabled"])
        with closing(bridge()) as b:
            snap = b.wait(lambda e:e["event"]=="quality")
            assert not snap["items"][model]["enabled"]
        data = dict(device=state["chip"], total=state["total"], model=model,
                    **{k:v for k,v in report.items() if k!="key"})
        output.write_text(json.dumps(data, indent=2, ensure_ascii=False)+"\n")
        print(model, "verified", {k:(v["score"],v["firstMs"],v["peak"]) for k,v in report["languages"].items()})


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--engine",type=Path,default=Path("dist/full/MicaRun.app/Contents/Resources/engine"))
    parser.add_argument("--model",required=True)
    parser.add_argument("--source",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--parent",type=Path)
    args=parser.parse_args()
    if args.source and not args.source.is_dir():
        parser.error("No model directory")
    if not args.model.isascii() or not args.model.replace("-","").isalnum():
        parser.error("Invalid model ID")
    run_quality(args.engine, args.model, args.source, args.output, parent=args.parent)
