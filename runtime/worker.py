"""Isolated MLX worker. stdin is private to its parent, stdout is JSON lines."""
import os
import sys
import json
import threading
import time
import traceback

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                  TOKENIZERS_PARALLELISM="false", TRANSFORMERS_VERBOSITY="error",
                  HF_HUB_DISABLE_PROGRESS_BARS="1", OMP_NUM_THREADS="2")


def emit(kind, **fields):
    print(json.dumps({"event": kind, **fields}, ensure_ascii=False, allow_nan=False),
          flush=True, file=channel)


def watch_parent(owner):
    while True:
        if os.getppid() != owner:
            os._exit(0)
        time.sleep(.5)


from pathlib import Path
import queue

sys.path.insert(0, str(Path(__file__).resolve().parent))
from micarun.language import final_segment
from micarun.chat_format import ChatFormat, load_chat_tokenizer
from micarun.elastic import switch
from micarun.calibration import configure, InterruptedCalibration
from micarun.handoff import Checkpoint, PrefillInterrupted, replay_plan
from micarun.prefix import PrefixCache, STEP, Turn

requests = queue.Queue()
# Writer and reader watch the same immutable tuple under CPython's GIL.
instruction = ("", 0, False, 0, False)
checkpoint = Checkpoint()
prefix_bank = PrefixCache()


def read_requests():
    global instruction
    try:
        for line in sys.stdin:
            msg = json.loads(line)
            if "drop" in msg or "countOnly" in msg:
                requests.put(msg)
                continue
            instruction = (msg["id"], msg["target"], msg.get("handoff") is True,
                           msg.get("allowance", 0), msg.get("lowerKV") is True)
            if "messages" in msg:
                requests.put(msg)
    finally:
        requests.put(None)


def compact_checkpoint(key, ids, level, layers, allowance):
    """Convert a bounded, evaluated MLX prefix one layer at a time after decode stops.

    No live reader can use the old context. A partial conversion is discarded
    and the parent can still replay the committed IDs with the same window.
    """
    import mlx.core as mx
    from mlx_lm.models.cache import KVCache
    from micarun.handoff import MAX_BYTES
    checkpoint.clear()
    if not key or not layers or not allowance:
        return 0
    try:
        # Accept only ordinary, packed half-precision layers. Check capacity
        # (not just the logical offset) before allocating even the first copy.
        if not all(type(layer) is KVCache and layer.offset==len(ids)
                   and all(t.dtype in (mx.float16,mx.bfloat16) and t.shape[-1]%64==0
                           for t in (layer.keys,layer.values)) for layer in layers):
            return 0
        size=sum(layer.nbytes for layer in layers)
        if size*17>min(MAX_BYTES,allowance)*32:
            return 0
        for i in range(len(layers)):
            packed=layers[i].to_quantized(group_size=64,bits=8)
            mx.eval(packed.keys,packed.values)
            layers[i]=packed
        return checkpoint.save(key,ids,level,layers,allowance,bits=8)
    except (AttributeError,TypeError,ValueError,RuntimeError,MemoryError):
        checkpoint.clear()
        return 0
    finally:
        mx.clear_cache()


