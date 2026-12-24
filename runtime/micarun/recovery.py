"""Checkpoints shared by desktop jobs and opt-in jobs. Ordinary HTTP and live turns are ephemeral.

The private workspace contains only work already being produced. The atomic
journal names the last complete unit. A crash can leave newer partial files,
which are ignored. Nothing executes on startup or loads from a pickle.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
import uuid

from .engines import RunError
from .machine import MIB
from .planner import ID_PATTERN, validate
from .precision import write_json

SCHEMA = 1
KEY = re.compile("[0-9a-f]{32}")
KINDS = {"chat","asr","tts","video","generate","quantize"}
BAD = "进度文件不完整或版本不兼容，请移除后重新开始。"


def stream_digest(f):
    h=hashlib.sha256()
    while block:=f.read(2*MIB):
        h.update(block)
    return h.hexdigest()


def digest(path):
    if path.is_symlink() or not path.is_file():
        raise RunError(BAD)
    with path.open("rb") as f:
        return stream_digest(f)


def fingerprint(path):
    info=path.stat()
    if not path.is_file():
        raise RunError("找不到原始媒体文件。")
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns)


def encoded(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(",",":"),sort_keys=True,
                      allow_nan=False).encode()


def safe_workspace(folder):
    if folder.is_symlink() or not folder.is_dir():
        raise RunError(BAD)
    for item in folder.iterdir():
        if item.is_symlink() or not item.is_file() or item.stat().st_nlink!=1:
            raise RunError(BAD)


class Workspace:
    """The journal owns the directory. The worker owns only its open handles."""
    def __init__(self, root):
        self.name=str(root)
    def cleanup(self):
        pass


def workspace(task,base,prefix):
    if getattr(task,"record",None):
        return Workspace(task.record.work)
    return tempfile.TemporaryDirectory(prefix=prefix,dir=base)


class Record:
    def __init__(self, shelf, key):
        self.shelf=shelf
        self.key=key
        self.root=shelf.root/key
        self.work=self.root/"work"
        self.manifest=self.root/"task.json"
        self.sealed={}
        self.flushed=0
        self.frozen=False
        self.warned=False

    def owned(self):
        marker=self.root/".micarun-task"
        try:
            return (not self.shelf.root.is_symlink() and not self.root.is_symlink()
                    and not marker.is_symlink() and marker.is_file() and marker.stat().st_size==32
                    and marker.read_bytes()==self.key.encode())
        except OSError:
            return False

    def retry_later(self):
        """Detach the last complete save on a temporary engine/admission failure."""
        if self.frozen or not self.owned():
            return
        self.frozen=True
        self.shelf.index(self)
        self.shelf.publish()

    def discard(self):
        if not self.frozen and self.owned():
            # Atomically take the entry out of the recoverable set first.
            with tempfile.TemporaryDirectory(dir=self.shelf.root,prefix=".discard-") as dest:
                self.root.rename(Path(dest)/"owned")
            self.shelf.pending.pop(self.key,None)

    def create(self,job):
        if self.shelf.root.is_symlink():
            raise RunError(BAD)
        self.shelf.root.mkdir(mode=0o700,exist_ok=True)
        self.root.mkdir(mode=0o700)
        (self.root/".micarun-task").write_text(self.key)
        self.work.mkdir(mode=0o700)
        if job.kind in ("asr","video"):
            src=Path(job.args["path"])
            job.fingerprint=fingerprint(src)  # stable identity for a new session
            cache=self.shelf.temp
            # App-created recordings and extracted audio normally vanish on
            # exit. Preserve only those assets needed by this pending task.
            if cache and src.resolve().is_relative_to(cache) and job.kind=="asr":
                if (src.stat().st_size>250*MIB or src.is_symlink()
                        or not re.fullmatch(r"\.[a-zA-Z0-9]{1,10}",src.suffix)):
                    raise RunError(BAD)
                dst=self.root/("input"+src.suffix.lower())
                shutil.copyfile(src,dst)
                job.args["path"]=str(dst)
                job.fingerprint=fingerprint(dst)
        self.save(job)

    def seal(self,name):
        self.sealed[name]=digest(self.work/name)

    def remember_frame(self, job, data):
        name=f'frame-{data["index"]}.json'
        write_json(self.work/name,data)
        self.seal(name)

    def save(self,job):
        if self.frozen:
            return
        if not self.owned():
            raise RunError(BAD)
        model=job.args.get("model")
        row=self.shelf.models.get(model,{})
        motion=None
        if job.kind=="generate" and job.checkpoint:
            cp=job.checkpoint
            motion=dict(peaks=cp.peaks,times=cp.times,hashes={str(k):v for k,v in cp.hashes.items()})
        saved_args=job.args
        if job.kind=="chat" and job.prefix and job.window.get("context"):
            # Legacy readers need the effective settings. Only new, explicitly
            # marked Auto records may rebuild 16-bit KV at a lower precision.
            saved_args=dict(job.args,contextWindow=job.window["context"],kvBits=job.window["kvBits"])
        state=dict(schema=SCHEMA, id=job.id, kind=job.kind, args=saved_args,
                   background=job.background, time=int(time.time()), cursor=job.cursor,
                   fingerprint=job.fingerprint, progress=job.progress, motion=motion,
                   revision=row.get("revision"), bits=job.bits, mode=job.precision_modes.get(model),
                   prefix=job.prefix, pieces=job.pieces, reloads=job.reloads,
                   transitions=job.transitions, adaptive=job.adaptive,
                   finalBits=job.final_bits, fixedTail=job.fixed_tail, percent=job.percent,
                   artifacts=self.sealed)
        if job.kind=="chat" and job.prefix and job.window.get("context"):
            if not job.args.get("kvBits") and job.window["kvBits"]==16:
                state["kvAuto"]=True
            if job.kv_change:
                state["kvChange"]=job.kv_change
        payload=encoded(state)
        if len(payload)>4*MIB:
            raise RunError(BAD)
        write_json(self.manifest,dict(task=state,checksum=hashlib.sha256(payload).hexdigest()))
        self.flushed=time.monotonic()

    def flush(self,job,*,force=False):
        if not force and time.monotonic()-self.flushed<.4:
            return
        try:
            self.save(job)
        except (OSError,ValueError,RunError):
            if not self.warned:
                self.warned=True
                self.shelf.emit(dict(event="notice",message="本机无法保存最新进度，任务仍在运行。"))

    def read(self):
        if (not self.owned() or self.manifest.is_symlink() or not self.manifest.is_file()
                or self.manifest.stat().st_size>8*MIB):
            raise RunError(BAD)
        entry=json.loads(self.manifest.read_bytes())
        s=entry["task"]
        if (hashlib.sha256(encoded(s)).hexdigest()!=entry.get("checksum")
                or s["schema"]!=SCHEMA or s["kind"] not in KINDS or not ID_PATTERN.fullmatch(s["id"])
                or type(s["cursor"])!=int or not 0<=s["cursor"]<=86_400_000
                or type(s["time"])!=int or not 0<=s["time"]<2**40
                or type(s["percent"])!=int or not 0<=s["percent"]<=100
                or type(s["background"])!=bool or not isinstance(s["args"],dict)
                or not isinstance(s["progress"],dict) or not isinstance(s["artifacts"],dict)
                or not isinstance(s["pieces"],list) or not isinstance(s["prefix"],list)
                or not isinstance(s["fingerprint"],list) or not isinstance(s["reloads"],list)
                or type(s.get("adaptive",False))!=bool or not isinstance(s.get("transitions",[]),list)
                or not all(isinstance(row,dict) for row in s.get("transitions",[]))
                or type(s["bits"])!=int or s["bits"] not in (0,1,2,3,4,5,6,7,8,16,32)):
            raise RunError(BAD)
        return s

    def preview(self,s):
        return dict(key=self.key,kind=s["kind"],model=s["args"].get("model",""),
                    cursor=s["cursor"],time=s["time"],percent=s["percent"],
                    total=s["progress"].get("total",0))

    def validate(self,s,control):
        safe_workspace(self.work)
        args=validate(s["kind"],s["args"])
        model=args.get("model")
        encoding_only=s["kind"]=="generate" and s["cursor"]==5
        if s["revision"] and not encoding_only and (model not in control.installed
                              or self.shelf.models[model]["revision"]!=s["revision"]):
            raise RunError("请先恢复原任务使用的模型版本。")
        if s["kind"] in ("asr","video"):
            path=Path(args["path"])
            if not path.is_file() or fingerprint(path)!=tuple(s["fingerprint"]):
                raise RunError("原始媒体文件已移动或更改，无法继续。")
        if s["kind"]=="chat":
            if (s["cursor"]!=len(s["prefix"]) or len(s["prefix"])>args["maxTokens"]
                    or any(type(n)!=int or n<0 or n>=2**31 for n in s["prefix"])
                    or not all(isinstance(x,str) for x in s["pieces"])):
                raise RunError(BAD)
            if "kvAuto" in s and (s["kvAuto"] is not True or not s["cursor"]
                    or args.get("kvBits")!=16 or not args.get("contextWindow")):
                raise RunError(BAD)
            if "kvChange" in s:
                change=s["kvChange"]
                if (not isinstance(change,dict) or set(change)!=
                        {"kvBeforeBits","kvChangeToken","kvChangeReason","kvReservationDelta"}
                        or args.get("kvBits")!=8 or not args.get("contextWindow")
                        or type(change["kvBeforeBits"])!=int or change["kvBeforeBits"]!=16
                        or type(change["kvChangeToken"])!=int or not 0<change["kvChangeToken"]<=s["cursor"]
                        or type(change["kvReservationDelta"])!=int or not 0<change["kvReservationDelta"]<2**48
                        or change["kvChangeReason"] not in ("resume","pressure","budget")):
                    raise RunError(BAD)
        if s["kind"]=="asr":
            progress=s["progress"]
            samples=progress.get("samples",0)
            if (type(samples)!=int or not 0<=samples<=7200*16000 or
                    round(samples*1000/16000)!=s["cursor"]):
                raise RunError(BAD)
            last=0
            for span in progress.get("segments",[]):
                if (not isinstance(span["text"],str) or type(span["from"])!=int
                        or type(span["to"])!=int or not last<=span["from"]<span["to"]<=s["cursor"]):
                    raise RunError(BAD)
                last=span["to"]
        if s["kind"]=="quantize":
            progress=s["progress"]
            if (s["bits"]!=args["bits"] or s["cursor"]>100
                    or (progress.get("refine") and (s["bits"]!=4
                        or progress.get("initialGroup") not in (64,128) or "initialCheck" not in progress))):
                raise RunError(BAD)
        for name,checksum in s["artifacts"].items():
            if (not re.fullmatch(r"[a-z0-9._-]{1,80}",name)
                    or name.startswith(".") or digest(self.work/name)!=checksum):
                raise RunError(BAD)
        if s["kind"]=="tts":
            # Never reconnect live playback or resend already heard samples.
            args["stream"]=False
            from .speech import split_text
            if len(s["pieces"])!=s["cursor"] or s["cursor"]>len(split_text(args["text"])):
                raise RunError(BAD)
            for i in range(s["cursor"]):
                rate,peak=s["pieces"][i]
                if (rate not in (24000,44100,48000) or type(peak)!=int or peak<0 or
                        f"{i}.pcm" not in s["artifacts"] or (self.work/f"{i}.pcm").stat().st_size%2):
                    raise RunError(BAD)
        if s["kind"]=="video":
            if s["cursor"]>120 or any(f"frame-{i}.json" not in s["artifacts"] for i in range(s["cursor"])):
                raise RunError(BAD)
        if s["kind"]=="generate":
            if s["cursor"]>5 or s["finalBits"] not in (0,6,8,16):
                raise RunError(BAD)
            cp=s["motion"]
            if (s["cursor"] and not cp) or cp and (
                    len(cp["times"])!=4 or len(cp["peaks"])!=3
                    or any(type(n)!=int or n<0 for n in cp["times"]+cp["peaks"])
                    or set(cp["hashes"])!={str(i) for i in range(1,min(4,s["cursor"])+1)}):
                raise RunError(BAD)
            for i in range(1,s["cursor"]+1):
                if (f"state-{i}.safetensors" if i<5 else "frames.rgb") not in s["artifacts"]:
                    raise RunError(BAD)
            if encoding_only:
                # No weights or latent files are interpreted by the MP4 writer.
                from .motion_spec import PROFILES
                w,h,frames,_,_=PROFILES[args["profile"]]
                if (self.work/"frames.rgb").stat().st_size!=w*h*frames*3:
                    raise RunError(BAD)
        return args

    def populate(self,job,s):
        from .speech import VoiceCheckpoint
        from .generation import Checkpoint
        name=job.args.get("model")
        bits=s["bits"]
        row=self.shelf.models.get(name,{})
        if (job.kind in ("chat","asr") and bits and bits!=row.get("bits")
                and (name,bits) not in job.variants):
            raise RunError("请先恢复原任务使用的精度副本。")
        if s["mode"] is not None:
            job.precision_modes[name]=s["mode"]
        job.bits=bits
        job.reloads=s["reloads"]
        job.transitions=s.get("transitions",[])
        if job.kind=="generate":
            job.adaptive=s.get("adaptive",job.adaptive)
        job.cursor=s["cursor"]
        job.progress=s["progress"]
        job.final_bits=s["finalBits"]
        job.fixed_tail=s["fixedTail"]
        job.percent=s["percent"]
        job.pieces=s["pieces"]
        job.prefix=s["prefix"]
        if job.kind=="chat" and job.prefix:
            # Missing permission means a legacy or manually pinned checkpoint.
            # A prior 8-bit prefix also stays pinned through all future resumes.
            if job.args.get("contextWindow") and job.args.get("kvBits") in (8,16):
                job.window=dict(context=job.args["contextWindow"],kvBits=job.args["kvBits"])
            if s.get("kvAuto"):
                job.args["kvBits"]=0
            job.kv_change=s.get("kvChange",{})
        job.fingerprint=tuple(tuple(i) if isinstance(i,list) else i for i in s["fingerprint"])
        job.resumed=1
        job.record=self
        self.sealed=s["artifacts"]
        if job.kind=="tts":
            job.checkpoint=VoiceCheckpoint(None,job)
        if job.kind=="generate" and s["motion"]:
            cp=job.checkpoint=Checkpoint(None,job)
            cp.times=s["motion"]["times"]
            cp.peaks=s["motion"]["peaks"]
            cp.hashes={int(k):v for k,v in s["motion"]["hashes"].items()}
        if job.kind=="asr" and job.cursor and bits:
            job.precision_modes[name]=str(bits)
        self.shelf.pending.pop(self.key,None)

    def announce(self,job):
        args={k:v for k,v in job.args.items() if k!="path"}
        self.shelf.emit(dict(event="restoring",id=job.id,kind=job.kind,args=args,background=job.background,
                             cursor=job.cursor,model=job.args.get("model",""),bits=job.bits,
                             text="".join(job.pieces) if job.kind=="chat" else "",
                             media=Path(job.args.get("path","")).name))
        if job.kind=="video":
            for i in range(job.cursor):
                frame=json.loads((self.work/f"frame-{i}.json").read_bytes())
                self.shelf.emit(dict(frame,event="frame",id=job.id,kind="video"))
        self.shelf.publish()


class Recovery:
    def __init__(self,data,models,emit,temp=None):
        self.root=Path(data)/"unfinished"
        self.temp=Path(temp).resolve() if temp else None
        self.emit,self.models=emit,models
        self.pending={}
        if self.root.is_dir() and not self.root.is_symlink():
            for item in self.root.iterdir():
                if KEY.fullmatch(item.name):
                    self.index(Record(self,item.name))

    def index(self,record):
        try:
            self.pending[record.key]=record.preview(record.read())
        except (OSError,RunError,KeyError,TypeError,ValueError,AttributeError,RecursionError,OverflowError):
            if record.owned():
                self.pending[record.key]=dict(key=record.key,invalid=True,time=0)

    def publish(self):
        self.emit(dict(event="recovery",items=sorted(self.pending.values(),key=lambda i:-i["time"])))

    def begin(self,job):
        record=Record(self,uuid.uuid4().hex)
        try:
            record.create(job)
        except Exception:
            record.discard()
            raise
        job.record=record

    def handle(self,control,key,remove=False):
        if not isinstance(key,str) or not KEY.fullmatch(key) or key not in self.pending:
            raise RunError("没有可恢复的任务。")
        r=Record(self,key)
        if remove:
            r.discard()
            self.publish()
            return
        try:
            state=r.read()
            args=r.validate(state,control)
            # Same-session retry gets its own UI identity. Completed jobs and
            # generated media from earlier attempts keep their original IDs.
            ident=state["id"]
            if ident in control.recent:
                ident=uuid.uuid4().hex
            control.submit(ident,state["kind"],args,state["background"],restore=(r,state))
        except (TypeError,ValueError,KeyError,IndexError,AttributeError,RecursionError,OSError) as ex:
            raise RunError(BAD) from ex
