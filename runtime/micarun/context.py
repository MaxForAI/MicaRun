"""Bounded tokenizer-only preflight. No weight reads, code imports from a model, or prompt logs."""
from collections import OrderedDict
import hashlib
import json
import subprocess
import threading
import time

from .catalog import expected_files, matches

def kv_bytes(config, tokens):
    """Dense grouped-query attention estimate, two 16-bit tensors per layer."""
    cfg = config.get("text_config") or config
    if not isinstance(cfg, dict) or any(cfg.get(k) for k in ("kv_lora_rank", "linear_num_key_heads")):
        return None
    heads = cfg.get("num_attention_heads")
    kv = cfg.get("num_key_value_heads", heads)
    depth = cfg.get("num_hidden_layers")
    width = cfg.get("head_dim")
    if not width and type(heads) is int and heads > 0 and type(cfg.get("hidden_size")) is int:
        width = cfg["hidden_size"] // heads
    if not all(type(n) is int and 0 < n <= 8192 for n in (kv, depth, width)):
        return None
    return 4 * tokens * kv * depth * width


def limits(tokens, context, maximum, config):
    remaining = max(0, context - tokens)
    fields = dict(context=context, contextChecked=True, promptTokens=tokens, maxOutputTokens=remaining,
                  kvBytes=kv_bytes(config, min(context, tokens+maximum)))
    if tokens + maximum > context:
        fields.update(action="reject", reason=f"输入 {tokens} 个 token，模型上限 {context}，最多还可输出 {remaining} 个。")
    return fields


class Meter:
    """One short-lived helper per engine at most. Retain only digests and counts."""
    def __init__(self, python, root):
        self.python, self.script = python, root / "count_tokens.py"
        self.lock = threading.Lock()
        self.process_lock = threading.Lock()
        self.proc = None
        self.recent = OrderedDict()
        self.closed = False

    def stop(self, closing=False):
        with self.process_lock:
            self.closed |= closing
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()

    def measure(self, model, folder, args):
        # Verify the exact files used by the local tokenizer, including its template.
        # There is no reason to touch multi-gigabyte tensors to count input tokens.
        payload = json.dumps(args["messages"], ensure_ascii=False, sort_keys=True).encode()
        files = [s for s in model["files"] if not s["name"].endswith((".safetensors", ".gguf"))]
        if not expected_files(model, folder) or not all(matches(folder/s["name"], s) for s in files):
            raise ValueError("Tokenizer verification failed")
        stamp = hashlib.sha256(payload + json.dumps(files,sort_keys=True).encode()).digest()
        with self.lock:
            entry = self.recent.get(stamp)
            if entry and entry[0] > time.monotonic():
                count = entry[1]
            else:
                with self.process_lock:
                    if self.closed:
                        raise ValueError("closed")
                    self.proc = child = subprocess.Popen(
                        [self.python, "-I", "-B", "-u", self.script, folder],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                try:
                    try:
                        output, _ = child.communicate(payload, timeout=20)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.communicate()
                        raise
                finally:
                    with self.process_lock:
                        self.proc = None
                if child.returncode or not output.strip().isdigit():
                    raise ValueError("Cannot count this template")
                count = int(output)
                self.recent[stamp] = time.monotonic()+90, count
                if len(self.recent) > 32:
                    self.recent.popitem(last=False)
        config = json.loads((folder/"config.json").read_bytes())
        return limits(count, model["context"], args.get("maxTokens",512), config)
