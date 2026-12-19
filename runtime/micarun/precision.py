"""Per-model preferences and file ownership. This module never imports MLX."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from .catalog import valid, expected_files, Cancelled
from .elastic import ELASTIC_ID, NINE
from .engines import RunError, TaskInterrupt, IntegrityError
from .machine import MIB
from .motion_spec import MODEL as VIDEO
from .repack import INDEX, WEIGHTS
from .routing import WHISPER

TEXT = {"qwen3-06-4bit", "qwen3-06-8bit", "qwen3-4b-instruct", "qwen3-8b-4bit",
        "qwen3-14b-4bit", NINE}
RECIPE = 1
ON_DEMAND = "auto4"
SPEECH_FILE = "ggml-base.bin"
SPEECH_SIZES = {5:55295433, 8:81768585}


def targets(model):
    if model["id"]==WHISPER:
        return (8,5)
    if model["id"] in TEXT:
        return (6,4,3) if model["bits"]==8 else (3,)
    return ()


def modes(model):
    if model["id"] == ELASTIC_ID:
        return ("auto","source","light","compact")
    if model["id"] == VIDEO:
        return ("auto","8","6")
    if not targets(model):
        return (str(model["bits"]),)
    optional=(ON_DEMAND,) if 4 in targets(model) else ()
    return ("auto",*optional,str(model["bits"]),*(str(b) for b in targets(model)))


def estimate(model, bits):
    if model["id"]==WHISPER:
        return SPEECH_SIZES[bits]
    # Layout-specific estimates for the pinned recipe include auxiliary files
    # and leave out the vision tower in text-only copies.
    expected = model.get("precisionBytes", {}).get(str(bits))
    if expected:
        return expected
    # Upper estimate. Each group of 64 values has a 16 bit scale and bias.
    # Keep a margin for metadata, tokenizer and untouched parameters.
    weights=sum(f["bytes"] for f in model["files"] if f["name"].endswith(".safetensors"))
    ratio=(64*bits+32)/(64*model["bits"]+32)
    return model["bytes"]-weights + int(weights*(ratio+.015)) + MIB


def reservation(model, size=None):
    """Model charge for admission, including KV and activation headroom."""
    original=model["estimateMiB"] * MIB
    if not size:
        return original
    saved=max(0,model["bytes"]-size)
    return max(original//3, original - saved*9//10)


def reservations(model):
    if not model.get("estimateMiB"):
        return {}
    if not targets(model):
        return {str(model["bits"]): reservation(model)} if model["kind"] in ("tts","asr") else {}
    result={str(model["bits"]):reservation(model)}
    for bits in targets(model):
        result[str(bits)]=reservation(model,estimate(model,bits))
    return result


def auxiliary(model):
    return [s for s in model["files"] if not s["name"].endswith(".safetensors")
            and s["name"] not in (INDEX,"config.json",SPEECH_FILE)]


def record_files(model):
    if model["id"]==WHISPER:
        return {SPEECH_FILE}
    return {WEIGHTS,INDEX,"config.json",*(s["name"] for s in auxiliary(model))}


def hash_file(path, interrupt):
    digest=hashlib.sha256()
    with path.open("rb") as f:
        while block:=f.read(2*MIB):
            if interrupt.is_set():
                raise Cancelled
            digest.update(block)
    return dict(name=path.name,bytes=path.stat().st_size,sha256=digest.hexdigest())


def write_json(path, value):
    if path.is_symlink() or path.parent.is_symlink():
        raise OSError("Unexpected symbolic link")
    with tempfile.NamedTemporaryFile(dir=path.parent,mode="w",delete=False) as out:
        tmp=Path(out.name)
        json.dump(value,out,separators=(",",":"))
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


class PrecisionBank:
    """Versions are scoped to a pinned source revision, and never overwrite it."""
    def __init__(self, data, models):
        self.root=Path(data)/"precisions"
        self.prefs=Path(data)/"precision.json"
        self.models=models
        self.versions={}
        self.errors={}
        self.selected={}
        for name, model in models.items():
            for bits in targets(model):
                if not os.path.lexists(self.path(name,bits)):
                    continue
                try:
                    self.versions[name,bits]=self.read(name,bits)
                except RunError:
                    self.errors[name,bits]=True
        try:
            if self.prefs.is_symlink() or self.prefs.stat().st_size>16384:
                return
            chosen=json.loads(self.prefs.read_text())
            if isinstance(chosen,dict):
                for name,mode in chosen.items():
                    if self.selectable(name,mode):
                        self.selected[name]=mode
        except (OSError,ValueError,TypeError):
            pass

    def path(self, name, bits):
        return self.root/(name+"-q"+str(bits))

    def read(self, name, bits):
        src=self.models[name]
        folder=self.path(name,bits)
        marker=folder/".micarun"
        try:
            if (self.root.is_symlink() or folder.is_symlink() or marker.is_symlink()
                or not marker.is_file() or marker.stat().st_size>65536):
                raise ValueError()
            record=json.loads(marker.read_text())
            if (record["recipe"]!=RECIPE or record["source"]!=name or record["bits"]!=bits
                or record["revision"]!=src["revision"] or bits not in targets(src)):
                raise ValueError()
            specs=record["files"]
            if (not isinstance(specs,list) or len(specs)!=len(record_files(src))
                    or {s["name"] for s in specs}!=record_files(src)):
                raise ValueError()
            files={s["name"]:s for s in specs}
            for item in auxiliary(src):
                if files[item["name"]]!=item:
                    raise ValueError()
            for item in specs:
                if type(item["bytes"]) is not int or item["bytes"]<=0:
                    raise ValueError()
                if item["name"] in {SPEECH_FILE,WEIGHTS,INDEX,"config.json"}:
                    if not isinstance(item.get("sha256"),str) or len(item["sha256"])!=64:
                        raise ValueError()
            version=dict(src,files=specs,bits=bits,bytes=sum(f["bytes"] for f in specs))
            if not valid(version,folder,full=False):
                raise ValueError()
            return version
        except (ValueError,TypeError,KeyError,OSError) as ex:
            raise RunError("该精度的本地文件不完整，请检查模型目录。") from ex

    def selectable(self, name, mode):
        if type(name) is not str or name not in self.models or type(mode) is not str:
            return False
        model=self.models[name]
        if mode not in modes(model):
            return False
        if mode == ON_DEMAND:
            return (name,4) not in self.versions and (name,4) not in self.errors
        return not mode.isdigit() or int(mode) not in targets(model) or (name,int(mode)) in self.versions

    def save(self, name, mode):
        if not self.selectable(name,mode):
            raise RunError("精度不可用，请先生成本地副本。")
        updated={**self.selected,name:mode}
        try:
            write_json(self.prefs,updated)
        except OSError as ex:
            raise RunError("精度设置无法保存，请检查本机存储。") from ex
        self.selected=updated

    def information(self):
        return {key:dict(mode=self.selected.get(key),
                         choices=tuple(m for m in modes(row) if m!=ON_DEMAND or self.selectable(key,m)),
                         estimates={str(n):estimate(row,n) for n in targets(row)},
                         reservations=reservations(row),
                         versions={str(n):self.versions[key,n]["bytes"] for n in targets(row)
                                   if (key,n) in self.versions},
                         damaged=[str(n) for n in targets(row) if (key,n) in self.errors])
                for key,row in self.models.items()}

    def available(self):
        return {key:spec["bytes"] for key,spec in self.versions.items()}

    def validate_new(self, name, bits):
        if (type(name) is not str or name not in self.models or type(bits) is not int
                or bits not in targets(self.models[name])):
            raise RunError("当前权重不支持这种量化。")
        if self.root.is_symlink() or os.path.lexists(self.path(name,bits)):
            raise RunError("目标精度目录已存在，已保留原文件。")

    def remove(self,name,bits):
        if (type(name) is not str or type(bits) is not int or (name,bits) not in self.versions):
            raise RunError("只能移除由本应用生成的精度副本。")
        version=self.read(name,bits)
        folder=self.path(name,bits)
        if version!=self.versions[name,bits] or not expected_files(version,folder):
            raise RunError("副本已变化，未删除任何文件。")
        if self.selected.get(name)==str(bits):
            self.save(name,"auto")
        with tempfile.TemporaryDirectory(prefix=".discard-",dir=self.root) as tmp:
            folder.rename(Path(tmp)/"owned")
            del self.versions[name,bits]

    def finish(self, task):
        """Called under the scheduler lock after its final cancellation check."""
        name,bits=task.args["model"],task.args["bits"]
        self.validate_new(name,bits)
        folder=self.path(name,bits)
        task.checkpoint.stage.rename(folder)
        try:
            self.versions[name,bits]=self.read(name,bits)
            self.save(name,"auto" if task.args.get("useAuto") else str(bits))
        except Exception:
            self.versions.pop((name,bits),None)
            folder.rename(task.checkpoint.stage)
            raise

    def begin(self, task, source):
        name,bits=task.args["model"],task.args["bits"]
        self.validate_new(name,bits)
        model=self.models[name]
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        if self.root.is_symlink() or shutil.disk_usage(self.root).free < estimate(model,bits)+512*MIB:
            raise RunError("本机剩余空间不足，已保留源权重。")
        work=task.checkpoint=Preparation(self.root)
        interrupt=TaskInterrupt(task)
        if not valid(model,source,cancel=interrupt):
            raise IntegrityError(name)
        for spec in auxiliary(model):
            if interrupt.is_set():
                raise Cancelled
            shutil.copyfile(source/spec["name"],work.stage/spec["name"])
        return work.stage

    def seal(self,task):
        name,bits=task.args["model"],task.args["bits"]
        folder=task.checkpoint.stage
        model=self.models[name]
        interrupt=TaskInterrupt(task)
        aux={s["name"]:s for s in auxiliary(model)}
        files=[]
        for item in sorted(record_files(model)):
            path=folder/item
            if path.is_symlink() or not path.is_file() or not path.stat().st_size:
                raise RunError("精度副本不完整，未保存。")
            if item in aux:
                from .catalog import matches
                if not matches(path,aux[item],cancel=interrupt):
                    raise RunError("分词文件校验失败。")
                files.append(aux[item])
            else:
                files.append(hash_file(path,interrupt))
        record=dict(recipe=RECIPE,source=name,bits=bits,revision=model["revision"],files=files)
        write_json(folder/".micarun",record)
        return sum(f["bytes"] for f in files)


class Preparation:
    def __init__(self,root):
        self.owner=tempfile.TemporaryDirectory(prefix=".prepare-",dir=root)
        self.stage=Path(self.owner.name)/"model"
        self.stage.mkdir(mode=0o700)

    def cleanup(self):
        self.owner.cleanup()
