"""Use a small private admission budget and the real P14 to test reuse across prompts."""
import argparse
import json
from pathlib import Path
import queue
import sys
import tempfile
import time

from smoke import check_pid_gone

BASE = Path(__file__).resolve().parents[1]


def measure(root, weights, temp):
    sys.path.insert(0, str(root))
    from micarun.catalog import read_catalog
    from micarun.controller import Controller
    from micarun.elastic import ELASTIC_ID
    from micarun.engines import Engines
    from micarun.machine import Mac, MIB
    from micarun.p14 import descriptor
    models = read_catalog(root / "catalog.json")
    models[ELASTIC_ID] = descriptor()
    paths = {k: (root if m["bundled"] else temp) / "models" / k for k,m in models.items()}
    paths[ELASTIC_ID] = weights
    machine = Mac()
    events = queue.Queue()
    engine = Engines(root, temp, models, paths, python=root / "python/bin/python3.13")
    control = Controller(machine, engine, events.put, settings={"idle":120})
    data = dict(chip=machine.chip, model=ELASTIC_ID, budgetMiB=14600, turns=[])
    prompt = "从第一项开始，用中文逐项介绍一百个不同的中国城市。每行写一个带序号的城市名和三条详细的旅游建议。"

    def wait(test, timeout=130):
        end = time.monotonic() + timeout
        while True:
            event = events.get(timeout=max(.01,end - time.monotonic()))
            if event["event"] in {"error","failed"}:
                raise AssertionError(event)
            if test(event):
                return event

    def ask(name, limit):
        return control.submit(name,"chat",dict(model=ELASTIC_ID, maxTokens=limit, temperature=0,
                           messages=[dict(role="user",content=prompt)]))

    try:
        deadline = time.monotonic() + 240
        while machine.pressure() != "normal" or (machine.available() or 0) < 17500*MIB:
            if time.monotonic() > deadline:
                raise RuntimeError("Insufficient headroom for the full restoration check.")
            time.sleep(2)
        with control.condition:
            regular = control.cap
            control.cap = data["budgetMiB"] * MIB
        previous = None
        for name in ("first", "second"):
            task = ask(name, 36)
            done = wait(lambda e:e.get("id")==name and e["event"]=="done")
            state = control.snapshot()
            pid = state["workers"]["chat"]
            assert (previous is None) == done["cold"]
            assert previous is None or pid == previous
            previous = pid
            assert state["precision"]["level"] == 2 and task.target == 2
            assert not done["transitions"] and done["tokens"] > 0 and done["text"].strip()
            assert task.charge == 13800*MIB
            row = dict(cold=done["cold"], tokens=done["tokens"], tier=task.target,
                       reloads=len(done["transitions"]), charge=task.charge,
                       physical=machine.footprint(pid), active=state["activeBytes"], firstMs=done["visibleMs"])
            data["turns"].append(row)
            print("PASS", name, row, flush=True)
        with control.condition:
            control.cap = regular
            start = time.monotonic()
            ask("long", 1000)
        wait(lambda e:e.get("id")=="long" and e["event"]=="delta")
        change = wait(lambda e:e.get("id")=="long" and e.get("precision"))["precision"]
        ms = round((time.monotonic()-start)*1000)
        assert ms >= 3990 and change["level"] == 0 and change["after"] > change["before"]
        assert change["after"] - change["before"] == 1320*MIB
        wait(lambda e:e.get("id")=="long" and e["event"]=="delta")
        assert control.snapshot()["workers"]["chat"] == previous
        data.update(sameProcess=True, restoreAfterMs=ms, transition=change,
                    restoredPhysical=machine.footprint(previous))
        print("PASS higher budget restored planes after", ms, "ms with the same worker", flush=True)
        control.cancel("long")
        wait(lambda e:e.get("id")=="long" and e["event"]=="cancelled")
        check_pid_gone(previous)
        data["workerExited"] = True
        assert not engine.pids()
        return data
    finally:
        control.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine",type=Path,default=BASE/"dist/full/MicaRun.app/Contents/Resources/engine")
    parser.add_argument("--weights",type=Path,default=BASE/".build/p14-home/support/models/qwen36-35b-p14")
    parser.add_argument("--output",type=Path,default=BASE/".build/warm-p14.json")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        report = measure(args.engine.resolve(), args.weights.resolve(), Path(tmp))
    args.output.write_text(json.dumps(report,indent=2)+"\n")
