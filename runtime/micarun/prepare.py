"""Local weight conversion in a cancellable, low-priority child."""
import os
import subprocess
import time

from .catalog import Cancelled
from .machine import MIB
from .engines import messages, RunError, stop_child, TaskInterrupt
from .capabilities import speech_file


def run(engines,task,emit):
    name,bits=task.args["model"],task.args["bits"]
    model=engines.models[name]
    folder=engines.paths[name]
    start=time.monotonic()
    emit("stage",label="校验源权重")
    stage=engines.bank.begin(task,folder)
    watch=TaskInterrupt(task)
    if watch.is_set():
        raise Cancelled
    emit("stage",label=f"正在生成 {bits} 位权重")
    report={}
    if speech_file(model):
        source = folder/speech_file(model)
        weight=stage/source.name
        from .whisper_pack import convert
        report=convert(engines,task,source,weight,model["revision"],emit)
    else:
        command=[str(engines.chat.python),"-I","-B","-u",str(engines.root/"quantize.py"),
                 str(os.getpid()),str(folder),str(stage),str(model["bits"]),str(bits),model["revision"],
                 "1" if task.charge>=model["bytes"]+1024*MIB else "0",
                 "1" if task.progress.get("refine") else "0"]
        proc=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
               stderr=None if os.getenv("MICA_DIAGNOSTICS")=="1" else subprocess.DEVNULL,bufsize=0)
        with engines._lock:
            engines._children["quantize"]=proc
        try:
            engines.changed()
            for packet in messages(proc,task):
                if packet["event"]=="progress":
                    task.percent=max(0,min(98,packet["percent"]))
                    prev=task.cursor
                    task.cursor=task.percent
                    emit("stage",label=f"生成 {bits} 位权重 · {task.percent}%",percent=task.percent,
                         committed=prev//10<task.percent//10)
                elif packet["event"]=="regroup":
                    task.progress.update(refine=True,initialGroup=packet["group"],
                                         initialCheck=packet.get("check"))
                    task.cursor=task.percent=0
                    emit("stage",label="正在用更小的分组重新校准 4 位副本",percent=0,committed=True)
                elif packet["event"]=="checking":
                    emit("stage",label="正在用中英文检查副本",percent=98,committed=True)
                elif packet["event"]=="packed" and packet.get("bits")==bits:
                    check=packet["check"]
                    if not check:
                        raise RunError("副本未能正常回答，已保留原精度。")
                    if task.args["useAuto"] and not check["automatic"]:
                        raise RunError("低精度副本未通过自动校准，已保留原精度。")
                    check["group"]=packet["group"]
                    if task.progress.get("refine"):
                        check.update(initialGroup=task.progress["initialGroup"],
                                     initialCheck=task.progress["initialCheck"])
                    task.progress["check"]=check
                    report=dict(check=check,peakBytes=packet["peak"],projections=packet["projections"],
                                reusedBytes=packet["reusedBytes"],reusedBlocks=packet["reusedBlocks"],
                                repairedBlocks=packet["repairedBlocks"],blocks=packet["blocks"])
                else:
                    raise RunError("量化进程返回无效结果。")
            if proc.wait(timeout=6) or not report:
                raise RunError("生成失败，原模型不受影响。请检查磁盘空间和模型格式。")
        finally:
            stop_child(proc)
            with engines._lock:
                engines._children.pop("quantize",None)
            engines.changed()
    task.percent=99
    emit("stage",label="校验本地副本",percent=99)
    written=engines.bank.seal(task)
    if watch.is_set():
        raise Cancelled
    return dict(model=name, bits=bits, bytes=written, resumed=task.resumed, useAuto=task.args["useAuto"],
                elapsedMs=round((time.monotonic()-start)*1000),**report)
