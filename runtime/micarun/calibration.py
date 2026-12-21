"""Private, reproducible calibration of compatible MLX models.

Only synthetic probes enter the measurements. Preserve neither prompts nor
activations. A changed revision, shape, hardware or runtime invalidates a plan.
"""
import hashlib
import json
import math
from pathlib import Path
import time

from . import VERSION
from .elastic import Dense
from .machine import MIB

SCHEMA = 6
# Layer ranking, portfolio selection and the final gate use disjoint text.
SAMPLES = ("次の電車は九時。", "회의 일정 확인", "改期到周四。", "Two seats cost $8.", "return x + 1")
SELECTION = (
    "明天早上先去图书馆还书，再把下午的两场会议改到周五。",
    "A baker divides a dozen small rolls equally between three families. Each gets",
    "来週の旅行では朝の電車に乗って海辺の町へ出かける予定です。",
    "화요일 오후에 친구들과 함께 공원을 걷고 저녁을 먹기로 했어요.",
    "def first_unique(items):\n    seen = set()\n    for value in items:\n        if value",
)
HOLDOUT = ("こんにちは、雨です。", "오늘은 맑다.", "请保留原文。", "The train leaves at 5.", "a=[2,7,4]")
LIMITS = ((.04,.68),(.10,.50))


def identity(row, chip):
    spec = [SCHEMA,VERSION,chip,row["revision"],row["bits"],
            [(s["name"],s["bytes"],s.get("sha256") or s.get("gitBlob")) for s in row["files"]]]
    return hashlib.sha256(json.dumps(spec,separators=(",",":")).encode()).hexdigest()


