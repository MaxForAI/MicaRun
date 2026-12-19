"""Local weight conversion in a cancellable, low-priority child."""
import os
import subprocess
import time

from .catalog import Cancelled
from .engines import RunError, stop_child, TaskInterrupt
from .precision import WHISPER, SPEECH_FILE, SPEECH_SIZES
from .video import messages


def run(engines,task,emit):
    name,bits=task.args["model"],task.args["bits"]
    model=engines.models[name]
    folder=engines.paths[name]
    start=time.monotonic()
    task.percent=0
    emit("stage",label="校验源权重")
    stage=engines.bank.begin(task,folder)
    watch=TaskInterrupt(task)
    if watch.is_set():
        raise Cancelled
    emit("stage",label=f"正在生成 {bits} bit 权重")
    report={}
    if name==WHISPER:
        weight=stage/SPEECH_FILE
        command=[str(engines.root/"bin/whisper-quantize"),str(folder/SPEECH_FILE),str(weight),
                 {8:"q8_0",5:"q5_0"}[bits]]
        engines._call(task,command,120,"语音权重量化失败。")
        if not weight.is_file() or weight.stat().st_size!=SPEECH_SIZES[bits]:
            raise RunError("语音权重大小异常，未保存。")
    else:
        command=[str(engines.chat.python),"-I","-B","-u",str(engines.root/"quantize.py"),
                 str(os.getpid()),str(folder),str(stage),str(model["bits"]),str(bits)]
        proc=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
               stderr=None if os.getenv("MICA_DIAGNOSTICS")=="1" else subprocess.DEVNULL,bufsize=0)
        with engines._lock:
            engines._children["quantize"]=proc
        try:
            engines.changed()
            for packet in messages(proc,task):
                if packet["event"]=="progress":
                    task.percent=max(0,min(98,packet["percent"]))
                    emit("stage",label=f"生成 {bits} bit 权重 · {task.percent}%",percent=task.percent)
                elif packet["event"]=="packed" and packet.get("bits")==bits:
                    report=dict(peakBytes=packet["peak"],projections=packet["projections"])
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
