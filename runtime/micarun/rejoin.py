"""Reattach a shared kit owner without weakening the library lock.

One transient, local rendezvous exists only while the original owner is
absent and another computing client is still connected. A private library
gives access to inference. Administrative access also requires the owner's
explicit 256-bit key, supplied over stdin and never written by this service.
"""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import select
import socket
import stat
import tempfile
import time

from . import VERSION
from .kit_config import RequestError


def read_key(fd):
    raw = bytearray()
    deadline = time.monotonic() + 5
    while len(raw) < 65:
        if not select.select([fd], [], [], max(0, deadline - time.monotonic()))[0]:
            break
        block = os.read(fd, 65 - len(raw))
        if not block:
            break
        raw.extend(block)
    if not re.fullmatch(b"[0-9a-f]{64}\n", raw):
        raise RequestError("invalidRequest", "恢复密钥格式无效。")
    return bytes.fromhex(raw[:-1].decode("ascii"))


def _private(path, kind):
    info = path.lstat()
    return kind(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077


def _write(fd, data):
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


class Rendezvous:
    def __init__(self, data, profile, args, key=None):
        self.data = data
        self.marker = data / ".micarun-rejoin"
        self.key = key
        self.config = dict(profile=profile, version=VERSION, name=args.name, idle=args.idle,
                           preference=args.preference, cap=args.cap_mib, protected=bool(key))
        self.challenge = None

    def _proof(self, info, role):
        message = json.dumps([role, info], sort_keys=True).encode()
        return hmac.new(self.key or bytes.fromhex(info["nonce"]), message, hashlib.sha256).hexdigest()

    def remove(self):
        self.challenge = None
        self.marker.unlink(missing_ok=True)

    def publish(self, path):
        if not _private(self.data, stat.S_ISDIR):
            return False
        info = dict(config=self.config, path=str(path), nonce=secrets.token_hex(32))
        with tempfile.NamedTemporaryFile(dir=self.data, prefix=".lease-", delete=False) as f:
            try:
                f.write(json.dumps(dict(info=info, proof=self._proof(info, "host"))).encode())
                f.flush()
                os.replace(f.name, self.marker)
            finally:
                Path(f.name).unlink(missing_ok=True)
        self.challenge = self._proof(info, "client")
        return True

    def accept(self, name, proof):
        if (self.challenge and name == self.config["name"] and isinstance(proof, str)
                and secrets.compare_digest(self.challenge, proof)):
            self.remove()
            return True
        return False

    def connect(self):
        if not _private(self.data, stat.S_ISDIR) or not _private(self.marker, stat.S_ISREG):
            return None
        with os.fdopen(os.open(self.marker, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK), "rb") as f:
            packet = json.loads(f.read(4096))
        info = packet["info"]
        path = Path(info["path"])
        if (info["config"] != self.config or not re.fullmatch(r"/tmp/mcr-[\w-]+/local", str(path))
                or not _private(path.parent, stat.S_ISDIR) or not _private(path, stat.S_ISSOCK)
                or not secrets.compare_digest(packet["proof"], self._proof(info, "host"))):
            raise RequestError("forbidden", "共享服务仍在运行，请核对原应用、运行配置和恢复密钥。")
        peer = socket.socket(socket.AF_UNIX)
        try:
            peer.settimeout(4)
            peer.connect(str(path))
            peer.sendall(json.dumps(dict(op="rejoin", name=self.config["name"],
                                         token=self._proof(info, "client"))).encode() + b"\n")
            first = peer.recv(65536)
            if not first:
                raise ConnectionError
            peer.settimeout(None)
            return peer, first
        except BaseException:
            peer.close()
            raise


def relay(connection):
    """Bounded stdio proxy for the existing Swift transport. No new controller."""
    peer, first = connection
    with peer:
        try:
            _write(1, first)
            while True:
                readable, _, _ = select.select([0, peer], [], [])
                if peer in readable:
                    data = peer.recv(65536)
                    if not data:
                        break
                    _write(1, data)
                if 0 in readable:
                    data = os.read(0, 65536)
                    if not data:
                        break
                    peer.sendall(data)
        except OSError:
            pass