def checksum(note):
    # JSON-normalize integer layer keys before sorting. The file is data only.
    payload=json.dumps(json.loads(json.dumps(note,allow_nan=False)),sort_keys=True,separators=(",",":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def read_cache(file, key):
    try:
        if file.is_symlink() or file.parent.is_symlink() or file.stat().st_size>128*1024:
            return
        note = json.loads(file.read_bytes())
        if note["key"] != key or note["schema"]!=SCHEMA:
            return
        saved=note.pop("checksum",None)
        if saved==checksum(note):
            return note
    except (TypeError, KeyError, OSError, ValueError, RecursionError, OverflowError):
        return


def summary(note, cached):
    return dict(status="calibrated" if note["counts"][1] else "protected",
                checked=len(note["order"]), counts=note["counts"], savings=note["savings"],
                quality=note["quality"], limits=LIMITS, workspace=note["workspace"], elapsedMs=note["elapsedMs"],
                cached=cached, low=note["low"])


def probes(tok, samples):
    import mlx.core as mx
    ids = []
    for s in samples:
        ids.extend(tok.encode(s,add_special_tokens=False)[:10])
    if not ids:
        raise ValueError("Empty probes")
    return mx.array([ids])


def distribution(model, data):
    import mlx.core as mx
    # Bound the resident comparison tensors even for very large vocabularies.
    logits = model(data)[0,1::2].astype(mx.float32)
    logp = logits - mx.logsumexp(logits,axis=-1,keepdims=True)
    mx.eval(logp)
    return logp


def measure(adapter, sample, ref, indices, groups=1):
    import mlx.core as mx
    # Keep at most one layer's old matrices during the single-block scan.
    # Joint validation uses the same path as a production downgrade instead.
    original = []
    try:
        for i in indices:
            for mod,_ in adapter.blocks[i]:
                original.append((mod,adapter.snapshot(mod)))
                adapter.reduce(mod)
        lp = distribution(adapter.model,sample)
        kl = mx.sum(mx.exp(ref)*(ref-lp),axis=-1).reshape(groups,-1).mean(axis=1)
        same = (mx.argmax(ref,axis=-1)==mx.argmax(lp,axis=-1)).reshape(groups,-1).mean(axis=1)
        mx.eval(kl,same)
        losses,hits=kl.tolist(),same.tolist()
        if not all(math.isfinite(v) for v in losses+hits):
            raise ValueError("Invalid calibration logits")
        result={"kl":round(max(0.,sum(losses)/groups),7), "agreement":round(sum(hits)/groups,5)}
        if groups>1:
            result.update(worstKL=max(0.,max(losses)),leastAgreement=min(hits))
        return result
    finally:
        for mod,previous in original:
            adapter.reset(mod,previous)
        mx.clear_cache()


def _score(result):
    return (isinstance(result, dict)
            and all(type(result.get(k)) in (int, float) for k in ("kl", "agreement"))
            and 0 <= result["kl"] < 2**52 and 0 <= result["agreement"] <= 1)


def acceptable(result, tier):
    kl, agreement = LIMITS[tier-1]
    return _score(result) and result["kl"] <= kl and agreement <= result["agreement"]


def layouts(scores, savings, depth, prefix, size):
    """Nested tiers can move between layouts without reloading prior blocks."""
    by_cost = sorted(scores,key=lambda i:(scores[i]/savings[i],i))
    by_center = sorted(scores,key=lambda i:(abs(i-(depth-1)*.5),i))
    rank = {i:n for n,i in enumerate(by_cost)}
    central = {i:n for n,i in enumerate(by_center)}
    mixed = sorted(scores,key=lambda i:(rank[i]+central[i],rank[i]))
    seen=set()
    for label,order in (("sensitivity",by_cost),("balanced",mixed),("middle",by_center)):
        order = prefix+[i for i in order if i not in prefix]
        reduced = frozenset(order[:size])
        if reduced not in seen:
            seen.add(reduced)
            yield label,order


def risk(score):
    # Avoid a small aggregate drift masking a badly affected language.
    return (score["kl"]+.25*score["worstKL"]+.06*(1-score["agreement"])
            +.02*(1-score["leastAgreement"]))


class InterruptedCalibration(Exception):
    """A real request needs the warm worker. Do not publish a partial plan."""


def select(adapter, scores, prefix, size, tier, data, ref, checkpoint=None):
    candidates=[]
    adapter.counts=(0,size,size)
    try:
        for label,order in layouts(scores,adapter.savings,len(adapter.layers),prefix,size):
            if checkpoint:
                checkpoint()
            adapter.order=order
            adapter.apply(1)
            score=measure(adapter,data,ref,[],len(SELECTION))
            candidates.append((score,label,order))
    finally:
        adapter.apply(0)
    passing=[row for row in candidates if acceptable(row[0],tier)]
    score,label,order=min(passing or candidates,key=lambda row:risk(row[0]))
    return order,dict(layout=label,compared=len(candidates),selection=score)


def calibrate(adapter, tok, tick=lambda n,d:None, checkpoint=None):
    """Rank isolated perturbations by KL per byte, then test real combinations."""
    import mlx.core as mx
    start = time.monotonic()
    if checkpoint:
        adapter.verify_sources(checkpoint)
    else:
        adapter.verify_sources()
    data = probes(tok,SAMPLES)
    baseline = distribution(adapter.model,data)
    scores = {}
    for n,i in enumerate(sorted(adapter.blocks)):
        tick(n,len(adapter.blocks))
        scores[i] = measure(adapter,data,baseline,[i])["kl"]
    tick(len(scores),len(scores))
    del baseline
    order = sorted(scores,key=lambda i:(scores[i]/adapter.savings[i],i))
    # Equal-length groups, one sequence. This also works on models that do not
    # support batched prefill. Reference tensors are bounded to 35+25 positions.
    groups = [tok.encode(text,add_special_tokens=False) for text in SELECTION]
    length=min(14,min(map(len,groups)))//2*2
    if length<2:
        raise ValueError("Empty selection probes")
    selection=mx.array([[item for group in groups for item in group[:length]]])
    reference=distribution(adapter.model,selection)
    data = probes(tok,HOLDOUT)
    ref = distribution(adapter.model,data)
    counts, gains, quality = [0], [0], []
    for tier, fraction in enumerate((.25,.65),1):
        size = max(1,round(len(order)*fraction))
        result = None
        while size > counts[-1]:
            candidate,plan=select(adapter,scores,order[:counts[-1]],size,tier,selection,reference,checkpoint)
            adapter.order=candidate
            current=plan["selection"]
            if acceptable(current,tier):
                try:
                    adapter.apply(1)
                    current = measure(adapter,data,ref,[])
                finally:
                    adapter.apply(0)
                if acceptable(current,tier):
                    order=candidate
                    result=dict(current,**plan)
                    break
            size //= 2
        adapter.order=order
        if result is None:
            size = counts[-1]
            result = quality[-1] if quality else {"kl":0., "agreement":1.}
        # No safe first tier means no automatic swap.
        if tier == 1 and not size:
            adapter.counts = (0,0,0)
            return dict(schema=SCHEMA, order=order, scores=scores, counts=[0,0,0], savings=[0,0,0],
                        quality=[current], low=adapter.low, workspace=adapter.workspace,
                        elapsedMs=round((time.monotonic()-start)*1000))
        quality.append(result)
        counts.append(size)
        gains.append(sum(adapter.savings[i] for i in order[:size]))
    mx.synchronize()
    adapter.counts = tuple(counts)
    return dict(schema=SCHEMA, order=order, scores=scores, counts=counts, savings=gains,
                quality=quality, low=adapter.low, workspace=adapter.workspace,
                elapsedMs=round((time.monotonic()-start)*1000))


def apply_cached(adapter,note):
    try:
        order,counts = note["order"],note["counts"]
        if (not isinstance(order,list) or not all(type(n) is int for n in order)
                or sorted(order)!=sorted(adapter.blocks) or note["low"]!=adapter.low
                or not isinstance(counts, list) or len(counts)!=3 or any(type(n) is not int for n in counts)
                or not 0==counts[0]<=counts[1]<=counts[2]<=len(order)
                or not isinstance(note["quality"], list) or len(note["quality"])!=(2 if counts[1] else 1)
                or any(not _score(q) for q in note["quality"])
                or (not counts[1] and (counts[2] or acceptable(note["quality"][0],1)))
                or (counts[1] and any(not acceptable(note["quality"][t-1],t) for t in (1,2)))
                or (counts[1] and any("selection" in q and not acceptable(q["selection"],t)
                                      for t,q in enumerate(note["quality"],1)))
                or note["workspace"]!=adapter.workspace or type(note["elapsedMs"]) is not int
                or [sum(adapter.savings[i] for i in order[:n]) for n in counts]!=note["savings"]):
            return False
        adapter.order = order
        adapter.counts = tuple(counts)
        return True
    except (TypeError,IndexError,KeyError,ValueError):
        return False


def configure(model, tok, folder, request, tick, *, checkpoint=None):
    import mlx.core as mx
    from .precision import write_json
    key = request["key"]
    file = Path(request["directory"])/(key+".json")
    version = [mx.__version__,mx.device_info()["device_name"]]
    try:
        adapter = Dense(model,folder)
    except (AttributeError, KeyError, ValueError, TypeError, IndexError, OSError):
        return None,dict(status="fixed")
    note = read_cache(file,key)
    if note and note.get("runtime")==version and apply_cached(adapter,note):
        return (adapter if adapter.counts[1] else None),summary(note,True)
    # Never start a probe while already short of swap workspace.
    required=max(512*MIB,adapter.workspace*2 + 256*MIB)
    if request.get("deferProbe"):
        return None,dict(status="deferred", reason="idle", required=required)
    if request["headroom"] < required:
        return None,dict(status="deferred",required=required)
    try:
        note = calibrate(adapter,tok,tick,checkpoint)
    except InterruptedCalibration:
        if adapter.level or adapter.reduced:
            raise RuntimeError("Incomplete layer restoration")
        return None,dict(status="deferred", reason="interrupted", required=required)
    except (ValueError,TypeError,AttributeError,RuntimeError,IndexError,OSError,KeyError):
        if adapter.level or adapter.reduced:
            raise  # fail the worker closed if a restoration itself failed
        return None,dict(status="protected",reason="probe_failed")
    if not note:
        return None,dict(status="protected",reason="probe_failed")
    note.update(key=key, runtime=version)
    try:
        file.parent.mkdir(exist_ok=True,mode=0o700)
        write_json(file,dict(note,checksum=checksum(note)))
    except OSError:
        pass  # a read-only/full disk must not break an in-memory calibration
    return (adapter if adapter.counts[1] else None),summary(note,False)
