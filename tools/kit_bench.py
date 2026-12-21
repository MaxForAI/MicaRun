"""Repeatable text, admission and memory probes against exported local kits."""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import socket
import statistics
import subprocess
import sys
import tempfile
import time

from kit_smoke import ROOT, Connection, attach, engine_cmd, prompt
sys.path.insert(0, str(ROOT/"runtime"))
from micarun.machine import Mac, MIB

GREET = "Say good morning in English."
LONG = {
    "zh": "请写一篇很长的故事，描述雨后去森林里旅行，故事至少写五百字，分成五段。第一段从雨停了开始。",
    "en": "Write a long five-paragraph story about travelling into the forest after a rainstorm. Use at least 500 words. Start with The rain stopped.",
}


@contextmanager
def launch(engine, data, *, shared=False, cap=None):
    args = engine_cmd(engine, data)
    if shared:
        args += ["--shared"]
    if cap:
        args += ["--cap-mib", str(cap)]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        try:
            conn = Connection(child.stdout, child.stdin)
            hello = conn.wait(None, "ready")[1]
            assert hello["state"]["workers"] == 0
            yield conn, child.pid, hello
        finally:
            child.stdin.close()
            assert child.wait(timeout=18) == 0


def compare(engine, base, machine):
    result = {}
    for mode in ("private", "shared"):
        with launch(engine, base/mode, shared=mode=="shared") as (first, pid, info):
            result[mode] = dict(emptyHostBytes=machine.footprint(pid), workerSamples=[], hostSamples=[])
            settings = result[mode]
            first.call("warm", "warm")

            def pair(second, pids):
                for n in range(4):
                    for conn in (first,second):
                        row = conn.call(f"greet{n}", "chat", args=prompt(GREET,32))
                        assert row["model"] == starter and row["bits"] == 4 and not row["cold"]
                    if n:
                        states = [c.call(f"status{n}", "status")["state"] for c in
                                  ([first,second] if mode=="private" else [first])]
                        assert all(st["workers"]==1 and st["footprint"] > 0 for st in states)
                        settings["workerSamples"].append(sum(st["footprint"] for st in states))
                        settings["hostSamples"].append(sum(machine.footprint(p) for p in pids))
                        settings.update(workers=len(states), caps=[s["cap"] for s in states])
                assert first.call("release","release")["state"]["workers"] == 0
                settings["afterReleaseHostBytes"] = machine.footprint(pid)
                settings["afterReleaseWorkers"] = 0
            starter = next(m["id"] for m in info["models"] if m["kind"] == "chat" and m["bundled"])
            if mode == "private":
                with launch(engine, base/"another") as (second,pid2,_):
                    second.call("warm","warm")
                    pair(second, (pid,pid2))
                    assert second.call("release","release")["state"]["workers"] == 0
            else:
                invitation = first.call("grant", "invite", name="second", scopes=["chat"])["invitation"]
                sock, second = attach(invitation)
                try:
                    second.wait(None,"ready")
                    pair(second, (pid,))
                finally:
                    sock.shutdown(socket.SHUT_RDWR)
                    sock.close()
            settings.update(workerMedian=statistics.median(settings["workerSamples"]),
                            hostMedian=statistics.median(settings["hostSamples"]))
            print(mode,settings["workers"],"worker MiB",round(settings["workerMedian"]/MIB,2),
                  "host MiB",round(settings["hostMedian"]/MIB,2),flush=True)
    return result


def steady(engines, base):
    values = []
    refs = {}
    for index, engine in enumerate(engines):
        with launch(engine, base/f"steady{index}") as (c,_,hello):
            c.call("warm","warm")
            for lang, text in LONG.items():
                c.call("prepare"+lang,"chat",args=prompt(text, 32))
            for repeat in range(3):
                for lang, text in LONG.items():
                    key = f"{lang}{repeat}"
                    started = c.send(key,"chat", args=prompt(text, 128))
                    stamp,_ = c.wait(key,"delta")
                    end, row = c.wait(key)
                    assert not row["cold"] and row["text"] == "".join(p["text"] for p in c.packets(key,"delta"))
                    digest = hashlib.sha256(row["text"].encode()).hexdigest()
                    refs.setdefault(lang,digest)
                    values.append(dict(version=hello["version"],lang=lang,trial=repeat+1,
                                       firstMs=round((stamp-started)*1000),totalMs=round((end-started)*1000),
                                       model=row["model"],bits=row["bits"],tokens=row["tokens"],
                                       tps=row["tps"],match=digest==refs[lang]))
            assert c.call("release","release")["state"]["workers"] == 0
            print(hello["version"],[(v["lang"],v["tokens"],v["tps"],v["match"]) for v in values[-6:]],flush=True)
    return values


def tight(engine, base):
    limits = []
    for cap in (512, 1100):
        with launch(engine, base/f"limited{cap}", cap=cap) as (c,_,hello):
            advice = c.call("recommend","recommend")["recommendation"]
            plan = c.call("plan","plan",kind="chat",args=prompt(GREET,32))["plan"]
            if cap == 512:
                assert plan["action"] == "reject" and not advice["ready"] and not advice["suggested"]
                c.send("no","chat",args=prompt(GREET,32))
                c.wait("no","failed",timeout=5)
                assert not c.call("state","status")["state"]["workers"]
            else:
                assert plan["action"] == "run" and advice["ready"] == plan["model"]
                assert c.call("yes","chat",args=prompt(GREET,32))["text"]
                assert not c.call("free","release")["state"]["workers"]
            limits.append(dict(capMiB=cap, decision=plan["action"], ready=advice["ready"],
                               workersAfterRelease=0))
    print("PASS hard ceilings", limits, flush=True)
    return limits


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--engine", type=Path, default=ROOT/"dist/MicaRunKit/engine")
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--output",type=Path)
    options=parser.parse_args()
    engine=options.engine.resolve()
    machine=Mac()
    report=dict(chip=machine.chip,ramBytes=machine.total)
    with tempfile.TemporaryDirectory(prefix="MicaRun memory ") as tmp:
        base=Path(tmp)
        report["memory"]=compare(engine,base,machine)
        report["limits"]=tight(engine,base)
        report["steady"]=steady([engine, options.reference.resolve(), options.reference.resolve(), engine]
                                if options.reference else [engine],base)
    if options.output:
        options.output.write_text(json.dumps(report,indent=2)+"\n")
