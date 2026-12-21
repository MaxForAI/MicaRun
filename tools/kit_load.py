"""Bilingual prewarm and contention measurements. No microphone or playback."""
import argparse
import json
from pathlib import Path
import tempfile
import time

from kit_bench import ROOT, launch, LONG
from kit_smoke import attach, prompt
from kit_shared import close


def sample(engine, data, lang, query, trial):
    result = dict(language=lang, trial=trial)
    with launch(engine,data) as (c, _, _):
        t = time.monotonic()
        prepare = c.call("prepare","prepareChat")
        assert prepare["result"] == "prepared", prepare.get("result")
        assert c.call("again","prepareChat")["result"] == "resident"
        voice = c.call("prepareVoice","prepareSpeech",args=dict(language=lang))
        assert voice["result"] == "prepared" and not c.packets("prepareVoice","audio")
        result.update(preparationMs=round((time.monotonic()-t)*1000),
                      chatPreparation=prepare["diagnostics"],voicePreparation=voice["diagnostics"])
        invitation = c.call("grant","invite",name="batch",scopes=["chat"],ttl=160)["invitation"]
        sock, peer = attach(invitation)
        try:
            peer.wait(None,"ready")
            for case in ("prepared","mixed"):
                if case == "mixed":
                    peer.send("long","chat", background=True, args=prompt(LONG[lang],400))
                    peer.wait("long","delta")
                    assert c.call("busy","prepareChat")["result"]=="busy"
                start = c.send(case+"text","chat",args=prompt(query,40))
                first, _ = c.wait(case+"text","delta")
                # The workload uses a one-sentence answer. Submit the complete
                # answer for speech, with the background job still runnable.
                sentence = c.wait(case+"text")[1]["text"]
                spoken = c.send(case+"voice","tts",args=dict(text=sentence,voice="auto",retrySlowVoice=True))
                first_audio, _ = c.wait(case+"voice","audio")
                answer = c.wait(case+"text")[1]
                sound = c.wait(case+"voice")[1]
                assert not answer["cold"] and sound["sampleRate"]==24000
                result[case] = dict(chat=answer["diagnostics"],speech=sound["diagnostics"],
                                    firstTextMs=round((first-start)*1000,2),
                                    firstAudioMs=round((first_audio-start)*1000,2),
                                    voiceWaitMs=round((first_audio-spoken)*1000,2))
            resumed = peer.wait("long")[1]
            assert resumed.get("resumed",0) > 0
            assert resumed["text"] == "".join(p["text"] for p in peer.packets("long","delta"))
            result["background"] = dict(tokens=resumed["tokens"],resumes=resumed.get("resumed",0),
                                        reused=resumed.get("reusedTokens",0), diagnostics=resumed["diagnostics"])
        finally:
            close(sock)
        assert c.call("release","release")["state"]["workers"]==0
        assert c.call("throttle","prepareChat")["result"]=="cooldown"
        assert c.call("throttle2","prepareSpeech")["result"]=="cooldown"
        result.update(released=True, skippedBusy=True, cooldown=True)
    return result


if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--engine",type=Path, default=ROOT/"dist/MicaRunKit-Speech/engine")
    p.add_argument("--output",type=Path)
    o=p.parse_args()
    results=[]
    with tempfile.TemporaryDirectory(prefix="MicaRunMixed-") as td:
        for i in range(1,4):
            for language,query in (("zh","只说一句中文的早上好。"),("en","Say good morning in English.")):
                record=sample(o.engine.resolve(),Path(td)/(language+str(i)),language,query,i)
                results.append(record)
                print("PASS",language,i,record["prepared"]["firstAudioMs"],record["mixed"]["firstAudioMs"],
                      record["background"]["resumes"],flush=True)
    if o.output:
        o.output.write_text(json.dumps(results,indent=2)+"\n")
