"""Opt-in local API jobs. Only explicit submissions can create this private shelf."""
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import tempfile
import time

from .api_inputs import (Problem, need, object_from, chat_request, generation_request,
                         speech_request, video_request, audio_request, safe_data)
from .chat_contract import Output, ContractError
from .engines import RunError
from .fairness import identity
from .json_contract import normalize
from .machine import MIB
from .precision import write_json
from .recovery import Record, KEY, BAD, digest, encoded, fingerprint, stream_digest

JOBS = b"/v1/jobs"
JOB_MEDIA = {b"/v1/jobs/audio/transcriptions":"asr", b"/v1/jobs/videos/analysis":"video"}
JOB_URL = re.compile(rb"/v1/jobs/job_([0-9a-f]{32})(?:/(pause|resume|cancel|result))?")
LIFETIME = 7*86400
MAX_JOBS = 32
KINDS = ("chat","asr","video","tts","generate")
CURSOR_UNITS = {"chat":"tokens","asr":"milliseconds","video":"frames","tts":"segments","generate":"steps"}
TERMINAL = ("completed","cancelled","failed")
EXCEPTIONS = (OSError, ValueError, AttributeError, TypeError, KeyError, IndexError,
              OverflowError, RecursionError, RunError, Problem)
SUFFIX = {"tts":".wav","generate":".mp4"}
MIME = {"tts":"audio/wav","generate":"video/mp4"}


def route(target, method):
    """Return (expects body, is media, key, action) for recognized URLs."""
    if target == JOBS:
        need(method in (b"GET",b"POST"), "方法不支持。",405)
        return method==b"POST",False,"","submit" if method==b"POST" else "list"
    if target in JOB_MEDIA:
        need(method==b"POST","方法不支持。",405)
        return True,True,"","submit"
    match=JOB_URL.fullmatch(target)
    if not match:
        return None
    action=match[2].decode() if match[2] else "delete" if method==b"DELETE" else "get"
    expected = {"delete":b"DELETE","pause":b"POST","resume":b"POST","cancel":b"POST"}.get(action,b"GET")
    need(method==expected,"方法不支持。",405)
    return False,False,match[1].decode(),action


def submission(c,target,ctype,raw,defaults,available,installed):
    payload = preset = None
    if target in JOB_MEDIA:
        kind=JOB_MEDIA[target]
        if kind=="asr":
            data,ext,language,model=audio_request(ctype,raw,defaults["asr"])
            options=dict(language=language,model=model)
        else:
            data,options=video_request(ctype,raw,defaults)
            ext=".mp4"
            need(not options["audio"] or options["audioModel"] in available["asr"],
                 "字幕识别模型尚未就绪。",404)
        args=safe_data(kind,path="/input"+ext,**options)
        payload=(data,ext)
    else:
        item=object_from(raw,{"kind","request"})
        kind=item.get("kind")
        body=item.get("request")
        need(kind in ("chat","tts","generate") and isinstance(body,dict))
        raw=encoded(body)
        if kind=="chat":
            args,stream,_=chat_request(raw,defaults["chat"])
            need(args["model"]!="apple-foundation","系统模型只支持实时请求。")
            need(not stream,"持久作业只返回完整结果，请关闭 stream。")
        elif kind=="tts":
            args=speech_request(raw,defaults["tts"],c.voices,installed)
            need(not args["stream"],"持久作业请使用完整 WAV。")
            if body.get("voice","").startswith("preset_"):
                preset=body["voice"]
        else:
            args=generation_request(raw,defaults["generate"],available["generate"])
    need(args["model"] in available[kind],"指定模型未安装或不支持此接口。",404)
    return kind,args,payload,preset


def progress(phase, cursor, work):
    """Expose only the committed position, never prompts, paths or intermediate text."""
    if phase not in KINDS or type(cursor) is not int or not 0<=cursor<=86_400_000:
        raise RunError(BAD)
    fields=dict(phase=phase,cursor=cursor,cursor_unit=CURSOR_UNITS[phase])
    # The chat max_tokens is a ceiling, not a known length.
    total=5 if phase=="generate" else work.get("total") if phase!="chat" else None
    if type(total) is int and 0<total<=86_400_000 and cursor<=total:
        fields["total"]=total
    return fields


def read_file(path,limit):
    if (path.is_symlink() or not path.is_file() or path.stat().st_nlink!=1
            or path.stat().st_size>limit):
        raise RunError(BAD)
    return json.loads(path.read_bytes())


