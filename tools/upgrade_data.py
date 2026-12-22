"""Reuse real model files and preferences across two application bundles in a disposable home."""
import argparse
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import sys
import plistlib
import subprocess

from smoke import Bridge, ask
from update_feed import sha256

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"runtime"))
from micarun.migration import migrate
from micarun.catalog import read_catalog


def snapshot(directory):
    return {p.relative_to(directory): sha256(p) for p in directory.rglob("*") if p.is_file()}


def bridge(app, home):
    engine = app.resolve() / "Contents/Resources/engine"
    return Bridge(engine / "python/bin/python3.13", engine, home)


def check_follow_precision(bridge):
    bridge.send("api",enabled=True,port=0)
    auth = bridge.wait(lambda e:e["event"]=="api" and e["enabled"])
    secret = auth.pop("key")
    def check(expected, **options):
        payload = {"model":"qwen3-06-4bit","messages":[{"role":"user","content":"Hi."}],
                   "max_tokens":8,"temperature":0,**options}
        client = HTTPConnection("127.0.0.1",auth["port"],timeout=60)
        try:
            client.request("POST", "/v1/chat/completions", json.dumps(payload),
                           {"Authorization":"Bearer "+secret, "Content-Type":"application/json"})
            res = client.getresponse()
            response = res.read()
            bits = res.getheader("X-MicaRun-Initial-Bits")
            assert res.status == 200 and bits == str(expected), (res.status,bits,response[:180])
        finally:
            client.close()
    check(4)
    check(3,precision="desktop")
    bridge.send("settings",followPrecision=True)
    bridge.state(followPrecision=True)
    check(3)
    check(4,precision="source")
    bridge.send("api",enabled=False)
    bridge.wait(lambda e:e["event"]=="api" and not e["enabled"])


