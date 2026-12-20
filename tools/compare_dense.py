"""Compare matched counts of compatible MLP layers on text excluded from calibration."""
import argparse
from pathlib import Path
import json
import math
import statistics
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from precision_eval import BASE, TEXT, mx, load
from micarun.catalog import read_catalog, valid
from micarun.elastic import Dense, switch, protected_order
from micarun.calibration import calibrate
from micarun.machine import Mac, MIB


def compare(folder):
    host=Mac()
    row=read_catalog(BASE/"resources/catalog.json").get(folder.name)
    if row:
        assert row["kind"]=="chat" and valid(row,folder)
    else:
        from micarun.imported import supported,describe
        from micarun.precision import hash_file
        import threading
        files=[hash_file(f,threading.Event()) for f in sorted(folder.iterdir()) if supported(f.name)]
        row=describe(folder,files)
    assert host.pressure()=="normal" and host.available()>row["estimateMiB"]*MIB
    mx.set_cache_limit(64*MIB)
    model,tok=load(folder,tokenizer_config={"local_files_only":True},trust_remote_code=False)
    adapter=Dense(model,folder)
    note=calibrate(adapter,tok)
    if not note["counts"][1]:
        raise RuntimeError("No safe reduced tier to compare")
    original=adapter.order
    texts={lang:[tok.encode(t,add_special_tokens=False) for t in rows] for lang,rows in TEXT.items()}
    reference={}

    def measure():
        result={}
        for language,items in texts.items():
            losses,divergences,hits=[],[],[]
            for i,ids in enumerate(items):
                logits=model(mx.array([ids[:-1]]))[0].astype(mx.float32)
                lp=logits-mx.logsumexp(logits,axis=-1,keepdims=True)
                mx.eval(lp)
                baseline=reference.setdefault((language,i),lp)
                losses.extend((-lp[mx.arange(len(ids)-1),mx.array(ids[1:])]).tolist())
                kl=mx.sum(mx.exp(baseline)*(baseline-lp),axis=-1)
                divergences.extend(kl.tolist())
                hits.extend((mx.argmax(baseline,axis=-1)==mx.argmax(lp,axis=-1)).tolist())
                del logits,lp,kl
            result[language]=dict(tokens=len(hits),agreement=statistics.mean(hits),
                                  kl=statistics.mean(divergences),ppl=math.exp(statistics.mean(losses)))
        return result

    report=dict(chip=host.chip,model=folder.name,baseline=measure(),comparisons={})
    middle=[i for i in protected_order(len(model.layers)) if i in adapter.blocks]
    for label,ranking in (("middle",middle),("calibrated",original)):
        adapter.order=ranking
        comparisons=[]
        for level in (1,2):
            shift=switch(adapter,level)
            metrics=measure()
            comparisons.append(dict(shift=shift,metrics=metrics))
            print(label,level,metrics,flush=True)
        report["comparisons"][label]=comparisons
        switch(adapter,0)
        assert measure()==report["baseline"]
    for level in (0,1):
        middle,selected=[data[level]["shift"] for data in report["comparisons"].values()]
        assert len(middle["layers"])==len(selected["layers"])
        assert middle["before"]-middle["after"]==selected["before"]-selected["after"]
    report["exactRestore"]=True
    return report


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("source",type=Path)
    p.add_argument("output",type=Path)
    args=p.parse_args()
    data=compare(args.source.resolve())
    args.output.write_text(json.dumps(data,indent=2)+"\n")
    print("PASS matched bytes and exact restoration",flush=True)
