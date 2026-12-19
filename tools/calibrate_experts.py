"""Rank P14 layers by loss of the third expert bit on held-out calibration text."""
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"runtime"))
from calibrate_layers import CALIBRATION
import mlx.core as mx
from micarun.catalog import valid
from micarun.experts import Planes, Routed, trunk_and_ranks
from mlx_lm.models.base import create_attention_mask, create_ssm_mask
from micarun.machine import GIB, Mac
from micarun.p14 import descriptor


def rank(folder):
    host=Mac()
    print("Headroom",host.pressure(),host.available(),flush=True)
    if host.pressure()!="normal" or (host.available() or 0)<5*GIB:
        raise RuntimeError("Not enough headroom to calibrate P14")
    if not valid(descriptor(),folder):
        raise ValueError("Expected the verified P14 bank")
    mx.set_cache_limit(64*1024**2)
    model,tok,ranks=trunk_and_ranks(folder)
    model.eval()
    data=mx.array([tok.encode("\n".join(CALIBRATION),add_special_tokens=False)])
    # One stream for the reference plus an independent branch for each candidate.
    # Each branch differs from the reference at exactly one MLP. All streams
    # advance together, so there is never more than one bank of experts in RAM.
    ref=-1
    live={ref:model.model.embed_tokens(data)}
    causal=create_attention_mask(live[ref])
    recurrent=create_ssm_mask(live[ref])
    for i,layer in enumerate(model.model.layers):
        if host.pressure()!="normal" or (host.available() or 0)<2*GIB:
            raise RuntimeError("Pressure increased, stopping calibration")
        start=time.monotonic()
        bank=Planes(folder,i,ranks[i],1)
        layer.mlp=Routed(layer.mlp,bank)
        mask=recurrent if layer.is_linear else causal
        before=live[ref]
        for key in list(live):
            live[key]=layer(live[key],mask=mask)
            mx.eval(live[key])
        if 2 <= i < 38:
            bank.resize(0)
            live[i]=layer(before,mask=mask)
            mx.eval(live[i])
            if i==2:
                bank.resize(1)
                if not mx.array_equal(live[ref],layer(before,mask=mask)).item():
                    raise RuntimeError("P14 plane restore mismatch")
        layer.mlp.switch_mlp=None
        del bank
        mx.clear_cache()
        print("layer",i,"streams",len(live),round(time.monotonic()-start,3),mx.get_active_memory(),flush=True)
    def distribution(x):
        hidden=model.model.norm(x)
        logits=model.language_model.lm_head(hidden)[0].astype(mx.float32)
        return logits-mx.logsumexp(logits,axis=-1,keepdims=True)
    baseline=distribution(live.pop(ref))
    probs=mx.exp(baseline)
    mx.eval(baseline,probs)
    scores={i:float(mx.mean(mx.sum(probs*(baseline-distribution(x)),axis=-1)).item())
            for i,x in live.items()}
    return dict(peakBytes=mx.get_peak_memory(),model=folder.name,tokens=int(data.size),order=sorted(scores,key=scores.get),
                kl=scores,protected=[0,1,38,39])


if __name__=="__main__":
    result=rank(Path(sys.argv[1]).resolve())
    Path(sys.argv[2]).write_text(json.dumps(result,indent=2)+"\n")
    print("PASS P14 restored",result["order"])
