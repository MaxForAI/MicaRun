"""Optional, local-only grants. No socket exists until the owner asks for one."""
import json
from pathlib import Path
import queue
import secrets
import shutil
import socket
import tempfile
import threading
import time
from weakref import WeakValueDictionary

from .engines import RunError
from .fairness import Limits, identity
from .kit_config import PROFILES, PUBLIC, RequestError
from .kit_library import ModelLibrary
from .routing import SYSTEM
from .session import Session, check_id, lines


def lease_seconds(grant):
    # Sleep must not extend an invitation. Conversely, moving the Mac's
    # wall clock back cannot give an already running connection extra time.
    return min(grant["expires"]-time.monotonic(), grant.get("expiresWall",float("inf"))-time.time())


class Writer:
    """A slow client cannot block the admission lock or fill RAM indefinitely."""
    def __init__(self, stream, lost):
        self.stream, self.lost = stream, lost
        self.pending = queue.Queue(maxsize=512)
        self.remaining = 8 * 1024**2
        self.lock = threading.Lock()
        self.closed = False
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def __call__(self, obj):
        frame = (json.dumps(obj, allow_nan=False, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        with self.lock:
            if self.closed:
                return
            if len(frame) > self.remaining or self.pending.full():
                self.closed = True
                self.lost()
                return
            self.remaining -= len(frame)
            self.pending.put_nowait(frame)

    def _run(self):
        try:
            while True:
                frame = self.pending.get()
                if frame is None:
                    return
                self.stream.write(frame)
                self.stream.flush()
                with self.lock:
                    self.remaining += len(frame)
        except (ValueError, OSError):
            self.lost()

    def close(self):
        with self.lock:
            self.closed = True
        try:
            self.pending.put(None, timeout=0.25)
        except queue.Full:
            self.lost()
        self.thread.join(timeout=1)


def disconnect(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


class Hub:
    """One-use invitations scoped to this owner process and this OS user.

    Store only the random bearer in process memory. The issuer chooses the name,
    scopes and lifetime. A guest cannot create grants, release peers, import
    files, use saved voices, or address another session's tasks.
    """
    def __init__(self, control, name, send, *, shared=False, profile="full", data=None, join=None):
        self.control = control
        self.shared = shared
        self.join = join
        self.data = data
        self.workspaces = WeakValueDictionary()
        self.profile = profile
        self.components = set(PROFILES[profile])
        self.public = PUBLIC & (self.components | {"observe", "jobs"})
        # The media methods below accept a path chosen by the host. A guest
        # invitation never carries permission to read the host's files.
        self.owner_scopes = self.public | {"manage"} | (self.components & {"video","generate"})
        self.owner = Session(control, name, send, self.owner_scopes, self)
        control.accounts.bind(self.owner.label)
        self.claims = {}
        self.library = ModelLibrary(self, data) if data else None
        self.api = None
        self.listener = None
        self.path = None
        self.limit = threading.BoundedSemaphore(12)

    def usage(self, snap):
        clients = [self.owner] + [v["session"] for v in self.claims.values() if v.get("session")]
        now=time.monotonic()
        return [dict(name=s.label, **self.control.accounts.usage(identity(s.label), self.control.queue,
                    self.control.busy, snap.get("footprints", {}), now)) for s in clients if not s.closed]

    def update(self, snap):
        # Called while holding control.condition.
        if self.library and snap.get("event") in ("store", "progress", "profile", "quality"):
            self.library.update(snap)
        if snap.get("event") == "state":
            for name, grant in list(self.claims.items()):
                if lease_seconds(grant) <= 0:
                    self.revoke(name)
                elif grant.get("session"):
                    grant["session"].update(snap)
            self.owner.update(snap)

    def manage(self, op, msg, *, issuer=None):
        name = check_id(msg.get("name"))
        if op == "revoke":
            return dict(accepted=self.revoke(name))
        scopes, ttl = msg.get("scopes"), msg.get("ttl", 300)
        ids = msg.get("voiceIDs", [])
        if (not isinstance(scopes, list) or not scopes or not all(isinstance(k,str) for k in scopes)
                or not set(scopes) <= self.public or
                ("jobs" in scopes and not set(scopes) & {"chat", "tts", "asr"}) or
                type(ttl) is not int or not 1 <= ttl <= 3600 or name == self.owner.label or
                name in self.claims or len(self.claims) >= 8):
            raise RequestError("invalidRequest", "请使用独立应用名称、有限时长和当前组件可分享的权限。")
        if (not isinstance(ids,list) or len(ids)>128 or not all(isinstance(k,str) for k in ids)
                or ids and (issuer is not None or "tts" not in scopes or not self.data or
                            not set(ids) <= {v["id"] for v in self.control.voices.private_options(
                                self.control.installed, None)
                                if v["model"] == SYSTEM or "neuralVoice" in self.components})):
            raise RequestError("forbidden", "仅启动应用可向语音连接授予已就绪的音色。")
        try:
            limits = self.control.accounts.http if issuer is not None else Limits.parse(msg)
        except ValueError as exc:
            raise RequestError("invalidRequest", str(exc)) from None
        if self.listener is None:
            self._start()
        key = secrets.token_urlsafe(32)
        grant = dict(key=key, scopes=set(scopes), expires=time.monotonic()+ttl,
                     expiresWall=time.time()+ttl, issuer=issuer, voice_ids=frozenset(ids))
        # Expiry must not depend on telemetry ticks, traffic or a client polling.
        self.claims[name] = grant
        self.control.accounts.bind(name,limits)
        timer = threading.Timer(ttl, self._expire, args=(name, grant))
        grant["timer"] = timer
        timer.daemon = True
        timer.start()
        return dict(invitation=dict(path=str(self.path), name=name, token=key))

    def revoke_issuer(self, issuer):
        with self.control.condition:
            for name, grant in list(self.claims.items()):
                if grant.get("issuer") is issuer:
                    self._revoke(name)

    def endpoint(self, op, msg):
        if op == "startAPI":
            # Import and bind only on explicit opt-in by the owner.
            if not self.api:
                from .api_server import API
                self.api = API(self.control, self)
            port = msg.get("port", 0)
            try:
                limits = Limits.parse(msg)
            except ValueError as exc:
                raise RequestError("invalidRequest",str(exc)) from None
            if self.api.server and (port not in (0, self.api.server.port) or
                    ("maxQueued" in msg or "memoryMiB" in msg) and self.control.accounts.http != limits or
                    "jobsPerKey" in msg and self.api.server.jobs_per_key != msg["jobsPerKey"]):
                raise RequestError("busy", "请先关闭正在运行的本机接口。")
            if not self.api.server:
                self.control.accounts.http=limits
            return dict(endpoint=self.api.switch(True, port, jobs_per_key=msg.get("jobsPerKey")))
        if op == "rotateAPI" and self.api:
            return dict(endpoint=self.api.rotate())
        if op == "stopAPI":
            self.stop_api()
            return dict(accepted=True)
        raise RequestError("unavailable", "本机接口尚未开启。")

    def stop_api(self):
        if self.api:
            self.api.close()
            self.api = None

    def _expire(self, name, issued):
        with self.control.condition:
            if self.claims.get(name) is issued:
                self._revoke(name)

    def revoke(self, name):
        with self.control.condition:
            return self._revoke(name)

    def _revoke(self, name):
        grant = self.claims.pop(name, None)
        if grant and grant.get("timer"):
            grant["timer"].cancel()
        if grant and grant.get("session"):
            grant["session"].close()
            disconnect(grant["sock"])
        if grant:
            self.control.accounts.forget(name)
        if not self.claims:
            self._stop()
        self.control.condition.notify_all()
        return bool(grant)

    def retire(self):
        """Discard old invitations before opening a fresh one-owner rendezvous."""
        with self.control.condition:
            self.stop_api()
            self.owner.close()
            self._stop()
            for name, grant in list(self.claims.items()):
                if not grant.get("session"):
                    self._revoke(name)
            if self.shared and self.join and self._computing():
                try:
                    self._start()
                    if not self.join.publish(self.path):
                        self._stop()
                except OSError:
                    # Failure to offer re-entry must not interrupt existing work.
                    self._stop()
            self.control.condition.notify_all()

    def _computing(self):
        return any(g.get("session") and not g["session"].closed and g["scopes"] - {"observe"}
                   and lease_seconds(g) > 0 for g in self.claims.values())

    def detach(self):
        """End only the initiating lease in explicit shared mode.

        Only the original initiator can rejoin. Observers, unused invites
        and half-open sockets must never keep a service alive.
        """
        with self.control.condition:
            if not self.shared:
                return
            while True:
                for name, grant in list(self.claims.items()):
                    if lease_seconds(grant) <= 0:
                        self.revoke(name)
                if self.owner.closed and not self._computing():
                    return
                left = min((lease_seconds(g) for g in self.claims.values()), default=None)
                self.control.condition.wait(timeout=max(0,left) if left is not None else None)

    def close(self):
        with self.control.condition:
            self.stop_api()
            self.owner.close()
            for name in list(self.claims):
                self.revoke(name)
            self._stop()

    def _start(self):
        # macOS sun_path is short. Do not disclose the data directory.
        self.path = Path(tempfile.mkdtemp(prefix="mcr-", dir="/tmp")) / "local"
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener = listener
        try:
            listener.bind(str(self.path))
            self.path.chmod(0o600)
            listener.listen(8)
            listener.settimeout(0.25)
            threading.Thread(target=self._accept, args=(listener,), daemon=True).start()
        except Exception:
            self._stop()
            raise

    def _stop(self):
        if self.join and self.join.challenge:
            try:
                self.join.remove()
            except OSError:
                pass
        if self.listener is not None:
            self.listener.close()
            self.listener = None
            shutil.rmtree(self.path.parent, ignore_errors=True)

    def _accept(self, listener):
        while self.listener is listener:
            try:
                peer, _ = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            if self.limit.acquire(False):
                threading.Thread(target=self._serve, args=(peer, listener), daemon=True).start()
            else:
                peer.close()

    def _serve(self, sock, listener):
        writer = session = None
        try:
            with sock, sock.makefile("rb") as fin, sock.makefile("wb") as fout:
                sock.settimeout(3)
                stream = lines(fin)
                auth = next(stream)
                name, token = check_id(auth.get("name")), auth.get("token")
                with self.control.condition:
                    if listener is not self.listener:
                        return
                    grant = self.claims.get(name)
                    if auth.get("op") == "rejoin":
                        if not (self.owner.closed and self._computing() and self.join and
                                self.join.accept(name, token)):
                            return
                        scopes = self.owner_scopes if self.join.key else self.public - {"jobs"}
                        grant = None
                    elif (self.owner.closed or not grant or not grant.get("key") or not isinstance(token, str) or
                            lease_seconds(grant) <= 0 or
                            not secrets.compare_digest(grant["key"], token)):
                        return
                    else:
                        scopes = grant["scopes"]
                    sock.settimeout(None)
                    writer = Writer(fout, lambda: disconnect(sock))
                    session = Session(self.control, name, writer, scopes, self)
                    if grant:
                        session.voice_ids = grant.get("voice_ids", frozenset())
                        session.expires_at = int(grant["expiresWall"])
                        session.aggregate = grant.get("issuer") is not None
                        grant.update(session=session, sock=sock, key=None)
                    else:
                        self.owner = session
                        self.control.condition.notify_all()
                    session.ready(rejoined=grant is None)
                def authorized():
                    return not grant or lease_seconds(grant)>0
                for msg in stream:
                    if not session.handle(msg,lease=authorized):
                        break
        except (StopIteration, OSError, TypeError, ValueError, RunError):
            pass
        finally:
            with self.control.condition:
                if session is self.owner:
                    self.retire()
                elif session and self.claims.get(name, {}).get("session") is session:
                    self.revoke(name)
            if writer:
                writer.close()
            self.limit.release()
