"""Exercise real Swift CLI, loopback HTTP and embedded clients in one disposable runtime."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import statistics
import tempfile
import time

from api_smoke import check_closed
from kit_bench import LONG, Mac, launch
from kit_endpoint import CHAT, RUNTIME, cli, http
from kit_shared import close, reclaimed
from kit_smoke import ROOT, attach, prompt


def stream_finished(peer, key):
    _, result = peer.wait(key)
    assert result["text"] and result["text"] == "".join(
        e["text"] for e in peer.packets(key, "delta")
    )
    assert len(peer.packets(key, "done")) == 1
    return result


def cycle(owner, pool, ep, exe, number, lang):
    """Open a new guest on each pass so leaked sessions become visible."""
    # IDs must be unique within a connection. Reuse one across different clients
    # to check that a caller cannot interrupt another client's work by ID.
    key = f"same-{number}"
    invitation = owner.call(f"invite-{number}", "invite", name="reader", scopes=["chat"], ttl=90)
    sock, guest = attach(invitation["invitation"])
    try:
        ready = guest.wait(None, "ready")[1]
        assert ready["capabilities"] == ["chat"] and "ssdCache" not in ready["features"]
        guest.send(key, "chat", args=prompt(LONG[lang], 256), background=True)
        guest.wait(key, "delta")
        assert not owner.call(f"foreign-{number}", "cancel", target=key)["accepted"]
        text = "用一句话说早上好。" if lang == "zh" else "Say good morning in one sentence."
        start = owner.send(key, "chat", args=prompt(text, 32))
        body = dict(messages=prompt(text)["messages"], max_tokens=32, temperature=0, stream=True)
        rest = pool.submit(http, ep, CHAT, body)
        swift = pool.submit(cli, exe, ep, ["ask", text])
        tick, _ = owner.wait(key, "delta")
        front = stream_finished(owner, key)
        assert rest.result(timeout=60).strip() and swift.result(timeout=60).strip()
        back = stream_finished(guest, key)
        assert not front["cold"] and back["resumed"] >= 1
        assert guest.call("tasks", "tasks")["tasks"] == []
        if number % 5 == 0:
            guest.send("cut", "chat", args=prompt(LONG[lang], 256))
            guest.wait("cut", "delta")
            assert guest.call("interrupt", "cancel", target="cut")["accepted"]
            guest.wait("cut", "cancelled")
            assert not guest.packets("cut", "done")
        return round((tick-start)*1000, 2), back["resumed"]
    finally:
        close(sock)


def quiescent(owner, clients):
    until = time.monotonic() + 8
    while True:
        key = "settled-" + str(time.monotonic_ns())
        state = owner.call(key, "status")["state"]
        if len(state["clients"]) == clients:
            return state
        assert time.monotonic() < until, "guest sessions did not drain"
        time.sleep(.05)


def run(engine, exe, base, seconds, period):
    machine = Mac()
    timings = {"zh": [], "en": []}
    host, worker = [], []
    rotations = resumes = n = 0
    with launch(engine, base, cap=2400) as (owner, pid, hello), ThreadPoolExecutor(2) as pool:
        start = time.monotonic()
        model = owner.call("load", "warm")["model"]
        ep = owner.call("start", "startAPI", port=0)["endpoint"]
        initial = owner.call("initial", "status")["state"]
        clients = len(initial["clients"])
        assert initial["workers"] == 1
        while n < 2 or time.monotonic()-start < seconds:
            cycle_start = time.monotonic()
            lang = ("zh", "en")[n % 2]
            n += 1
            # Completed replies are no longer needed by this test client.
            owner.events.clear()
            ms, times = cycle(owner, pool, ep, exe, n, lang)
            resumes += times
            timings[lang].append(ms)
            if n % 10 == 0:
                old = ep
                ep = owner.call(f"rotate-{n}", "rotateAPI")["endpoint"]
                http(old, RUNTIME, expected=401)
                rotations += 1
            state = quiescent(owner, clients)
            assert state["workers"] == 1 and state["warm"] == model and state["cap"] == initial["cap"]
            assert http(ep, RUNTIME)["workers"] == 1
            host.append(machine.footprint(pid))
            worker.append(state["footprint"])
            if n == 1 or n % 10 == 0:
                print("cycles", n, "resumes", resumes, "hostMiB", round(host[-1]/2**20, 1),
                      "workerMiB", round(worker[-1]/2**20, 1), flush=True)
            left = start + seconds - time.monotonic()
            if left > 0:
                time.sleep(max(0, min(left, cycle_start+period-time.monotonic())))
        elapsed = time.monotonic()-start
        assert not (base/"kv-cache").exists()
        owner.call("stop", "stopAPI")
        check_closed(ep["port"])
        idle = time.monotonic()
        stamp, _ = owner.wait(None, "state", timeout=55, after=idle,
                              predicate=lambda e: e["state"]["workers"] == 0)
        assert owner.call("confirm", "status")["state"]["workers"] == 0
    assert reclaimed(base)

    def memory(values):
        return dict(first=values[0], last=values[-1], maximum=max(values),
                    firstTenMedian=statistics.median(values[:10]),
                    lastTenMedian=statistics.median(values[-10:]))

    return dict(version=hello["version"], model=model, cycles=n, elapsedSeconds=round(elapsed, 1),
                foregroundMedianMs={k: round(statistics.median(v), 2) for k, v in timings.items()},
                clientRequests=n*4, guestCancellations=n//5, resumes=resumes, rotations=rotations,
                workerBytes=memory(worker), hostBytes=memory(host), idleObservedSeconds=round(stamp-idle, 2),
                workersAfterIdle=0, guestSessionsDrained=True, libraryReleased=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--engine", type=Path, default=ROOT/"dist/MicaRunKit-Text/engine")
    p.add_argument("--cli", type=Path, default=ROOT/"dist/MicaRunKit-Text/micactl")
    p.add_argument("--seconds", type=int, default=1200)
    p.add_argument("--period", type=float, default=6)
    p.add_argument("--output", type=Path)
    opts = p.parse_args()
    if opts.seconds < 0 or not 0 <= opts.period <= 12:
        p.error("expected a nonnegative duration and a period between 0 and 12 seconds")
    with tempfile.TemporaryDirectory(prefix="MicaRun-Soak-") as temp:
        result = run(opts.engine.resolve(), opts.cli.resolve(), Path(temp)/"kit",
                     opts.seconds, opts.period)
    print("PASS", result)
    if opts.output:
        opts.output.write_text(json.dumps(result, indent=2)+"\n")
