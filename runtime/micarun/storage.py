"""Library inventory, optional storage budget and consent-bound download cleanup."""
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import secrets
import shutil
import stat
import time

from .downloads import key
from .engines import RunError
from .machine import MIB
from .precision import estimate, write_json

STALE = "下载状态已变化，请刷新清单后重新确认。"
FULL = "超出模型存储预算，请调整预算或在模型库中释放空间。"
UNREADABLE = "无法完整读取模型目录，请检查存储权限。"
GROUPS = ("models", "copies", "downloads", "unfinished", "jobs", "media", "cache", "other")
OWNER = os.getuid()
MAX_FILES = 60000
MAX_MIB = 128 * 1024 * 1024
TTL = 180


def category(parts):
    first=parts[0]
    if first=="models":
        return "downloads" if len(parts)>1 and parts[1].startswith(".") else "models"
    if first=="precisions":
        return "copies"
    if first=="api-jobs" or first.startswith("jobs-"):
        return "jobs"
    if first=="unfinished":
        return "unfinished"
    if first in ("notes","voices","media","voices.json"):
        return "media"
    if first in ("kv-cache","cache","calibration"):
        return "cache"
    return "other"


@contextmanager
def directory(name, parent=None):
    fd=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def allocated(s, name):
    # Range downloads truncate the file to its final length before writing
    # the first chunk. Count only allocated extents for those sparse files.
    return min(s.st_size, s.st_blocks*512) if name.endswith(".part") else s.st_size


def scan(home, *, weights_only=False, temp=None):
    """No file contents, link traversal or double counting of hard links."""
    sizes={name:0 for name in GROUPS}
    seen=set()
    skipped=0
    visited=0
    incomplete=False
    def walk(fd,parts,media=False):
        nonlocal skipped,visited,incomplete
        if len(parts)>10:
            incomplete=True
            return
        with os.scandir(fd) as entries:
            for entry in entries:
                if not parts and weights_only and entry.name not in ("models","precisions"):
                    continue
                visited+=1
                if visited>MAX_FILES:
                    incomplete=True
                    return
                path=(*parts,entry.name)
                try:
                    s=entry.stat(follow_symlinks=False)
                    if stat.S_ISDIR(s.st_mode):
                        with directory(entry.name,fd) as child:
                            walk(child,path,media)
                    elif stat.S_ISREG(s.st_mode):
                        ident=(s.st_dev,s.st_ino)
                        if ident not in seen:
                            seen.add(ident)
                            group="media" if media else category(path)
                            sizes[group]+=allocated(s,entry.name) if group=="downloads" else s.st_size
                    else:
                        skipped+=1
                except OSError:
                    incomplete=True
    try:
        with directory(home) as fd:
            walk(fd,())
        if temp and not weights_only and temp!=home and home not in temp.parents and temp not in home.parents:
            with directory(temp) as fd:
                walk(fd,(),True)
    except OSError:
        incomplete=True
    return dict(sizes=sizes,totalBytes=sum(sizes.values()),skipped=skipped,incomplete=incomplete,
                modelBytes=sum(sizes[k] for k in ("models","copies","downloads")))


def stamp(s):
    return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)


def checked(s, folder):
    if (s.st_uid!=OWNER or (not stat.S_ISDIR(s.st_mode) if folder else
            (not stat.S_ISREG(s.st_mode) or s.st_nlink!=1))):
        raise ValueError("Unexpected item")
    return stamp(s)


@contextmanager
def candidate(home, model):
    """Pin directories by descriptor. Never accept a caller-supplied path."""
    name=model["id"]
    if not name or Path(name).name!=name or name.startswith("."):
        raise ValueError("Unexpected model")
    files={entry["name"] for entry in model["files"]}
    root=".partial-"+name
    with directory(home/"models") as parent, directory(root,parent) as folder:
        allowed={"files","download.json"} | {f+ext for f in files for ext in (".part",".map")}
        names=set(os.listdir(folder))
        if not names<=allowed or "download.json" not in names:
            raise ValueError("Unmanaged transfer")
        state={("",root):checked(os.fstat(folder),True)}
        amount=0
        for child in names:
            s=os.stat(child,dir_fd=folder,follow_symlinks=False)
            state[("",child)]=checked(s,child=="files")
            if child!="files":
                amount+=allocated(s,child)
        if state["","download.json"][2]>1024:
            raise ValueError("Invalid marker")
        with os.fdopen(os.open("download.json",os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,
                              dir_fd=folder),"rb") as handle:
            if checked(os.fstat(handle.fileno()),False)!=state["","download.json"]:
                raise ValueError("Changed marker")
            marker=json.loads(handle.read(1025))
        if (type(marker) is not dict or set(marker)!={"owner","key","received","intent"} or
                marker["owner"]!=name or marker["key"]!=key(model) or
                type(marker["received"]) is not int or not 0<=marker["received"]<=model["bytes"]):
            raise ValueError("Unrecognized transfer")
        with ExitStack() as stack:
            stage=None
            if "files" in names:
                stage=stack.enter_context(directory("files",folder))
                if checked(os.fstat(stage),True)!=state["","files"]:
                    raise ValueError("Changed directory")
                for f in os.listdir(stage):
                    if f not in files:
                        raise ValueError("Unexpected file")
                    state["files",f]=checked(os.stat(f,dir_fd=stage,follow_symlinks=False),False)
                    amount+=state["files",f][2]
            def erase():
                # Delete only listed regular files, never a recursive tree. Keep
                # the marker until the very end. New siblings are never removed.
                if checked(os.stat(root,dir_fd=parent,follow_symlinks=False),True)!=state["",root]:
                    raise ValueError("Changed directory")
                for (sub,f),previous in state.items():
                    if not sub and f in ("files",root,"download.json"):
                        continue
                    at=stage if sub else folder
                    if checked(os.stat(f,dir_fd=at,follow_symlinks=False),False)!=previous:
                        raise ValueError("Changed file")
                    os.unlink(f,dir_fd=at)
                if stage is not None:
                    if os.fstat(stage).st_ino!=os.stat("files",dir_fd=folder,follow_symlinks=False).st_ino:
                        raise ValueError("Changed stage")
                    os.rmdir("files",dir_fd=folder)
                if checked(os.stat("download.json",dir_fd=folder,follow_symlinks=False),False)!=state["","download.json"]:
                    raise ValueError("Changed marker")
                os.unlink("download.json",dir_fd=folder)
                os.rmdir(root,dir_fd=parent)
            yield state,amount,erase


