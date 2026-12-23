"""Chat capacity planning. All sizes are bytes; never infer RAM from file size alone."""
import json
from pathlib import Path

from .context import kv_bytes
from .machine import MIB

MAX_WINDOW = 32768
KV_CHOICES = (0, 8, 16)  # 0 = Auto


def facts(config, fallback):
    c = config.get("text_config") or config
    if not isinstance(c, dict):
        return {}
    trained = next((c[k] for k in ("max_position_embeddings", "n_positions", "max_seq_len", "seq_length")
                    if type(c.get(k)) is int and 128 <= c[k] <= 2**28), fallback)
    result = {"trainedContext":trained}
    unit = kv_bytes(c, 1)
    # Do not extrapolate hybrid/state-space caches, sliding windows or MLA.
    if (not unit or c.get("sliding_window") and c.get("use_sliding_window") is not False
            or c.get("attention_chunk_size") or c.get("conv_L_cache") or c.get("attention_sink_size")
            or c.get("use_attention_sinks") or c.get("sliding_window_pattern")
            or c.get("full_attention_interval") or c.get("kv_lora_rank")
            or any(t != "full_attention" for t in c.get("layer_types") or [])):
        return result
    heads = c.get("num_attention_heads") or 0
    hidden = c.get("hidden_size")
    dim = c.get("head_dim") or (hidden//heads if type(heads) is int and heads>0 and type(hidden) is int else 0)
    if type(dim) is int and 0 < dim <= 8192:
        result.update(kvBytesPerToken=unit, kv8=dim%64==0)
        if type(heads) is int and 0<heads<=8192:
            result["queryHeads"]=heads
    return result


def enrich(row, folder=None, *, index=None):
    if row.get("kind")!="chat" or row.get("planes") or row.get("engine","mlx")!="mlx":
        return
    row["engine"]="mlx"
    spec=next((s for s in row["files"] if s["name"]=="config.json"),{})
    if index is not None:
        row.update(index.get(spec.get("gitBlob") or spec.get("sha256"), {}))
    if folder is None:
        return
    try:
        path=folder/"config.json"
        if not path.is_symlink() and 0<path.stat().st_size<=4*MIB:
            row.update(facts(json.loads(path.read_bytes()),row.get("context",4096)))
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        pass


def catalog_facts(rows):
    path=Path(__file__).with_name("context_specs.json")
    try:
        index=json.loads(path.read_bytes())
    except (OSError,ValueError):
        index={}
    for row in rows:
        enrich(row,index=index)


def window_fields(args, error):
    """Validate at every ingress, including direct CLI tasks and restored records."""
    window=args.get("contextWindow",0)
    bits=args.get("kvBits",0)
    overflow=args.get("overflow","reject")
    if type(window) is not int or not (window==0 or 256<=window<=MAX_WINDOW):
        raise error("上下文长度请选择自动或 256 到 32768。")
    if type(bits) is not int or bits not in KV_CHOICES:
        raise error("KV 缓存请选择自动、8 位或 16 位。")
    if overflow not in ("reject","compact"):
        raise error("上下文超限策略无效。")
    return {k:args[k] for k in ("contextWindow","kvBits","overflow") if k in args}


def input_bound(args):
    # A conservative dispatch hint. The worker always checks the actual chat template.
    return (args.get("maxTokens",512) + 64 +
            sum(len(m["content"].encode("utf8"))+32 for m in args.get("messages",())))


def kv_unit(row,bits):
    fp16=row.get("kvBytesPerToken",0)
    if bits==8:
        # One scale + bias per 64 MLX elements, or a Q8_0 scale per 32 GGML elements.
        return (fp16*17+31)//32
    return fp16


def choose_window(row, args, base, room, pressure, *, bound=None):
    """base already includes the old window. Charge only incremental cache once.
    For large baselines also enforce a weights + activation + KV lower bound.
    """
    registered=row.get("context") or 4096
    trained=row.get("trainedContext",registered)
    engine=row.get("engine","mlx")
    requested=args.get("contextWindow",0)
    bits=args.get("kvBits",0)
    can8=bool(row.get("kv8") and row.get("kvBytesPerToken"))
    ceiling=min(trained,MAX_WINDOW) if row.get("kvBytesPerToken") else min(registered,trained,MAX_WINDOW)
    if engine=="foundation":
        return dict(engine=engine,trainedContext=trained,context=min(requested or ceiling,ceiling),
                    maxContext=ceiling if base<=room else 0,kvBits=0,kv8=False,bytes=base,kvBytes=None,
                    windowError="系统模型由 macOS 管理缓存精度。" if bits else (
                        "所选窗口超过系统模型支持的上下文长度。" if requested>ceiling else None))
    if bits==8 and not can8:
        return dict(engine=engine,windowError="此模型未验证 8 位 KV 缓存，请使用自动或 16 位。")
    unit=kv_unit(row,16)
    # Never shrink the original reservation when changing KV precision.
    # The resolver already priced a chosen lower-bit copy in base.
    original=(row.get("estimateMiB") or 0)*MIB
    indirect=max(0,original-base)
    weights=max(0,(row.get("bytes") or 0)-indirect)
    fixed=max(base-registered*unit, weights+min(384*MIB, max(0,base-weights)//2))
    # Include Python/Metal working memory in addition to the KV arrays.
    # MLX quantized attention can materialize a [heads, 256, tokens] score
    # matrix; the FP16 fused kernel need not. Keep scratch out of kvBytes.
    if unit and engine=="mlx":
        fixed=max(fixed,weights+1280*MIB)
    def charge_per_token(precision):
        scratch=0
        if precision==8 and engine=="mlx":
            scratch=4*256*row.get("queryHeads",0)
        return kv_unit(row,precision)+scratch
    def fit(precision):
        step=charge_per_token(precision)
        if room<base:
            return 0
        if not step:
            return ceiling
        capacity=max(0,(room-fixed)//step)
        return min(ceiling,capacity//256*256 if capacity<ceiling else ceiling)
    target=bound if bound is not None else input_bound(args)
    if not bits:
        needs=min(ceiling,requested or target)
        bits=8 if (can8 and charge_per_token(8)<charge_per_token(16) and
                   (pressure=="warning" or needs>fit(16))) else 16
    safe=fit(bits)
    wanted=requested or min(ceiling,max(registered,((target+1023)//1024)*1024))
    actual=min(wanted,safe)
    step=charge_per_token(bits)
    cost=max(base,fixed+step*actual) if step else base
    error=None
    if requested>ceiling:
        error=f"当前模型已验证的上下文上限为 {ceiling} 个 token。"
    elif requested>safe or actual<min(256,registered):
        # Show the real charge to the scheduler so it can wait for busy workers.
        actual=min(ceiling,wanted)
        cost=max(base,fixed+step*actual) if step else base
    return dict(engine=engine,trainedContext=trained,context=actual,maxContext=safe,
                kvBits=bits,kv8=can8,bytes=cost,kvBytes=kv_unit(row,bits)*actual if step else None,
                windowError=error)


def snapshot(row, state, args=None):
    if row.get("kind")!="chat":
        return {}
    footprints=state.get("footprints",{})
    charges=state.get("reservations",{})
    used=sum(max(footprints.get(k) or 0,charges.get(k) or 0) for k in set(footprints)|set(charges) if k!="chat")
    pending=sum(max(0,v-(footprints.get(k) or 0)) for k,v in charges.items() if k!="chat")
    warm=state.get("footprints",{}).get("chat") or 0
    cap=state.get("cap",0)
    free=state.get("available")
    room=cap-used if free is None else min(cap-used,free+warm-384*MIB-pending)
    room=max(0,room-(0 if "asr" in charges else state.get("asrReserve",0))
             -(384*MIB if state.get("pressure")=="warning" else 0))
    base=row.get("estimateMiB",0)*MIB
    choice=choose_window(row,args or {},base,room,state.get("pressure","normal"),bound=row.get("context") or 4096)
    if choice.get("windowError"):
        return {**choice,"fit":"unsupported","roomBytes":room,"downloadBytes":row.get("bytes",0)}
    status=("wait" if "chat" in charges or state.get("pressure")=="critical" or not choice["maxContext"] or choice["bytes"]>room
            else "tight" if choice["bytes"]>room*.8 or choice["context"]<(row.get("context") or 4096)
            else "fits")
    return {**choice,"fit":status,"roomBytes":room,"downloadBytes":row.get("bytes",0)}
