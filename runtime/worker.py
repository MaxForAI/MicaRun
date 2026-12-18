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


def complete(model, tokenizer, task, context):
    import mlx.core as mx
    from mlx_lm import stream_generate
    from mlx_lm.sample_utils import make_sampler

    prompt = tokenizer.apply_chat_template(
        task["messages"], add_generation_prompt=True, tokenize=True, enable_thinking=False)
    limit = task["maxTokens"]
    if len(prompt) + limit > context:
        emit("error", message=f"本轮输入约 {len(prompt)} 个 token，加上输出上限超过 {context}。请缩短内容或新建对话。")
        return
    sampler = make_sampler(temp=task["temperature"], top_p=0.9)
    started = time.monotonic()
    first = None
    mx.reset_peak_memory()
    for result in stream_generate(model, tokenizer, prompt, max_tokens=limit, sampler=sampler,
                                  prefill_step_size=512):
        if result.text:
            first = first or time.monotonic()
            emit("delta", text=result.text)
    seconds = time.monotonic() - started
    mx.synchronize()
    emit("done", tokens=result.generation_tokens, promptTokens=result.prompt_tokens,
         tps=round(result.generation_tps, 2), finish=result.finish_reason, seconds=round(seconds, 3),
         firstMs=round((first-started)*1000) if first else None,
         peakBytes=mx.get_peak_memory(), activeBytes=mx.get_active_memory())


def main():
    import mlx.core as mx
    from mlx_lm import load
    mx.set_cache_limit(96 * 1024**2)
    model, tokenizer = load(sys.argv[1], trust_remote_code=False,
                            tokenizer_config={"local_files_only": True})
    mx.synchronize()
    emit("ready", activeBytes=mx.get_active_memory(), device=mx.device_info()["device_name"])
    for line in sys.stdin:
        complete(model, tokenizer, json.loads(line), int(sys.argv[2]))


if __name__ == "__main__":
    channel, sys.stdout = sys.stdout, sys.stderr
    parent = int(sys.argv[3]) if len(sys.argv) > 3 else os.getppid()
    threading.Thread(target=watch_parent, args=(parent,), daemon=True).start()
    try:
        main()
    except Exception:
        if os.environ.get("MICA_DIAGNOSTICS") == "1":
            traceback.print_exc()
        emit("fatal", message="文本引擎运行失败。请检查模型完整性、Metal 和可用内存。")
        sys.exit(1)
