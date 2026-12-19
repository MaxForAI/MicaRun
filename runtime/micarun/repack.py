"""Stream pinned MLX affine safetensors into a separate text-only checkpoint.

Only the conversion worker imports MLX. No full dequantized tensor, model or
tokenizer ever needs to be constructed in the scheduling process.
"""
from contextlib import ExitStack
import json
import math
import os
from pathlib import Path
import struct


WIDTH = {"U32":4, "BF16":2, "F16":2, "F32":4}
BLOCK = 2 * 1024**2
GROUP = 64
WEIGHTS = "model.safetensors"
INDEX = WEIGHTS + ".index.json"


def tensors(source):
    with source.open("rb") as inp:
        length, = struct.unpack("<Q",inp.read(8))
        if not 2 <= length <= 16*1024**2:
            raise ValueError("Bad safetensors header length")
        table = json.loads(inp.read(length))
    start = 8 + length
    size = source.stat().st_size - start
    spans = []
    for name, row in table.items():
        if name == "__metadata__":
            continue
        a, b = row["data_offsets"]
        shape, dtype = row["shape"], row["dtype"]
        if (not all(type(n) is int and n > 0 for n in shape) or dtype not in WIDTH
                or not 0 <= a < b <= size or b-a != math.prod(shape)*WIDTH[dtype]):
            raise ValueError("Invalid tensor layout")
        spans.append((a,b))
        if not name.startswith(("vision_tower.", "model.visual.")):
            yield name, (source,start+a,b-a,dtype,shape)
    cursor=0
    for a,b in sorted(spans):
        if cursor != a:
            raise ValueError("Gap or overlap in source weights")
        cursor=b
    if cursor != size:
        raise ValueError("Unexpected source size")


