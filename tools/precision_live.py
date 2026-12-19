"""Verify a sustained warning can change a prepared copy without duplicating text."""
from pathlib import Path
import argparse
import json
import tempfile
import time

from elastic_smoke import verify_stream
from precision_smoke import BASE, DEFAULT, select, remove
from precision_bench import release
from smoke import Bridge, ask, check_pid_gone
from micarun.catalog import read_catalog, valid
from micarun.machine import Mac
from micarun.elastic import NINE


def run(root, source, out, home, bits):
    name=source.name
    row=read_catalog(root/"catalog.json")[name]
    native=row["bits"]
    machine=Mac()
    assert not row["bundled"] and valid(row,source,full=False)
    b=Bridge(root/"python/bin/python3.13",root,home)
    try:
        print("headroom",b.state()["available"],flush=True)
        b.send("importModel",model=name,folder=str(source),precision={"mode":"auto","prepare":bits})
        event=b.wait(lambda e:e["event"]=="store" and e.get("result"),300)
        assert event["result"]=="installed",event
        result=b.wait(lambda e:e.get("kind")=="quantize" and e["event"]=="done",600)
        assert result["bits"]==bits and result["bytes"]==row["precisionBytes"][str(bits)]
        assert b.state()["precisionLibrary"][name]["mode"]=="auto"
        print("prepared",result,flush=True)
        select(b,name,native)
        b.send("pressure",level="warning")
        b.state(pressure="warning")
        prompt="请从第一项开始，用中文依次介绍一百个不同的中国城市。每行写一个带序号的城市名、与其他城市的差异和三条详细的旅游建议。"
        ask(b,"locked",prompt,64,name)
        locked=b.done("locked")
        assert locked["bits"]==native and not locked.get("reloads") and not locked["transitions"]
        print("manual unchanged",native,flush=True)
        b.send("pressure",level="normal")
        release(b)
        select(b,name,"auto")
        b.send("settings",deep=bits==3,idle=120)
        b.state(pressure="normal",deep=bits==3)
        count=220 if name==NINE else 450 if name=="qwen3-4b-instruct" else 1500
        ask(b,"live",prompt,count,name)
        b.wait(lambda e:e["event"]=="delta",180)
        start=b.state(warmBits=native)
        first=start["workers"]["chat"]
        report=dict(chip=machine.chip,model=name,native=native,requested=bits,prepared=result,
                    before=machine.footprint(first),manualUnchanged=True,signal="test warning")
        print("native footprint",report["before"],flush=True)
        b.send("pressure",level="warning")
        shift=b.wait(lambda e:e["event"]=="stage" and e.get("precision"),60)
        assert shift["precision"]["after"]<shift["precision"]["before"]
        assert b.state(pressure="warning")["workers"]["chat"]==first
        report.update(shift=shift["precision"],reduced=machine.footprint(first))
        print("same process",report["shift"],flush=True)
        yielded=b.wait(lambda e:e["event"]=="stage" and e.get("deferred"),60)
        boundary=time.monotonic()
        assert yielded["cursor"]>0
        check_pid_gone(first)
        print("old worker exited at",yielded["cursor"],flush=True)
        resumed=b.wait(lambda e:e["event"]=="stage" and e.get("resumed"),60)
        assert resumed["bits"]==bits
        b.wait(lambda e:e["event"]=="delta",180)
        latency=round((time.monotonic()-boundary)*1000)
        second=b.state(warmBits=bits)["workers"]["chat"]
        assert second!=first
        report.update(reloaded=machine.footprint(second),cursor=yielded["cursor"],
                      replayToTextMs=latency,oldExited=True)
        b.send("pressure",level="normal")
        done=b.wait(lambda e:e.get("id")=="live" and e["event"]=="done",240)
        assert done["bits"]==bits and done["resumed"]==1 and len(done["reloads"])==1
        assert done["reloads"][0]["cursor"]==yielded["cursor"]
        report.update(streamCharacters=verify_stream(b,done),tokens=done["tokens"],reloads=done["reloads"])
        ask(b,"next","请只回复一个词，表示你好。",20,name)
        assert b.done("next")["bits"]==native
        check_pid_gone(second)
        report.update(nextNative=True)
        release(b)
        remove(b,name,bits)
        b.send("removeModel",model=name)
        b.wait(lambda e:e["event"]=="store" and e.get("result")=="removed")
        assert valid(row,source)
        out.write_text(json.dumps(report,indent=2)+"\n")
        print("PASS",json.dumps(report),flush=True)
    finally:
        b.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("source",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--bits",type=int,required=True)
    parser.add_argument("--engine",type=Path,default=DEFAULT)
    a=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="active-copy-",dir=BASE/".build") as tmp:
        run(a.engine.resolve(),a.source.resolve(),a.output,Path(tmp),a.bits)
