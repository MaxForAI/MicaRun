"""Opt-in fixed-revision transfers shared by desktop and embedded owners."""
from pathlib import Path
import shutil
import tempfile
import subprocess
import uuid
import threading

from .catalog import Cancelled, expected_files, fetch_files, valid, matches
from .engines import IntegrityError, RunError, signature
from .machine import MIB
from .capabilities import inspect
from .precision import ON_DEMAND, modes, targets, estimate
from .routing import FISH
from .downloads import Download, key


class Store:
    def __init__(self, control, fetch=fetch_files, *, data=None):
        self.control = control
        self.fetch = fetch
        self.thread = self.cancel = None
        self.current = None
        self.keep = False
        self.closing = False
        self.storage = None
        if data is not None:
            from .storage import Storage
            self.storage=control.storage=Storage(self,data)

    def model(self, name):
        if not isinstance(name, str) or name not in self.control.engines.models:
            raise RunError("请选择目录中的模型。")
        model = self.control.engines.models[name]
        if model["bundled"]:
            raise RunError("内置模型由应用管理，无法单独修改。")
        return model, self.control.engines.paths[name]

    @staticmethod
    def owned(model, folder):
        marker = folder / ".micarun"
        try:
            return (expected_files(model, folder) and marker.stat().st_size < 256 and
                    marker.read_text() == model["id"] + "\n" + model["revision"])
        except (OSError, UnicodeError):
            return False

    def describe(self):
        with self.control.condition:
            items, partial = {}, {}
            for name, model in self.control.engines.models.items():
                if model["bundled"]:
                    continue
                folder = self.control.engines.paths[name]
                if folder.is_symlink() or folder.exists():
                    items[name] = ("managed" if self.owned(model, folder) else "external")
                if not self.current or self.current["name"] != name:
                    record = Download(model,folder).read()
                    if record:
                        partial[name] = record["received"] if record.get("key") == key(model) else 0
            return {"event": "store", "items": items, "transfer": self.current, "partial":partial}

    def discard(self, name):
        with self.control.condition:
            if self.current:
                raise RunError("请先暂停正在进行的下载。")
            Download(*self.model(name)).discard()
            self.control.emit(self.describe())

    def _busy(self, name):
        c = self.control
        if c.quality and c.quality.current and c.quality.current["model"] == name:
            return True
        return any(job.args.get("model") == name or
                   (job.kind == "video" and job.args.get("audio") and job.args.get("audioModel") == name)
                   for job in [*c.queue, *c.busy.values()])

    def _reuse_video(self, model, stage, cancel):
        """Clone exact shared components locally. Removal of either pack remains safe."""
        c = self.control
        with c.condition:
            peers = [(c.engines.models[k], c.engines.paths[k]) for k in c.installed
                     if c.engines.models[k]["kind"] == "generate"]
        for other, source in peers:
            if not expected_files(other, source):
                continue
            for spec in model["files"]:
                if cancel.is_set():
                    raise Cancelled
                name = spec["name"]
                if (not spec.get("sha256") or (stage/name).exists() or not any(
                        spec["sha256"] == item.get("sha256") and name == item["name"]
                        for item in other["files"])):
                    continue
                if matches(source/name, spec, cancel=cancel):
                    stage.mkdir(mode=0o700, exist_ok=True)
                    # Clone on APFS only. The regular installer verifies every file.
                    subprocess.run(["/bin/cp","-c",str(source/name),str(stage/name)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _intent(self, model, request, received=0):
        if request is None:
            return None, None
        if type(request) is not dict or not self.control.bank:
            raise RunError("精度设置无效。")
        name = model["id"]
        mode, prepare = request.get("mode"), request.get("prepare")
        if mode not in modes(model):
            raise RunError("请先选择支持的推理精度。")
        if prepare is not None and (mode != "auto" or type(prepare) is not int):
            raise RunError("仅 Auto 支持预备轻量副本。")
        if mode.isdigit() and int(mode) in targets(model):
            prepare = int(mode)
        bank = self.control.bank
        if mode == ON_DEMAND and not bank.selectable(name,mode):
            raise RunError("已有 4 位文件，请直接选择 Auto。")
        if prepare is not None and (name,prepare) in bank.versions:
            prepare = None
        if prepare is not None:
            bank.validate_new(name, prepare)
        required = model["bytes"] - received + (estimate(model,prepare) if prepare else 0)
        if shutil.disk_usage(bank.root.parent).free < required + 512*MIB:
            raise RunError("剩余空间不足以保存所选模型和精度，请检查本机存储。")
        return mode, prepare

    def import_mlx(self, folder):
        from .imported import install
        if isinstance(folder,str):
            source=Path(folder)
            if (source.suffix.lower()==".gguf" or source.is_dir() and not source.is_symlink()
                    and not next(source.glob("*.safetensors"),None) and
                    any(path.suffix.lower()==".gguf" for path in source.iterdir())):
                from .native_chat import install as install_gguf
                return self._import(folder, "local-gguf", install_gguf)
        self._import(folder, "local-mlx", install)

    def import_legacy(self, folder):
        from .migration import import_old
        self._import(folder, "legacy-app", import_old)

    def _import(self, folder, name, install):
        c = self.control
        with c.condition:
            if (not isinstance(folder,str) or not c.bank or self.current or c.restart_ticket
                    or self.closing or c.paused or c.suspended or c.stopping):
                raise RunError("暂时无法导入模型，请等待当前操作完成。")
            self.cancel=threading.Event()
            self.keep=False
            self.current=dict(name=name,bytes=0,total=0,pausable=False)
            self.thread=threading.Thread(target=install,name="import-"+name,daemon=True,
                                         args=(self,Path(folder),self.cancel))
            c.emit(self.describe())
            self.thread.start()

    def _check_install(self, model, target):
        name = model["id"]
        if name in self.control.installed:
            raise RunError("此模型已经就绪。")
        if self._busy(name):
            raise RunError("此模型仍在使用中。")
        if target.parent.is_symlink() or target.is_symlink() or (
                target.exists() and not self.owned(model, target)):
            raise RunError("目标目录有其他文件，已保留原文件。请先检查模型目录。")

    def install_matched(self, model, source, cancel):
        """Finish a folder import in the existing cancellable transfer slot."""
        c = self.control
        name = model["id"]
        with c.condition:
            if cancel.is_set() or self.closing or c.stopping or c.paused or c.suspended:
                raise Cancelled
            target = c.engines.paths[name]
            try:
                self._check_install(model, target)
                if self.storage:
                    self.storage.admit(model["bytes"])
            except RunError as error:
                raise RuntimeError(str(error)) from error
            self.current.update(name=name,total=model["bytes"])
            c.emit(self.describe())
        self._download(model, target, cancel, sources={"model":str(source)})

    def start(self, name, sources=None, intent=None):
        model, target = self.model(name)
        if model.get("imported"):
            raise RunError("请重新选择本机 MLX 模型文件夹。")
        if model.get("localOnly"):
            if type(sources) is not dict or any(type(sources.get(k)) is not str for k in ("bank","tokenizer")):
                raise RunError("该模型只支持导入本地权重。")
        elif sources is not None:
            if (type(sources) is not dict or type(sources.get("model")) is not str
                    or model["kind"] not in ("chat", "tts", "asr", "generate")):
                raise RunError("该模型不支持本地导入。")
            folder = Path(sources["model"])
            if not folder.is_absolute() or folder.is_symlink() or not folder.is_dir():
                raise RunError("请选择本机模型目录。")
        c = self.control
        with c.condition:
            if c.restart_ticket:
                raise RunError("正在重启更新，请稍后再安装模型。")
            if self.closing or c.paused or getattr(c,"suspended",False) or c.stopping:
                raise RunError("请先恢复接单，再安装模型。")
            if self.current:
                raise RunError("已有下载任务，请等待完成或取消。")
            self._check_install(model, target)
            download = Download(model, target) if sources is None and self.fetch is fetch_files else None
            cached = download.read() if download else {}
            if cached.get("key") != key(model):
                cached = {}
            if intent is None:
                intent = cached.get("intent")
            mode, prepare = self._intent(model, intent, cached.get("received",0))
            if self.storage:
                extra=estimate(model,prepare) if prepare else 0
                self.storage.admit(model["bytes"]-cached.get("received",0)+extra)
            self.cancel = threading.Event()
            self.keep = False
            self.current = {"name": name, "bytes": cached.get("received",0),
                            "total": model["bytes"], "pausable":bool(download)}
            self.thread = threading.Thread(target=self._download, name="download", daemon=True,
                                           args=(model, target, self.cancel, sources, mode, prepare, download, intent))
            c.emit(self.describe())
            self.thread.start()

    def _download(self, model, target, cancel, sources=None, mode=None, prepare=None, download=None, intent=None):
        c = self.control
        name = model["id"]
        error_code = None
        result, message = "installed", "已安装，现在可以在对话中选择此模型。"

        if model["kind"] != "chat":
            message = model["title"] + " 已就绪，可在功能页和本地 API 中选择。"

        def progress(n, total):
            with c.condition:
                if cancel.is_set():
                    raise Cancelled
                self.current = {"name": name, "bytes": n, "total": total, "pausable":bool(download)}
                if download:
                    download.save(n)
                c.emit({"event": "progress", **self.current})

        try:
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if target.parent.is_symlink():
                raise ValueError()
            with tempfile.TemporaryDirectory(dir=target.parent, prefix=".install-") as temp:
                if download:
                    download.begin(intent)
                stage = download.stage if download else Path(temp) / "new"
                if model.get("localOnly"):
                    from .p14 import import_bank
                    import_bank(model, stage, progress, cancel, sources)
                elif sources is not None:
                    from .p14 import copy_sources
                    copy_sources(model,stage,progress,cancel,{"model":Path(sources["model"])})
                else:
                    if model["kind"] == "generate":
                        self._reuse_video(model, stage, cancel)
                    if download:
                        self.fetch(model,stage,progress,cancel,cache=download.root)
                    else:
                        self.fetch(model,stage,progress,cancel)
                voice = getattr(c.engines, "voice", None) if model["kind"]=="tts" else None
                try:
                    checked = signature(model, stage) if voice else None
                except IntegrityError:
                    error_code = "integrity"
                    raise RuntimeError("文件校验失败，安装未完成，源文件未改变。") from None
                if not valid(model, stage, cancel=cancel, parallel=name==FISH):
                    error_code = "integrity"
                    raise RuntimeError("文件校验失败，安装未完成，源文件未改变。")
                (stage / ".micarun").write_text(name + "\n" + model["revision"])
                with c.condition:
                    if cancel.is_set() or c.stopping or c.paused or self.closing:
                        raise Cancelled
                    if self._busy(name) or target.is_symlink() or target.parent.is_symlink():
                        raise ValueError()
                    if self.storage:
                        self.storage.admit(0,final=True)
                    previous = Path(temp) / "old"
                    if target.exists():
                        if not self.owned(model, target):
                            raise ValueError()
                        target.rename(previous)
                    try:
                        stage.rename(target)
                    except Exception:
                        if previous.exists():
                            previous.rename(target)
                        raise
                    if voice:
                        voice.installed(model, target, checked)
                    inspect(model, target)
                    c.installed.append(name)
                    if c.quality:
                        c.quality.refresh(name)
                        c.quality.publish()
                    # A preparation failure must not misreport a valid source as a
                    # failed download. Only a published copy can become the default.
                    try:
                        if prepare:
                            c.submit("pack-"+uuid.uuid4().hex, "quantize",
                                     dict(model=name,bits=prepare,useAuto=mode=="auto"),persist=True)
                            message = f"源文件已安装，正在准备 {prepare} 位副本。"
                        elif mode:
                            c.bank.save(name, mode)
                    except RunError as exc:
                        message = "源文件已安装，精度未切换。" + str(exc)
                    c.condition.notify_all()
        except Cancelled:
            result, message = "cancelled", "已取消下载。"
            if download and self.keep:
                result, message = "paused", "已暂停下载，保留已完成的文件与分片。"
        except (RuntimeError,RunError) as ex:
            result, message = "failed", str(ex)
        except (OSError, ValueError):
            result, message = "failed", "无法写入模型，请检查磁盘空间、文件及目录权限。"
        except Exception:
            result, message = "failed", "安装失败，请稍后重试。"
        finally:
            with c.condition:
                if result in ("installed","cancelled") and (download or result=="installed"):
                    try:
                        Download(model,target).discard()
                    except OSError:
                        message += " 下载缓存未能清理。"
                self.current = None
                c.emit(dict(self.describe(), result=result, name=name, message=message,
                            **({"code":error_code} if error_code else {})))
                c.condition.notify_all()

    def stop(self, *, closing=False, keep=False):
        with self.control.condition:
            self.keep = keep or closing
            if closing:
                self.closing = True
            if self.cancel:
                self.cancel.set()
            thread = self.thread
        if thread:
            thread.join(timeout=3)

    def remove(self, name):
        model, target = self.model(name)
        c = self.control
        with c.condition:
            if self.current or self._busy(name):
                raise RunError("请先等待下载或正在使用此模型的任务结束。")
            bank = getattr(c.engines, "bank", None)
            if bank and any(source == name for source, bits in bank.versions):
                raise RunError("请先在精度管理中移除此模型的量化副本。")
            if not self.owned(model, target):
                raise RunError("目录不属于 MicaRun 或已发生变化，未移除任何文件。")
            if bank and bank.selected.get(name)==ON_DEMAND:
                bank.save(name,"auto")
            if c.engines.chat.model == name:
                c.engines.chat.unload()
            voice = getattr(c.engines, "voice", None)
            if voice and voice.model == name:
                voice.unload()
            # Only a verified, app-owned directory may enter the disposable tree.
            with tempfile.TemporaryDirectory(dir=target.parent, prefix=".remove-") as temp:
                target.rename(Path(temp) / "removed")
                if voice:
                    voice.verified.pop(name, None)
                if name in c.installed:
                    c.installed.remove(name)
            if c.quality:
                c.quality.removed(name)
            if model.get("imported"):
                c.emit(dict(event="localModel",removed=name))
                c.engines.models.pop(name,None)
                c.engines.paths.pop(name,None)
                directory = bank.root.parent/"imports"
                if not directory.is_symlink():
                    (directory/(name+".json")).unlink(missing_ok=True)
                c.routes={k:v for k,v in c.routes.items() if v!=name}
            c.emit(dict(self.describe(), result="removed", name=name, message="已从本机移除该版本。"))
            c.condition.notify_all()
