"""Optional, authenticated loopback API. It never exposes administrative actions."""
import base64
import hashlib
import re
from contextlib import contextmanager
import json
from pathlib import Path
import queue
import secrets
import select
import socket
from socketserver import BaseRequestHandler, ThreadingTCPServer
import tempfile
import threading
import time

from .api_inputs import (ANALYSIS, ASR, AUDIO_LIMIT, CHAT, ENDPOINTS, GENERATE, JSON_LIMIT,
                         MODELS, READ_ONLY, SCHEMA, SPEECH, VOICE_LIST, voices_filter, UPLOADS, Problem, audio_request,
                         chat_request, generation_request, need, safe_data, speech_request,
                         video_request, object_from)
from .api_jobs import ApiJobs, JOB_MEDIA, MAX_JOBS, route as job_route, submission
from . import responses, embeddings
from .engines import QueueFull, RunError
from .chat_contract import Output, ContractError
from .fairness import identity
from .routing import SYSTEM, api_defaults, available_models

HOST = "127.0.0.1"
DEFAULT_PORT = 11439
RUNTIME = b"/v1/runtime"
ESTIMATE = RUNTIME + b"/estimate"
INVITATIONS = b"/v1/runtime/invitations"


def job_owner(headers, required):
    """Independent of the rotating HTTP credential. Never save or echo a key."""
    key = headers.get(b"x-micarun-job-key")
    if key is None and not required:
        return None  # Preserve the legacy desktop shelf.
    need(key is not None and re.fullmatch(b"[a-f0-9]{64}",key),
         "请提供此客户端专用的 X-MicaRun-Job-Key。",403)
    return hashlib.sha256(b"micarun.http.jobs\0" + key).hexdigest()


