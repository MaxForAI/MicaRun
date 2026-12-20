"""Bounded, restartable conversion for the bundled whisper.cpp quantizer.

The CLI is fed complete groups of GGML tensors. A large matrix may also be
split at a row boundary since both supported formats operate on 32-value
blocks within a row. Reassemble the original dimensions exactly once. Keep
native quantization, block layouts and rounding identical to a single run.
"""
from dataclasses import dataclass
import math
import os
from pathlib import Path
import struct
import tempfile

from .capabilities import ggml_header
from .catalog import Cancelled
from .engines import RunError, TaskInterrupt
from .machine import MIB
from .repack import BlockLog, private_file

CHUNK=12*MIB
# whisper.cpp quantize CLI name, file type, tensor type, bytes per 32 values.
TYPES={8:("q8_0",7,8,34),5:("q5_0",8,6,22)}
# Matrices kept in their source type by the pinned native converter.
KEEP={b"encoder.conv1.bias",b"encoder.conv2.bias",
      b"encoder.positional_embedding",b"decoder.positional_embedding"}
INVALID="语音权重大小异常，未保存。"


def exact(f,n):
    data=f.read(n)
    if len(data)!=n:
        raise RunError(INVALID)
    return data


def preamble(f):
    f.seek(48)
    mel,fft=struct.unpack("<2i",exact(f,8))
    if not (0<mel<=512 and 0<fft<=4096):
        raise RunError(INVALID)
    f.seek(4*mel*fft,1)
    count,=struct.unpack("<i",exact(f,4))
    if not 0<count<=200000:
        raise RunError(INVALID)
    for _ in range(count):
        size,=struct.unpack("<I",exact(f,4))
        if size>128:
            raise RunError(INVALID)
        exact(f,size)
    length=f.tell()
    if length>16*MIB:
        raise RunError(INVALID)
    f.seek(0)
    return exact(f,length)


@dataclass(frozen=True)
class Part:
    offset:int
    length:int
    source:bytes
    expected:bytes
    final:bytes
    output:int


def parts(f,bits):
    _,_,kind,stride=TYPES[bits]
    total=os.fstat(f.fileno()).st_size
    seen=set()
    while f.tell()<total:
        dims,size,dtype=struct.unpack("<3i",exact(f,12))
        if not 1<=dims<=4 or not 0<size<=512 or dtype not in (0,1):
            raise RunError(INVALID)
        shape=struct.unpack(f"<{dims}i",exact(f,4*dims))
        name=exact(f,size)
        if (not all(0<n<1000000 for n in shape) or math.prod(shape)>=2**31
                or name in seen or b"\0" in name or len(seen)>=16384):
            raise RunError(INVALID)
        seen.add(name)
        pack=dims==2 and name not in KEEP
        if pack and shape[0]%32:
            raise RunError(INVALID)
        offset=f.tell()
        width=shape[0] if pack else math.prod(shape)
        rows=shape[1] if pack else 1
        step=(4 if dtype==0 else 2)*width
        if step>CHUNK or offset+rows*step>total:
            raise RunError(INVALID)
        unit=CHUNK//step

        def header(t,d):
            return struct.pack(f"<{3+dims}i",dims,size,t,*d)+name

        output_type=kind if pack else dtype
        for start in range(0,rows,unit):
            n=min(unit,rows-start)
            piece=(width,n) if pack else shape
            yield Part(offset+start*step,n*step,header(dtype,piece),header(output_type,piece),
                       b"" if start else header(output_type,shape),n*(width//32*stride if pack else step))
        f.seek(offset+rows*step)
    if not seen:
        raise RunError(INVALID)


def batches(f,bits):
    rows=[]
    size=0
    for part in parts(f,bits):
        if rows and size+part.length>CHUNK:
            yield rows
            rows=[]
            size=0
        rows.append(part)
        size+=part.length
    if rows:
        yield rows


def convert(engines,task,source,output,revision,emit):
    bits=task.args["bits"]
    option,ftype,_,_=TYPES[bits]
    watch=TaskInterrupt(task)
    if ggml_header(source)[-1]%1000!=1:
        raise RunError(INVALID)
    with (source.open("rb") as src, private_file(output) as dst,
          private_file(output.parent.parent/"blocks.sha256") as ledger,
          tempfile.TemporaryDirectory(dir=engines.temp) as base):
        head=preamble(src)
        # The bundled whisper.cpp quantization format is version 2. Check
        # the complete native header of every fragment before accepting it.
        outhead=head[:44]+struct.pack("<i",2000+ftype)+head[48:]
        groups=list(batches(src,bits))
        total=len(head)+sum(len(m.final)+m.output for group in groups for m in group)
        log=BlockLog(ledger,dst,f"ggml-1:{revision}:{bits}:{CHUNK}".encode()+outhead)
        if dst.write(outhead)!=len(head):
            raise RunError(INVALID)
        dst.truncate(total)
        start=len(head)
        inp,out=Path(base)/"batch.bin",Path(base)/"quant.bin"
        command=[str(engines.root/"bin/whisper-quantize"),str(inp),str(out),option]

        def native(group):
            with inp.open("wb") as w:
                w.write(head)
                for item in group:
                    w.write(item.source)
                    src.seek(item.offset)
                    w.write(exact(src,item.length))
            out.unlink(missing_ok=True)
            engines._call(task,command,120,"语音权重量化失败。")
            result=[]
            with out.open("rb") as r:
                if exact(r,len(outhead))!=outhead:
                    raise RunError(INVALID)
                for item in group:
                    if exact(r,len(item.expected))!=item.expected:
                        raise RunError(INVALID)
                    result.append(item.final+exact(r,item.output))
                if r.read(1):
                    raise RunError(INVALID)
            return result

        for group in groups:
            if watch.is_set():
                raise Cancelled
            ranges=[]
            for item in group:
                size=len(item.final)+item.output
                ranges.append((start,size))
                start+=size
            log.update(ranges,lambda:native(group))
            task.cursor=task.percent=min(98,start*100//total)
            emit("stage",label=f"生成 {bits} 位权重 · {task.percent}%",percent=task.percent,committed=True)
        if start!=total or total>=source.stat().st_size:
            raise RunError(INVALID)
        return dict(reusedBlocks=log.checked,repairedBlocks=log.repaired,
                    reusedBytes=log.reused,blocks=log.index)
