"""Inspect formats, not display names. No MLX imports, custom code, downloads or user text."""
import json
import re
import struct
from pathlib import Path

from .repack import layout, lower_bits, rewrite


def speech_file(row):
    files = row.get("files", ())
    if row["kind"] == "asr" and len(files) == 1 and files[0]["name"].endswith(".bin"):
        return files[0]["name"]


def ggml_header(file):
    with file.open("rb") as handle:
        header = struct.unpack("<12i", handle.read(48))
    if header[0] != 0x67676d6c or not all(0 < n < 1_000_000 for n in header[1:11]):
        raise ValueError("Invalid whisper.cpp header")
    return header


def candidate(row):
    """Before download only offer recipes for a plausible weight container.
    The actual files have the final say, including after a local import.
    """
    info = row.get("inspection")
    if info is not None:
        return tuple(info["targets"])
    # Header audit of the pinned source. Recheck the files themselves on
    # installation; a catalog hint never grants conversion permission.
    if row.get("sourceOnly"):
        return ()
    if speech_file(row) and row["bits"] == 16:
        return (8, 5)
    if (row["kind"] == "chat" and not row.get("localOnly")
            and any(f["name"].endswith(".safetensors") for f in row.get("files", ()))
            and row["bits"] in (4, 6, 8, 16)):
        return lower_bits(row["bits"])
    return ()


def supports_layers(row):
    if row.get("planes"):
        return True
    if "inspection" in row:
        return bool(row["inspection"].get("layers"))
    return row["kind"] == "chat" and bool(candidate(row))


# Accept gated, conventional and fused dense feed-forward blocks. A live model
# must also expose matching projections. Leave attention, experts and heads alone.
MLP = re.compile(r"(?:^|\.)(?:layers|blocks|h)\.(\d+)\.(?:mlp|ffn|feed_forward|feedforward)\."
                 r"(?:gate_proj|up_proj|down_proj|gate_up_proj|gate_up|w[123]|fc[12]|fc_in|fc_out|c_fc|c_proj)$")


def block_tag(name):
    match = MLP.search(name)
    if match:
        return int(match[1]), match[0].lstrip(".")


def inspect(row, folder):
    """Only bounded local metadata reads. An unsupported format stays at its source precision."""
    if row.get("engine","mlx")!="mlx" or row.get("planes") or row.get("kind") not in ("chat","asr"):
        return
    from .memory_plan import enrich
    enrich(row,folder)
    base = {k:v for k,v in row.items() if k not in ("inspection", "sourceOnly")}
    result = {"status":"fixed", "targets":[], "layers":0}
    if row.get("architecture"):
        result["architecture"] = row["architecture"]
    try:
        options = candidate(base)
        if speech_file(row):
            result["architecture"] = "Whisper · GGML"
            if options and ggml_header(folder/speech_file(row))[-1] % 1000 == 1:
                result.update(targets=list(options),status="ready")
            return
        if not options:
            return
        path = folder/"config.json"
        if path.is_symlink() or path.stat().st_size > 4*1024*1024:
            return
        config = json.loads(path.read_bytes())
        family = config.get("model_type")
        if not isinstance(family,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}",family):
            return
        result["architecture"] = family
        bits = row["bits"]
        group = rewrite(config, bits, options[0])["quantization"]["group_size"]
        paths = sorted(folder.glob("model*.safetensors"))
        if not paths or any(p.is_symlink() for p in paths):
            return
        table,groups,_,output,header,total=layout(paths,bits,options[0],group)
        # Use the real projection layout, including untouched tensors, instead
        # of extrapolating a single compression ratio to embeddings and norms.
        packed=sum(output[w]["data_offsets"][1]-output[w]["data_offsets"][0] for w,_,_ in groups)
        overhead=sum(f.get("bytes",0) for f in row["files"] if not f["name"].endswith(".safetensors"))
        estimates={str(n):total-packed+packed*n//options[0]+len(header)+overhead+1024*1024 for n in options}
        if 4 in options and group>32:
            # A failed 4-bit comparison gets one finer grouping. It needs a
            # second set of scales per projection, never two copies on disk.
            scale_bytes=sum(output[k]["data_offsets"][1]-output[k]["data_offsets"][0]
                            for _,s,b in groups for k in (s,b))
            estimates["4"]+=scale_bytes*(group//32-1)
        matches = {}
        for name,_,_ in groups:
            tag = block_tag(name.removesuffix(".weight"))
            if tag:
                matches.setdefault(tag[0], []).append(name)
        # The worker checks the actual module tree and protects the outer blocks.
        depth = max(matches, default=-1) + 1
        count = sum(len(keys) >= 2 and 2 <= index < depth-2 for index,keys in matches.items())
        result.update(targets=list(options), group=group, layers=count, depth=depth,
                      projections=len(groups), estimates=estimates, status="pending" if count else "ready")
    except (AttributeError, KeyError, IndexError, TypeError, ValueError, OSError, struct.error, OverflowError):
        pass
    finally:
        row["inspection"] = result


def inspect_installed(models,paths):
    from .catalog import valid
    for name,row in models.items():
        if row["kind"] in ("chat","asr") and valid(row,paths[name],full=False):
            inspect(row, paths[name])
