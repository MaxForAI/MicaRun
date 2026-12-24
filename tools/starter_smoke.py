"""Run the one-model edition in a clean home, without using a microphone or speaker."""
import argparse
import json
from pathlib import Path
import re
import statistics
import tempfile
from smoke import Bridge, ask

PROMPTS = {
    "zh": "你好！请用中文打个招呼。",
    "en": "Hi! Say hello in one short sentence in English.",
    "ja": "こんにちは。日本語で短く挨拶してください。",
    "ko": "안녕하세요! 한국어로 짧게 인사해 주세요.",
}
SCRIPT = {"zh": r"[一-鿿]", "en": "[a-zA-Z]", "ja": "[ぁ-ゟァ-ヿ]", "ko": "[가-힣]"}


def run(python, root, home, rounds=3):
    b = Bridge(python, root, home)
    try:
        s = b.state()
        # The OS can supply Apple Intelligence without adding weights to the app.
        starter = "gemma3-270m-dwq"
        local = [model for model in s["installed"] if model != "apple-foundation"]
        assert local == [starter] and not s["workers"], s
        assert s["asrReserve"] == 0
        b.send("settings", idle=120)
        b.send("profile", force=True)
        e = b.wait(lambda i: i["event"] == "profile" and not i.get("current"))
        assert e["sample"]["tokens"] >= 12 and e["sample"]["tps"] > 0 and e["recommended"], e
        assert e["chip"] == s["chip"] and e["total"] == s["total"]
        print("Profile", e["chip"], e["total"], e["recommended"], e["sample"], flush=True)
        rows = []
        for n in range(rounds):
            for lang,question in PROMPTS.items():
                key = f"ask-{lang}-{n}"
                ask(b, key, question, tokens=56, model="auto" if n else starter)
                r = b.done(key)
                assert r["model"] == starter and r["bits"] == 4, r
                answer = r["text"].strip()
                chunks = "".join(i["text"] for i in b.events if i.get("id") == key and i["event"] == "delta")
                print(key, r["visibleMs"], r["tps"], repr(answer), flush=True)
                assert chunks == r["text"] and re.search(SCRIPT[lang], answer), r
                assert not re.search(r"(.{4,})\1{3}", answer)
                rows.append(dict(lang=lang, round=n+1, text=answer, ms=r["visibleMs"], tps=r["tps"],
                                 tokens=r["tokens"], peak=r["peakBytes"]))
                if n == 0 and lang == "zh":
                    b.send("greeted")
                    b.wait(lambda i:i["event"]=="profile" and not i.get("first"))
        voices = next(i["apple"] for i in b.events if i["event"] == "voices")
        spoken = {}
        for code, text in (("en", "Hello from this Mac."), ("zh", "你好，世界。"),
                           ("ja", "こんにちは。今日は晴れです。"), ("ko", "안녕하세요. 반갑습니다.")):
            matches = {v["voice"]: v["name"] for v in voices if v["language"].startswith(code + "-")}
            if not matches and code in ("ja", "ko"):
                print("SKIP system voice unavailable", code)
                continue
            key = "speaker-" + code
            b.submit(key, "tts", model="macos-speech", text=text)
            voice = b.done(key)
            assert voice["duration"] > 0 and Path(voice["path"]).is_file()
            if code in ("ja", "ko"):
                assert voice["voice"] in matches, code
            spoken[code] = dict(voice=matches.get(voice["voice"], voice["voice"]), seconds=voice["duration"])
            print("PASS speech file", code, spoken[code], flush=True)
        b.send("pause")
        b.wait(lambda i: i["event"]=="released")
        b.state(warm="",workers={},tasks=[],paused=True)
        b.send("resume")
        b.send("settings", idle=0)
        ask(b,"reload","Hello, say one word.")
        assert b.done("reload")["cold"]
        assert b.state(warm="",workers={},tasks=[],paused=False,idle=0)["installed"] == s["installed"]
        print("PASS system voice, no weight downloads, pause, resume, immediate idle eviction")
        for lang in PROMPTS:
            print(lang, "median ms", statistics.median(r["ms"] for r in rows if r["lang"]==lang))
        return dict(chip=e["chip"], total=e["total"], sample=e["sample"], results=rows, systemVoices=spoken)
    finally:
        b.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--app",type=Path,default=Path("dist/preview/MicaRun Preview.app"))
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    engine=(args.app / "Contents/Resources/engine").resolve()
    with tempfile.TemporaryDirectory(prefix="MicaRun 270M ") as home:
        report=run(engine / "python/bin/python3.13",engine,Path(home))
    if args.output:
        args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
