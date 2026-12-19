"""Score identical token sequences on one local copy, in one disposable process."""
import json
import os
from pathlib import Path
import sys

os.environ.update(HF_HUB_OFFLINE="1",TOKENIZERS_PARALLELISM="false")
sys.path.insert(0,str(Path(__file__).resolve().parent))
from precision_eval import TEXT
import mlx.core as mx
from mlx_lm import load


def score(folder):
    mx.set_cache_limit(64*1024**2)
    model,tok=load(folder,tokenizer_config={"local_files_only":True},trust_remote_code=False)
    report={}
    for lang,items in TEXT.items():
        predicted,original,logp=[],[],[]
        for text in items:
            ids=tok.encode(text,add_special_tokens=False)
            logits=model(mx.array([ids[:-1]]))[0].astype(mx.float32)
            chosen=logits[mx.arange(len(ids)-1),mx.array(ids[1:])]
            logp.extend((chosen-mx.logsumexp(logits,axis=-1)).tolist())
            predicted.extend(mx.argmax(logits,axis=-1).tolist())
            original.extend(ids[1:])
            del logits,chosen
        report[lang]=dict(tokens=original,predictions=predicted,logp=logp)
    return report


if __name__=="__main__":
    print(json.dumps(score(Path(sys.argv[1]))))
