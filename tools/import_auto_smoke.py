"""Admit a separately fingerprinted offline MLX folder and invalidate its evidence.

This probe requires a compatible chat checkpoint that can pass two short
checks per language. Never modify the original or the user's library.
"""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

from smoke import ask, Bridge

PROMPTS={"zh":"请用中文问好。","en":"Say hello.","ja":"こんにちは。","ko":"안녕하세요."}


def verify(engine, source):
    engine=engine.resolve()
    original=hashlib.sha256((source/"config.json").read_bytes()).digest()
    with tempfile.TemporaryDirectory(prefix="MicaRun-Import-") as base:
        root=Path(base).resolve()
        fixture=root/"Local MLX"
        subprocess.run(["/bin/cp","-cR",str(source.resolve()),str(fixture)],check=True)
        config=fixture/"config.json"
        assert config.is_file() and not config.is_symlink()
        # A trailing newline changes the package digest without changing semantics.
        config.write_bytes(config.read_bytes()+b"\n")
        def open_app():
            return closing(Bridge(engine/"python/bin/python3.13",engine,root))
        with open_app() as b:
            starter=b.state()["installed"][0]
            b.send("importMLX",folder=str(fixture))
            event=b.wait(lambda e:e["event"]=="store" and "result" in e,timeout=180)
            assert event["result"]=="installed" and event["name"].startswith("mlx-")
            name=event["name"]
            initial=next(e for e in reversed(b.events) if e["event"]=="quality")["items"][name]
            assert not initial["enabled"] and not initial["reports"]
            b.send("autoCandidate",model=name,enabled=True)
            b.wait(lambda e:e["event"]=="quality" and e["current"] and e["current"]["model"]==name)
            done=b.wait(lambda e:e["event"]=="quality" and not e["current"],timeout=750)["items"][name]
            assert done["enabled"] and done["reports"],done.get("problem")
            report=next(iter(done["reports"].values()))
            result=dict(bits=report["bits"],scores={k:v["score"] for k,v in report["languages"].items()})
            print("Imported model checks",result,flush=True)
        with open_app() as b:
            q=b.wait(lambda e:e["event"]=="quality")
            assert q["items"][name]["enabled"] and q["items"][name]["reports"]==done["reports"]
            result["selected"]={}
            for code,prompt in PROMPTS.items():
                ask(b,code,prompt,tokens=55)
                response=b.done(code)
                expected=name if report["languages"][code]["eligible"] else starter
                assert response["model"]==expected and response["text"].strip()
                result["selected"][code]=response["model"]==name
            b.send("autoCandidate",model=name,enabled=False)
            b.wait(lambda e:e["event"]=="quality" and not e["items"][name]["enabled"])
            ask(b,"auto",PROMPTS["en"])
            assert b.done("auto")["model"]==starter
            ask(b,"pinned",PROMPTS["en"],model=name)
            assert b.done("pinned")["model"]==name
            result.update(pinned=True,excluded=True)
            b.send("autoCandidate",model=name,enabled=True)
            b.wait(lambda e:e["event"]=="quality" and e["items"][name]["enabled"])
        # Change only the disposable managed copy. The old score must not outlive it.
        saved=root/"support"/"models"/name/"config.json"
        assert saved.resolve().parent==saved.parent and saved.read_bytes().endswith(b"\n")
        saved.write_bytes(saved.read_bytes()[:-1]+b" ")
        with open_app() as b:
            snap=b.wait(lambda e:e["event"]=="quality")["items"].get(name)
            assert not snap or not (snap["enabled"] or snap["reports"])
            ask(b,"changed",PROMPTS["en"])
            assert b.done("changed")["model"]==starter
            result.update(invalidated=True)
        assert hashlib.sha256((source/"config.json").read_bytes()).digest()==original
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("engine",type=Path)
    parser.add_argument("source",type=Path)
    parser.add_argument("--out",type=Path)
    options=parser.parse_args()
    summary=verify(options.engine,options.source)
    print("PASS",summary)
    if options.out:
        options.out.write_text(json.dumps(summary,indent=2)+"\n")
