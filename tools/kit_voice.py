"""Measure system voice startup without text generation or playback hardware."""
import argparse
import base64
import json
from pathlib import Path
import tempfile

from kit_bench import ROOT, launch


def measure(engine):
    rows = []
    with tempfile.TemporaryDirectory(prefix="MicaRun voice control ") as home:
        with launch(engine, Path(home)/"control") as (client, _, _):
            for n in range(3):
                for lang, text in (("zh", "早上好！"), ("en", "Good morning!")):
                    key = f"{lang}{n}"
                    assert client.call(key+"-release", "release")["state"]["workers"] == 0
                    for phase in ("cold", "repeat"):
                        request = key + "-" + phase
                        fields = dict(text=text, voice="auto", rate=190, retrySlowVoice=True)
                        start = client.send(request, "tts", args=fields)
                        tick, first = client.wait(request, "audio")
                        end, final = client.wait(request)
                        assert final["model"] == "macos-speech" and first["offset"] == 0
                        diag=final["diagnostics"]
                        assert diag["totalMs"]>=diag["firstAudioMs"]>=diag["queueMs"] and diag["reservedBytes"]>0
                        packets = client.packets(request, "audio")
                        labels = [p.get("label") for p in client.packets(request, "stage")]
                        sizes = [len(base64.b64decode(p["pcm"], validate=True)) for p in packets]
                        assert sizes and all(size > 0 and size % 2 == 0 for size in sizes)
                        result = dict(lang=lang, trial=n+1, phase=phase,
                                      firstMs=round((tick-start)*1000), doneMs=round((end-start)*1000),
                                      fallback="使用同一系统声音重新合成" in labels, packets=len(packets),
                                      voice=final["voice"], firstBytes=sizes[0], bytes=sum(sizes),diagnostics=diag)
                        print(result, flush=True)
                        rows.append(result)
            assert client.call("end", "release")["state"]["workers"] == 0
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", type=Path, default=ROOT/"dist/MicaRunKit/engine")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = measure(args.engine.resolve())
    args.output.write_text(json.dumps(result, indent=2)+"\n")
