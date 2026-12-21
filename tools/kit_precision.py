"""Run actual text and Whisper conversions on isolated APFS clones only."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import wave

from kit_bench import launch
from kit_smoke import ROOT, attach, prompt
from kit_shared import close
from kit_endpoint import cli


def fingerprint(folder):
    return {f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in folder.iterdir() if f.is_file()}


def exercise(engine, cli_path, root, source, model, bits):
    data = root/model
    weights = data/"models"/model
    weights.parent.mkdir(parents=True)
    (data/".micarunkit").write_text("MicaRunKit-1\n")
    subprocess.run(["cp","-cR", source/model, weights],check=True)
    previous = fingerprint(weights)
    speech = model.startswith("whisper")
    with launch(engine,data) as (c, _, hello):
        assert "quantize" in hello["features"]
        info = c.call("query","precisionInfo",model=model)["precisionInfo"]
        assert bits in info["targets"] and bits not in info["copies"]
        g = c.call("invite","invite",name="peer",scopes=["asr" if speech else "chat"])["invitation"]
        sock, peer = attach(g)
        try:
            peer.wait(None,"ready")
            for op in ("precisionInfo","quantize","selectPrecision","removePrecision"):
                peer.send(op,op,approved=True,model=model,bits=bits)
                assert peer.wait(op,"failed")[1]["code"]=="forbidden"
        finally:
            close(sock)
        for key,requested,permission in (("denied",bits,False),("invalid",32,True)):
            c.send(key,"quantize",model=model,bits=requested,approved=permission)
            c.wait(key,"failed")
        c.call("remember","selectPrecision",model=model,precision="source",approved=True)
        if not speech:
            c.send("interrupt","quantize",model=model,bits=bits,approved=True)
            c.wait("interrupt","stage",predicate=lambda p:p.get("percent",0)>0)
            assert c.call("stop","cancel",target="interrupt")["accepted"]
            c.wait("interrupt","cancelled")
            assert not c.call("partial","precisionInfo",model=model)["precisionInfo"]["copies"]
        c.send("convert","quantize",model=model,bits=bits,approved=True)
        row = c.wait("convert",timeout=300)[1]
        progress = c.packets("convert","stage")
        assert row["bits"]==bits and any(p.get("percent")==99 for p in progress)
        ready = c.call("check","precisionInfo",model=model)["precisionInfo"]
        assert ready["selected"]==str(info["sourceBits"]) and bits in ready["copies"]
        c.call("choose","selectPrecision",model=model,precision=bits,approved=True)
        result = dict(model=model,convertedMs=row["elapsedMs"],fromBits=info["sourceBits"],
                      bits=bits, bytes=ready["bytes"][str(bits)], manualOnly=bits in ready["manualOnly"],
                      ownerOnly=True, preservedSelection=True, progressEvents=len(progress))
    with launch(engine,data) as (c, _, hello):
        assert bits in next(m for m in hello["models"] if m["id"]==model)["bits"]
        if speech:
            wav = root/"example.wav"
            c.call("speech","tts",args=dict(text="Hello, this is a local speech recognition test.",
                                           voice="Samantha",rate=185))
            chunks = c.packets("speech","audio")
            with wave.open(str(wav),"wb") as f:
                f.setparams((1,2,chunks[0]["rate"],0,"NONE",""))
                f.writeframes(b"".join(base64.b64decode(p["pcm"]) for p in chunks))
            op, request = "asr", dict(model=model, path=str(wav),language="en")
        else:
            op, request = "chat",prompt("请说一句问候语。",32,model)
        for precision, expected in [("saved",bits),("source",info["sourceBits"])]:
            reply = c.call(precision,op,args=dict(request,precision=precision))
            assert reply["text"].strip() and reply["bits"]==expected
        if speech and cli_path:
            ep = c.call("listen","startAPI")["endpoint"]
            assert cli(cli_path,ep,["transcribe",str(wav),"--model",model,"--precision",str(bits),
                                    "--language","en"]).strip()
            c.call("closeAPI","stopAPI")
            result["clientPCM"] = True
        c.call("drop","release")
        removed = c.call("remove","removePrecision",model=model,bits=bits,approved=True)["precisionInfo"]
        assert removed["selected"] == "auto" and not removed["copies"]
        assert fingerprint(weights)==previous
        result.update(sourceUnchanged=True,reopened=True,sourceAndCopyRan=True,removed=True)
        print("PASS",result,flush=True)
        return result


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--engine",type=Path,default=ROOT/"dist/MicaRunKit-Speech/engine")
    p.add_argument("--models",type=Path,required=True)
    p.add_argument("--cli",type=Path,default=ROOT/"SDK/.build/release/micactl")
    p.add_argument("--output",type=Path)
    opts = p.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRun-Precision-") as tmp:
        results = [exercise(opts.engine.resolve(),opts.cli.resolve(),Path(tmp),opts.models.resolve(),name,bits)
                   for name,bits in (("qwen3-06-4bit",3),("whisper-base",8))]
    if opts.output:
        opts.output.write_text(json.dumps(results,indent=2)+"\n")
