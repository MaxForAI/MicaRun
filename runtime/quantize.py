"""A disposable child. Only the controller can publish the resulting directory."""
import gc
import json
import math
import os
from pathlib import Path
import sys
import threading
import time
import traceback

sys.path.insert(0,str(Path(__file__).resolve().parent))
from micarun.repack import convert
from micarun.chat_format import local_tokenizer_options


def watch(parent):
    while os.getppid() == parent:
        time.sleep(.4)
    os._exit(0)


def check_copy(src, dst, bits, compare):
    """Private synthetic inputs only. A format check cannot detect an empty decoder."""
    import mlx.core as mx
    from mlx_lm import load, generate
    from micarun.calibration import distribution, probes, HOLDOUT
    def open_local(folder):
        return load(folder,trust_remote_code=False,tokenizer_config=local_tokenizer_options(folder))
    quality={}
    if compare:
        original,tok=open_local(src)
        sample=probes(tok,HOLDOUT)
        ref=distribution(original,sample)
        del original,tok
        gc.collect()
        mx.clear_cache()
    model,tok=open_local(dst)
    if compare:
        lp=distribution(model,sample)
        kl=float(mx.mean(mx.sum(mx.exp(ref)*(ref-lp),axis=-1)).item())
        same=float(mx.mean(mx.argmax(ref,axis=-1)==mx.argmax(lp,axis=-1)).item())
        if not math.isfinite(kl) or not math.isfinite(same):
            return None
        quality=dict(kl=round(max(0,kl),6),agreement=round(same,5))
    good=0
    for text in ("Hi! Say hello in one short sentence in English.","你好！请用中文打个招呼。"):
        ids=tok.apply_chat_template([dict(role="user",content=text)],
                                    add_generation_prompt=True,tokenize=True,enable_thinking=False)
        answer=generate(model,tok,prompt=ids,max_tokens=20,verbose=False).strip()
        good+=bool(answer and any(c.isalnum() for c in answer))
    if not good:
        return None
    automatic=good==2 and ((compare and kl<=.20 and same>=.50) or (not compare and bits>=4))
    return dict(automatic=automatic,probes=good,**quality)


def main():
    parent, src, dst, original, bits, revision, compare, refine = sys.argv[1:]
    threading.Thread(target=watch,args=(int(parent),),daemon=True).start()
    last=-1
    def tick(done,total):
        nonlocal last
        pct = done*100//total
        if pct>last:
            last=pct
            print(json.dumps(dict(event="progress",percent=pct)),flush=True)
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", TOKENIZERS_PARALLELISM="false",
                      TRANSFORMERS_VERBOSITY="error", HF_HUB_DISABLE_PROGRESS_BARS="1")
    from micarun.repack import refine_needed
    import mlx.core as mx
    while True:
        record=convert(Path(src),Path(dst),int(original),int(bits),tick,revision=revision,
                       refine=refine=="1")
        print(json.dumps(dict(event="checking")),flush=True)
        check=check_copy(Path(src),Path(dst),int(bits),compare=="1")
        if not refine_needed(record,check,compare=="1"):
            print(json.dumps(dict(event="packed",check=check,**record)),flush=True)
            return
        # Discard all references before overwriting a previously mapped file.
        # A new block identity prevents mixing the first and second layouts.
        gc.collect()
        mx.synchronize()
        mx.clear_cache()
        print(json.dumps(dict(event="regroup",group=record["group"],check=check)),flush=True)
        refine="1"
        last=-1


if __name__=="__main__":
    try:
        main()
    except Exception:
        if os.getenv("MICA_DIAGNOSTICS")=="1":
            traceback.print_exc()
        sys.exit(1)
