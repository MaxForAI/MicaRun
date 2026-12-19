"""Measure the packaged app on fixed prompts only. Never use private session data."""
from http.client import HTTPConnection
import argparse
import json
import os
from pathlib import Path
import re
import tempfile

from smoke import Bridge, ask, check_pid_gone

TESTS={
    "zh":[("short","从 1 数到 100，每个数字后面写出对应的中文大写数字。",""),
          ("instruction",'只输出 JSON 对象，name 为 Mia，count 为数字 7。不能包含 Markdown。',''),
          ("code","只写一行 Python 赋值，把 numbers 里所有正数的和存到 total，使用 sum。",""),
          ("writing","为图书馆写一则 30 到 60 个汉字的通知。须含“周六”、“闭馆”和“周日”，不加标题。","zh"),
          ("follow","项目代号是「水杉」。请记住它。","水杉")],
    "en":[("short","List numbers 1 through 100 followed by each number spelled out in English.",""),
          ("instruction",'Return only JSON with the name Mia and the numeric count 7, using keys name and count. No Markdown.',''),
          ("code","One Python assignment only. Use sum to assign the sum of positive values in numbers to total.",""),
          ("writing","Write a library notice in 15 to 30 words. Include Saturday, closed, and Sunday. No title.","en"),
          ("follow","The project name is Juniper. Remember this.","Juniper")]
}


def match(category,text,expected):
    if category=="writing":
        if expected=="zh":
            return all(c in text for c in ("周六","闭馆","周日")) and 30<=len(re.findall("[\u3400-\u9fff]",text))<=60
        return all(c in text.lower() for c in ("saturday","closed","sunday")) and 15<=len(text.split())<=30
    if category=="instruction":
        try:
            return json.loads(text)=={"name":"Mia","count":7}
        except ValueError:
            return False
    if category=="code":
        return bool(re.fullmatch(r"total\s*=\s*sum\(\s*\[?\s*(\w+) for \1 in numbers if \1\s*>\s*0\s*\]?\s*\)", text.strip()))
    return text.strip().strip("。.")==expected if expected else None


def run(home, root, model, pack, subset):
    if pack is not None:
        target=home/"support/models"/model
        target.mkdir(parents=True)
        for file in pack.iterdir():
            if file.is_file():
                os.link(file,target/file.name)
    b=Bridge(root/"python/bin/python3.13",root,home)
    try:
        assert model in b.state()["installed"],model
        measurements=[]
        for i in range(3):
            for lang, tests in TESTS.items():
                b.send("releaseIdle")
                b.state(workers={},tasks=[])
                cases = [("cold",*tests[0][1:]),*(tests if i==0 and not subset else tests[:1])]
                for category,text,expected in cases:
                    uid=lang+"-"+category+"-"+str(i)
                    msgs=[{"role":"user","content":text}]
                    if category=="follow":
                        msgs+=[{"role":"assistant","content":"OK"},
                               {"role":"user","content":"项目代号是什么？只输出代号。" if lang=="zh" else "What is the project name? Reply only with the name."}]
                    b.submit(uid,model=model,messages=msgs,maxTokens=96,temperature=0)
                    r=b.done(uid)
                    assert r["text"].strip() and r["model"]==model
                    result={k:r.get(k) for k in ("tokens","tps","visibleMs","cold","peakBytes","finish","bits")}
                    assert bool(r["cold"])==(category=="cold") and r["peakBytes"]>0
                    result.update(language=lang,category=category,passed=match(category,r["text"],expected))
                    print(model,uid,r["visibleMs"],r["tps"],result["passed"],repr(r["text"][:80]),flush=True)
                    measurements.append(result)
        b.send("api",enabled=True,port=0)
        event=b.wait(lambda e:e["event"]=="api" and e["enabled"])
        client=HTTPConnection("127.0.0.1",event["port"],timeout=60)
        key=event.pop("key")
        client.request("POST","/v1/chat/completions",json.dumps(dict(model=model,temperature=0,max_tokens=512,
            messages=[dict(role="user",content="What is 8 times 9? Give the final number.")])),
            {"Authorization":"Bearer "+key,"Content-Type":"application/json"})
        res=client.getresponse()
        assert res.status==200 and res.getheader("X-MicaRun-Model")==model
        out=json.loads(res.read())["choices"][0]
        print("API",out["finish_reason"],repr(out["message"]["content"][-90:]),flush=True)
        assert "72" in out["message"]["content"] and out["finish_reason"]=="stop"
        client.close()
        ask(b,"stopnow",TESTS["zh"][0][1],1024,model)
        b.wait(lambda e:e.get("id")=="stopnow" and e["event"]=="delta")
        b.send("cancel",id="stopnow")
        b.wait(lambda e:e.get("id")=="stopnow" and e["event"]=="cancelled")
        b.send("settings",idle=0)
        b.state(workers={},tasks=[],idle=0)
        ask(b,"after","Write hello.",48,model)
        assert b.done("after")["text"].strip()
        b.state(workers={},tasks=[])
        print("PASS API, cancellation, idle and cold restart",model,flush=True)
        return measurements
    finally:
        b.close()


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--app",type=Path,default=Path("dist/full/MicaRun.app"))
    p.add_argument("--model",required=True)
    p.add_argument("--pack",type=Path)
    p.add_argument("--output",type=Path)
    p.add_argument("--manual",action="store_true")
    args=p.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        results=run(Path(tmp),args.app.resolve()/"Contents/Resources/engine",args.model,args.pack,args.manual)
        if args.output:
            args.output.write_text(json.dumps(results,indent=2)+"\n")