def contract_from(state):
    """Re-validate the saved output schema before allowing guided generation."""
    saved=state["args"]["contract"]
    tools={k:dict(parameters=normalize(f["parameters"])) for k,f in saved["tools"].items()
           if re.fullmatch(r"[A-Za-z0-9_-]{1,64}",k)}
    if len(tools)!=len(saved["tools"]) or len(tools)>16 or type(saved["required"]) is not bool:
        raise RunError(BAD)
    return dict(tools=tools,required=saved["required"],schema=None if tools else normalize(saved["schema"]))


class Journal(Record):
    """The scheduler owns inference. This shelf owns the result until deletion."""
    def __init__(self,shelf,key):
        super().__init__(shelf,key)
        self.status=self.root/"status.json"
        self.job=None
        self.meta={}
        self.last_progress=0.0
        self.pause_requested=False
        self.prepared_result=None

    def discard(self):
        # Controller.discard releases worker resources before delivering completion.
        # The job sink handles the separate result transaction.
        pass

    def retry_later(self):
        # The controller calls this when an admitted task has a checkpoint
        # but cannot currently continue (for example, model no longer present).
        # Keep it on this shelf for an explicit retry, never the desktop shelf.
        if self.owned():
            self.frozen=True

    def announce(self,job):
        self.job=job

    @property
    def queue_owner(self):
        # Internal turn identity only. Keep it off task status, events and logs.
        return self.meta.get("owner")

    def attach(self,job):
        self.job=job
        if job.kind in ("video","asr"):
            job.fingerprint=fingerprint(Path(job.args["path"]))
        job.record=self
        self.save(job)

    def destroy(self):
        self.frozen=False
        super().discard()

    def create_dir(self,kind,args,payload,preset,owner=None):
        self.root.mkdir(mode=0o700)
        (self.root/".micarun-task").write_text(self.key)
        self.work.mkdir(mode=0o700)
        if payload:
            data,ext=payload
            path=self.root/("input"+ext)
            with path.open("xb") as out:
                out.write(data)
            args["path"]=str(path)
        self.meta=dict(kind=kind,model=args["model"],created_at=int(time.time()),
                       precision=args.get("precision",""),preset=preset)
        if owner is not None:
            self.meta["owner"]=owner
        self.set_status("queued")

    def set_status(self,status,**fields):
        if not self.owned():
            raise RunError(BAD)
        now=int(time.time())
        meta=dict(self.meta,status=status,updated_at=now,expires_at=now+LIFETIME,**fields)
        if "error" not in fields:
            meta.pop("error",None)
        if self.job:
            if self.job.kind!=self.meta.get("phase") and "total" not in fields:
                meta.pop("total",None)
            meta["phase"]=self.job.kind
            meta["bits"]=self.job.bits
            meta["phase_model"]=self.job.args["model"]
        write_json(self.status,meta)
        self.meta=meta

    def load_meta(self):
        if not self.owned():
            raise RunError(BAD)
        meta=read_file(self.status,8192)
        if "owner" in meta and not re.fullmatch("[a-f0-9]{64}",meta["owner"]):
            raise RunError(BAD)
        if (meta["kind"] not in KINDS or meta["status"] not in (*TERMINAL,"queued","running","paused")
                or not isinstance(meta["model"],str) or not re.fullmatch("[a-zA-Z0-9_-]{1,72}",meta["model"])
                or any(type(meta[k]) is not int for k in ("created_at","updated_at","expires_at"))):
            raise RunError(BAD)
        phase=meta.get("phase",meta["kind"])
        if ((phase!=meta["kind"] and (meta["kind"],phase)!=("video","asr"))
                or ("phase_model" in meta and not re.fullmatch("[a-zA-Z0-9_-]{1,72}",meta["phase_model"]))
                or type(meta.get("bits",0)) is not int or not 0<=meta.get("bits",0)<=32
                or any(not 0<=meta[k]<2**40 for k in ("created_at","updated_at","expires_at"))
                or type(meta.get("cursor",0)) is not int or not 0<=meta.get("cursor",0)<=86_400_000
                or ("error" in meta and meta["error"] not in ("inference_failed","schema_mismatch","storage_or_inference_error","retry_available"))):
            raise RunError(BAD)
        if meta["status"]=="completed":
            if (type(meta.get("size")) is not int or not 0<meta["size"]<2**40
                    or not re.fullmatch(r"[0-9a-f]{64}",meta.get("sha256",""))
                    or meta.get("content_type")!=MIME.get(meta["kind"],"application/json")):
                raise RunError(BAD)
        self.meta=meta
        if meta["status"] not in TERMINAL:
            s=self.read()
            if phase!=s["kind"]:
                meta.pop("phase_model",None)
                meta.pop("total",None)
            phase=s["kind"]
            if phase!=meta["kind"] and (meta["kind"],phase)!=("video","asr"):
                raise RunError(BAD)
            # Use the validated status model, not arbitrary checkpoint fields.
            meta.update(status="paused",bits=s["bits"],**progress(phase,s["cursor"],s["progress"]))
        else:
            self.trim()

    def trim(self):
        """After terminal commit, drop the prompt, inputs and bulky intermediate files."""
        if not self.owned():
            return
        keep={".micarun-task","status.json"}
        if self.meta["status"]=="completed":
            keep.add("result"+SUFFIX.get(self.meta["kind"],".json"))
        for item in self.root.iterdir():
            if item.name not in keep:
                if item.is_symlink() or item.is_file():
                    item.unlink()
                elif item.name=="work" and item.is_dir():
                    shutil.rmtree(item)

    @property
    def cancelling(self):
        # Acknowledged cancellation is terminal on disk, even if the worker
        # has not stopped using the private input directory yet.
        return self.job is not None and self.meta["status"] == "cancelled"

    def request_cancel(self):
        if self.cancelling:
            return
        try:
            self.set_status("cancelled", **progress(self.job.kind, self.job.cursor, self.job.progress))
        except EXCEPTIONS as exc:
            raise Problem(507, "无法记录取消操作，请检查作业目录和剩余磁盘空间。") from exc
        self.pause_requested = False
        self.shelf.control.cancel(self.job.id)

    def view(self):
        details={k:self.meta[k] for k in ("kind","model","created_at","updated_at","expires_at","status",
                                          "error","cursor","content_type","size","bits","phase_model") if k in self.meta}
        if self.job:
            details.update(attempt=self.job.resumed,**progress(self.job.kind,self.job.cursor,self.job.progress))
            # Stable, scoped machine codes only. Worker labels may contain input.
            if self.cancelling:
                # A live caller may delete only after the worker has drained.
                details.update(status="running", wait_code="cancelling")
            elif self.pause_requested:
                details["wait_code"]="saving"
            elif self.job.cancel.is_set():
                details["wait_code"]="cancelling"
            elif self.job.wait_code:
                details["wait_code"]=self.job.wait_code
                details["status"]="queued"
        elif "cursor" in details:
            details.update(progress(self.meta.get("phase",self.meta["kind"]),details["cursor"],self.meta))
        if details["status"]=="paused":
            details["wait_code"]="resumeRequired"
        return dict(id="job_"+self.key,object="local.job",**details)

    def run(self,kind,args,state=None):
        self.frozen=False
        self.pause_requested=False
        kwargs={"restore":(self,state)} if state is not None else {"journal":self}
        kwargs["account"]=identity(self.shelf.client,self.queue_owner or "anonymous")
        if self.shelf.client:
            kwargs.update(client=self.shelf.client, precision=self.meta.get("precision") or "auto")
        self.shelf.control.submit("async-"+secrets.token_hex(12),kind,args,True,sink=self.receive,**kwargs)

    def resume(self):
        state=self.read()
        kind=state["kind"]
        if kind!=self.meta["kind"] and not (kind=="asr" and self.meta["kind"]=="video"):
            raise RunError(BAD)
        if kind in ("video","asr"):
            path=Path(state["args"]["path"])
            if (path.parent!=self.root or path.is_symlink() or path.stat().st_nlink!=1 or
                    not re.fullmatch(r"(input\.(wav|mp3|m4a|aiff|mp4)|caption\.m4a)",path.name)):
                raise RunError(BAD)
        args=self.validate(state,self.shelf.control)
        if kind=="chat":
            if state["args"].get("contract"):
                args["contract"]=contract_from(state)
            if self.meta.get("precision"):
                args["precision"]=self.meta["precision"]
        if kind=="tts" and self.meta.get("preset"):
            c=self.shelf.control
            current=(c.voices.private_voice(self.meta["preset"],c.installed,self.shelf.voice_ids)
                     if self.shelf.client else c.voices.resolve(self.meta["preset"],c.installed))
            if not current or any(args[k]!=v for k,v in current.items() if k!="voice" or v!="auto"):
                raise RunError("请重新授权原音色后继续。")
        self.run(kind,args,state)

    def video_result(self,event):
        meta=read_file(self.root/"video.json",8192)
        meta["frames"]=[]
        for i in range(self.job.cursor):
            frame=read_file(self.work/f"frame-{i}.json",2*MIB)
            meta["frames"].append({k:frame[k] for k in ("index","timeMs","text","tags")})
        meta.update(model=event["model"],audio=event["audio"])
        if event["audio"]!="ready":
            return meta
        # Commit the vision pass before moving on to a separately scheduled ASR.
        write_json(self.root/"vision.json",meta)
        self.move_output(".m4a",self.root/"caption.m4a")
        args=safe_data("asr",path=str(self.root/"caption.m4a"),model=self.job.args["audioModel"])
        self.run("asr",args)
        return None

    def move_output(self,suffix,dst):
        src=self.shelf.control.engines.temp/(self.job.id+suffix)
        if src.is_symlink() or not src.is_file() or src.stat().st_nlink!=1 or dst.is_symlink():
            raise RunError(BAD)
        # Use a temporary name on the destination volume for cross-volume homes.
        try:
            src.replace(dst)
        except OSError:
            with tempfile.NamedTemporaryFile(dir=self.root,delete=False) as out, src.open("rb") as inp:
                shutil.copyfileobj(inp,out,2*MIB)
            Path(out.name).replace(dst)
            src.unlink()
        dst.chmod(0o600)

    def result(self,event):
        kind=self.job.kind
        if kind=="chat":
            reason=event["finish"]
            message=dict(role="assistant",content=event["text"])
            if self.job.args.get("contract"):
                message,reason,_=Output(self.job.args["contract"]).finish(event["text"])
            tokens=event["tokens"]
            prompts=event["promptTokens"]
            return dict(id="chatcmpl-job_"+self.key,object="chat.completion",created=int(time.time()),
                        model=event["model"],choices=[dict(index=0,message=message,finish_reason=reason)],
                        micarun={k:event[k] for k in ("engine","context","kvBits","diagnostics","compacted",
                                    "compactedTurns","originalPromptTokens","rateScope") if k in event},
                        usage=dict(prompt_tokens=prompts,completion_tokens=tokens,total_tokens=prompts+tokens))
        if kind=="asr":
            if self.meta["kind"]=="video":
                return dict(read_file(self.root/"vision.json",24*MIB),audio_model=event["model"],
                            text=event["text"],segments=event["segments"])
            return {k:event[k] for k in ("text","model","segments","duration")}
        if kind=="video":
            return self.video_result(event)
        raise RunError(BAD)

    def prepare_result(self,job):
        if job.kind not in SUFFIX:
            return
        path=self.shelf.control.engines.temp/(job.id+SUFFIX[job.kind])
        try:
            before=fingerprint(path)
            checksum=digest(path)
            if before==fingerprint(path):
                self.prepared_result=(before,checksum)
        except (OSError,RunError):
            # The normal commit path validates the actual destination.
            pass

    def finish(self,event):
        kind=self.meta["kind"]
        dest=self.root/("result"+SUFFIX.get(kind,".json"))
        if kind in SUFFIX:
            self.move_output(SUFFIX[kind],dest)
        else:
            result=self.result(event)
            if result is None:
                return
            write_json(dest,result)
        # A same-volume rename preserves file identity. Recheck a copied or
        # changed result rather than associating it with a stale checksum.
        prepared=self.prepared_result
        checksum=prepared[1] if prepared and prepared[0]==fingerprint(dest) else digest(dest)
        self.set_status("completed",**progress(self.job.kind,self.job.cursor,self.job.progress),size=dest.stat().st_size,
                        sha256=checksum,content_type=MIME.get(kind,"application/json"))
        self.job=None
        self.trim()

    def receive(self,event):
        """Invoked under the scheduler's condition. No socket writes here."""
        with self.shelf.control.condition:
            if not self.job or event["id"]!=self.job.id:
                return
            what=event["event"]
            if self.cancelling:
                if what in ("done", "failed", "cancelled"):
                    self.job = None
                    try:
                        self.trim()
                    except OSError:
                        # load_meta retries cleanup from the terminal record.
                        pass
                    self.shelf.publish()
                return
            try:
                if what=="videoInfo":
                    write_json(self.root/"video.json",{k:event[k] for k in ("duration","interval")})
                elif what=="queued":
                    self.set_status("queued",cursor=self.job.cursor)
                elif what=="started" or what=="stage" and event.get("resumed"):
                    model=self.meta["model"] if self.meta["kind"]=="video" else self.job.args["model"]
                    self.set_status("running",model=model,cursor=self.job.cursor)
                elif what=="stage" and event.get("deferred"):
                    self.set_status("queued",cursor=self.job.cursor)
                elif what in ("stage","delta"):
                    # Pollers always see the current cursor. Coalesce desktop updates.
                    now=time.monotonic()
                    if not (event.get("committed") or event.get("saved")) and now-self.last_progress<.5:
                        return
                    self.last_progress=now
                elif what=="done":
                    self.finish(event)
                elif what in ("failed","cancelled"):
                    if what == "cancelled" and self.pause_requested:
                        # Only the worker can advance a token/segment boundary. It
                        # has stopped writing here. Keep the last valid save on error.
                        self.flush(self.job, force=True)
                        self.frozen = True
                    if self.frozen or event.get("reason")=="queue_timeout":
                        saved=self.read()
                        reason={"error":"retry_available"} if what=="failed" else {}
                        self.set_status("paused",**progress(saved["kind"],saved["cursor"],saved["progress"]),**reason)
                    elif what=="failed":
                        self.set_status("failed",error="inference_failed")
                    else:
                        self.set_status("cancelled")
                    self.job=None
                    if self.meta["status"] in TERMINAL:
                        self.trim()
                else:
                    return
            except EXCEPTIONS as exc:
                if what in ("done","failed","cancelled") and self.job:
                    self.job=None
                    code="schema_mismatch" if isinstance(exc,ContractError) else "storage_or_inference_error"
                    try:
                        self.set_status("failed",error=code)
                        self.trim()
                    except EXCEPTIONS:
                        self.meta.update(status="failed",error=code)
                elif self.job:
                    self.warned=True
            self.shelf.publish()