def complete(model, tokenizer, adapter, task, context):
    import mlx.core as mx
    from mlx_lm.generate import generate_step, generation_stream, wired_limit
    from mlx_lm.sample_utils import make_sampler
    from mlx_lm.models.cache import make_prompt_cache

    before_tokenizer = time.monotonic()
    try:
        turn = ChatFormat(tokenizer, task["messages"])
    except Exception as error:
        from jinja2.exceptions import TemplateError
        if not isinstance(error, TemplateError):
            raise
        emit("rejected", reason="template", message="此模型无法按当前顺序处理这些对话角色。")
        return
    prompt = turn.prompt
    kv8 = task.get("kvBits")==8
    if kv8:
        # Compact KV is private to one invocation and never enters prefix storage.
        task.pop("cache",None)
        if checkpoint.bits!=8 or checkpoint.owner!=task.get("resumeKey"):
            checkpoint.clear()
        prefix_bank.saved=None
        if task.get("prefix"):
            # A warm handoff may have just freed a much larger 16-bit context.
            mx.clear_cache()
    tokenize_ms = round((time.monotonic()-before_tokenizer)*1000, 2)
    limit = task["maxTokens"]
    if len(prompt) + limit > context:
        remaining = max(0, context - len(prompt))
        emit("rejected", reason="context_length", promptTokens=len(prompt), context=context,
             maxOutputTokens=remaining, message=f"输入 {len(prompt)} 个 token，模型上限 {context}，"
             f"最多还可输出 {remaining} 个。请缩短输入或调低输出上限。")
        return
    sampler = make_sampler(temp=task["temperature"], top_p=0.9)
    started = time.monotonic()
    first = decoded = None
    mx.reset_peak_memory()
    committed = list(task.get("prefix", ()))
    start_count = len(committed)
    detok = tokenizer.detokenizer
    for token in committed:
        if turn.include(token):
            detok.add_token(token)
            _ = detok.last_segment

    def target():
        rid, level, _, _, _ = instruction
        return level if adapter is not None and rid == task["id"] else 0

    def asked_to_yield():
        rid, _, handoff, _, _ = instruction
        return handoff and rid == task["id"]

    def progress(count, total):
        nonlocal prefill_end
        if count == total and prefill_end is None:
            prefill_end = time.monotonic()
        checkpoint.expire()
        if count < total and asked_to_yield():
            raise PrefillInterrupted
        prefix.progress(count, total, cache)

    changes = 0
    prefill_start = prefill_end = None
    prefix = Turn(prefix_bank)
    reused = 0
    key = task.get("resumeKey")
    stopped = False
    handed_off = False
    if key and task.get("interruptible"):
        emit("prefill", promptTokens=len(prompt))
    with wired_limit(model, [generation_stream]):
        while len(committed) < limit:
            level = target()
            if adapter is not None and adapter.level != level:
                checkpoint.clear()
                prefix_bank.saved = None
                stats = switch(adapter, level)
                changes += 1
                emit("precision", at=len(committed), **stats)
            # The in-flight checkpoint is private to its invocation. Cross-turn
            # reuse starts only on new requests, at source precision.
            ids = prompt + committed
            cache, offset = checkpoint.take(key, ids, level,bits=8 if kv8 else 16)
            if cache is None:
                cache = make_prompt_cache(model)
                if kv8 and not all(callable(getattr(layer,"to_quantized",None)) for layer in cache):
                    emit("rejected",reason="template",message="此模型的缓存布局不支持 8 位 KV，请选择 16 位。")
                    return
                if not (changes or committed or level) and task.get("cache"):
                    prefix = prefix_bank.begin(task["cache"], prompt, cache)
                    offset = prefix.offset
            if changes:
                prefix.key = None
                prefix.capture = None
            reused += offset
            active_sampler = sampler
            if task.get("grammar") and turn.stop and not turn.header:
                from micarun.guided import GuidedSampler
                active_sampler = GuidedSampler(sampler, tokenizer, task["grammar"], turn.stop, committed)
            # On a greedy resume without full KV, restore the original shape
            # of every decode step. A single batched prefix is faster but can
            # change the continuation, even for an identical model and prompt.
            inputs, replay = ids[offset:], []
            if committed and not changes and task["temperature"] == 0:
                # After a format change only the tokens *since* that boundary
                # require step-by-step replay. Earlier IDs form a fixed prefix.
                boundary=task.get("kvBoundary",0) if kv8 else 0
                inputs, replay = replay_plan(ids, len(prompt)+boundary, offset)
            skip = len(replay)
            if replay:
                forced = iter(replay)
                delegate = active_sampler

                def restore(logits):
                    token = next(forced, None)
                    if token is not None:
                        return mx.array([token], dtype=mx.uint32)
                    return delegate(logits)

                active_sampler = restore
            prefill_start = prefill_start or time.monotonic()
            stream = generate_step(mx.array(inputs), model, prompt_cache=cache,
                                   prompt_progress_callback=progress,
                                   max_tokens=limit-len(committed)+skip, sampler=active_sampler,
                                   prefill_step_size=STEP, kv_bits=8 if kv8 else None,
                                   kv_group_size=64, quantized_kv_start=0)
            try:
                for token, _logprobs in stream:
                    if skip:
                        skip -= 1
                        if asked_to_yield():
                            raise PrefillInterrupted
                        continue
                    if token in turn.stop:
                        stopped = True
                        break
                    # Decode rate includes all sampled tokens, even non-visible
                    # channels. First visible text is timed independently.
                    decoded = decoded or time.monotonic()
                    committed.append(token)
                    segment = ""
                    if turn.include(token):
                        detok.add_token(token)
                        segment = detok.last_segment
                    if segment:
                        first = first or time.monotonic()
                    emit("piece", token=token, text=segment)
                    checkpoint.expire()
                    if len(committed) < limit and asked_to_yield():
                        handed_off = True
                        break
                    if len(committed) == limit or (target() != level and changes < 6):
                        break
            except PrefillInterrupted:
                handed_off = True
            finally:
                stream.close()
                mx.synchronize(generation_stream)
            if stopped or handed_off:
                break
            del cache, stream
    if handed_off:
        # No future token may reach the parent after this acknowledgement.
        # A foreground cancellation must not replace a paused background
        # request's checkpoint. Only an actual resumable job gets a budget.
        allowance = instruction[3]
        saved=0
        if allowance and not kv8:
            if instruction[4]:
                prefix.capture=prefix_bank.saved=None
                saved=compact_checkpoint(key,prompt+committed,level,cache,allowance)
            else:
                saved=checkpoint.save(key,prompt+committed,level,cache,allowance)
        emit("yielded", id=task["id"], cursor=len(committed), cachedTokens=saved)
        return
    if not turn.visible:
        # The generator and Metal stream have both been closed above.
        # Exhausting the output limit inside a reasoning channel is safe.
        emit("rejected", reason="no_visible_output", promptTokens=len(prompt),
             message="模型在输出上限内没有生成最终答复。请提高输出上限或简化问题。")
        return
    detok.finalize()
    elapsed = time.monotonic() - started
    count = len(committed) + int(stopped)
    duration = time.monotonic() - decoded if decoded else elapsed
    prefill_ms = round((prefill_end-prefill_start)*1000, 2) if prefill_end else None
    decode_ms = round((time.monotonic()-prefill_end)*1000, 2) if prefill_end else None
    cache_info = prefix.finish(not changes and not asked_to_yield(), prefill_ms, len(prompt))
    emit("done", tokens=count, promptTokens=len(prompt), tail=final_segment(detok.last_segment, stopped),
         tokenizeMs=tokenize_ms, prefillMs=prefill_ms, decodeMs=decode_ms,
         tps=round(max(0,count-start_count-1) / max(.001,duration), 2),
         finish="stop" if stopped else "length", seconds=round(elapsed, 3),
         precisionLevel=adapter.level if adapter else 0, changes=changes, reusedTokens=reused,
         firstMs=round((first-started)*1000) if first else None,
         peakBytes=mx.get_peak_memory(), activeBytes=mx.get_active_memory(), **cache_info)


