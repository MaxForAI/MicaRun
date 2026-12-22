"""Optional per-library local KV storage. Files contain sensitive attention tensors.

Nothing is created until a caller explicitly opts in. Keep the allocator and
eviction policy usable from the lightweight control process without MLX.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import time

from . import VERSION

MIB = 1024**2
MAX_ENTRY = 96 * MIB
DISK_LIMIT = 512 * MIB
MAX_ENTRIES = 24
LIFETIME = 24 * 3600
RESERVE = 1024 * MIB
SCHEMA = 1
PATTERN = re.compile(r"([0-9a-f]{64})-([0-9a-f]{64})\.safetensors")


def model_key(row, bits):
    """Hash the exact verified model, tokenizer and template, including derived copies."""
    files = [(f["name"], f["bytes"], f.get("sha256") or f.get("gitBlob")) for f in row["files"]]
    if not files or not all(f[2] for f in files):
        return None
    raw = [SCHEMA, VERSION, row["id"], row.get("revision"), bits, sorted(files)]
    return hashlib.sha256(json.dumps(raw, separators=(",", ":")).encode()).hexdigest()


def digest(f):
    f.seek(0)
    h = hashlib.sha256()
    for block in iter(lambda: f.read(1024**2), b""):
        h.update(block)
    return h.hexdigest()


def private(s):
    return s.st_uid == os.getuid() and not (s.st_mode & 0o077)


class Disk:
    def __init__(self, root):
        self.root = Path(root)

    def folder(self, create=False):
        if create:
            self.root.mkdir(mode=0o700, exist_ok=True)
        try:
            s = self.root.lstat()
        except FileNotFoundError:
            return False
        if not (stat.S_ISDIR(s.st_mode) and private(s)):
            raise PermissionError("Unsafe cache directory")
        return True

    def entries(self, *, clear=False, newest=None):
        if not self.folder():
            return []
        active = []
        now = time.time()
        for path in self.root.iterdir():
            match = PATTERN.fullmatch(path.name)
            partial = re.fullmatch(r"\.writing-[a-z0-9_]+", path.name)
            if not match and not partial:
                continue
            try:
                s = path.lstat()
                if not stat.S_ISREG(s.st_mode):
                    continue
                age = now - s.st_mtime
                if clear or partial and age > 300:
                    path.unlink()
                elif partial:
                    continue
                elif (not 0 <= age < LIFETIME or not private(s) or s.st_nlink != 1 or
                      not 16 <= s.st_size <= MAX_ENTRY):
                    path.unlink()
                else:
                    active.append((s.st_atime_ns, s.st_size, path, match[1], match[2]))
            except FileNotFoundError:
                continue
        # Prefer the just-published file even on a volume with coarse access times.
        # A previous writer may have exited between publishing and pruning.
        active.sort(key=lambda e: (e[2] == newest, e), reverse=True)
        used = 0
        kept = []
        keys = set()
        for entry in active:
            if entry[3] in keys or used + entry[1] > DISK_LIMIT or len(kept) >= MAX_ENTRIES:
                entry[2].unlink(missing_ok=True)
            else:
                used += entry[1]
                keys.add(entry[3])
                kept.append(entry)
        return kept

    def status(self, clear=False):
        entries = self.entries(clear=clear)
        return dict(bytes=sum(e[1] for e in entries), count=len(entries), limit=DISK_LIMIT,
                    lifetimeSeconds=LIFETIME, maxEntryBytes=MAX_ENTRY)

    def write(self, key, size, save):
        if not 0 < size < MAX_ENTRY or not re.fullmatch("[0-9a-f]{64}", key):
            return False
        if not self.folder(create=True) or shutil.disk_usage(self.root).free < RESERVE + size + MIB:
            return False
        with tempfile.NamedTemporaryFile(dir=self.root, prefix=".writing-", delete=False) as f:
            path = Path(f.name)
            try:
                save(f)
                f.flush()
                n = os.fstat(f.fileno()).st_size
                if not 16 <= n <= min(MAX_ENTRY, DISK_LIMIT) or shutil.disk_usage(self.root).free < RESERVE:
                    return False
                sha = digest(f)
                target = self.root / f"{key}-{sha}.safetensors"
                # A failed rename must leave both the old value and other keys intact.
                os.replace(path, target)
                self.entries(newest=target)
                return True
            finally:
                path.unlink(missing_ok=True)

    def read(self, keys, load):
        """Try the longest exact token match. Verify the same fd MLX will read."""
        entries = {e[3]: e for e in self.entries()}
        for key, offset in reversed(keys.items()):
            if key not in entries:
                continue
            _, n, path, _, sha = entries[key]
            try:
                with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
                    s = os.fstat(f.fileno())
                    if (not stat.S_ISREG(s.st_mode) or not private(s) or s.st_nlink != 1 or
                            s.st_size != n or digest(f) != sha):
                        raise ValueError("Discard damaged cache")
                    f.seek(0)
                    result = load(f, offset, key)
                    os.utime(f.fileno(), ns=(time.time_ns(), s.st_mtime_ns))
                    return result
            except (ValueError, KeyError, IndexError, TypeError, OSError, OverflowError, RuntimeError, RecursionError):
                path.unlink(missing_ok=True)
        return None
