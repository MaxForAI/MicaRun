"""Rank layers by isolated changes to next-token distributions. Never uses evaluation prompts."""
import json
import os
from pathlib import Path
import sys
os.environ.update(HF_HUB_OFFLINE="1",TOKENIZERS_PARALLELISM="false")
import mlx.core as mx
from mlx_lm import load

# Deliberately separate from precision_eval.py.
CALIBRATION=(
    "骑车从图书馆到学校需要十二分钟。路口红灯亮了，大家停下来等行人经过。",
    "给我写一封礼貌的中文邮件，说明周四的面试需要改到下周一。请保留联系电话。",
    "Recipe: pour milk into the bowl, whisk the eggs and season them before adding the mushrooms.",
    "Compare two pricing plans for 250 seats. Include a table with the monthly fee and renewal date.",
    "def distinct(values):\n    return list(dict.fromkeys(values))\n\nprint(distinct([9,2,9,2]))",
)


def run(folder):
    model,tok=load(folder,tokenizer_config={"local_files_only":True},trust_remote_code=False)
    mx.set_cache_limit(64*1024**2)
    data=mx.array([tok.encode("\n".join(CALIBRATION),add_special_tokens=False)])
    def distribution():
        logits=model(data)[0].astype(mx.float32)
        return logits-mx.logsumexp(logits,axis=-1,keepdims=True)
    baseline=distribution()
    probs=mx.exp(baseline)
    mx.eval(baseline,probs)
    scores={}
    for index,layer in enumerate(model.layers):
        if index<2 or index>=len(model.layers)-2:
            continue
        refs={}
        for field in ("gate_proj","up_proj","down_proj"):
            mod=getattr(layer.mlp,field)
            refs[field]=(mod.weight,mod.scales,mod.biases,mod.bits)
            reduced=4 if mod.bits==8 else 3
            arrays=mx.quantize(mx.dequantize(mod.weight,mod.scales,mod.biases,group_size=64,
                                             bits=mod.bits),group_size=64,bits=reduced)
            mx.eval(*arrays)
            mod.weight,mod.scales,mod.biases=arrays
            mod.bits=reduced
        scores[index]=float(mx.mean(mx.sum(probs*(baseline-distribution()),axis=-1)).item())
        for field,ref in refs.items():
            mod=getattr(layer.mlp,field)
            mod.weight,mod.scales,mod.biases,mod.bits=ref
        mx.clear_cache()
    return dict(order=sorted(scores,key=scores.get),kl=scores,tokens=int(data.size))


if __name__=="__main__":
    result={}
    for folder in map(Path,sys.argv[1:-1]):
        result[folder.name]=run(folder)
        print(folder.name,result[folder.name]["order"],flush=True)
    Path(sys.argv[-1]).write_text(json.dumps(result,indent=2)+"\n")
