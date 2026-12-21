"""Verify prior SDK -> current SDK and component changes in a throwaway library."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

from kit_bench import launch
from kit_library_check import digest
from kit_smoke import ROOT, engine_cmd, prompt

CHAT, AUDIO = "qwen3-06-4bit", "whisper-base"


def protected(engine, data):
    result = subprocess.run(engine_cmd(engine, data), input=b"", capture_output=True, timeout=30)
    assert result.returncode == 2 and json.loads(result.stdout)["event"] == "failed"


def snapshot(folder):
    files = [folder/".micarunkit", folder/"settings.json"]
    files.extend(p for p in (folder/"models").rglob("*") if p.is_file())
    return {p.relative_to(folder): (p.stat().st_mtime_ns, digest(p)) for p in files}


def verify(old, packages, source, root):
    current = packages/"MicaRunKit/engine"
    unrelated, data = root/"unmarked", root/"upgrade"
    unrelated.mkdir()
    sentinel = unrelated/"settings.json"
    sentinel.write_text('{"preference":"quality","idle":120}\n')
    protected(current, unrelated)
    assert list(unrelated.iterdir()) == [sentinel]
    with launch(old, data) as (_, _, hello):
        assert hello["version"].startswith(("0.15.","0.16."))
        reference_profile = "legacy" if hello["version"].startswith("0.15.") else "full"
    (data/"models").mkdir(exist_ok=True)
    for model in (CHAT, AUDIO):
        src = source/model
        assert src.is_dir() and not src.is_symlink()
        subprocess.run(["/bin/cp", "-cR", src, data/"models"/model], check=True)
    # A host application can store its own preferences. The SDK must leave them alone.
    (data/"settings.json").write_bytes(sentinel.read_bytes())
    initial = snapshot(data)
    rows = []
    reference = None
    for name, engine in ((reference_profile, old), ("full", current),
                         ("text", packages/"MicaRunKit-Text/engine"),
                         ("speech", packages/"MicaRunKit-Speech/engine"),
                         ("full", current)):
        with launch(engine, data) as (client, _, hello):
            assert hello["protocol"] == 1 and hello.get("profile", "legacy") == name
            models = {row["id"] for row in hello["models"]}
            assert CHAT in models and (AUDIO in models) == (name != "text")
            if name == "full":
                protected(current, data)
            if name == "text":
                client.send("deny", "recommend", kind="asr")
                assert client.wait("deny", "failed")[1]["code"] == "unsupported"
            if name != "legacy":
                catalog = {r["id"]: r for r in client.call("catalog", "catalog")["catalog"]}
                assert catalog[CHAT]["installed"] and (AUDIO in catalog) == (name != "text")
            assert not client.call("idle", "status")["state"]["workers"]
            reply = client.call("request", "chat", args=prompt("早上好，请用中文打个招呼。", 24, CHAT))
            assert reply["model"] == CHAT and reply["bits"] == 4 and reply["text"]
            if reference is None:
                reference = reply["text"]
            assert reply["text"] == reference
            assert client.call("release", "release")["state"]["workers"] == 0
            rows.append(dict(version=hello["version"], profile=name, asrVisible=AUDIO in models,
                             chat=reply["model"], bits=reply["bits"], match=True))
        print("PASS", rows[-1], flush=True)
    assert snapshot(data) == initial
    return dict(steps=rows, preservedFiles=len(initial), changedFiles=0,
                concurrentWriterRejected=True, unmarkedDirectoryRejected=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--packages", type=Path, default=ROOT/"dist")
    parser.add_argument("--existing-models", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRun upgrade ") as temp:
        report = verify(args.reference.resolve(), args.packages.resolve(),
                        args.existing_models.resolve(), Path(temp))
    args.output.write_text(json.dumps(report, indent=2)+"\n")
    print("PASS models, marker and host settings preserved, conflicting writer rejected")
