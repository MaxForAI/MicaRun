"""Opt-in, single-owner, unordered-compute / ordered-result short chats."""
import json
import time

from .context import kv_bytes
from .machine import MIB

MAX_TOTAL = 1024
MAX_OUTPUT = 256


def prepare(control, raw):
    """Validate all inputs before queueing. Never merge other sessions."""
    from .kit_config import RequestError
    from .planner import validate
    groups, name, limit = raw.get("inputs"), raw.get("model"), raw.get("maxTokens",128)
    if (not isinstance(groups,list) or not 2 <= len(groups) <= 4 or
            not isinstance(name,str) or name == "auto" or
            type(limit) is not int or not 1 <= limit <= MAX_OUTPUT or
            set(raw) - {"inputs","model","maxTokens"}):
        raise RequestError("invalidRequest","批量对话需要指定模型、2 到 4 组消息，每组最多输出 256 个 token。")
    row = control.engines.models.get(name)
    if not row or name not in control.installed or row["kind"]!="chat" or row.get("planes"):
        raise RequestError("unavailable","请选择已安装的普通文本模型。")
    items = [validate("chat",dict(messages=g,maxTokens=limit,model=name,temperature=0)) for g in groups]
    if sum(len(m["content"]) for a in items for m in a["messages"]) > 16000:
        raise RequestError("invalidRequest","批量对话仅适用于短输入。")
    config = control.engines.paths[name]/"config.json"
    if config.is_symlink() or not config.is_file() or config.stat().st_size > 1024**2:
        raise RequestError("unavailable","无法估算模型批量内存。")
    cfg = json.loads(config.read_bytes())
    kv = kv_bytes(cfg,min(MAX_TOTAL,row["context"])) if isinstance(cfg,dict) else None
    if not kv:
        raise RequestError("unsupported","此模型的缓存布局不适用批量对话。")
    # Charge every sequence at its maximum context plus logits and workspace
    # in addition to ordinary model admission. This is not a physical hard cap.
    return items[0], [a["messages"] for a in items], len(items)*(kv+160*MIB)


def generate(model,tokenizer,task,context,emit,interrupted):
    """MLX child only. Publish all rows together. A yielded batch starts over."""
    import mlx.core as mx
    from mlx_lm.generate import BatchGenerator
    from mlx_lm.models.cache import make_prompt_cache
    from jinja2.exceptions import TemplateError
    from .chat_format import ChatFormat
    from .language import final_segment
    from .prefix import layout

    started = time.monotonic()
    limit = task["maxTokens"]
    if not layout(make_prompt_cache(model)):
        emit("rejected",reason="batch_layout",message="此缓存布局不支持批量推理，请逐条运行。")
        return
    turns = []
    for i,messages in enumerate(task["batch"]):
        try:
            turn = ChatFormat(tokenizer, messages)
        except TemplateError:
            emit("rejected",reason="template",message=f"第 {i+1} 组消息不符合对话模板。")
            return
        total = min(context,MAX_TOTAL)
        n = len(turn.prompt)
        if not n or n+limit > total:
            emit("rejected",reason="context_length",promptTokens=n,context=total,
                 maxOutputTokens=max(0,total-n),message=f"第 {i+1} 组输入与输出合计上限为 {total} 个 token。")
            return
        turns.append(turn)

    tokenize_ms = round((time.monotonic()-started)*1000,2)
    emit("prefill")
    mx.reset_peak_memory()
    generator = BatchGenerator(model,max_tokens=limit,stop_tokens=[[t] for t in turns[0].stop],
                               prefill_step_size=128,prefill_batch_size=len(turns),
                               completion_batch_size=len(turns))
    tokens,finish = [[] for _ in turns],[None]*len(turns)
    first = None
    prefill = time.monotonic()
    yielded = False
    try:
        ids = generator.insert([turn.prompt for turn in turns])
        while True:
            if interrupted():
                yielded = True
                break
            progress,replies = generator.next()
            if not progress and not replies:
                break
            if replies and first is None:
                first = time.monotonic()
            for item in replies:
                i = ids.index(item.uid)
                if item.finish_reason != "stop":
                    tokens[i].append(item.token)
                if item.finish_reason is not None:
                    finish[i] = item.finish_reason
    finally:
        generator.close()
    del generator
    if yielded:
        emit("yielded",id=task["id"],cursor=0,cachedTokens=0)
        return
    if not all(finish) or first is None:
        raise RuntimeError("Incomplete batch")
    end = time.monotonic()
    output = []
    for i,turn in enumerate(turns):
        detok = tokenizer.detokenizer
        segments = []
        for token in tokens[i]:
            if turn.include(token):
                detok.add_token(token)
                segments.append(detok.last_segment)
        if not turn.visible:
            emit("rejected",reason="no_visible_output",message=f"第 {i+1} 组在上限内未返回可见内容。")
            return
        detok.finalize()
        segments.append(final_segment(detok.last_segment,finish[i]=="stop"))
        output.append(dict(index=i,text="".join(segments),tokens=len(tokens[i]),promptTokens=len(turn.prompt),
                           finish=finish[i]))
    count = sum(map(len,tokens))
    emit("batchDone",batchResults=output,tokens=count,promptTokens=sum(len(t.prompt) for t in turns),
         tps=round(count/max(.001,end-prefill),2),peakBytes=mx.get_peak_memory(),
         activeBytes=mx.get_active_memory(),tokenizeMs=tokenize_ms,
         prefillMs=round((first-prefill)*1000,2),decodeMs=round((end-first)*1000,2))
