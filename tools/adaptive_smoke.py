"""Exercise two levels of pressure response using a real 8-bit MLX chat pack.

Pressure notifications are injected through the desktop control pipe. No
memory stress process, network activity, real user library or playback.
"""
import argparse
from contextlib import closing
import json
from pathlib import Path
import tempfile

from smoke import Bridge, ask


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("engine",type=Path)
    parser.add_argument("fixture",type=Path)
    args=parser.parse_args()
    root=args.engine.resolve()
    report={}
    text="List all whole numbers from one through one thousand, one number per line."
    def start():
        return closing(Bridge(root/"python/bin/python3.13",root,home))
    def chat(b,key):
        ask(b,key,text,1950,model)
        b.wait(lambda e:e["event"]=="delta" and e["id"]==key)
    def finish(b,key):
        end=b.done(key)
        assert end["text"]=="".join(e["text"] for e in b.events if e.get("id")==key and e["event"]=="delta")
        return end

    with tempfile.TemporaryDirectory(prefix="MicaRun adaptive ") as d:
        home=Path(d)
        with start() as b:
            b.send("importMLX",folder=str(args.fixture.resolve()))
            e=b.wait(lambda e:e["event"]=="store" and "result" in e)
            assert e["result"]=="installed",e
            model=e["name"]
            b.send("settings",idle=120,deep=False)
            chat(b,"in-process")
            cal=b.state()["precisionLibrary"][model]["calibration"]
            report["calibration"]=cal
            print("calibration",cal,flush=True)
            assert cal["status"]=="calibrated"
            b.send("pressure",level="warning")
            transition=b.wait(lambda e:e.get("id")=="in-process" and (e.get("precision") or e["event"]=="done"))
            assert "precision" in transition,transition.get("tokens")
            b.send("pressure",level="normal")
            end=finish(b,"in-process")
            report["inProcess"]=dict(tokens=end["tokens"],streamMatches=True,transitions=end["transitions"])
            print("in process",report["inProcess"],flush=True)
            assert end["transitions"][0]["level"]==1 and end["transitions"][-1]["level"]==0
            b.send("releaseIdle")
            b.wait(lambda e:e["event"]=="state" and not e["workers"])
            b.submit("pack","quantize",model=model,bits=6,useAuto=True)
            result=b.done("pack")
            report["copy"]=dict(check=result["check"],size=result["bytes"])
            print("copy",report["copy"],flush=True)
            assert result["check"]["automatic"]
            chat(b,"reload")
            b.send("pressure",level="warning")
            change=b.wait(lambda e:e.get("id")=="reload" and (e.get("bits")==6 or e["event"]=="done"))
            assert change.get("bits")==6,change.get("tokens")
            b.send("pressure",level="normal")
            end=finish(b,"reload")
            assert end["bits"]==6 and end["reloads"][0]["beforeBits"]==8
            report["reload"]=dict(transition=end["reloads"][0],tokens=end["tokens"],streamMatches=True)
            print("reload",report["reload"],flush=True)
        with start() as b:
            info=b.state()["precisionLibrary"][model]
            assert info["mode"]=="auto" and info["versions"]["6"] and not info["manualCopies"]
            b.send("pressure",level="warning")
            b.wait(lambda e:e["event"]=="state" and e["pressure"]=="warning")
            ask(b,"cold","Hi! Say hello.",32,model)
            result=b.done("cold")
            assert result["bits"]==6 and result["text"]
            b.send("setPrecision",model=model,mode="8")
            b.wait(lambda e:e["event"]=="precisionSaved")
            ask(b,"pinned","Hi! Say hello.",32,model)
            reply=b.done("pinned")
            assert reply["bits"]==8 and not reply["transitions"]
            report["underWarning"]=dict(auto=result["bits"],fixed=reply["bits"])
        # Test the opt-in separately with no lower copy available. Keep pressure
        # asserted until the conversion is queued, then close the whole host.
        with start() as b:
            b.send("removePrecision",model=model,bits=6)
            b.wait(lambda e:e["event"]=="precisionRemoved")
            b.send("setPrecision",model=model,mode="auto4")
            b.wait(lambda e:e["event"]=="precisionSaved")
            chat(b,"automatic")
            b.send("pressure",level="warning")
            queued=b.wait(lambda e:(e.get("kind")=="quantize" and e["event"]=="queued") or
                            (e.get("id")=="automatic" and e["event"]=="done"))
            assert queued["event"]=="queued" and queued["bits"]==4 and queued["model"]==model
            end=finish(b,"automatic")
            state=b.state()
            assert end["bits"]==8 and end["transitions"]
            assert "quantize" not in state["workers"] and len(state["tasks"])==1
            assert state["precisionLibrary"][model]["mode"]=="auto"
        with start() as b:
            checkpoint=b.wait(lambda e:e["event"]=="recovery")
            assert len(checkpoint["items"])==1
            pending=checkpoint["items"][0]
            assert pending["kind"]=="quantize" and pending["cursor"]==0
            b.send("restoreTask",key=pending["key"])
            b.wait(lambda e:e.get("id")==queued["id"] and e.get("label")=="正在用更小的分组重新校准 4 位副本")
            b.wait(lambda e:e.get("id")==queued["id"] and 15<=e.get("percent",0)<95)
        with start() as b:
            retry=b.wait(lambda e:e["event"]=="recovery")["items"]
            assert len(retry)==1 and retry[0]["key"]==pending["key"] and retry[0]["cursor"]>=15
            b.send("restoreTask",key=pending["key"])
            converted=b.done(queued["id"])
            assert converted["reusedBlocks"]>0 and converted["check"]["group"]==32
            assert not converted["check"]["initialCheck"]["automatic"]
            state=b.state()
            library=state["precisionLibrary"][model]
            assert converted["bits"]==4 and converted["check"]["automatic"]
            assert library["mode"]=="auto" and library["versions"]["4"] and not library["manualCopies"]
            b.send("pressure",level="warning")
            b.wait(lambda e:e["event"]=="state" and e["pressure"]=="warning")
            ask(b,"follow","Say hello in one short sentence in English.",40,model)
            follow=b.done("follow")
            assert follow["bits"]==4 and follow["text"]
            report["onDemand"]=dict(queuedOnWarning=True,ranDuringWarning=False,
                                    restoredAfterQuit=True,reusedBlocks=converted["reusedBlocks"],
                                    resumedAt=retry[0]["cursor"],bytes=converted["bytes"],
                                    selected=follow["bits"],check=converted["check"])
    print(json.dumps(report,ensure_ascii=False))

if __name__=="__main__":
    main()
