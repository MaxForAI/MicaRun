"""Bounded tokenizer-only preflight. No weight reads, code imports from a model, or prompt logs."""
from collections import OrderedDict
from contextlib import contextmanager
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
        self.owner = None
        self.recent = OrderedDict()
        self.closed = False

    def stop(self, closing=False, *, owner=None):
        with self.process_lock:
            self.closed |= closing
            if owner is not None and owner is not self.owner:
                return
            if self.proc and self.proc.poll() is None:
                try:
                    self.proc.terminate()
                except ProcessLookupError:
                    pass

    @contextmanager
    def _exclusive(self, cancel):
        # A cancelled queued estimate must not wait for, or kill, a peer's tokenizer.
        while not self.lock.acquire(timeout=.05):
            self._check(cancel)
        try:
            self._check(cancel)
            yield
        finally:
            self.lock.release()

    def _check(self, cancel):
        if self.closed or cancel is not None and cancel.is_set():
            raise ValueError("Meter closed or request cancelled")

    def measure(self, model, folder, args):
        original=self._measure_once(model,folder,args)
        if (original.get("action")!="reject" or args.get("overflow")!="compact"
                or args.get("contract") or args.get("embedding")):
            return original
        from .history_compact import candidates
        for messages,turns in candidates(args["messages"],original["context"],args.get("maxTokens",512)):
            fit=self._measure_once(model,folder,dict(args,messages=messages))
            if fit.get("action")!="reject":
                return dict(fit,compacted=True,compactedTurns=turns,
                            originalPromptTokens=original["promptTokens"])
        return original

    def _measure_once(self, model, folder, args):
        cancel=args.get("_countCancel")
        cap=args.get("contextWindow") or model["context"]
        maximum=args.get("maxTokens",512)
        if model.get("engine","mlx")!="mlx":
            from .native_chat import native_command
            command=native_command(self.script.parent,model,folder,"--count")
            payload=({k:v for k,v in args.items() if not k.startswith("_")}
                     if model["engine"]=="foundation" else args["messages"])
            if model["engine"]!="foundation" and not expected_files(model,folder):
                raise ValueError("Unexpected model files")
            stamp=None
            if model["engine"]=="llama.cpp":
                # Scope reuse to the caller, installed revision and exact shards.
                files=[]
                for row in model["files"]:
                    s=(folder/row["name"]).stat()
                    files.append((row["name"],s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns))
                stamp=hashlib.sha256(json.dumps([args.get("_countScope"),model.get("revision"),files,payload],
                                     sort_keys=True).encode()).digest()
            with self._exclusive(cancel):
                entry=self.recent.get(stamp)
                if entry and entry[0]>time.monotonic():
                    count,exact=entry[1],True
                else:
                    with self.process_lock:
                        self._check(cancel)
                        self.owner=cancel
                        self.proc=child=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                                          stderr=subprocess.DEVNULL)
                    try:
                        try:
                            raw,_=child.communicate(json.dumps(payload).encode()+b"\n",timeout=25)
                        except subprocess.TimeoutExpired:
                            child.kill()
                            child.communicate()
                            raise
                    finally:
                        with self.process_lock:
                            self.proc=self.owner=None
                    result=json.loads(raw)
                    count=result["tokens"]
                    if type(count) is not int or count<0:
                        raise ValueError("Tokenizer failed")
                    exact=not result.get("estimated",False)
                    if stamp and exact:
                        self.recent[stamp]=time.monotonic()+90,count
                        if len(self.recent)>32:
                            self.recent.popitem(last=False)
            fields=limits(count,cap,maximum,{})
            fields["contextChecked"]=exact
            if model.get("kvBytesPerToken"):
                from .memory_plan import kv_unit
                fields["kvBytes"]=kv_unit(model,args.get("kvBits"))*min(cap,count+maximum)
            return fields
        # Verify the exact files used by the local tokenizer, including its template.
        # There is no reason to touch multi-gigabyte tensors to count input tokens.
        payload = json.dumps(args["messages"], ensure_ascii=False, sort_keys=True).encode()
        files = [s for s in model["files"] if not s["name"].endswith((".safetensors", ".gguf"))]
        if not expected_files(model, folder) or not all(matches(folder/s["name"], s) for s in files):
            raise ValueError("Tokenizer verification failed")
        stamp = hashlib.sha256(payload + json.dumps([args.get("_countScope"),files],sort_keys=True).encode()).digest()
        with self._exclusive(cancel):
            entry = self.recent.get(stamp)
            if entry and entry[0] > time.monotonic():
                count = entry[1]
            else:
                with self.process_lock:
                    self._check(cancel)
                    self.owner=cancel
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
                        self.proc = self.owner = None
                if child.returncode or not output.strip().isdigit():
                    raise ValueError("Cannot count this template")
                count = int(output)
                self.recent[stamp] = time.monotonic()+90, count
                if len(self.recent) > 32:
                    self.recent.popitem(last=False)
        config = json.loads((folder/"config.json").read_bytes())
        fields=limits(count,cap,maximum,config)
        if args.get("kvBits")==8 and fields.get("kvBytes"):
            fields["kvBytes"]=(fields["kvBytes"]*17+31)//32
        return fields
