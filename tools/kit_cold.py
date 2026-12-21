"""Compare weight verification and real cold-start time with a selected local pack."""
import argparse
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import os

from kit_bench import ROOT, launch, prompt

QUERIES = dict(zh="用中文说一句早上好。", en="Say good morning in English.")


def check_gate(engine):
    """Neither EOF nor an unexpected line can access the non-existent model."""
    cmd = [engine/"python/bin/python3.13", "-I", "-B", "-u", engine/"worker.py",
           engine/"missing", "4096", str(os.getpid()), "0", "text", "--await-verified"]
    for signal in (b"", b"start\n"):
        child = subprocess.run(cmd, input=signal, stdout=subprocess.PIPE, timeout=35)
        assert child.returncode == 0 and not child.stdout
    print("PASS validation barrier rejects EOF and unknown command before model access", flush=True)


def compare(engines, folder, pack):
    rows, answers = [], {}
    name = pack.name
    with ExitStack() as group:
        clients = {}
        for label, engine in engines.items():
            client, _, _ = group.enter_context(launch(engine, folder/label))
            installed = client.call("install", "install", approved=True, method="local",
                                    model=name, directory=str(pack))
            assert installed["result"] == "installed"
            clients[label] = client
        for n in range(3):
            for lang, text in QUERIES.items():
                for label in (list(clients) if lang=="zh" else list(clients)[::-1]):
                    client = clients[label]
                    key = lang+str(n)
                    started = client.send(key,"chat",args=prompt(text,32,name))
                    tick,_ = client.wait(key,"delta")
                    _, row = client.wait(key)
                    assert row["model"] == name and row["cold"] and row["text"]
                    digest = hashlib.sha256(row["text"].encode()).hexdigest()
                    answers.setdefault(lang,digest)
                    sample = dict(model=name,language=lang,trial=n+1,mode=label,
                                  firstTextMs=round((tick-started)*1000), verifyMs=row.get("verifyMs"),
                                  loadMs=row.get("loadMs"), match=answers[lang]==digest)
                    rows.append(sample)
                    assert client.call("release-"+key,"release")["state"]["workers"] == 0
                    print(sample,flush=True)
    return rows


def fresh(engines, folder, pack):
    """A new independent host and empty calibration directory for every cold start."""
    rows, answers = [], {}
    name = pack.name
    assert pack.is_dir() and not pack.is_symlink()
    for n in range(3):
        for lang, text in QUERIES.items():
            for label in (list(engines) if (n+int(lang=="en"))%2==0 else list(engines)[::-1]):
                data = folder / f"{label}-{lang}-{n}"
                (data/"models").mkdir(parents=True)
                (data/".micarunkit").write_text("MicaRunKit-1\n")
                subprocess.run(["/bin/cp","-cR",pack,data/"models"/name],check=True)
                with launch(engines[label], data) as (client, _, hello):
                    for phase in ("fresh","warm"):
                        started = client.send(phase,"chat",args=prompt(text,32,name))
                        tick,_ = client.wait(phase,"delta")
                        _,row = client.wait(phase)
                        assert row["model"] == name and row["cold"] == (phase=="fresh") and row["text"]
                        digest = hashlib.sha256(row["text"].encode()).hexdigest()
                        answers.setdefault(lang,digest)
                        item = dict(model=name,version=hello["version"],mode=label,language=lang,
                                    trial=n+1,phase=phase,bits=row["bits"],tokens=row["tokens"],
                                    firstTextMs=round((tick-started)*1000),verifyMs=row.get("verifyMs"),
                                    loadMs=row.get("loadMs"),match=answers[lang]==digest)
                        rows.append(item)
                        print(hello["version"],name,lang,n+1,phase,item["firstTextMs"],item["match"],flush=True)
                    assert client.call("release","release")["state"]["workers"]==0
    return rows


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--engine",type=Path,default=ROOT/"dist/MicaRunKit/engine")
    p.add_argument("--reference",type=Path)
    p.add_argument("--fresh",action="store_true",help="Use isolated data directories, including for v0.15")
    p.add_argument("--pack",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    args = p.parse_args()
    engine = args.engine.resolve()
    check_gate(engine)
    with tempfile.TemporaryDirectory(prefix="MicaRun cold ") as temp:
        variants = {"current":engine}
        if args.reference:
            variants["reference"] = args.reference.resolve()
        data = (fresh if args.fresh else compare)(variants,Path(temp),args.pack.resolve())
        args.output.write_text(json.dumps(data,indent=2)+"\n")
    assert all(row["match"] for row in data)
