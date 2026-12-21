"""Sweep committed-token boundaries with a real uncached MLX restart."""
import argparse
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
CASES = {
    "zh": "春天来了，树上长出了新叶子。" * 60 + "\n请用中文写一首关于春天的长诗，多写一些。",
    "en": "Write a long five-paragraph story about travelling into the forest after a rainstorm. Use at least 500 words. Start with The rain stopped."
}


def run(worker, engine):
    cmd = [engine/"python/bin/python3.13", "-I", "-B", "-u", worker,
           engine/"models/gemma3-270m-dwq", "4096"]
    env = dict(HOME=str(Path.home()), PATH="/usr/bin:/bin:/usr/sbin:/sbin", MICA_DIAGNOSTICS="1")
    results = {}
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.PIPE, env=env) as child:
        try:
            assert json.loads(child.stdout.readline())["event"] == "ready"
            def generate(text, limit, ids):
                item = dict(messages=[dict(role="user", content=text)], maxTokens=limit, temperature=0,
                            id="fixture", prefix=ids, target=0, adaptive=False)
                child.stdin.write(json.dumps(item).encode() + b"\n")
                child.stdin.flush()
                tokens, pieces = [], []
                while True:
                    p = json.loads(child.stdout.readline())
                    if p["event"] == "done":
                        return tokens, pieces, p["tail"]
                    assert p["event"] == "piece", p["event"]
                    tokens.append(p["token"])
                    pieces.append(p["text"])

            for language, text in CASES.items():
                limit = 192 if language == "zh" else 72
                tokens, pieces, tail = generate(text, limit, [])
                assert len(tokens) >= 8
                cuts = list(range(1, min(32, len(tokens))))
                cuts += [v for v in (32, 47, 64, len(tokens)-1) if v >= 32 and v < len(tokens)]
                diffs = []
                for n in sorted(set(cuts)):
                    new_tokens, new_pieces, new_tail = generate(text, limit, tokens[:n])
                    if (new_tokens != tokens[n:] or
                            "".join(pieces[:n]+new_pieces)+new_tail != "".join(pieces)+tail):
                        different = next((i+n for i,(a,b) in enumerate(zip(tokens[n:],new_tokens)) if a!=b),None)
                        diffs.append(dict(cut=n, firstDifferentToken=different))
                results[language] = dict(tokens=len(tokens), checked=len(set(cuts)), mismatches=diffs)
                print(language, len(tokens), "tokens", len(set(cuts)), "boundaries", len(diffs), "differences",
                      diffs[:3], flush=True)
        finally:
            child.stdin.close()
            if child.wait(timeout=20) != 0:
                raise RuntimeError("Probe worker failed")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", type=Path, default=ROOT/"dist/MicaRunKit/engine")
    parser.add_argument("--source-worker", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    engine = args.engine.resolve()
    result = run((ROOT/"runtime" if args.source_worker else engine)/"worker.py", engine)
    if args.output:
        args.output.write_text(json.dumps(result,indent=2)+"\n")
    assert not any(x["mismatches"] for x in result.values()), "Greedy continuation diverged"