def encode(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def error_object(exc):
    kind = {401:"authentication_error", 404:"not_found", 429:"rate_limit_error",
            503:"unavailable"}.get(exc.code, "server_error" if exc.code >= 500 else "invalid_request_error")
    return {"error": {"message":str(exc), "type":kind, "code":str(exc.code)}}


def new_key():
    return "mica-" + secrets.token_urlsafe(32)


class LocalServer(ThreadingTCPServer):
    daemon_threads = True
    request_queue_size = 8
    allow_reuse_address = True

    def __init__(self, port, control, hub=None, *, jobs_per_key=None):
        # Only a user-initiated opt-in imports the optional protocol parser.
        import h11
        self.h11 = h11
        self.secret = new_key()
        self.control = control
        self.hub = hub
        self.kit = bool(hub and hub.data is not None)
        self.jobs_per_key = jobs_per_key
        self.endpoints = set(READ_ONLY) | set(ENDPOINTS) | {responses.PATH, embeddings.PATH}
        if self.kit:
            if not hasattr(control, "api_jobs"):
                control.api_jobs = ApiJobs(control,hub.data,lambda _:None)
            self.endpoints -= {path for path, kind in ENDPOINTS.items() if kind not in hub.components}
            if "asr" not in hub.components:
                self.endpoints.discard(ASR)
            if "tts" not in hub.components:
                self.endpoints -= {VOICE_LIST, SPEECH}
        if hub:
            self.endpoints.update((RUNTIME, ESTIMATE, INVITATIONS))
        self.closing = threading.Event()
        self.lock = threading.Lock()
        self.jobs = set()
        self.sockets = set()
        self.slots = threading.BoundedSemaphore(4)
        super().__init__((HOST, port), Handler)
        self.port = self.server_address[1]

    def process_request(self, request, address):
        if self.closing.is_set() or address[0] != HOST or not self.slots.acquire(blocking=False):
            try:
                request.sendall(b"HTTP/1.1 503 Busy\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
            finally:
                self.shutdown_request(request)
            return
        with self.lock:
            self.sockets.add(request)
        try:
            super().process_request(request, address)
        except Exception:
            self.release(request)
            raise

    def release(self, request):
        with self.lock:
            self.sockets.discard(request)
        self.slots.release()

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.release(request)

    def handle_error(self, request, address):
        # Do not pass client content or credentials to traceback logs.
        pass

    def stop(self):
        self.closing.set()
        if self.hub:
            self.hub.revoke_issuer(self)
        self.shutdown()
        self.server_close()
        with self.lock:
            clients, jobs = list(self.sockets), list(self.jobs)
        for job_id in jobs:
            self.control.cancel(job_id)
        for client in clients:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


class API:
    def __init__(self, control, hub=None):
        self.control = control
        self.hub = hub
        self.server = None

    def status(self, *, secret=False):
        server = self.server
        detail = {"event":"api", "enabled":bool(server)}
        if server:
            detail.update(base=f"http://{HOST}:{server.port}/v1", port=server.port,
                          hint=server.secret[-4:])
            if secret:
                detail["key"] = server.secret
        return detail

    def switch(self, enabled, port=DEFAULT_PORT, *, jobs_per_key=None):
        if type(enabled) is not bool or type(port) is not int or not (port == 0 or 1024 <= port <= 65535):
            raise RunError("请输入 1024 至 65535 之间的端口。")
        if jobs_per_key is not None and (type(jobs_per_key) is not int or
                not 1 <= jobs_per_key <= MAX_JOBS or not self.hub or self.hub.data is None):
            raise RunError("开发包每个作业密钥可保存 1 至 32 条作业。")
        if not enabled:
            self.close()
        elif not self.server:
            try:
                self.server = LocalServer(port, self.control, self.hub, jobs_per_key=jobs_per_key)
            except OSError as e:
                raise RunError("无法开启接口，请检查端口是否被占用。") from e
            except ImportError as e:
                raise RunError("本地 API 组件缺失，请重新安装应用。") from e
            self.thread = threading.Thread(target=self.server.serve_forever, args=(.08,),
                                           name="loopback", daemon=True)
            self.thread.start()
        return self.status(secret=True)

    def rotate(self):
        if not self.server:
            raise RunError("请先开启本地 API。")
        with self.control.condition:
            self.server.secret = new_key()
            if self.hub:
                self.hub.revoke_issuer(self.server)
        return self.status(secret=True)

    def close(self):
        if self.server:
            self.server.stop()
            self.thread.join(1)
            self.server = None


class Handler(BaseRequestHandler):
    job_owner = None
    def handle(self):
        self.request.settimeout(10)
        self.started = self.streaming = self.finished = False
        self.queue_ms = 0
        self.h = self.server.h11
        self.conn = self.h.Connection(self.h.SERVER, max_incomplete_event_size=16*1024)
        self.control = self.server.control
        self.task_id = "api-" + secrets.token_hex(12)
        try:
            target, ctype, body = self.read()
            state = self.control.snapshot()
            self.available = available_models(self.control.engines.models, state["installed"])
            defaults = self.defaults = api_defaults(state["routes"])
            if self.server.kit:
                for kind in self.available:
                    if kind not in self.server.hub.components:
                        self.available[kind] = []
                if "neuralVoice" not in self.server.hub.components:
                    self.available["tts"] = [s for s in self.available["tts"] if s == SYSTEM]
            if self.job_route:
                self.jobs(target,ctype,body,state)
            elif target == RUNTIME:
                self.runtime(state)
            elif target == ESTIMATE:
                from .task_plan import FIELDS, task_plan
                try:
                    plan=task_plan(self.control,object_from(body,FIELDS),self.server.hub.components,
                                   defaults=defaults,storage=self.control.api_jobs.root.parent,http=True,
                                   shelf=self.control.api_jobs,owner=self.job_owner,
                                   jobs_per_key=self.server.jobs_per_key)
                except RunError as exc:
                    raise Problem(400,str(exc)) from None
                self.json(plan)
            elif target == INVITATIONS:
                self.invite(body)
            elif target == SCHEMA:
                from .openapi import schema
                shared = any(row["available"] for row in self.control.voices.public(state["installed"]))
                entry=self.control.engines.models.get(embeddings.DEFAULT_MODEL)
                automatic=bool(entry and embeddings.DEFAULT_MODEL in self.available["chat"] and embeddings.member(entry))
                doc = schema(self.available, defaults, self.server.port, shared=shared, embedding_auto=automatic,
                             components=self.server.hub.components if self.server.kit else None)
                self.json(self.runtime_schema(doc))
            elif target == MODELS:
                self.list_models()
            elif target == VOICE_LIST:
                self.json({"object":"list","data":self.control.voices.public(
                    state["installed"], voices_filter(self.query))})
            elif target == embeddings.PATH:
                self.embeddings(*embeddings.request(body,defaults["chat"],self.control.engines.models))
            elif target == responses.PATH:
                self.responses(*responses.parse_request(body,defaults["chat"]))
            elif target == CHAT:
                self.chat(*chat_request(body, defaults["chat"]))
            elif target == SPEECH:
                self.media("tts", speech_request(body, defaults["tts"], self.control.voices,
                                                 state["installed"]), ".wav", b"audio/wav")
            elif target == ASR:
                self.transcribe(*audio_request(ctype, body, defaults["asr"]))
            elif target == GENERATE:
                args = generation_request(body, defaults["generate"], self.available["generate"])
                self.media("generate", args, ".mp4", b"video/mp4")
            elif target == ANALYSIS:
                self.analyze(*video_request(ctype, body, defaults))
        except Problem as exc:
            self.fail(exc)
        except (ValueError, TypeError, UnicodeError, self.h.RemoteProtocolError):
            self.fail(Problem(400, "无法解析请求。"))
        except (OSError, self.h.LocalProtocolError):
            return
        except Exception:
            self.fail(Problem(500, "本机处理失败。"))

    def runtime_schema(self, doc):
        s = self.server
        paths = doc["paths"]
        if s.kit:
            for path in list(paths):
                if path.encode() not in s.endpoints and not path.startswith("/v1/jobs"):
                    del paths[path]
        if s.hub:
            from .task_plan import describe
            paths[ESTIMATE.decode()]=describe(k for k in self.available if k in s.hub.components)
            paths[RUNTIME.decode()] = {"get":{"operationId":"runtimeStatus",
                "responses":{"200":{"description":"Aggregate scheduler and budget. No client names or prompts."}}}}
            paths[INVITATIONS.decode()] = {"post":{"operationId":"connectRuntime",
                "requestBody":{"required":True,"content":{"application/json":{"schema":{
                    "type":"object","additionalProperties":False,"required":["name","scopes"],
                    "properties":{"name":{"type":"string"},"ttl":{"type":"integer","minimum":1,"maximum":300},
                    "scopes":{"type":"array","items":{"type":"string","enum":sorted(
                        s.hub.public & {"chat","tts","asr"})},"minItems":1}}}}}},
                "responses":{"200":{"description":"Single-use local MicaRunKit invitation."}}}}
        return doc

    def runtime(self, state):
        from . import VERSION
        hub = self.server.hub
        with self.control.condition:
            usage=self.control.accounts.usage(identity(owner=self.job_owner or "anonymous"),
                self.control.queue,self.control.busy,state.get("footprints",{}),time.monotonic())
        self.json(dict(usage=usage,version=VERSION, profile=hub.profile, workers=len(state["workers"]),
                       components=sorted(hub.components),jobs=True,jobKeyRequired=self.server.kit,
                       jobLimit=MAX_JOBS,jobsPerKey=self.server.jobs_per_key,
                       availableModels={k:v for k,v in self.available.items() if k in hub.components},
                       foundationStatus=state.get("foundationStatus"),
                       lastReleaseMs=(state.get("receipt") or {}).get("elapsedMs"),
                       active=len(state["tasks"]), warm=state["warm"], bits=state["warmBits"],
                       pressure=state["pressure"], cap=state["cap"], idle=state["idle"],
                       scopes=sorted(hub.public & {"chat","tts","asr"})))

    def invite(self, body):
        s = self.server
        packet = object_from(body, {"name", "scopes", "ttl"})
        ttl, scopes = packet.get("ttl", 300), packet.get("scopes")
        need(type(ttl) is int and 1 <= ttl <= 300 and isinstance(scopes, list) and
             1 <= len(scopes) <= 3 and all(isinstance(k, str) and k in ("chat", "asr", "tts")
                                             and k in s.hub.public for k in scopes),
             "仅可申请已安装组件的短期推理权限。", 403)
        with self.control.condition:
            need(not s.closing.is_set() and secrets.compare_digest(s.secret, self.authorized),
                 "请提供当前会话的访问密钥。", 401)
            try:
                result = s.hub.manage("invite", packet, issuer=s)
            except RunError as error:
                raise Problem(400, str(error)) from None
        self.json(result["invitation"])

    def fail(self, exc):
        try:
            if not self.started:
                self.json(error_object(exc), exc.code)
            elif self.streaming and not self.finished:
                self.event(error_object(exc))
                self.finish_stream()
        except (OSError, self.h.ProtocolError):
            pass

    def read(self):
        deadline = time.monotonic()+30
        req = None
        body = bytearray()
        while True:
            need(time.monotonic() < deadline, "请求超时。", 408)
            item = self.conn.next_event()
            if item is self.h.NEED_DATA:
                data = self.request.recv(16384)
                if not data:
                    raise ConnectionResetError
                self.conn.receive_data(data)
            elif isinstance(item, self.h.Request):
                req = item
                pairs = list(req.headers)
                headers = dict(pairs)
                need(len(pairs) <= 64 and all(
                    sum(k == key for k, _ in pairs) <= 1 for key in (
                        b"host", b"authorization", b"content-type", b"content-length", b"x-micarun-job-key")))
                hosts = [f"{host}:{self.server.port}".encode() for host in (HOST, "localhost")]
                need(headers.get(b"host") in hosts and b"origin" not in headers and
                     b"sec-fetch-site" not in headers, "仅限本机非浏览器客户端。", 403)
                self.authorized = self.server.secret
                token = b"Bearer " + self.authorized.encode()
                need(secrets.compare_digest(headers.get(b"authorization", b""), token),
                     "请提供当前会话的访问密钥。", 401)
                target, sep, self.query = req.target.partition(b"?")
                need(not sep or target==VOICE_LIST,"接口不存在。",404)
                self.job_route = job_route(target,req.method)
                self.job_owner = job_owner(headers,False)
                if self.job_route:
                    if self.server.kit and target in JOB_MEDIA:
                        need(JOB_MEDIA[target] in self.server.hub.components,"当前组件不支持此作业。",404)
                    self.job_owner = job_owner(headers,self.server.kit)
                    has_body,upload = self.job_route[:2]
                else:
                    need(target in self.server.endpoints, "接口不存在。", 404)
                    readonly = target in READ_ONLY or target == RUNTIME
                    need(req.method == (b"GET" if readonly else b"POST"), "方法不支持。", 405)
                    has_body,upload = not readonly,target in UPLOADS
                need(b"transfer-encoding" not in headers and b"content-encoding" not in headers,
                     "需直接提交带 Content-Length 的请求。")
                length = int(headers.get(b"content-length", b"0"))
                maximum = AUDIO_LIMIT if upload else JSON_LIMIT
                need(0 <= length <= maximum, "请求内容过大。", 413)
                need(has_body == (length > 0), "请求长度无效。")
                ctype = headers.get(b"content-type", b"").decode("ascii")
                if has_body:
                    fmt = "multipart/form-data" if upload else "application/json"
                    need(ctype.split(";")[0].strip().lower() == fmt, "请求格式不支持。", 415)
                if self.conn.they_are_waiting_for_100_continue:
                    self.write(self.h.InformationalResponse(status_code=100, headers=[]))
            elif isinstance(item, self.h.Data):
                need(req is not None and len(body)+len(item.data) <= length)
                body.extend(item.data)
            elif isinstance(item, self.h.EndOfMessage):
                need(req is not None and len(body) == length)
                return target, ctype, bytes(body)
            else:
                raise Problem(400, "请求格式不支持。")

    def write(self, event):
        self.request.sendall(self.conn.send(event))

    def begin(self, content, size=None, code=200):
        headers = [(b"content-type", content), (b"connection",b"close"), (b"cache-control",b"no-store"),
                   (b"x-content-type-options",b"nosniff")]
        if code == 200 and getattr(self, "output_model", ""):
            headers.append((b"x-micarun-model", self.output_model.encode("ascii")))
            if getattr(self,"initial_bits",0):
                headers.append((b"x-micarun-initial-bits", str(self.initial_bits).encode()))
            for key,val in getattr(self,"chat_headers",{}).items():
                headers.append((b"x-micarun-"+key,str(val).encode("ascii")))
            headers.append((b"server-timing", f"queue;dur={self.queue_ms}".encode("ascii")))
            if getattr(self, "timing", None):
                headers.append((b"x-micarun-timing", encode(self.timing)))
        if content == b"audio/pcm":
            headers.append((b"x-micarun-sample-rate", str(self.sample_rate).encode()))
        if size is not None:
            headers.append((b"content-length", str(size).encode()))
        self.write(self.h.Response(status_code=code, headers=headers))
        self.started = True

    def send(self, data):
        self.write(self.h.Data(data=data))

    def end(self):
        self.write(self.h.EndOfMessage())
        self.finished = True

    def json(self, item, code=200):
        data = encode(item)
        self.begin(b"application/json; charset=utf-8", len(data), code)
        self.send(data)
        self.end()

    def event(self, item):
        self.send(b"data: " + encode(item) + b"\n\n")

    def finish_stream(self):
        self.send(b"data: [DONE]\n\n")
        self.end()

    def jobs(self,target,ctype,body,state):
        _,_,key,action = self.job_route
        shelf = self.control.api_jobs
        owner = self.job_owner
        s = self.server
        def authorized():
            need(not s.closing.is_set(),"接口已关闭。",503)
            need(secrets.compare_digest(s.secret,self.authorized),"会话密钥已变更。",401)
        if action=="result":
            with s.lock:
                authorized()
            # File verification can outlive an API credential. Check again
            # before sending the first byte without holding either lock for I/O.
            stream,size,mime = shelf.output(key,owner=owner)
            with stream:
                with s.lock:
                    authorized()
                self.begin(mime.encode(),size)
                while data:=stream.read(65536):
                    self.send(data)
                self.end()
            return
        # Use the same lock order as live requests, including after a slow upload.
        with self.control.condition,s.lock:
            authorized()
            if action=="list":
                reply = dict(object="list",data=shelf.listing(owner=owner))
            elif action=="submit":
                params=submission(self.control,target,ctype,body,self.defaults,self.available,state["installed"])
                reply=shelf.submit(*params,owner=owner,jobs_per_key=s.jobs_per_key)
            else:
                if action=="resume" and s.kit:
                    meta=shelf.find(key,owner=owner).meta
                    need(meta["kind"] in s.hub.components and
                         (meta["kind"]!="tts" or meta["model"]==SYSTEM or "neuralVoice" in s.hub.components),
                         "当前组件无法恢复此作业，请使用原组件。",409)
                reply=shelf.action(key,action,owner=owner)
        self.json(reply,202 if action=="submit" else 200)

    def list_models(self):
        rows = [dict(id=name, object="model", owned_by="micarun", created=0, kind=kind,
                     default=name == self.defaults[kind])
                for kind, names in self.available.items() for name in names]
        for item in rows:
            if item["kind"]=="chat" and item["id"]!="auto":
                row=self.control.engines.models.get(item["id"],{})
                item.update({k:row[k] for k in ("engine","quantization","context","trainedContext","kv8")
                             if row.get(k) is not None})
        defaults = self.defaults
        if self.server.kit:
            defaults = {k:v for k,v in defaults.items() if k in self.server.hub.components}
        self.json(dict(object="list", data=rows, defaults=defaults))

    @contextmanager
    def events(self, kind, args):
        """A request borrows one normal scheduler job and never owns a worker."""
        need(args["model"] in self.available[kind], "指定模型未安装或不支持此接口。", 404)
        inbox = queue.SimpleQueue()
        def enqueue(event):
            # Don't block the scheduler or accumulate the whole recording for
            # clients that stopped reading. Terminal events always get through.
            if event["event"] == "audio" and inbox.qsize() >= 128:
                raise RunError("客户端读取语音过慢。")
            inbox.put(event)

        s = self.server
        with self.control.condition, s.lock:
            need(not s.closing.is_set(), "接口已关闭。", 503)
            need(secrets.compare_digest(s.secret, self.authorized), "会话密钥已变更。", 401)
            try:
                self.control.submit(self.task_id, kind, args, sink=enqueue,
                                    account=identity(owner=self.job_owner or "anonymous"))
            except RunError as exc:
                raise Problem(429 if isinstance(exc,QueueFull) else 503, str(exc)) from None
            s.jobs.add(self.task_id)

        def receive():
            timeout = {"chat":390, "asr":3800, "tts":1900, "generate":3800, "video":1900}[kind]
            deadline = time.monotonic() + timeout
            completed = 0
            last = 0
            while True:
                now = time.monotonic()
                need(now < deadline, "本机任务超时。", 504)
                if now - last > .12:
                    last = now
                    if s.closing.is_set() or select.select([self.request], [], [], 0)[0]:
                        raise ConnectionAbortedError
                try:
                    event = inbox.get(timeout=.15)
                except queue.Empty:
                    continue
                if event["event"] == "started":
                    # The optional subtitle job has its own initial queue wait.
                    self.queue_ms += event["waitMs"]
                    if kind=="chat":
                        self.chat_headers={name:event[k] for k,name in
                            (("engine",b"engine"),("kvBits",b"kv-bits"),("context",b"context"))
                            if k in event}
                if event.get("diagnostics"):
                    self.timing = event["diagnostics"]
                if event["event"] == "failed":
                    code = 503 if event.get("reason") == "queue_timeout" else 422
                    raise Problem(code, event["message"])
                if event["event"] == "cancelled":
                    raise Problem(503, "本次任务已取消。")
                # Long neural speech can outlast a single timeout. Advance only
                # after a new committed segment, never on replay of the same one.
                if kind == "tts" and event["event"] == "stage" and (event.get("current") or 0) > completed:
                    completed = event["current"]
                    deadline = now + timeout
                yield event
                if event["event"] == "done":
                    return
        try:
            yield receive()
        finally:
            self.control.cancel(self.task_id)
            with s.lock:
                s.jobs.discard(self.task_id)

    def embeddings(self,args,encoding):
        with self.events("chat",args) as events:
            for ev in events:
                if ev["event"]=="started":
                    self.output_model=ev["model"]
                    self.initial_bits=ev.get("bits",0)
                elif ev["event"]=="done":
                    self.json(embeddings.output(ev,encoding))

    def responses(self,args,stream,request):
        def emit(item):
            self.send(b"event: "+item["type"].encode("ascii")+b"\ndata: "+encode(item)+b"\n\n")
        result=responses.Response(request,args,emit if stream else None)
        try:
            first=True
            with self.events("chat",args) as events:
                for ev in events:
                    if ev["event"]=="started" and first:
                        first=False
                        self.output_model=ev["model"]
                        self.initial_bits=ev.get("bits",0)
                        if stream:
                            self.begin(b"text/event-stream; charset=utf-8")
                            self.streaming=True
                        result.start(self.output_model)
                    elif ev["event"]=="delta" and stream:
                        result.feed(ev["text"])
                    elif ev["event"]=="done":
                        body=result.done(ev)
                        if stream:
                            self.end()
                        else:
                            self.json(body)
        except Problem as exc:
            if not self.started or not self.streaming:
                raise
            result.failed(exc)
            self.end()

    def chat(self, args, stream, include_usage):
        base = {"id": "chatcmpl-" + self.task_id, "created": int(time.time()),
                "object":"chat.completion.chunk" if stream else "chat.completion"}

        def chunk(delta, reason=None):
            self.event(dict(base, choices=[dict(index=0, delta=delta, finish_reason=reason)]))

        contract = Output(args["contract"]) if args.get("contract") else None
        with self.events("chat", args) as events:
            for ev in events:
                if ev["event"] == "started":
                    self.output_model = base["model"] = ev["model"]
                    self.initial_bits = ev.get("bits",0)
                    if stream and not self.started:
                        self.begin(b"text/event-stream; charset=utf-8")
                        self.streaming = True
                        chunk({"role":"assistant", "content":""})
                elif ev["event"] == "delta" and stream:
                    if contract:
                        for delta in contract.feed(ev["text"]):
                            chunk(delta)
                    else:
                        chunk({"content":ev["text"]})
                elif ev["event"] == "done":
                    if not stream or include_usage:
                        base["micarun"] = {k:ev[k] for k in ("engine","kvBits","context","compacted",
                            "compactedTurns","originalPromptTokens","estimatedTokens","rateScope","diagnostics") if k in ev}
                    # SSE has already sent the admission headers. Its final
                    # usage chunk and non-streaming headers use actual precision.
                    if not stream and "kvBits" in ev:
                        self.chat_headers[b"kv-bits"]=ev["kvBits"]
                    usage = dict(prompt_tokens=ev["promptTokens"], completion_tokens=ev["tokens"],
                                 total_tokens=ev["promptTokens"]+ev["tokens"])
                    reason = "length" if ev["finish"] == "length" else "stop"
                    message = dict(role="assistant", content=ev["text"])
                    more = []
                    if contract:
                        try:
                            message, reason, more = contract.finish(ev["text"])
                        except ContractError:
                            raise Problem(422,"输出未通过 JSON 校验。请增加输出上限、简化结构或换用更强的模型。") from None
                    if stream:
                        for delta in more:
                            chunk(delta)
                        chunk({}, reason)
                        if include_usage:
                            self.event(dict(base, choices=[], usage=usage))
                        self.finish_stream()
                    else:
                        self.json(dict(base, usage=usage, choices=[
                            dict(index=0, message=message, finish_reason=reason)]))

    def media(self, kind, args, extension, media_type):
        output = self.control.engines.temp / (self.task_id + extension)
        pcm = kind == "tts" and args.get("stream")
        offset = 0
        try:
            with self.events(kind, args) as events:
                for ev in events:
                    if pcm and ev["event"] == "audio":
                        raw = base64.b64decode(ev["pcm"], validate=True)
                        need(raw and not len(raw) % 2 and ev["offset"] == offset,
                             "语音数据不连续。", 500)
                        if not self.started:
                            need(ev["rate"] in (24000,44100,48000), "不支持的采样率。", 500)
                            self.output_model = args["model"]
                            self.sample_rate = ev["rate"]
                            self.begin(b"audio/pcm")
                        need(ev["rate"] == self.sample_rate, "采样率发生变化。", 500)
                        self.send(raw)
                        offset += len(raw)//2
                    if ev["event"] == "done":
                        if pcm:
                            # Only successful streams get a final HTTP chunk.
                            # Never mix an SSE or JSON error into binary audio.
                            need(offset > 0, "没有生成可播放的音频。", 500)
                            if "duration" in ev:
                                need(abs(offset/self.sample_rate-ev["duration"]) <= .001,
                                     "语音数据不完整。", 500)
                            self.end()
                            return
                        with output.open("rb") as file:
                            self.output_model = ev["model"]
                            self.begin(media_type, output.stat().st_size)
                            while data := file.read(65536):
                                self.send(data)
                            self.end()
        finally:
            output.unlink(missing_ok=True)

    def transcribe(self, data, ext, language, model):
        # Ignore uploaded file names. No local path is accepted from clients.
        with tempfile.TemporaryDirectory(dir=self.control.engines.temp) as tmp:
            file = Path(tmp) / ("input" + ext)
            file.write_bytes(data)
            need(model in self.available["asr"], "语音识别模型尚未就绪。", 404)
            args = safe_data("asr", path=str(file), language=language, model=model)
            with self.events("asr", args) as events:
                for ev in events:
                    if ev["event"] == "done":
                        self.output_model = ev["model"]
                        self.json({"text":ev["text"], "model":ev["model"]})

    def analyze(self, data, options):
        need(options["model"] in self.available["video"], "画面识别模型不可用。", 404)
        if options["audio"]:
            need(options["audioModel"] in self.available["asr"], "字幕识别模型尚未就绪。", 404)
        # Upload only. Neither a remote URL nor a local path can be supplied.
        track = self.control.engines.temp / (self.task_id + ".m4a")
        result = {"model": options["model"], "frames": []}
        try:
            with tempfile.TemporaryDirectory(dir=self.control.engines.temp) as tmp:
                src = Path(tmp) / "input.mp4"
                src.write_bytes(data)
                args = safe_data("video", path=str(src), **options)
                with self.events("video", args) as events:
                    for ev in events:
                        if ev["event"] == "videoInfo":
                            result.update(duration=ev["duration"], interval=ev["interval"])
                        elif ev["event"] == "frame":
                            result["frames"].append({k:ev[k] for k in ("index","timeMs","text","tags")})
                        elif ev["event"] == "done":
                            result["audio"] = ev["audio"]
            if result["audio"] == "ready":
                self.task_id = "api-" + secrets.token_hex(12)
                args = safe_data("asr", path=str(track), model=options["audioModel"])
                with self.events("asr", args) as events:
                    for ev in events:
                        if ev["event"] == "done":
                            result.update(audio_model=ev["model"], text=ev["text"], segments=ev["segments"])
            self.output_model = result["model"]
            self.json(result)
        finally:
            track.unlink(missing_ok=True)
