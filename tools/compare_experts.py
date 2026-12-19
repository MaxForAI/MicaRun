"""Evaluate equal-byte P14 allocations by streaming one real expert bank at a time."""
import json
import math
from pathlib import Path
import sys
from precision_eval import TEXT
import mlx.core as mx
from mlx_lm.models.base import create_attention_mask, create_ssm_mask
from micarun.catalog import valid
from micarun.elastic import protected_order
from micarun.experts import Planes, Routed, trunk_and_ranks
from micarun.machine import Mac, GIB
from micarun.p14 import descriptor


def allocations(order):
    result={"full":[2]*40}
    for name,light,deep in (("middle",8,20),("calibrated",8,20),("protected",11,22)):
        ranking=protected_order(40) if name=="middle" else order
        for key,n in (("light",light),("deep",deep)):
            depths=[2 if name=="protected" else 1]*40
            for index in ranking[:n]:
                depths[index]=0
            if name=="protected" and key=="light":
                for index in ranking[n:n+2]:
                    depths[index]=1
            result[name+"_"+key]=depths
    return result


def compare(folder, order):
    machine=Mac()
    if machine.pressure()!="normal" or (machine.available() or 0)<5*GIB:
        raise RuntimeError("Insufficient headroom")
    if not valid(descriptor(),folder):
        raise ValueError("Expected P14 pack")
    mx.set_cache_limit(64*1024**2)
    model,tok,ranks=trunk_and_ranks(folder)
    model.eval()
    profiles=allocations(order)
    descriptions=[]
    for lang,lines in TEXT.items():
        for line in lines:
            ids=tok.encode(line, add_special_tokens=False)
            initial=model.model.embed_tokens(mx.array([ids[:-1]]))
            descriptions.append((lang,mx.array(ids[1:]),initial))
    working={key:[d[2] for d in descriptions] for key in profiles}
    for i,layer in enumerate(model.model.layers):
        if machine.pressure()!="normal" or (machine.available() or 0)<2*GIB:
            raise RuntimeError("Headroom changed")
        bank=Planes(folder,i,ranks[i],2)
        layer.mlp=Routed(layer.mlp,bank)
        for key in sorted(profiles,key=lambda k:-profiles[k][i]):
            bank.resize(profiles[key][i])
            for j,x in enumerate(working[key]):
                mask=create_ssm_mask(x) if layer.is_linear else create_attention_mask(x)
                working[key][j]=layer(x,mask=mask)
                mx.eval(working[key][j])
        layer.mlp.switch_mlp=None
        del bank
        mx.clear_cache()
    results={}
    refs={}
    for key,hidden in working.items():
        samples={}
        for lang in TEXT:
            correct,kl,match=[],[],[]
            for j,(language,ids,_) in enumerate(descriptions):
                if lang!=language:
                    continue
                logits=model.language_model.lm_head(model.model.norm(hidden[j]))[0].astype(mx.float32)
                dist=logits-mx.logsumexp(logits,axis=-1,keepdims=True)
                ref=refs.setdefault(j,dist)
                kl.extend(mx.sum(mx.exp(ref)*(ref-dist),axis=-1).tolist())
                match.extend((mx.argmax(dist,axis=-1)==mx.argmax(ref,axis=-1)).tolist())
                correct.extend(dist[mx.arange(ids.size),ids].tolist())
            samples[lang]=dict(tokens=len(correct),ppl=round(math.exp(-sum(correct)/len(correct)),4),
                               agreement=round(sum(match)/len(match),5),kl=round(sum(kl)/len(kl),7))
        saved=sum((10,1,0)[d] for d in profiles[key])*6*1024**2
        results[key]=dict(samples=samples,depths=profiles[key],saved=saved)
        print(key,saved,samples,flush=True)
    return dict(model=folder.name,chip=machine.chip,peakBytes=mx.get_peak_memory(),results=results)


if __name__=="__main__":
    folder, ranking, output = map(Path,sys.argv[1:])
    result=compare(folder.resolve(),json.loads(ranking.read_text())["order"])
    output.write_text(json.dumps(result,indent=2)+"\n")