class ApiJobs:
    def __init__(self,control,data,emit,*,client="",voice_ids=frozenset()):
        self.control,self.emit=control,emit
        self.client=client
        self.voice_ids=voice_ids
        self.models=control.engines.models
        self.root=Path(data)/"api-jobs"
        self.jobs={}
        self.pending={}
        if self.root.is_dir() and not self.root.is_symlink():
            for folder in self.root.iterdir():
                if not KEY.fullmatch(folder.name):
                    continue
                item=Journal(self,folder.name)
                try:
                    item.load_meta()
                except EXCEPTIONS:
                    if not item.owned():
                        continue
                    item.meta=dict(kind="unknown",status="failed",model="",updated_at=0,created_at=0,
                                   expires_at=0,error="invalid_journal")
                self.jobs[item.key]=item
            self.expire()

    def expire(self):
        for key,item in list(self.jobs.items()):
            if item.meta.get("expires_at") and item.meta["expires_at"]<=time.time() and not item.job:
                try:
                    item.destroy()
                    del self.jobs[key]
                except OSError:
                    pass

    def listing(self, *, owner=None):
        with self.control.condition:
            self.expire()
            return [j.view() for j in sorted(self.jobs.values(),key=lambda r:-r.meta["created_at"])
                    if j.meta.get("owner")==owner]

    def publish(self):
        self.emit(dict(event="apiJobs",items=self.listing()))

    def limit_code(self, owner=None, jobs_per_key=None):
        """Called with the scheduler lock. Estimates must never remove files."""
        now = time.time()
        live = [j for j in self.jobs.values() if j.job or not j.meta.get("expires_at")
                or j.meta["expires_at"] > now]
        if len(live) >= MAX_JOBS:
            return "jobLimit"
        if (owner is not None and jobs_per_key is not None and
                sum(j.meta.get("owner") == owner for j in live) >= jobs_per_key):
            return "keyJobLimit"
        return None

    def submit(self,kind,args,payload=None,preset=None,*,owner=None,jobs_per_key=None):
        with self.control.condition:
            self.expire()
            # Keep the physical ceiling even if cleanup of expired files failed.
            need(len(self.jobs)<MAX_JOBS,"最多保留 32 个作业，请先清除旧作业。",429)
            need(self.limit_code(owner,jobs_per_key) is None,
                 "当前作业密钥的保存名额已满，请先清理自己的旧作业。",429)
            need(not self.control.queue_full(background=True,account=identity(self.client,owner or 'anonymous')),"后台队列已满，请稍后再试。",429)
            need(not self.root.is_symlink(),"作业目录不可用。",409)
            self.root.mkdir(mode=0o700,exist_ok=True)
            amount=len(payload[0]) if payload else 0
            need(shutil.disk_usage(self.root).free>amount+256*MIB,"保存作业的可用空间不足。",507)
            journal=Journal(self,secrets.token_hex(16))
            self.jobs[journal.key]=journal
            try:
                request=dict(args)
                journal.create_dir(kind,request,payload,preset,owner)
                journal.run(kind,request)
            except EXCEPTIONS as exc:
                self.jobs.pop(journal.key,None)
                journal.destroy()
                if isinstance(exc,Problem):
                    raise
                raise Problem(503,"无法保存或排队此作业，请检查磁盘与调度状态。") from exc
            return journal.view()

    def find(self,key,*,owner=None):
        self.expire()
        need(isinstance(key,str) and key in self.jobs and self.jobs[key].meta.get("owner")==owner,
             "找不到作业。",404)
        return self.jobs[key]

    def pause(self, key, *, owner=None):
        """Persist the next acknowledged boundary, without switching to another shelf."""
        with self.control.condition:
            item = self.find(key,owner=owner)
            need(item.job is not None and not item.cancelling, "当前作业无法暂停。", 409)
            item.pause_requested = True
            self.control.cancel(item.job.id)
            return item.view()

    def action(self,key,action,*,owner=None):
        with self.control.condition:
            item=self.find(key,owner=owner)
            if action=="get":
                return item.view()
            if action=="pause":
                return self.pause(key,owner=owner)
            if action=="resume":
                need(not item.job and item.meta["status"]=="paused","此作业当前不可继续。",409)
                need(not self.control.queue_full(background=True,account=identity(self.client,item.queue_owner or 'anonymous')),"后台队列已满，进度已保留，请稍后再试。",429)
                try:
                    item.resume()
                except EXCEPTIONS as exc:
                    raise Problem(409,"无法继续，请检查原模型、音色授权和进度文件。") from exc
            elif action=="cancel":
                if item.job:
                    item.request_cancel()
                elif item.meta["status"]=="paused":
                    item.set_status("cancelled")
                    item.trim()
                else:
                    need(item.meta["status"]=="cancelled","作业已经结束。",409)
            elif action=="delete":
                need(not item.job,"请先取消运行中的作业。",409)
                item.destroy()
                del self.jobs[key]
                self.publish()
                return dict(id="job_"+key,deleted=True)
            else:
                raise Problem(400,"无效的作业操作。")
            self.publish()
            return item.view()

    def export(self,key):
        source,_,mime=self.output(key)
        suffix={"application/json":".json","audio/wav":".wav","video/mp4":".mp4"}[mime]
        with source, tempfile.NamedTemporaryFile(dir=self.control.engines.temp,suffix=suffix,
                                                  prefix="export-",delete=False) as out:
            shutil.copyfileobj(source,out,2*MIB)
        self.emit(dict(event="jobOutput",path=out.name))

    def output(self,key,*,owner=None):
        # Verify the same descriptor we send. A large movie must not block
        # unrelated work or allow a path replacement between check and use.
        bad="作业结果校验失败。"
        with self.control.condition:
            item=self.find(key,owner=owner)
            need(item.meta["status"]=="completed" and item.owned(),"作业尚无结果。",409)
            kind=item.meta["kind"]
            path=item.root/("result"+SUFFIX.get(kind,".json"))
            size,expected=item.meta["size"],item.meta["sha256"]
        source=None
        try:
            source=os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb")
            before=os.fstat(source.fileno())
            need(stat.S_ISREG(before.st_mode) and before.st_nlink==1 and before.st_size==size,bad,409)
            need(stream_digest(source)==expected,bad,409)
            source.seek(0)
            with self.control.condition:
                need(self.find(key,owner=owner) is item and item.owned(),bad,409)
                after=path.lstat()
                need(os.path.samestat(before,after) and after.st_nlink==1 and after.st_size==size
                     and after.st_mtime_ns==before.st_mtime_ns and after.st_ctime_ns==before.st_ctime_ns,bad,409)
            return source,size,MIME.get(kind,"application/json")
        except (OSError,Problem) as exc:
            if source is not None:
                source.close()
            if isinstance(exc,Problem):
                raise
            raise Problem(409,bad) from None