def main():
    import mlx.core as mx
    from mlx_lm.utils import load_model
    # The parent can overlap imports with validation, never model access.
    # EOF, cancellation or an unexpected frame must fail closed.
    if len(sys.argv) > 6 and (sys.argv[6:] != ["--await-verified"] or
                             sys.stdin.readline(10) != "verified\n"):
        return
    mx.set_cache_limit(64 * 1024**2)
    folder = Path(sys.argv[1])
    adapter = None
    if len(sys.argv)>5 and sys.argv[5]=="planes":
        from micarun.experts import load_p14
        model, tokenizer, adapter = load_p14(folder,int(sys.argv[4]))
    else:
        model, config = load_model(folder, trust_remote_code=False)
        tokenizer = load_chat_tokenizer(folder, config)
    calibration = None
    mx.synchronize()
    emit("ready", activeBytes=mx.get_active_memory(), device=mx.device_info()["device_name"],
         initial=adapter.apply(adapter.level) if adapter and adapter.level else None)
    threading.Thread(target=read_requests, daemon=True).start()
    while True:
        try:
            task = requests.get(timeout=1 if checkpoint.owner or prefix_bank.saved else None)
        except queue.Empty:
            checkpoint.expire()
            prefix_bank.expire()
            continue
        if task is None:
            return
        # A steady stream of non-caching requests may never time out above.
        prefix_bank.expire()
        if "countOnly" in task:
            # No generation, cache reset, calibration, instruction or hidden
            # state change. Use the tokenizer already attached to these weights.
            try:
                tokens=len(ChatFormat(tokenizer,task["countOnly"]).prompt)
            except Exception:
                tokens=None
            emit("counted",tokens=tokens)
            del task
            continue
        if "drop" in task:
            if task["drop"] == "prefix":
                prefix_bank.saved = None
            if task["drop"] == checkpoint.owner:
                checkpoint.clear()
            continue
        if checkpoint.bits==8 and (task.get("resumeKey")!=checkpoint.owner or task.get("kvBits")!=8):
            checkpoint.clear()
        if task.get("batch"):
            from micarun.batching import generate
            if adapter is not None and adapter.level:
                emit("rejected", reason="batch_layout", message="请先释放正在动态降档的模型。")
                continue
            prefix_bank.saved = None
            generate(model,tokenizer,task,int(sys.argv[2]),emit,
                     lambda: instruction[2] and instruction[0]==task["id"])
            continue
        if task.get("embedding"):
            checkpoint.clear()
            from micarun.embeddings import embed
            if adapter is not None and adapter.level:
                emit("precision",**switch(adapter,0))
            embed(model,tokenizer,task,int(sys.argv[2]),emit)
            continue
        request = task.get("calibration")
        idle = task.get("maintenance")
        if task.get("adaptive") and request:
            # Consecutive short turns share one pending plan. Rebuilding the
            # structural adapter here would scan every layer on every turn.
            pending = (request.get("deferProbe") and calibration and
                       calibration.get("reason") in ("idle", "interrupted"))
            if calibration is None or (calibration["status"]=="deferred" and not pending):
                def check_idle():
                    if idle and instruction[0] == task["id"] and instruction[2]:
                        raise InterruptedCalibration

                def tick(n,total):
                    check_idle()
                    emit("calibrating", index=n, total=total)
                if not request.get("deferProbe"):
                    checkpoint.clear()
                adapter,calibration = configure(model,tokenizer,folder,request,tick,
                                                checkpoint=check_idle if idle else None)
                mx.clear_cache()
            emit("calibration", report=calibration)
        if idle:
            emit("maintenanceDone")
            continue
        complete(model, tokenizer, adapter, task, task.get("context",int(sys.argv[2])))


if __name__ == "__main__":
    channel, sys.stdout = sys.stdout, sys.stderr
    parent = int(sys.argv[3]) if len(sys.argv) > 3 else os.getppid()
    threading.Thread(target=watch_parent, args=(parent,), daemon=True).start()
    try:
        main()
    except BrokenPipeError:
        # The parent disappeared. Do not write another packet to its pipe.
        os._exit(0)
    except Exception:
        if os.environ.get("MICA_DIAGNOSTICS") == "1":
            traceback.print_exc()
        emit("fatal", message="文本引擎运行失败。请检查模型完整性、Metal 和可用内存。")
        sys.exit(1)
