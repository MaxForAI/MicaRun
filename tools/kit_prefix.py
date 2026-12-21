"""Matched bilingual prefix trials in a disposable library. No user conversations."""
import argparse
import json
from pathlib import Path
import statistics
import subprocess
import tempfile

from kit_bench import launch
from kit_smoke import ROOT, attach, prompt
from kit_shared import close

PROMPTS = [
    ("zh", "今天下雨。"*256+"请用一句话描述天气。", "我出门应该带什么？"),
    ("en", "The sky is blue. "*205+"What color is the sky?", "Describe the weather in two words."),
]


def run(engine, path, *, model="auto"):
    def sample(c, name, messages, mode):
        args = dict(prompt("Hi", 16, model=model), messages=messages, cache=mode)
        start = c.send(name, "chat", args=args)
        first, _ = c.wait(name, "delta")
        end, row = c.wait(name)
        data = {k:row[k] for k in ("model", "bits", "promptTokens", "tokens", "cold", "loadMs",
                                    "verifyMs", "prefixTokens", "savedPrefixTokens", "prefixBytes",
                                    "peakBytes", "cacheSource", "diskReadMs", "diskWriteMs", "diskSaved")}
        data.update(firstMs=round((first-start)*1000, 2), totalMs=round((end-start)*1000, 2))
        return row["text"], data

    def release(c, key):
        assert c.call(key, "release")["state"]["workers"] == 0

    trials = []
    root = path/"kv-cache"
    with launch(engine, path) as (c, _, info):
        assert "ssdCache" in info["features"]
        assert c.call("stat", "cacheStatus")["cache"]["count"] == 0 and not root.exists()
        # Start with memory-only mode. No directory and no shared guest cache.
        initial = [dict(role="user", content=PROMPTS[0][1])]
        sample(c, "noDisk", initial, "memory")
        assert sample(c, "memory", initial, "memory")[1]["cacheSource"] == "memory"
        packet = c.call("invite", "invite", name="peer", scopes=["chat"], ttl=20)
        sock, guest = attach(packet["invitation"])
        try:
            guest.wait(None, "ready")
            assert sample(guest, "guest", initial, "memory")[1]["cacheSource"] == "none"
            for op in ("chat", "cacheStatus", "clearCache"):
                guest.send(op, op, args=dict(prompt("Hi"), cache="ssd"))
                assert guest.wait(op, "failed")[1]["code"] == "forbidden"
        finally:
            close(sock)
        assert not root.exists()
        for lang, text, follow in PROMPTS:
            initial = [dict(role="user", content=text)]
            for n in range(3):
                tag = f"{lang}{n}"
                assert not c.call(tag+"clear", "clearCache")["cache"]["bytes"]
                answer, original = sample(c, tag+"a", initial, "ssd")
                assert original["cacheSource"] == "none" and original["diskSaved"], original
                more = initial+[dict(role="assistant", content=answer), dict(role="user", content=follow)]
                m, warm = sample(c, tag+"b", more, "ssd")
                w, disabled = sample(c, tag+"off", more, "off")
                assert warm["cacheSource"] == "memory" and disabled["cacheSource"] == "none"
                assert not warm["cold"] and not disabled["cold"]
                # Alternate the cold-start order to avoid always favouring one arm.
                cold = {}
                for mode in (["off", "ssd"] if (len(trials)%2) else ["ssd", "off"]):
                    release(c, tag+"release"+mode)
                    cold[mode] = sample(c, tag+"cold"+mode, more, mode)
                d, disk = cold["ssd"]
                k, cold_off = cold["off"]
                assert disk["cold"] and cold_off["cold"] and disk["cacheSource"] == "ssd"
                assert cold_off["cacheSource"] == "none" and warm["prefixTokens"] == disk["prefixTokens"]
                assert m == w == k == d, "Cached and uncached greedy outputs differ"
                trials.append(dict(language=lang, trial=n+1, initial=original, warm=warm, warmOff=disabled,
                                   reload=disk, reloadOff=cold_off, matched=True))
                print(tag, "prefix", disk["prefixTokens"], "warm off/on", disabled["firstMs"], warm["firstMs"],
                      "cold off/on", cold_off["firstMs"], disk["firstMs"], flush=True)
        release(c, "end")
    # New host process and a damaged record. No prompt, text or IDs in the file metadata.
    with launch(engine, path) as (c, _, _):
        assert sample(c, "new", more, "ssd")[1]["cacheSource"] == "ssd"
        files = list(root.glob("*.safetensors"))
        assert files and all(p.stat().st_mode & 0o777 == 0o600 for p in files)
        release(c, "drop")
        for p in files:
            with p.open("r+b") as f:
                header = f.read(int.from_bytes(f.read(8),"little"))
                assert text[:50].encode() not in header and follow.encode() not in header
                f.seek(-1, 2)
                last = f.read(1)
                f.seek(-1, 2)
                f.write(bytes([last[0]^1]))
        again, row = sample(c, "damaged", more, "ssd")
        assert again == d and row["cacheSource"] == "none" and row["diskSaved"]
        changed = [dict(role="user",content="Different beginning. "+text)]
        assert sample(c, "changed", changed, "ssd")[1]["cacheSource"] == "none"
        assert not c.call("clear", "clearCache")["cache"]["count"] and not list(root.iterdir())
        assert sample(c, "afterClear", changed, "ssd")[1]["cacheSource"] == "none"
        c.call("clean", "clearCache")
        release(c, "release")
    summary = {}
    for lang, _, _ in PROMPTS:
        group = [r for r in trials if r["language"] == lang]
        summary[lang] = {k:statistics.median(t[k]["firstMs"] for t in group)
                         for k in ("warmOff","warm","reloadOff","reload")}
    return dict(trials=trials, medianFirstMs=summary, guestIsolated=True, memoryNoDisk=True,
                differentPrefixMiss=True, corruptionRecovered=True, restartHit=True, clearPassed=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", type=Path, default=ROOT/"dist/MicaRunKit/engine")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--model-dir", type=Path, help="Existing catalog pack. Make an isolated APFS clone.")
    opts = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRun-Prefix-") as td:
        path = Path(td)/"kit"
        if opts.model_dir:
            (path/"models").mkdir(parents=True)
            (path/".micarunkit").write_text("MicaRunKit-1\n")
            subprocess.run(["cp", "-cR", opts.model_dir, path/"models"], check=True)
        result = run(opts.engine.resolve(), path, model=opts.model_dir.name if opts.model_dir else "auto")
    print("PASS", result["medianFirstMs"])
    if opts.output:
        opts.output.write_text(json.dumps(result, indent=2)+"\n")
