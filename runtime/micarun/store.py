"""Opt-in, fixed-revision model downloads owned by the desktop application."""
from pathlib import Path
import tempfile
import threading

from .catalog import Cancelled, expected_files, fetch_files, valid
from .engines import RunError


class Store:
    def __init__(self, control, fetch=fetch_files):
        self.control = control
        self.fetch = fetch
        self.thread = self.cancel = None
        self.current = None
        self.closing = False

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
            items = {}
            for name, model in self.control.engines.models.items():
                if model["bundled"]:
                    continue
                folder = self.control.engines.paths[name]
                if folder.is_symlink() or folder.exists():
                    items[name] = ("managed" if self.owned(model, folder) else "external")
            return {"event": "store", "items": items, "transfer": self.current}

    def _busy(self, name):
        c = self.control
        return any((job.kind == "chat" and job.args["model"] == name) or
                   (job.kind in ("generate","quantize") and name == job.args["model"])
                   for job in [*c.queue, *c.busy.values()])

    def start(self, name, sources=None):
        model, target = self.model(name)
        if model.get("localOnly"):
            if type(sources) is not dict or any(type(sources.get(k)) is not str for k in ("bank","tokenizer")):
                raise RunError("该模型只支持导入本地权重。")
        elif sources is not None:
            raise RunError("该模型不支持本地导入。")
        c = self.control
        with c.condition:
            if self.closing or c.paused or c.stopping:
                raise RunError("请先恢复接单，再安装模型。")
            if self.current:
                raise RunError("已有下载任务，请等待完成或取消。")
            if name in c.installed:
                raise RunError("此模型已经就绪。")
            if self._busy(name):
                raise RunError("此模型仍在使用中。")
            if target.parent.is_symlink() or target.is_symlink() or (
                    target.exists() and not self.owned(model, target)):
                raise RunError("目标目录有其他文件，已保留原文件。请先检查模型目录。")
            self.cancel = threading.Event()
            self.current = {"name": name, "bytes": 0, "total": model["bytes"]}
            self.thread = threading.Thread(target=self._download, name="download", daemon=True,
                                           args=(model, target, self.cancel, sources))
            c.emit(self.describe())
            self.thread.start()

    def _download(self, model, target, cancel, sources=None):
        c = self.control
        name = model["id"]
        result, message = "installed", "已安装，现在可以在对话中选择此模型。"

        if model["kind"] == "generate":
            message = "视频生成模型已就绪，可在「视频生成」中试用。"

        def progress(n, total):
            with c.condition:
                if cancel.is_set():
                    raise Cancelled
                self.current = {"name": name, "bytes": n, "total": total}
                c.emit({"event": "progress", **self.current})

        try:
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if target.parent.is_symlink():
                raise ValueError()
            with tempfile.TemporaryDirectory(dir=target.parent, prefix=".install-") as temp:
                stage = Path(temp) / "new"
                if model.get("localOnly"):
                    from .p14 import import_bank
                    import_bank(model, stage, progress, cancel, sources)
                else:
                    self.fetch(model, stage, progress, cancel)
                if not valid(model, stage, cancel=cancel):
                    raise RuntimeError("文件校验失败，安装未完成，源文件未改变。")
                (stage / ".micarun").write_text(name + "\n" + model["revision"])
                with c.condition:
                    if cancel.is_set() or c.stopping or c.paused or self.closing:
                        raise Cancelled
                    if self._busy(name) or target.is_symlink() or target.parent.is_symlink():
                        raise ValueError()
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
                    c.installed.append(name)
                    c.condition.notify_all()
        except Cancelled:
            result, message = "cancelled", "已取消下载。"
        except RuntimeError as ex:
            result, message = "failed", str(ex)
        except (OSError, ValueError):
            result, message = "failed", "无法写入模型，请检查磁盘空间、文件及目录权限。"
        except Exception:
            result, message = "failed", "安装失败，请稍后重试。"
        finally:
            with c.condition:
                self.current = None
                c.emit(dict(self.describe(), result=result, name=name, message=message))
                c.condition.notify_all()

    def stop(self, *, closing=False):
        with self.control.condition:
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
            if c.engines.chat.model == name:
                c.engines.chat.unload()
            # Only a verified, app-owned directory may enter the disposable tree.
            with tempfile.TemporaryDirectory(dir=target.parent, prefix=".remove-") as temp:
                target.rename(Path(temp) / "removed")
                if name in c.installed:
                    c.installed.remove(name)
            c.emit(dict(self.describe(), result="removed", name=name, message="已从本机移除该版本。"))
            c.condition.notify_all()
