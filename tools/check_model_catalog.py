"""Validate optional chat checkpoints with the packaged MLX interpreter.

By default this is offline. --fetch downloads the exact auxiliary files and
bounded safetensors headers, never complete weight shards. No generation or
quality claim is made by this test. Use catalog_smoke.py for numerical tests.
"""
import argparse
from copy import deepcopy
import gc
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import threading
from types import SimpleNamespace
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "runtime"))
os.environ.update(TOKENIZERS_PARALLELISM="false", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                  TRANSFORMERS_VERBOSITY="error", HF_HUB_DISABLE_TELEMETRY="1")
from micarun.catalog import fetch_files, matches, read_catalog
from micarun.chat_format import ChatFormat, FINAL, load_chat_tokenizer
from micarun.imported import supported
from micarun.repack import layout, lower_bits, rewrite
from micarun.transfer import request

LIMIT = 16 * 1024**2


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


class Header:
    """Use repack.layout's actual validation, exposing only a header and its advertised file size."""
    def __init__(self, file, size):
        self.file, self.size = file, size

    def open(self, mode):
        return self.file.open(mode)

    def stat(self):
        return SimpleNamespace(st_size=self.size)


def fetch_header(model, spec, path):
    url = f"https://huggingface.co/{model['repository']}/resolve/{model['revision']}/{spec['name']}"
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        piece, headers = Path(temp)/"body", Path(temp)/"headers"

        def read(lo, end):
            for _ in range(3):
                count = request(url, piece, headers, lo, end, spec["bytes"], threading.Event(), threading.Event())
                if count == end-lo:
                    return piece.read_bytes()
            raise IOError("No valid Content-Range for " + spec["name"])

        first = read(0, min(65536, spec["bytes"]))
        end = 8 + struct.unpack("<Q", first[:8])[0]
        require(8 < end < LIMIT and end < spec["bytes"], "Invalid header length")
        data = first[:end] if end <= len(first) else first + read(len(first), end)
        json.loads(data[8:])
        piece.write_bytes(data)
        piece.replace(path)


def assets(row, cache, fetch):
    folder = cache / "folders" / row["repository"].split("/")[1]
    aux, weights = [], {}
    for spec in row["files"]:
        name = spec["name"]
        require(supported(name) and not spec.keys() & {"remote", "repository", "revision"}, name)
        if not name.endswith(".safetensors"):
            require(spec["bytes"] < 40 * 1024**2, "Unexpected auxiliary file size")
            aux.append(spec)
            continue
        path = cache / "headers" / (spec["sha256"] + ".head")
        if fetch and not path.exists():
            path.parent.mkdir(exist_ok=True, parents=True)
            fetch_header(row, spec, path)
        require(8 < path.stat().st_size < LIMIT and not path.is_symlink(), path.name)
        weights[name] = Header(path, spec["bytes"])
    if fetch:
        metadata = dict(row, files=aux, bytes=sum(f["bytes"] for f in aux))
        fetch_files(metadata, folder, lambda *_: None, threading.Event())
    for spec in aux:
        require(matches(folder / spec["name"], spec), "Metadata digest mismatch: " + spec["name"])
    require({p.name for p in folder.iterdir()} == {s["name"] for s in aux},
            "Use an isolated, metadata-only folder for each repository")
    return folder, weights


def placeholder(mx, spec):
    dtypes = {"U32":mx.uint32, "I32":mx.int32, "U8":mx.uint8, "I8":mx.int8,
              "BF16":mx.bfloat16, "F16":mx.float16, "F32":mx.float32, "F64":mx.float64}
    return mx.broadcast_to(mx.array(0, dtype=dtypes[spec["dtype"]]), spec["shape"])


def prepare(folder, files, mx):
    shards, mapping = {}, {}
    headers = hashlib.sha256()
    for name, head in sorted(files.items()):
        data = head.file.read_bytes()
        headers.update(data)
        require(struct.unpack("<Q", data[:8])[0] == len(data)-8, name)
        table = json.loads(data[8:])
        tensors, spans = {}, []
        for key, spec in table.items():
            if key == "__metadata__":
                continue
            require(key not in mapping, "Duplicate tensor: " + key)
            mapping[key] = name
            lo, hi = spec["data_offsets"]
            spans.append((lo, hi))
            # Only a scalar and the tensor's shape/dtype. Do not evaluate the graph.
            value = placeholder(mx, spec)
            require(hi-lo == value.nbytes and hi > lo, "Bad tensor span: " + key)
            tensors[key] = value
        cursor = 0
        for lo, hi in sorted(spans):
            require(lo == cursor, "Overlapping or missing bytes: " + name)
            cursor = hi
        require(cursor + len(data) == head.size, "Wrong shard size: " + name)
        shards[str(folder/name)] = tensors
    index = folder / "model.safetensors.index.json"
    if index.is_file():
        require(json.loads(index.read_bytes())["weight_map"] == mapping, "Stale shard index")
    return shards, len(mapping), headers.hexdigest()


def check_tokens(tokenizer, vocab, context):
    turns = ([{"role":"user", "content":"你好，请用中文打个招呼。"}],
             [{"role":"user", "content":"Hello!"}, {"role":"assistant", "content":"Hi."},
              {"role":"user", "content":"What is a comet?"}],
             [{"role":"system", "content":"Please answer."}, {"role":"user", "content":"Hello"}])
    lengths = []
    for messages in turns:
        fmt = ChatFormat(tokenizer, messages)
        require(0 < len(fmt.prompt) < context, "Missing or oversized template")
        require(fmt.stop and all(type(i) is int and 0 <= i < vocab for i in [*fmt.prompt, *fmt.stop]),
                "Invalid text or stop token")
        text = tokenizer.decode(fmt.prompt)
        require(all(m["content"] in text for m in messages), "Chat template lost message content")
        if "<|channel|>final<|message|>" in text:
            require(fmt.header, "Unable to read channels")
        if fmt.header:
            sample = "<|channel|>analysis<|message|>private<|end|><|start|>assistant" + FINAL + "Hello!"
            ids = tokenizer.encode(sample, add_special_tokens=False)
            require(tokenizer.decode([i for i in ids if fmt.include(i)]) == "Hello!", "Channel boundary")
        lengths.append(len(fmt.prompt))
    return lengths, sorted(fmt.stop)