class Storage:
    def __init__(self, store, home):
        self.store=store
        self.c=store.control
        self.home=Path(home)
        self.file=self.home/"storage-budget.json"
        self.ticket=None
        self.limit=0
        self.invalid=False
        if self.file.exists() or self.file.is_symlink():
            try:
                if self.file.is_symlink() or not self.file.is_file() or self.file.stat().st_size>1024:
                    raise ValueError()
                self.limit=self.validate(json.loads(self.file.read_bytes())["limitMiB"])
            except (OSError,ValueError,KeyError,TypeError,RunError):
                self.invalid=True

    @staticmethod
    def validate(amount):
        if type(amount) is not int or not 0<=amount<=MAX_MIB:
            raise RunError("请设置有效的模型存储预算。")
        return amount

    def check_copy(self,task):
        if self.limit and task.checkpoint:
            folder=task.checkpoint.stage
            extra=0 if self.home/"precisions" in folder.parents else sum(p.stat().st_size for p in folder.iterdir())
            self.admit(extra,final=True)

    def pending(self):
        current=self.store.current or {}
        amount=max(0,current.get("total",0)-current.get("bytes",0))
        for job in [*self.c.queue,*self.c.busy.values()]:
            if job.kind=="quantize":
                planned=estimate(self.c.engines.models[job.args["model"]],job.args["bits"])
                checkpoint=getattr(job,"checkpoint",None)
                if checkpoint and self.home/"precisions" in checkpoint.stage.parents:
                    # A transient conversion is already included in modelBytes.
                    staged=scan(checkpoint.stage)
                    if not staged["incomplete"]:
                        planned=max(0,planned-staged["totalBytes"])
                amount+=planned
        return amount

    def remaining(self, *, final=False, strict=False):
        with self.c.condition:
            if self.invalid:
                if strict:
                    raise RunError("请重新保存模型存储预算。")
                return 0
            if not self.limit:
                return None
            usage=scan(self.home,weights_only=True)
            if usage["incomplete"]:
                if strict:
                    raise RunError(UNREADABLE)
                return 0
            return self.limit*MIB-usage["modelBytes"]-(0 if final else self.pending())

    def admit(self,amount,*,final=False):
        room=self.remaining(final=final,strict=True)
        if room is not None and max(0,amount)>room:
            raise RunError(FULL)

    def preview(self):
        with self.c.condition:
            temp=getattr(self.c.engines,"temp",None)
            data=scan(self.home,temp=Path(temp) if temp else None)
            items={}
            rows=[]
            if not self.store.current:
                for name,model in self.c.engines.models.items():
                    if (model.get("bundled") or model.get("system") or model.get("imported") or
                            not model.get("files") or self.store._busy(name)):
                        continue
                    try:
                        with candidate(self.home,model) as (state,amount,_):
                            items[name]=state
                            rows.append(dict(model=name,bytes=amount))
                    except (OSError,ValueError,KeyError,TypeError,RecursionError):
                        continue
            token=secrets.token_hex(16)
            self.ticket=(token,time.monotonic()+TTL,items)
            return dict(data,limitMiB=self.limit, budgetInvalid=self.invalid, freeBytes=shutil.disk_usage(self.home).free,
                        pendingBytes=self.pending(),transferActive=bool(self.store.current),
                        candidates=rows,ticket=token,expiresIn=TTL)

    def request(self,op,msg):
        with self.c.condition:
            if op=="storageStatus":
                return self.preview()
            if msg.get("approved") is not True:
                raise RunError("请先确认本次存储操作。")
            if op=="storageBudget":
                amount=self.validate(msg.get("limitMiB"))
                write_json(self.file,dict(limitMiB=amount))
                self.limit,self.invalid=amount,False
                return dict(self.preview(),saved=True)
            ticket,self.ticket=self.ticket,None
            selected=msg.get("models")
            if (op!="storageClean" or self.store.current or not ticket or msg.get("ticket")!=ticket[0]
                    or time.monotonic()>ticket[1] or not isinstance(selected,list)
                    or not 1<=len(selected)<=min(128,len(ticket[2]))
                    or not all(isinstance(k,str) and k in ticket[2] for k in selected)
                    or len(set(selected))!=len(selected)):
                raise RunError(STALE)
            removed=0
            try:
                with ExitStack() as stack:
                    actions=[]
                    for name in selected:
                        if self.store._busy(name):
                            raise RunError(STALE)
                        model=self.c.engines.models[name]
                        state,amount,erase=stack.enter_context(candidate(self.home,model))
                        if state!=ticket[2][name]:
                            raise RunError(STALE)
                        actions.append(erase)
                        removed+=amount
                    for erase in actions:
                        erase()
            except (OSError,ValueError,KeyError,TypeError,RecursionError) as exc:
                raise RunError(STALE) from exc
            self.c.emit(self.store.describe())
            return dict(self.preview(),removedBytes=removed)
