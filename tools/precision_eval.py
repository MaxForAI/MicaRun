"""Paired teacher-forcing and timing on six short, original local prompts."""
import argparse
import json
import os
from pathlib import Path
import statistics
import sys
import time

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BASE / "runtime"))
os.environ.update(HF_HUB_OFFLINE="1",TOKENIZERS_PARALLELISM="false")
import mlx.core as mx
import numpy as np
from mlx_lm import load,stream_generate
from micarun.elastic import Dense, ELASTIC_ID, switch
from micarun.calibration import calibrate
from micarun.machine import Mac, GIB

TEXT = {
    "zh":[
        "凌晨四点，海港的灯光还映在水面上。小船缓慢驶过防波堤，甲板上的人一边整理渔网，一边等东边的云层透出橘色的光。",
        "会议纪要里写明，本周先在两台电脑上试用，下周再扩大测试。若每台设备每天处理二十条语音，三天共能转写一百二十条。",
        "函数读取一串数字，先滤掉负数，再将剩下的数字从小到大排列。如果结果为空，返回空列表，不能直接取第一个元素。"],
    "en":[
        "The last tram crossed the river as a band of sunlight slid under the storm clouds. A baker folded the striped awning and waved to the driver.",
        "There are five trays on each shelf. With four shelves and six cups per tray, the cabinet holds one hundred and twenty cups when full.",
        "A queue can track work that has not started. To prevent duplicated messages, the receiver acknowledges the last accepted item before retrying the request."],
}


def measure(folder):
    machine = Mac()
    mx.set_cache_limit(64*1024**2)
    note=None
    if folder.name==ELASTIC_ID:
        if machine.pressure()!="normal" or machine.available()<16*GIB:
            raise RuntimeError("Insufficient 35B headroom")
        from micarun.experts import load_p14
        from micarun.catalog import valid
        from micarun.p14 import descriptor
        assert valid(descriptor(),folder)
        model,tok,adapter = load_p14(folder)
    else:
        model,tok = load(folder,tokenizer_config={"local_files_only":True},trust_remote_code=False)
        adapter = Dense(model, folder)
        note=calibrate(adapter,tok)
        if not note["counts"][1]:
            raise RuntimeError("Calibration protected the original model, no lower tier to benchmark")
    baseline = {}
    report=[]
    for level in (0,1,2,0):
        shift = switch(adapter,level)
        samples = {}
        for lang in ("zh","en"):
            logp,agree,tps=[],[],[]
            for n,text in enumerate(TEXT[lang]):
                ids = tok.encode(text,add_special_tokens=False)
                output = model(mx.array([ids[:-1]]))[0].astype(mx.float32)
                preds = np.array(mx.argmax(output,axis=-1))
                correct = output[mx.arange(len(ids)-1),mx.array(ids[1:])]
                logp.extend(np.array(correct-mx.logsumexp(output,axis=-1)).tolist())
                ref = baseline.setdefault((lang,n),preds)
                agree.extend((ref==preds).tolist())
                del output,correct
                instruction = ("请扩写下面这段话，给出详细的背景。\n" if lang=="zh" else
                               "Expand this paragraph, adding more background and concrete examples.\n")
                prompt = tok.apply_chat_template([dict(role="user",content=instruction+text)],
                                                  add_generation_prompt=True,enable_thinking=False)
                first=None
                for chunk in stream_generate(model,tok,prompt,max_tokens=64):
                    if chunk.text and first is None:
                        first=time.monotonic()
                elapsed=time.monotonic()-(first or time.monotonic())
                if chunk.generation_tokens<8:
                    raise RuntimeError("Insufficient continuation")
                tps.append(round((chunk.generation_tokens-1)/elapsed,2))
                del chunk
            samples[lang]=dict(tokens=len(logp),ppl=round(float(np.exp(-np.mean(logp))),4),
                               agreement=round(float(np.mean(agree)),5),rates=tps,
                               median=statistics.median(tps))
        mx.clear_cache()
        row=dict(level=level,swap=shift,footprint=machine.footprint(os.getpid()),samples=samples)
        print(json.dumps(row),flush=True)
        report.append(row)
    for lang in TEXT:
        assert report[-1]["samples"][lang]["agreement"]==1.0
        assert report[-1]["samples"][lang]["ppl"]==report[0]["samples"][lang]["ppl"]
    return dict(chip=machine.chip,model=folder.name,results=report,calibration=note)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("folder",type=Path)
    p.add_argument("output",type=Path)
    a=p.parse_args()
    report = measure(a.folder.resolve())
    a.output.write_text(json.dumps(report,indent=2)+"\n")
