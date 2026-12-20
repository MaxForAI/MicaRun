"""Stream compatible MLX affine safetensors into a separate text-only checkpoint.

Only the conversion worker imports MLX. No full dequantized tensor, model or
tokenizer ever needs to be constructed in the scheduling process.
"""
from contextlib import ExitStack
import hashlib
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


def lower_bits(original):
    if type(original) is not int or original not in (4,6,8,16):
        return ()
    return tuple(b for b in (8,6,4,3) if b<original)


def floating_layout(table,bits,group,source_group):
    """Create only standard 2D affine matrices. Keep vectors and biases unchanged."""
    groups,consumed=[],set()
    output,cursor={"__metadata__":{"format":"mlx"}},0

    def put(name,dtype,shape):
        nonlocal cursor
        size=math.prod(shape)*WIDTH[dtype]
        output[name]={"dtype":dtype,"shape":shape,"data_offsets":[cursor,cursor+size]}
        cursor+=size

    for key,(_,_,_,dtype,shape) in table.items():
        if dtype=="U32" or key.endswith((".scales",".biases")):
            raise ValueError("Mixed packed and floating weights")
        if (dtype not in ("F16","BF16") or len(shape)!=2 or not key.endswith(".weight")
                or shape[1]%source_group or any(k in key.split(".") for k in ("experts","router","norm"))):
            put(key,dtype,shape)
            continue
        base=key[:-6]
        rows,cols=shape
        names=(key,base+"scales",base+"biases")
        put(key,"U32",[rows,cols*bits//32])
        for name in names[1:]:
            put(name,dtype,[rows,cols//group])
        groups.append(names)
        consumed.add(key)
    if not groups:
        raise ValueError("No standard floating point matrices")
    return finish_layout(table,groups,consumed,output,cursor)


def finish_layout(table,groups,consumed,output,cursor):
    header = json.dumps(output,separators=(",",":")).encode()
    header += b" "*(-len(header)%8)
    return table, groups, consumed, output, struct.pack("<Q",len(header))+header, cursor


def layout(files, original, bits, group_size=GROUP, *, target_group=None):
    if type(group_size) is not int or group_size not in (32, 64, 128):
        raise ValueError("Unsupported group size")
    if type(bits) is not int or bits not in lower_bits(original):
        raise ValueError("Unsupported conversion")
    if target_group is None:
        target_group=group_size
    if type(target_group) is not int or (target_group!=group_size and (bits!=4 or target_group!=32)):
        raise ValueError("Unsupported refinement")
    table = {}
    for source in files:
        for key, row in tensors(source):
            if key in table:
                raise ValueError("Duplicate weight")
            table[key] = row
    if original==16:
        return floating_layout(table,bits,target_group,group_size)
    # A projection can straddle two files. Use the global tensor map.
    groups, consumed = [], set()
    output, cursor = {"__metadata__":{"format":"mlx"}}, 0
    for key, (_, _, size, dtype, shape) in table.items():
        if key.endswith(".scales"):
            base=key[:-len("scales")]
            weight, bias = base+"weight", base+"biases"
            expected = [shape[0], shape[1]*group_size*original//32] if len(shape)==2 else None
            if (dtype not in ("BF16","F16") or not expected or
                    table.get(weight,())[3:] != ("U32",expected) or
                    table.get(bias,())[3:] != (dtype,shape)):
                raise ValueError("Expected 2D affine projections")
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
        elif key in consumed and target_group!=group_size:
            # Keep the input projection shape. Only the scale and bias matrices grow.
            shape=[shape[0],shape[1]*group_size//target_group]
            size=math.prod(shape)*WIDTH[dtype]
        output[key]={"dtype":dtype, "shape":shape, "data_offsets":[cursor,cursor+size]}
        cursor += size
    return finish_layout(table,groups,consumed,output,cursor)


def rewrite(config, original, bits):
    if (not isinstance(config.get("model_type"), str) or not config["model_type"]
            or "model_file" in config or "auto_map" in config):
        raise ValueError("Expected a native model configuration")
    if original==16:
        if (type(bits) is not int or bits not in lower_bits(original)
                or config.get("quantization") or config.get("quantization_config")
                or (config.get("text_config") or {}).get("quantization_config")):
            raise ValueError("Not an unquantized source")
        config["quantization"]=dict(bits=bits,group_size=GROUP,mode="affine")
        return config
    group = (config.get("quantization") or {}).get("group_size")
    if type(group) is not int or group not in (32, 64, 128) or type(bits) is not int or bits not in lower_bits(original):
        raise ValueError("Unsupported conversion")
    for field in ("quantization","quantization_config"):
        q = config.get(field)
        if field=="quantization_config" and q is None:
            continue
        if (not q or q.get("mode","affine")!="affine" or q.get("group_size")!=group
                or q.get("bits")!=original or any(isinstance(x,dict) for x in q.values())):
            raise ValueError("Not a uniform affine source")
        q["bits"]=bits
    return config


def metadata(config, table, total):
    index = {"metadata":{"total_size":total},"weight_map":{k:WEIGHTS for k in table if k!="__metadata__"}}
    return {name:(json.dumps(content,indent=2,ensure_ascii=False)+"\n").encode()
            for name,content in (("config.json",config),(INDEX,index))}


class BlockLog:
    """One digest per complete block, outside the final model directory.

    Offsets and lengths always come from the authenticated source layout. A
    missing, stale, torn or mismatched digest costs one recomputation. The
    source revision and recipe bind the ledger to the immutable input.
    """
    def __init__(self, ledger, stream, identity):
        self.log=ledger
        self.stream=stream
        self.key=hashlib.sha256(identity).digest()
        self.reused=self.checked=self.repaired=0
        self.index=0

    def update(self, ranges, produce):
        index=self.index
        self.index+=1
        seed=hashlib.sha256(self.key+struct.pack("<Q",index))
        cursor=32*index
        old=os.pread(self.log.fileno(),32,cursor)
        size=sum(n for _,n in ranges)
        if len(old)==32:
            probe=seed.copy()
            for offset,n in ranges:
                data=os.pread(self.stream.fileno(),n,offset)
                if len(data)!=n:
                    break
                probe.update(data)
            else:
                if probe.digest()==old:
                    self.reused+=size
                    self.checked+=1
                    return size
            self.repaired+=1
        pieces=produce()
        if len(pieces)!=len(ranges):
            raise ValueError("Unexpected output count")
        for (offset,n),data in zip(ranges,pieces):
            if len(data)!=n or os.pwrite(self.stream.fileno(),data,offset)!=n:
                raise OSError("Incomplete block")
            seed.update(data)
        if os.pwrite(self.log.fileno(),seed.digest(),cursor)!=32:
            raise OSError("Incomplete checkpoint")
        return size


def private_file(path):
    import stat
    fd=os.open(path,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
    try:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
            raise ValueError("Unsafe output file")
        return os.fdopen(fd,"rb+",buffering=0)
    except BaseException:
        os.close(fd)
        raise


def refine_needed(record, check, compared):
    """One 4-bit retry with smaller groups. Never retry below 32 or lower the gate."""
    return (record["bits"]==4 and record["group"]>32 and compared
            and not (check and check["automatic"]))


def convert(folder, out, original, bits, report, *, revision=None, refine=False):
    import mlx.core as mx
    import numpy as np
    from .affine_fit import fit_affine
    mx.set_cache_limit(32*1024**2)
    paths=sorted(folder.glob("model*.safetensors"))
    config = rewrite(json.loads((folder/"config.json").read_text()), original, bits)
    group = config["quantization"]["group_size"]
    dest_group = 32 if refine else group
    table, groups, consumed, dst, header, total = layout(paths,original,bits,group,target_group=dest_group)
    for field in ("quantization","quantization_config"):
        if config.get(field):
            config[field]["group_size"]=dest_group
    saved = 0
    with ExitStack() as stack:
        opened = {f:stack.enter_context(f.open("rb",buffering=0)) for f in paths}
        import tempfile
        if revision is None:
            stream=stack.enter_context((out/WEIGHTS).open("x+b",buffering=0))
            ledger=stack.enter_context(tempfile.TemporaryFile(dir=out))
        else:
            stream=stack.enter_context(private_file(out/WEIGHTS))
            ledger=stack.enter_context(private_file(out.parent/"blocks.sha256"))
        identity=json.dumps(["affine-2",revision,original,bits,group,dest_group,BLOCK]).encode()+header
        log=BlockLog(ledger,stream,identity)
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

        def region(key,offset,size):
            start,end=dst[key]["data_offsets"]
            if offset<0 or size<=0 or offset+size>end-start:
                raise ValueError("Invalid tensor write")
            return len(header)+start+offset,size

        def stride(key):
            info=dst[key]
            return info["shape"][-1]*WIDTH[info["dtype"]]

        def block(key, start, n):
            _,_,_,dtype,shape = table[key]
            stride=shape[-1]*WIDTH[dtype]
            data=read(key,start*stride,n*stride)
            fmt={"U32":"<u4","BF16":"<u2","F16":"<f2"}[dtype]
            values=mx.array(np.frombuffer(data,dtype=fmt).reshape(n,-1))
            return values.view(mx.bfloat16) if dtype=="BF16" else values

        def pack(keys, start, n):
            if original==16:
                expanded=block(keys[0],start,n)
            else:
                w,s,b=(block(k,start,n) for k in keys)
                expanded=mx.dequantize(w,s,b,group_size=group,bits=original,mode="affine")
            packed=mx.quantize(expanded,group_size=dest_group,bits=bits,mode="affine")
            # Repeated quantization at 4 -> 3 bits is particularly lossy.
            # Higher precision sources keep the native pinned MLX algorithm.
            if group == 64 and original == 4 and bits == 3:
                packed = fit_affine(mx,expanded,packed,bits)
            mx.eval(*packed)
            return [np.asarray(x.view(mx.uint16) if x.dtype==mx.bfloat16 else x).tobytes()
                    for x in packed]

        for keys in groups:
            rows, cols=dst[keys[1]]["shape"]
            count=max(1,BLOCK//(cols*dest_group))
            for start in range(0,rows,count):
                n=min(rows-start,count)
                ranges=[region(k,start*stride(k),n*stride(k)) for k in keys]
                saved+=log.update(ranges,lambda:pack(keys,start,n))
                report(saved,total)
        for key, (_,_,size,_,_) in table.items():
            if key in consumed:
                continue
            for off in range(0,size,BLOCK):
                n=min(size-off,BLOCK)
                saved+=log.update([region(key,off,n)],lambda:[read(key,off,n)])
                report(saved,total)
        if saved != total:
            raise ValueError("Incomplete checkpoint")
        os.fsync(stream.fileno())
    for name, data in metadata(config,dst,total).items():
        (out/name).write_bytes(data)
    mx.synchronize()
    mx.clear_cache()
    return dict(peak=mx.get_peak_memory(),tensors=len(table),projections=len(groups),
                bytes=len(header)+total, bits=bits,group=dest_group,reusedBytes=log.reused,
                reusedBlocks=log.checked,repairedBlocks=log.repaired,blocks=log.index)
