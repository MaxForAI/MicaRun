"""Measure a live, otherwise untouched SDK host after its last worker exits.

Reads only the test subprocess, via macOS rusage_info_v6 and ps. The reported
process energy delta is not a battery, display or whole-device power estimate.
"""
import argparse
from contextlib import ExitStack
import ctypes
import json
from pathlib import Path
import subprocess
import tempfile
import time

from kit_bench import ROOT, Mac, launch, prompt


def sample(mac, pid):
    # Darwin <sys/resource.h>, rusage_info_v6 includes ri_energy_nj.
    usage = (ctypes.c_uint64 * 64)()
    extended = mac.proc.proc_pid_rusage(pid, 6, ctypes.byref(usage)) == 0
    if not extended and mac.proc.proc_pid_rusage(pid, 2, ctypes.byref(usage)) != 0:
        raise RuntimeError("Host process telemetry unavailable")
    text = subprocess.check_output(["/bin/ps", "-p", str(pid), "-o", "time="], text=True).strip()
    total = 0
    for part in text.split(":"):
        total = 60*total + float(part)
    return dict(time=time.monotonic(), footprint=usage[9], cpuSeconds=total,
                wakeups=usage[5], packageWakeups=usage[4], energyNJ=usage[42] if extended else None)


def run(engines, base, seconds):
    mac, results = Mac(), {}
    with ExitStack() as group:
        hosts = []
        for idx, engine in enumerate(engines):
            client, pid, info = group.enter_context(launch(engine,base/f"host{idx}"))
            model = client.call("warm", "warm")["model"]
            reply = client.call("hello","chat",args=prompt("Greet me.",12,model))
            assert reply["text"]
            then = time.monotonic()
            state = client.call("active","status")["state"]
            assert state["workers"] == 1 and state["idle"] == 30
            hosts.append((client,pid,info["version"],then))
            results[info["version"]] = dict(loadedWorkerBytes=state["footprint"],windows=[])
        for client, pid, version, start in hosts:
            stamp,packet = client.wait(None, "state", predicate=lambda p:p["state"]["workers"] == 0,
                                       after=start,timeout=53)
            secondsToExit = stamp-start
            states = [(round(t-start,2),e["state"]["pressure"], e["state"].get("calibration"))
                      for t,e in client.events if start <= t <= stamp and e["event"] == "state"]
            assert 28 < secondsToExit < 46, (version, secondsToExit, states[-12:])
            results[version].update(idleReleaseS=round(secondsToExit,3), workers=0,
                                    pressureAtExit=packet["state"]["pressure"])
            print(version, "workers unloaded at", round(secondsToExit,2), flush=True)
        initial = [sample(mac,pid) for _,pid,_,_ in hosts]
        for window in range(3):
            time.sleep(seconds)
            for i, (client, pid, version, start) in enumerate(hosts):
                before = initial[i]
                after = initial[i] = sample(mac,pid)
                elapsed = after["time"] - before["time"]
                delta = after["energyNJ"] - before["energyNJ"] if after["energyNJ"] else None
                result = dict(elapsed=round(elapsed,3), hostBytes=after["footprint"],
                              interruptWakeups=after["wakeups"]-before["wakeups"],
                              packageWakeups=after["packageWakeups"]-before["packageWakeups"],
                              cpuSeconds=round(after["cpuSeconds"]-before["cpuSeconds"],3),
                              energyNanojoules=delta,
                              estimatedHostMilliwatts=round(delta/elapsed/1e6,4) if delta else None)
                results[version]["windows"].append(result)
                print(version, window+1, result, flush=True)
        for client, pid, version, _ in hosts:
            assert client.call("end", "status")["state"]["workers"] == 0
    return results


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--reference",type=Path)
    p.add_argument("--engine",type=Path,default=ROOT/"dist/MicaRunKit/engine")
    p.add_argument("--seconds",type=int,default=60)
    p.add_argument("--output",type=Path,required=True)
    args = p.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRun idle ") as temp:
        result = run([e.resolve() for e in (args.reference,args.engine) if e], Path(temp),args.seconds)
    args.output.write_text(json.dumps(result,indent=2)+"\n")