def layout(files, original, bits):
    if type(bits) is not int or bits not in (3,4,6) or original not in (4,8) or bits >= original:
        raise ValueError("Unsupported conversion")
    table = {}
    for source in files:
        for key, row in tensors(source):
            if key in table:
                raise ValueError("Duplicate weight")
            table[key] = row
    # A projection can straddle two files. Use the global tensor map.
    groups, consumed = [], set()
    output, cursor = {"__metadata__":{"format":"mlx"}}, 0
    for key, (_, _, size, dtype, shape) in table.items():
        if key.endswith(".scales"):
            base=key[:-len("scales")]
            weight, bias = base+"weight", base+"biases"
            expected = [shape[0], shape[1]*GROUP*original//32] if len(shape)==2 else None
            if (dtype not in ("BF16","F16") or not expected or
                    table.get(weight,())[3:] != ("U32",expected) or
                    table.get(bias,())[3:] != (dtype,shape)):
                raise ValueError("Expected 2D group-64 affine projections")
            groups.append((weight, key, bias))
            consumed.update(groups[-1])
    if not groups:
        raise ValueError("No compatible projections")
    for key, (_, _, size, dtype, shape) in table.items():
        if dtype=="U32":
            if key not in consumed:
                raise ValueError("Unknown packed parameter")
            shape = [shape[0], shape[1]*bits//original]
            size = math.prod(shape)*4
        output[key]={"dtype":dtype, "shape":shape, "data_offsets":[cursor,cursor+size]}
        cursor += size
    header = json.dumps(output,separators=(",",":")).encode()
    header += b" "*(-len(header)%8)
    return table, groups, consumed, output, struct.pack("<Q",len(header))+header, cursor


def rewrite(config, original, bits):
    if config.get("model_type") not in ("qwen3","qwen3_5") or "model_file" in config:
        raise ValueError("Unsupported family")
    for field in ("quantization","quantization_config"):
        q = config.get(field)
        if field=="quantization_config" and q is None:
            continue
        if (not q or q.get("mode","affine")!="affine" or q.get("group_size")!=GROUP
                or q.get("bits")!=original or any(isinstance(x,dict) for x in q.values())):
            raise ValueError("Not a uniform affine source")
        q["bits"]=bits
    return config


def metadata(config, table, total):
    index = {"metadata":{"total_size":total},"weight_map":{k:WEIGHTS for k in table}}
    return {name:(json.dumps(content,indent=2,ensure_ascii=False)+"\n").encode()
            for name,content in (("config.json",config),(INDEX,index))}


def convert(folder, out, original, bits, report):
    import mlx.core as mx
    import numpy as np
    from .affine_fit import fit_affine
    mx.set_cache_limit(32*1024**2)
    paths=sorted(folder.glob("model*.safetensors"))
    table, groups, consumed, dst, header, total = layout(paths, original, bits)
    config = rewrite(json.loads((folder/"config.json").read_text()), original, bits)
    saved = 0
    with ExitStack() as stack:
        opened = {f:stack.enter_context(f.open("rb",buffering=0)) for f in paths}
        stream=stack.enter_context((out/WEIGHTS).open("xb",buffering=0))
        if stream.write(header)!=len(header):
            raise OSError("Short write")
        stream.truncate(len(header)+total)

        def read(key, offset, count):
            src,start,size,_,_ = table[key]
            if offset+count > size:
                raise ValueError("Invalid tensor read")
            block=os.pread(opened[src].fileno(),count,start+offset)
            if len(block)!=count:
                raise OSError("Short read")
            return block

        def put(key, offset, data):
            nonlocal saved
            start,end=dst[key]["data_offsets"]
            if offset+len(data)>end-start:
                raise ValueError("Invalid tensor write")
            if os.pwrite(stream.fileno(),data,len(header)+start+offset)!=len(data):
                raise OSError("Short write")
            saved+=len(data)

        def block(key, start, n):
            _,_,_,dtype,shape = table[key]
            stride=shape[-1]*WIDTH[dtype]
            data=read(key,start*stride,n*stride)
            fmt={"U32":"<u4","BF16":"<u2","F16":"<f2"}[dtype]
            values=mx.array(np.frombuffer(data,dtype=fmt).reshape(n,-1))
            return values.view(mx.bfloat16) if dtype=="BF16" else values

        def pack(keys, start, n):
            w,s,b=(block(k,start,n) for k in keys)
            expanded=mx.dequantize(w,s,b,group_size=GROUP,bits=original,mode="affine")
            packed=mx.quantize(expanded,group_size=GROUP,bits=bits,mode="affine")
            # Repeated quantization at 4 -> 3 bits is particularly lossy.
            # Higher precision sources keep the native pinned MLX algorithm.
            if original == 4 and bits == 3:
                packed = fit_affine(mx,expanded,packed,bits)
            mx.eval(*packed)
            for key,x in zip(keys,packed):
                info=dst[key]
                stride=info["shape"][-1]*WIDTH[info["dtype"]]
                if x.dtype==mx.bfloat16:
                    x=x.view(mx.uint16)
                data=np.asarray(x).tobytes()
                if len(data)!=n*stride:
                    raise ValueError("Unexpected output shape")
                put(key,start*stride,data)

        for keys in groups:
            rows, cols=table[keys[1]][-1]
            count=max(1,BLOCK//(cols*GROUP))
            for start in range(0,rows,count):
                pack(keys,start,min(rows-start,count))
                report(saved,total)
        for key, (_,_,size,_,_) in table.items():
            if key in consumed:
                continue
            for off in range(0,size,BLOCK):
                put(key,off,read(key,off,min(size-off,BLOCK)))
            report(saved,total)
        if saved != total:
            raise ValueError("Incomplete checkpoint")
        os.fsync(stream.fileno())
    for name, data in metadata(config,table,total).items():
        (out/name).write_bytes(data)
    mx.synchronize()
    mx.clear_cache()
    return dict(peak=mx.get_peak_memory(),tensors=len(table),projections=len(groups),
                bytes=len(header)+total, bits=bits)
