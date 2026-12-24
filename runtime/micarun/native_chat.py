"""Trusted local GGUF imports and the optional, OS-managed Apple language model."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile

from .catalog import Cancelled, valid
from .engines import RunError
from .machine import MIB
from .precision import write_json

APPLE = "apple-foundation"
SPLIT = re.compile(r"(.+)-(\d{5})-of-(\d{5})\.gguf",re.I)
GGUF_ID = re.compile(r"gguf-[0-9a-f]{20}")
AUXILIARY = re.compile(r"(?:^|[-_. ])(?:mmproj|projector|draft|mtp|adapter|lora|vocab|clip)(?:[-_. ]|$)",re.I)


def foundation(root, registry):
    binary=root/"bin/foundation-worker"
    if not binary.is_file():
        return "notBundled"
    try:
        output=subprocess.check_output([binary,"--probe"],stdin=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL,timeout=4)
        status=json.loads(output)
        if not isinstance(status,dict):
            return "unavailable"
        if status.get("status")!="ready":
            return status.get("status","unavailable")
        cap=status["context"]
        if type(cap) is not int or not 256<=cap<=2**28:
            return "unavailable"
        registry[APPLE]=dict(id=APPLE,title="Apple Foundation Models",kind="chat",engine="foundation",
                             system=True,sourceOnly=True,bundled=True,manualOnly=True,bits=0,files=[],
                             context=min(cap,32768),trainedContext=cap,bytes=0,estimateMiB=3072,
                             revision="on-device",repository="Apple/FoundationModels",license="system",
                             architecture="Foundation Models",publisher="Apple",
                             languages=[v for v in status.get("languages",[]) if v in ("zh","en","ja","ko")])
        return "ready"
    except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):
        return "unavailable"


def native_command(root, model, folder, op):
    if model["engine"]=="foundation":
        return [str(root/"bin/foundation-worker"),op]
    return [str(root/"bin/gguf-worker"),op,str(folder/model["files"][0]["name"]),str(os.getpid())]


def parts(source):
    if not source.is_absolute() or source.is_symlink() or source.parent.is_symlink():
        raise ValueError("请选择本机普通文件。")
    if source.is_dir():
        files=[p for p in source.iterdir() if p.suffix.lower()==".gguf" and not AUXILIARY.search(p.stem)]
        first=[p for p in files if not SPLIT.fullmatch(p.name) or SPLIT.fullmatch(p.name)[2]=="00001"]
        if len(first)!=1:
            raise ValueError("目录包含多个模型或缺少首个分片。请直接选择一个 GGUF 主文件。")
        source=first[0]
    if source.suffix.lower()!=".gguf" or AUXILIARY.search(source.stem):
        raise ValueError("请选择 GGUF 对话模型，投影、草稿、适配器和词表不能单独推理。")
    match=SPLIT.fullmatch(source.name)
    result=[source]
    if match:
        count=int(match[3])
        if not 1<=int(match[2])<=count<=256:
            raise ValueError("GGUF 分片编号错误。")
        result=[source.with_name(f"{match[1]}-{n:05}-of-{count:05}"+source.suffix)
                for n in range(1,count+1)]
    for path in result:
        if path.is_symlink() or not path.is_file():
            raise ValueError("GGUF 分片不完整或包含符号链接。")
        with path.open("rb") as f:
            header=f.read(24)
        if len(header)!=24:
            raise ValueError("GGUF 文件不完整。")
        magic,version,tensors,keys=struct.unpack("<4sIQQ",header)
        if magic!=b"GGUF" or version not in (2,3) or not 0<tensors<=2**20 or keys>2**20:
            raise ValueError("GGUF 文件头无效或版本不受支持。")
    return result


def filename(index,count):
    return "model.gguf" if count==1 else f"model-{index+1:05}-of-{count:05}.gguf"


def describe(files,meta):
    if not isinstance(files,list) or not 1<=len(files)<=256:
        raise ValueError()
    for i,item in enumerate(files):
        if (set(item)!={"name","bytes","sha256"} or item["name"]!=filename(i,len(files))
            or type(item["bytes"]) is not int or not 24<=item["bytes"]<=2**42
            or not re.fullmatch("[a-f0-9]{64}",item["sha256"])):
            raise ValueError()
    if (type(meta.get("shards",1)) is not int or meta.get("shards",1)!=len(files)
            or type(meta.get("size")) is not int or not 0<meta["size"]<=sum(s["bytes"] for s in files)):
        raise ValueError("GGUF 分片数量或权重大小不正确。")
    arch=meta["architecture"]
    if not re.fullmatch("[a-zA-Z0-9_-]{1,60}",arch) or arch in ("clip","mmproj","adapter"):
        raise ValueError()
    layers,heads,width,trained=(meta[k] for k in ("layers","heads","width","trained"))
    if (not all(type(n) is int and 0<n<=8192 for n in (layers,heads,width)) or
            type(trained) is not int or not 128<=trained<=2**28):
        raise ValueError()
    label=meta.get("name","")
    if not isinstance(label,str) or not re.fullmatch(r"[\w][\w .+()-]{0,65}",label):
        label=arch
    if AUXILIARY.search(label):
        raise ValueError()
    quant=meta.get("quant","")
    if not isinstance(quant,str) or not re.fullmatch(r"[A-Za-z0-9_. +()/\-]{1,64}",quant):
        quant="GGUF"
    match=re.search(r"(?:IQ|TQ|Q|BF|F)(32|16|[1-8])",quant,re.I)
    bits=int(match[1]) if match else 0
    rev=hashlib.sha256(json.dumps(files,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    key="gguf-"+rev[:20]
    size=sum(item["bytes"] for item in files)
    row=dict(id=key,title=label,kind="chat",engine="llama.cpp",format="GGUF",quantization=quant,
             sourceOnly=True,architecture=arch,manualOnly=True,bundled=False,imported=True,
             repository="local/"+key,revision=rev,license="local",bits=bits,files=files,bytes=size,
             estimateMiB=round(size*1.08/MIB)+768,context=min(8192,trained),trainedContext=trained)
    value=meta.get("valueWidth")
    if meta.get("hybrid") is False and (not value or int(value)==width):
        row.update(kvBytesPerToken=4*layers*heads*width,kv8=width%32==0)
    return row


def discover(data,registry):
    folder=data/"imports"
    if folder.is_symlink():
        return
    for path in folder.glob("gguf-*.json"):
        try:
            if (not GGUF_ID.fullmatch(path.stem) or path.is_symlink() or
                    not path.is_file() or path.stat().st_size>512*1024):
                continue
            entry=json.loads(path.read_bytes())
            row=describe(entry["files"],entry["metadata"])
            if row["id"]==path.stem and valid(row,data/"models"/path.stem,full=False):
                registry[row["id"]]=row
        except (OSError,KeyError,TypeError,ValueError,AttributeError,RecursionError):
            continue


def install(store,source,cancel):
    c=store.control
    home=c.bank.root.parent
    models,manifests=home/"models",home/"imports"
    key=""
    try:
        sources=parts(source)
        for d in (models,manifests):
            if d.is_symlink():
                raise ValueError("模型目录不能是符号链接。")
            d.mkdir(exist_ok=True,mode=0o700)
        total=sum(p.stat().st_size for p in sources)
        if getattr(store,"storage",None):
            with c.condition:
                store.storage.admit(total)
                store.current.update(total=total)
        if total+256*MIB>shutil.disk_usage(models).free:
            raise ValueError("剩余磁盘空间不足，源文件已保留。")
        with tempfile.TemporaryDirectory(dir=models,prefix=".gguf-") as temp:
            stage=Path(temp)/"pack"
            stage.mkdir(mode=0o700)
            files=[]
            copied=0
            for i,p in enumerate(sources):
                digest=hashlib.sha256()
                name=filename(i,len(sources))
                with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW),"rb") as src,(stage/name).open("xb") as dst:
                    while chunk:=src.read(4*MIB):
                        if cancel.is_set():
                            raise Cancelled
                        dst.write(chunk)
                        digest.update(chunk)
                        copied+=len(chunk)
                        with c.condition:
                            store.current.update(bytes=copied,total=total)
                files.append(dict(name=name,bytes=(stage/name).stat().st_size,sha256=digest.hexdigest()))
            if copied!=total:
                raise ValueError("导入时源文件发生变化。")
            # Only staged files are visible to the GGUF shard resolver. No HTTP server.
            cmd=native_command(c.engines.root,dict(engine="llama.cpp",files=files),stage,"--inspect")
            try:
                out=subprocess.check_output(cmd,stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=45)
                meta=json.loads(out)
                row=describe(files,meta)
            except (KeyError,ValueError,TypeError,subprocess.SubprocessError):
                raise ValueError("无法验证 GGUF 架构、分片、词表或对话模板。") from None
            key=row["id"]
            target=models/key
            (stage/".micarun").write_text(key+"\n"+row["revision"])
            with c.condition:
                if cancel.is_set() or store.closing:
                    raise Cancelled
                if target.exists() or target.is_symlink() or key in c.installed:
                    raise ValueError("此 GGUF 模型已在本机。")
                if getattr(store,"storage",None):
                    store.storage.admit(0,final=True)
                write_json(manifests/(key+".json"),dict(files=files,metadata=meta))
                stage.rename(target)
                c.engines.models[key]=row
                c.engines.paths[key]=target
                c.installed.append(key)
                c.emit(dict(event="localModel",model={k:v for k,v in row.items() if k!="files"}))
                if c.quality:
                    c.quality.publish()
        result,message="installed","已验证并导入 GGUF，使用内置 llama.cpp。"
    except Cancelled:
        result,message="cancelled","已取消导入。"
    except (RunError,ValueError) as exc:
        result,message="failed",str(exc) or "GGUF 格式不受支持。"
    except Exception:
        result,message="failed","无法导入 GGUF，请检查文件与本机存储。"
    with c.condition:
        store.current=None
        c.emit(dict(store.describe(),result=result,name=key,message=message))
        c.condition.notify_all()