def run(old, new, model, expanded=False, preserve=None, seed_models=None):
    name = "qwen3-06-8bit"
    routes = {"chat": name, "api:chat": name, "asr": "whisper-base"}
    with tempfile.TemporaryDirectory(prefix="MicaRun-data-check-") as folder:
        home = Path(folder)
        support = home / "support"
        if seed_models:
            # Recent app bundles contain only Gemma. Simulate a previous
            # installation with optional weights, never use its real library.
            assert expanded and not preserve
            (support/"models").mkdir(parents=True)
            for item in ("qwen3-06-4bit", "whisper-base"):
                source = seed_models/item
                assert source.is_dir() and not source.is_symlink()
                subprocess.run(["/bin/cp", "-cR", source, support/"models"/item], check=True)
        previous_minor=int(plistlib.loads((old/"Contents/Info.plist").read_bytes())["CFBundleShortVersionString"].split(".")[1])
        catalog=read_catalog(new/"Contents/Resources/engine/catalog.json") if preserve else {}
        if preserve and previous_minor>=13:
            # Model a v0.13 installation where the user already retained older weights.
            migrate(preserve.resolve(),support,catalog)
        prior_voice=None
        before = bridge(old, home)
        try:
            previous = next(e["version"] for e in before.events if e["event"] == "ready")
            before.send("importModel", model=name, folder=str(model.resolve()))
            result = before.wait(lambda e: e["event"] == "store" and "result" in e)
            assert result["result"] == "installed", result.get("message")
            before.send("settings", idle=300, routes=routes, adaptive=False)
            before.send("setPrecision", model=name, mode="8")
            before.wait(lambda e: e["event"] == "precisionSaved" and e["model"] == name)
            if expanded:
                before.submit("make", "quantize", model="qwen3-06-4bit", bits=3)
                assert before.done("make")["bits"] == 3
                before.send("settings", preference="compact")
                if previous_minor<12:
                    before.state(preference="compact")
                else:
                    before.state(preference="balanced",conserve=True)
                    before.send("voices",action="create",name="Private voice",shared=False,
                                params=dict(model="macos-speech",voice="Samantha",rate=187))
                    prior_voice=before.wait(lambda e:e["event"]=="voices" and e["selected"])["selected"]
            before.send("greeted")
            original = before.state(idle=300, routes=routes, adaptive=False)
            assert name in original["installed"] and original["precisionLibrary"][name]["mode"] == "8"
        finally:
            before.close()
        files = snapshot(support)
        assert any(str(f).startswith("models/" + name + "/") for f in files)
        copied=[]
        if preserve:
            result=migrate(preserve.resolve(),support,catalog)
            copied=result["added"]
            keys={"qwen3-06-4bit","whisper-base"}
            assert set(result["retained"] if previous_minor>=13 else copied)==keys
            unchanged=snapshot(support)
            assert all(unchanged[k]==v for k,v in files.items())
            files=unchanged
        after = bridge(new, home)
        try:
            ready = next(e for e in after.events if e["event"] == "ready")
            latest = ready["version"]
            assert not ready["first"]
            if prior_voice:
                library = after.wait(lambda e:e["event"]=="voices")
                assert library["selected"]==prior_voice and not library["presets"][0]["shared"]
            state = after.state()
            if preserve:
                assert {"qwen3-06-4bit","whisper-base"} <= set(state["installed"])
            if expanded:
                assert state["preference"] == "balanced" and state["conserve"] and not state["followPrecision"]
                assert state["precisionLibrary"]["qwen3-06-4bit"]["mode"] == "3"
            else:
                assert original["preference"] == state["preference"]
            assert files == snapshot(support), "Upgrade changed persistent files on launch"
            for prop in ("idle", "routes", "adaptive", "deep", "adjustPinned"):
                assert original[prop] == state[prop], prop
            assert name in state["installed"] and state["precisionLibrary"][name]["mode"] == "8"
            after.send("reserveRestart", ticket="idle")
            assert after.wait(lambda e: e["event"] == "restartChecked" and e["ticket"] == "idle")["allowed"]
            after.send("releaseRestart", ticket="idle")
            ask(after, "reuse", "中国的首都是哪里？只回答城市名。", model=name)
            after.send("reserveRestart", ticket="busy")
            assert not after.wait(lambda e: e["event"] == "restartChecked" and e["ticket"] == "busy")["allowed"]
            answer = after.done("reuse")
            assert "北京" in answer["text"] and answer["bits"] == 8
        finally:
            after.close()
        post = snapshot(support)
        assert all(post.get(k) == val for k,val in files.items()), "Original data changed after reuse"
        if expanded:
            reopened = bridge(new,home)
            try:
                check_follow_precision(reopened)
                reopened.send("voices",action="create",name="旁白",shared=True,
                              params=dict(model="macos-speech",voice="Tingting",rate=187))
                preset = reopened.wait(lambda e:e["event"]=="voices" and e["selected"])["selected"]
            finally:
                reopened.close()
            final = bridge(new,home)
            try:
                library = final.wait(lambda e:e["event"]=="voices")
                saved={item["id"]:item for item in library["presets"]}
                assert library["selected"]==preset and saved[preset]["shared"]
                if prior_voice:
                    assert not saved[prior_voice]["shared"]
                final.state(followPrecision=True,conserve=True,routes=routes)
                assert not final.wait(lambda e:e["event"]=="api")["enabled"]
                print("Preserved quantized copy, compact mode, preset ID/consent. API remained off."
                      " Source/desktop routing confirmed at 4/3/3/4 bits.")
            finally:
                final.close()
        print(f"{previous} -> {latest}: {len(files)} unchanged files, preserved defaults and precision,"
              " busy relaunch deferred, 8-bit inference passed.")
        return dict(source=previous,target=latest,unchanged=len(files),migrated=copied,
                    verified8bit=True,deferredBusy=True,privateVoice=bool(prior_voice),
                    verifiedCopyAndRoutes=expanded)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old", type=Path, required=True)
    parser.add_argument("--new", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True, help="Local qwen3-06-8bit directory")
    parser.add_argument("--expanded", action="store_true", help="Check quantized copies, API routing and voices")
    parser.add_argument("--seed-models", type=Path, help="Populate a simulated previous home with Qwen and Whisper")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--preserve", type=Path, help="Retain bundled Qwen and Whisper from this old .app")
    args = parser.parse_args()
    data=run(args.old, args.new, args.model, args.expanded, args.preserve, args.seed_models)
    if args.output:
        args.output.write_text(json.dumps(data,indent=2)+"\n")
