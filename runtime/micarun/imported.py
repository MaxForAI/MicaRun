"""User-selected local MLX folders. No loaders, code, URLs or provider entries."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import time
import tempfile

from .capabilities import inspect
from .catalog import Cancelled, matches, valid
from .engines import RunError
from .machine import MIB
from .p14 import copy_sources
from .precision import hash_file, write_json

AUX = {"config.json", "generation_config.json", "model.safetensors.index.json",
       "tokenizer.json","tokenizer_config.json","tokenizer.model","special_tokens_map.json",
       "chat_template.jinja","merges.txt","vocab.json","added_tokens.json","tokenizer.model.v3",
       "sentencepiece.bpe.model","tiktoken.model"}
SHARD = re.compile(r"model(?:-[0-9]{5}-of-[0-9]{5})?\.safetensors")
IDENT = re.compile(r"mlx-[a-f0-9]{20}")


def supported(name):
    return name in AUX or SHARD.fullmatch(name)


def config_at(folder, name):
    path = folder/name
    if path.is_symlink() or path.stat().st_size>4*MIB:
        raise ValueError("Invalid configuration")
    obj = json.loads(path.read_bytes())
    if not isinstance(obj,dict):
        raise ValueError("Invalid configuration")

    def check(value):
        if isinstance(value,dict):
            for k,v in value.items():
                if k in ("auto_map","model_file","trust_remote_code","custom_pipelines") and v:
                    raise ValueError("Code is not supported")
                if k.endswith("_file") and v and (not isinstance(v,str) or v not in AUX):
                    raise ValueError("Not a local tokenizer asset")
                check(v)
        elif isinstance(value,list):
            for item in value:
                check(item)
    check(obj)
    return obj


def local_title(label, family, layers, revision):
    """A short local label never becomes a model ID, lookup key or path."""
    if (isinstance(label,str) and re.fullmatch(r"[\w][\w .+()-]{0,47}",label)
            and label.casefold() not in {"model","models","mlx","pack","weights"}
            and not re.fullmatch(r"[0-9a-fA-F]{20,}",label)):
        return label
    return f"{family} · {layers}L · {revision[:6]}"


def describe(folder, specs, label=None):
    names = {s["name"] for s in specs}
    if (len(names)!=len(specs) or not 1<=len(names)<=1024 or
        not all(supported(s["name"]) and type(s["bytes"]) is int and s["bytes"]>0
                and set(s)=={"name","bytes","sha256"} and re.fullmatch(r"[a-f0-9]{64}",s["sha256"])
                for s in specs) or not {"config.json","tokenizer_config.json","tokenizer.json"}<=names):
        raise ValueError("Unknown asset")
    shards = sorted(n for n in names if SHARD.fullmatch(n))
    if not shards or not (shards==["model.safetensors"] or
        shards==[f"model-{n+1:05d}-of-{len(shards):05d}.safetensors" for n in range(len(shards))]):
        raise ValueError("Missing shard")
    cfg = config_at(folder,"config.json")
    tok = config_at(folder,"tokenizer_config.json")
    if not tok.get("chat_template") and "chat_template.jinja" not in names:
        raise ValueError("Missing chat template")
    family=cfg["model_type"]
    if not isinstance(family,str) or not re.fullmatch("[a-zA-Z0-9_-]{1,60}",family):
        raise ValueError("Invalid architecture")
    bits=cfg["quantization"]["bits"] if cfg.get("quantization") else 16
    size=sum(s["bytes"] for s in specs)
    revision=hashlib.sha256(json.dumps(specs,separators=(",",":"),sort_keys=True).encode()).hexdigest()
    metadata=cfg.get("text_config") or cfg
    if not isinstance(metadata,dict):
        raise ValueError("Invalid text configuration")
    def setting(*keys,default):
        return next((metadata[k] for k in keys if metadata.get(k) is not None),default)
    context=setting("max_position_embeddings","n_positions","max_seq_len","seq_length",default=4096)
    if type(context) is not int or context < 128 or type(bits) is not int:
        raise ValueError("Unknown context or precision")
    layers=setting("num_hidden_layers","n_layers","n_layer","num_layers",default=0)
    if type(layers)!=int or not 1<=layers<=512:
        raise ValueError("Unknown model depth")
    name="mlx-"+revision[:20]
    row=dict(id=name, title=local_title(label,family,layers,revision), kind="chat", bits=bits,
             context=min(context,8192), repository="local/"+name, license="local", revision=revision,
             bundled=False, optional=True, manualOnly=True, imported=True, bytes=size,
             estimateMiB=round(size/MIB*1.18)+1024, files=specs)
    if not valid(row,folder,full=False):
        raise ValueError("Invalid local assets")
    inspect(row,folder)
    if not row.get("inspection",{}).get("targets") or (bits==16 and not row["inspection"]["layers"]):
        raise ValueError("Unsupported quantization format")
    return row


def discover(data,registry):
    manifests=data/"imports"
    if manifests.is_symlink():
        return
    for file in manifests.glob("mlx-*.json"):
        try:
            if not IDENT.fullmatch(file.stem) or file.is_symlink() or file.stat().st_size>512*1024:
                continue
            folder=data/"models"/file.stem
            if folder.is_symlink() or folder.parent.is_symlink():
                continue
            entry=json.loads(file.read_bytes())
            # Older preview manifests only contain the file list.
            row=(describe(folder,entry["files"],entry.get("label")) if isinstance(entry,dict)
                 else describe(folder,entry))
            if file.stem==row["id"] and file.stem not in registry:
                registry[file.stem]=row
        except (ValueError,KeyError,IndexError,OSError,TypeError,AttributeError,RecursionError):
            continue


def verify_backend(engines,stage,cancel):
    from .engines import stop_child
    proc=subprocess.Popen([str(engines.chat.python),"-I","-B",str(engines.root/"inspect_model.py"),str(stage)],
                          stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    start=time.monotonic()
    try:
        while proc.poll() is None:
            if cancel.wait(.08):
                raise Cancelled
            if time.monotonic()-start>45:
                raise RuntimeError("模型架构检查超时，未导入。")
        if proc.returncode:
            raise RuntimeError("内置 MLX 引擎不支持此模型架构或对话模板，未导入。")
    finally:
        stop_child(proc)


def catalog_match(folder, specs, rows, cancel):
    """Resolve an exact pack even when its folder was renamed or contains a README.

    The import pass has already hashed every supported file. Verify the Git blob
    IDs for small non-LFS assets here. The installer still checks the staged copy.
    Do not alias a fine-tune or a replacement template to a catalog model.
    """
    files = {s["name"]:s for s in specs}
    for row in rows:
        if not row.get("upstream") or row["kind"] != "chat":
            continue
        wanted = {s["name"]:s for s in row["files"]}
        if set(files).difference(wanted, {"model.safetensors.index.json"}):
            continue
        if any(files.get(k, {}).get("bytes") != s["bytes"] for k,s in wanted.items()):
            continue
        if any("sha256" in s and files[k]["sha256"] != s["sha256"] for k,s in wanted.items()):
            continue
        if all(matches(folder/k, s, cancel=cancel) for k,s in wanted.items() if "gitBlob" in s):
            return row


def install(store,source,cancel):
    c=store.control
    home=c.bank.root.parent
    models=home/"models"
    manifests=home/"imports"
    name=""
    try:
        if not source.is_absolute() or not source.is_dir() or source.is_symlink():
            raise ValueError()
        for directory in (models,manifests):
            if directory.is_symlink():
                raise ValueError()
            directory.mkdir(exist_ok=True,mode=0o700)
        files=sorted(p for p in source.iterdir() if supported(p.name))
        if not files or len(files)>1024 or any(p.is_symlink() or not p.is_file() for p in files):
            raise ValueError()
        total=sum(p.stat().st_size for p in files)
        if total+256*MIB>shutil.disk_usage(models).free:
            raise RuntimeError("本机剩余空间不足，已保留源权重。")
        specs=[hash_file(p,cancel) for p in files]
        with c.condition:
            rows=list(c.engines.models.values())
        known=catalog_match(source,specs,rows,cancel)
        if known:
            # Mixed and fixed formats may be valid for native inference even when
            # no local lower-precision recipe exists.
            return store.install_matched(known,source,cancel)
        if getattr(store,"storage",None):
            with c.condition:
                store.storage.admit(total)
                store.current.update(total=total)
        def progress(n,total):
            with c.condition:
                store.current.update(bytes=n,total=total)
        with tempfile.TemporaryDirectory(dir=models,prefix=".mlx-") as temp:
            stage=Path(temp)/"pack"
            copy_sources(dict(files=specs,title="MLX",bytes=total),stage,progress,cancel,{"model":source})
            row=describe(stage,specs,source.name)
            verify_backend(c.engines,stage,cancel)
            name=row["id"]
            target=models/name
            if not valid(row,stage,cancel=cancel):
                raise ValueError()
            with c.condition:
                if cancel.is_set() or store.closing:
                    raise Cancelled
                if target.exists() or target.is_symlink() or name in c.installed:
                    raise RuntimeError("此模型已经就绪。")
                (stage/".micarun").write_text(name+"\n"+row["revision"])
                if getattr(store,"storage",None):
                    store.storage.admit(0,final=True)
                write_json(manifests/(name+".json"),dict(files=specs,label=row["title"]))
                stage.rename(target)
                c.engines.models[name]=row
                c.engines.paths[name]=target
                c.installed.append(name)
                c.emit(dict(event="localModel",model={k:v for k,v in row.items() if k!="files"}))
                if c.quality:
                    c.quality.refresh(name)
                    c.quality.publish()
        result,message="installed","已导入本地 MLX 模型。首次自动推理时会校准。"
    except Cancelled:
        result,message="cancelled","已取消导入。"
    except (RunError,RuntimeError) as error:
        result,message="failed",str(error)
    except Exception:
        result,message="failed","无法导入。请选择可信的 MLX 对话模型，包含完整的半精度或仿射量化权重、分词器和对话模板。"
    # An exact match returned through Store._download, which already emitted
    # its own terminal event and released the transfer slot.
    with c.condition:
        store.current=None
        c.emit(dict(store.describe(),result=result,name=name,message=message))
        c.condition.notify_all()