def check_graph(folder, shards, engine, mx, config=None):
    real_glob = engine.glob.glob

    def names(path, *args, **kwargs):
        if str(path) == str(folder/"model*.safetensors"):
            return list(shards)
        return real_glob(path, *args, **kwargs)

    with patch.object(engine.glob, "glob", names), patch.object(mx, "load", lambda p: shards[str(p)]):
        model, cfg = engine.load_model(folder, lazy=True, strict=True, trust_remote_code=False,
                                      model_config=config)
    # Force layer interfaces and quantized matrix dimensions to agree, without
    # executing any kernels on synthetic weights or interpreting their logits.
    from mlx_lm.models.cache import make_prompt_cache
    cache = make_prompt_cache(model)
    output = model(mx.array([[1, 2]]), cache=cache)
    require(output.shape[:2] == (1, 2) and len(model.layers) > 0, "Incorrect output shape")
    vocab = output.shape[-1]
    step = model(mx.array([[3]]), cache=cache)
    require(step.shape == (1, 1, vocab), "Incorrect cached decode shape")
    return cfg, len(model.layers), vocab


def check(row, folder, files, engine, mx):
    config = json.loads((folder/"config.json").read_bytes())
    require(config.get("model_type") == row["architecture"] and not config.get("model_file"),
            "Unknown architecture or repository loader")
    bits = row["bits"]
    require(bits == config["quantization"]["bits"], "Unexpected bit width")
    choices = lower_bits(bits)
    if choices:
        try:
            group = rewrite(deepcopy(config), bits, choices[0])["quantization"]["group_size"]
            layout(list(files.values()), bits, choices[0], group)
        except ValueError:
            choices = ()
    require(bool(choices) != bool(row.get("sourceOnly")), "Incorrect precision options")
    shards, count, digest = prepare(folder, files, mx)
    cfg, layers, vocab = check_graph(folder, shards, engine, mx)
    # Repack plans are only hints until installed. Ensure the exact shapes the
    # converter would write also fit the native loader and cached decode.
    for target in choices:
        converted = rewrite(deepcopy(config), bits, target)
        group = converted["quantization"]["group_size"]
        _, _, _, table, _, _ = layout(list(files.values()), bits, target, group)
        tensors = {k:placeholder(mx, v) for k, v in table.items() if k != "__metadata__"}
        packed = {str(folder/"model.safetensors"):tensors}
        _, depth, width = check_graph(folder, packed, engine, mx, converted)
        require((layers, vocab)==(depth, width), "Conversion changed the decoder")
    tok = load_chat_tokenizer(folder, cfg)
    lengths, stops = check_tokens(tok, vocab, row["context"])
    if (folder/"tiktoken.model").is_file() and not (folder/"tokenizer.json").exists():
        # Independent reference vector from tiktoken 0.12.0, including a
        # sparse, non-default EOS ID, combining CJK, bytes and code.
        sample = "明天 Hello! 4567 日本語 한국어 😀\nif x: print('a')<|im_end|>"
        ids = [11779,47771,0,220,12972,22,220,4546,63011,78560,54078,28763,
               70005,222,198,361,1288,25,3189,1177,64,3432,163586]
        require(tok.encode(sample, add_special_tokens=False)==ids and
                tok.decode(ids)==sample and ids[-1] in stops, "Rank tokenizer mismatch")
    return dict(id=row["id"], revision=row["revision"], shards=len(shards),
                headerSha256=digest, index=(folder/"model.safetensors.index.json").is_file(),
                layers=layers, tensors=count, vocabulary=vocab,
                templateTokens=lengths, stopTokens=stops, conversionTargets=choices)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--fetch", action="store_true", help="Fetch metadata and bounded header ranges")
    parser.add_argument("--output", type=Path)
    parser.add_argument("models", nargs="*", help="Optional catalog IDs")
    args = parser.parse_args()
    import mlx.core as mx
    import mlx_lm.utils as engine
    mx.set_cache_limit(32 * 1024**2)
    mx.set_memory_limit(600 * 1024**2)
    rows = read_catalog(BASE / "resources/catalog.json")
    selected = [row for row in rows.values() if row.get("upstream")
                and (not args.models or row["id"] in args.models)]
    require(selected and not set(args.models).difference(row["id"] for row in selected), "Unknown ID")
    results, failures = [], []
    for row in selected:
        try:
            folder, files = assets(row, args.cache.resolve(), args.fetch)
            result = check(row, folder, files, engine, mx)
            results.append(result)
            print("PASS", row["id"], result["layers"], result["tensors"], flush=True)
        except Exception as error:
            print("FAIL", row["id"], type(error).__name__, str(error)[:180], flush=True)
            failures.append(row["id"])
        gc.collect()
        mx.clear_cache()
    if failures:
        raise SystemExit("Failed models: " + ", ".join(failures))
    if args.output:
        args.output.write_text(json.dumps(results, indent=2) + "\n")
    print("Validated", len(results), "model variants,", sum(r["shards"] for r in results), "shards")


if __name__ == "__main__":
    main()
