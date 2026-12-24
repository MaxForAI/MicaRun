"""Copy legacy bundled weights from a chosen app. Never run its code or replace user files."""
import ctypes
from contextlib import nullcontext
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import sys
import tempfile
import threading

from .catalog import Cancelled, valid
from .capabilities import inspect
from .engines import RunError
from .machine import MIB
from .p14 import copy_sources


def _regular(file, limit):
    if file.is_symlink() or not file.is_file() or file.stat().st_size > limit:
        raise ValueError("Invalid metadata")
    return file.read_bytes()


def legacy_sources(app, models):
    app = Path(app)
    if not app.is_absolute() or app.suffix != ".app" or app.is_symlink():
        raise ValueError("Select a local app bundle")
    contents = app/"Contents"
    engine = contents/"Resources"/"engine"
    sources = engine/"models"
    if any(p.is_symlink() or not p.is_dir() for p in (app,contents,contents/"Resources",engine,sources)):
        raise ValueError("No local weights")
    info = plistlib.loads(_regular(contents/"Info.plist", 1024*1024))
    if (not isinstance(info,dict) or info.get("CFBundleIdentifier") != "app.micarun.desktop"
            or not re.fullmatch(r"0\.(?:[0-9]|1[0-2])\.\d+",str(info.get("CFBundleShortVersionString","")))):
        raise ValueError("Choose an earlier MicaRun release")
    catalog = json.loads(_regular(engine/"catalog.json",4*MIB))
    if not isinstance(catalog,list):
        raise ValueError("Invalid catalog")
    included = {}
    for old in catalog:
        if not isinstance(old,dict) or old.get("bundled") is not True:
            continue
        name = old.get("id")
        if not isinstance(name,str) or not re.fullmatch(r"[a-z0-9-]+", name):
            raise ValueError("Invalid model ID")
        row = models.get(name)
        if (not row or row.get("bundled") or row.get("localOnly") or row.get("imported")
                or row["kind"] not in ("chat","asr") or old.get("kind") != row["kind"]):
            continue
        if name in included or row["revision"] != old.get("revision"):
            raise ValueError("Incompatible model revision")
        included[name] = sources/name
    if not included:
        raise ValueError("No matching legacy weights")
    return included


def _publish(src, dst):
    # On macOS an exclusive rename also protects against a new directory
    # appearing between the last check and publication.
    if sys.platform == "darwin":
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.renamex_np(os.fsencode(src), os.fsencode(dst), 0x00000004) != 0:  # RENAME_EXCL
            raise OSError(ctypes.get_errno(), "Could not commit model")
    else:
        if os.path.lexists(dst):
            raise FileExistsError()
        src.rename(dst)


def migrate(app, data, models, cancel=None, *, lock=None, progress=None, storage=None):
    """Idempotent even after a force quit. Only promote fully verified directories."""
    cancel = cancel or threading.Event()
    chosen = legacy_sources(app,models)
    data = Path(data)
    target = data/"models"
    if data.is_symlink() or target.is_symlink():
        raise ValueError("Unexpected link")
    target.mkdir(mode=0o700,parents=True,exist_ok=True)
    missing = []
    for key, src in chosen.items():
        if cancel.is_set():
            raise Cancelled()
        dest = target/key
        if os.path.lexists(dest):
            if not valid(models[key],dest,cancel=cancel):
                raise RunError("同名文件夹已有不同内容，未覆盖任何文件。")
            continue
        if not valid(models[key],src,full=False):
            raise ValueError("Incomplete source")
        missing.append(key)
    total = sum(models[k]["bytes"] for k in missing)
    if total and storage:
        with lock or nullcontext():
            storage.admit(total)
            if progress:
                progress(0,total)
    if total and shutil.disk_usage(target).free < total+128*MIB:
        raise RunError("空间不足，旧版应用和模型均已保留。")
    completed = 0
    def advance(n, size):
        if progress:
            progress(completed+n,total)
    with tempfile.TemporaryDirectory(dir=target,prefix=".legacy-") as directory:
        stage = Path(directory)
        for key in missing:
            model = models[key]
            folder = stage/key
            copy_sources(model,folder,advance,cancel,{"model":chosen[key]})
            if not valid(model,folder,cancel=cancel):
                raise RunError("文件校验失败，请修复后重试。")
            (folder/".micarun").write_text(key+"\n"+model["revision"])
            completed += model["bytes"]
        with lock or nullcontext():
            if cancel.is_set():
                raise Cancelled()
            if data.is_symlink() or target.is_symlink() or any(os.path.lexists(target/k) for k in missing):
                raise FileExistsError("Library changed")
            if total and storage:
                storage.admit(0,final=True)
            moved = []
            try:
                for key in missing:
                    st = (stage/key).stat()
                    _publish(stage/key,target/key)
                    moved.append((key,st.st_ino))
            except OSError:
                # Only roll back the exact directories just published here.
                for key, inode in reversed(moved):
                    if (target/key).lstat().st_ino == inode:
                        _publish(target/key,stage/key)
                raise
    return dict(added=missing, retained=[k for k in chosen if k not in missing], bytes=total)


def import_old(store, source, cancel):
    c = store.control
    def progress(done,total):
        with c.condition:
            store.current.update(bytes=done,total=total)
            c.emit(dict(event="progress",**store.current))
    status, message = "failed", "请选择包含兼容内置模型的旧版 MicaRun 应用。"
    result = {}
    try:
        result = migrate(source,c.bank.root.parent,c.engines.models,cancel,lock=c.condition,progress=progress,
                         storage=getattr(store,"storage",None))
        with c.condition:
            for key in result["added"]+result["retained"]:
                if key not in c.installed:
                    inspect(c.engines.models[key],c.engines.paths[key])
                    c.installed.append(key)
            if c.quality:
                c.quality.check_current()
                c.quality.publish()
        status = "installed"
        message = "已导入旧版内置模型，原有文件和设置已保留。" if result["added"] else "旧版内置模型已经可用。"
    except Cancelled:
        status, message = "cancelled","已取消导入。"
    except RunError as exc:
        message = str(exc)
    except (OSError, ValueError, TypeError, RuntimeError, KeyError, plistlib.InvalidFileException):
        pass
    finally:
        with c.condition:
            store.current = None
            c.emit(dict(store.describe(), result=status, name="legacy-app", message=message, **result))
            c.condition.notify_all()
