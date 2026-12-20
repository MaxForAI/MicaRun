"""AppKit bridge entry point. Run with the bundled interpreter in isolated mode."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from micarun import VERSION
from micarun.api_server import API, DEFAULT_PORT
from micarun.api_jobs import ApiJobs, Problem
from micarun.catalog import read_catalog
from micarun.capabilities import inspect_installed
from micarun.imported import discover as local_models
from micarun.controller import Controller
from micarun.engines import Engines, RunError
from micarun.machine import Mac
from micarun.store import Store
from micarun.precision import PrecisionBank
from micarun.p14 import descriptor
from micarun.profile import Profile
from micarun.notebook import Notebook
from micarun.quality import Quality
from micarun.voices import Voices
from micarun.selection import Timings
from micarun.recovery import Recovery
from micarun.routing import SYSTEM_MODELS, DEFAULTS, updated_routes
from micarun.planner import IDLE, PRESETS

lock = threading.Lock()


def emit(item):
    try:
        with lock:
            print(json.dumps(item, ensure_ascii=False, allow_nan=False), flush=True)
    except BrokenPipeError:
        pass


def config(data, registry):
    """Recover valid preferences independently, even if an imported model was removed."""
    path = data / "settings.json"
    try:
        if path.is_symlink() or path.stat().st_size > 1024 * 1024:
            return {}
        settings = json.loads(path.read_text())
    except (ValueError, OSError, RecursionError):
        return {}
    if not isinstance(settings, dict):
        return {}
    cleaned = {k: settings[k] for k in ("adaptive", "deep", "adjustPinned", "followPrecision",
                                       "conserve", "keepTasks") if type(settings.get(k)) is bool}
    if type(settings.get("idle")) is int and settings["idle"] in IDLE:
        cleaned["idle"] = settings["idle"]
    if isinstance(settings.get("preference"), str) and settings["preference"] in PRESETS:
        cleaned["preference"] = settings["preference"]
    routes = {}
    if isinstance(settings.get("routes"), dict):
        for slot, name in settings["routes"].items():
            try:
                routes = updated_routes(registry, routes, {slot:name})
            except ValueError:
                continue
    return dict(cleaned, routes=routes)


def save(data, settings):
    dest = data / "settings.json"
    with tempfile.NamedTemporaryFile(dir=data, delete=False, mode="w") as f:
        json.dump(settings, f)
    Path(f.name).replace(dest)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=Path.home() / "Library/Application Support/MicaRun")
    parser.add_argument("--temp", type=Path)
    args = parser.parse_args()
    data = args.data.resolve()
    data.mkdir(mode=0o700, parents=True, exist_ok=True)
    registry = read_catalog(ROOT / "catalog.json")
    bank = descriptor()
    registry[bank["id"]] = bank
    local_models(data,registry)
    paths = {i: ((ROOT if row["bundled"] else data) / "models" / i) for i, row in registry.items()}
    inspect_installed(registry,paths)
    with tempfile.TemporaryDirectory(prefix="MicaRun-", dir=args.temp) as tmp:
        engines = Engines(ROOT, Path(tmp), registry, paths)
        engines.bank = PrecisionBank(data, registry)
        control = Controller(Mac(), engines, emit, settings=config(data, registry))
        control.recovery=Recovery(data,registry,emit,args.temp)
        store = Store(control)
        control.quality = Quality(control, data)
        control.timings = Timings(data,control.machine,registry)
        control.voices = Voices(data, ROOT/"bin/voice-worker")
        control.api_jobs=ApiJobs(control,data,emit)
        control.notebook=Notebook(data,engines.temp,emit)
        api = API(control)
        profile = Profile(control,data)
        try:
            emit({"event": "ready", "version": VERSION, "first":profile.first,
                  "systemModels": [dict(id=k, kind=v[0], title=v[1]) for k,v in SYSTEM_MODELS.items()],
                  "defaults": DEFAULTS, "routes": control.routes, "models": [
                dict({k: v for k, v in row.items() if k != "files" and not k.startswith("_")},
                     assets=[dict(name=file.get("remote",file["name"]),bytes=file["bytes"],
                                  digest=file.get("sha256") or file.get("gitBlob"),
                                  repo=file.get("repository",row["repository"]),
                                  rev=file.get("revision",row["revision"]))
                             for file in row.get("files",[]) if not row.get("localOnly") and not row.get("imported")])
                for row in registry.values()]})
            control.recovery.publish()
            control.api_jobs.publish()
            control.notebook.publish()
            control.quality.publish()
            control.voices.refresh()
            emit(control.voices.snapshot())
            for line in sys.stdin:
                task_id = None
                try:
                    msg = json.loads(line)
                    if not isinstance(msg, dict):
                        raise RunError("控制消息格式错误。")
                    op, task_id = msg.get("op"), msg.get("id")
                    if op == "submit":
                        control.submit(task_id, msg.get("kind"), msg.get("args"), msg.get("background"),
                                       persist=msg.get("persist",True) is True)
                    elif op in ("restoreTask","discardTask"):
                        control.recovery.handle(control,msg.get("key"),op=="discardTask")
                    elif op == "cancel":
                        control.cancel(task_id)
                    elif op == "voices":
                        emit(control.voices.update(msg))
                    elif op == "checkQuality":
                        control.quality.start(msg.get("model"), bits=msg.get("bits"))
                    elif op == "stopQuality":
                        control.quality.cancel()
                    elif op == "autoCandidate":
                        control.quality.toggle(msg.get("model"), msg.get("enabled"), msg.get("bits"))
                        profile.show()
                    elif op == "profile":
                        profile.intent(msg)
                        profile.start(msg.get("force") is True)
                    elif op == "refreshProfile":
                        profile.intent(msg)
                        profile.show()
                    elif op == "greeted":
                        profile.finished_first()
                    elif op == "pause":
                        control.pause()
                        store.stop()
                    elif op == "background":
                        control.background(task_id)
                    elif op == "releaseIdle":
                        control.release_idle()
                    elif op == "suspend":
                        control.suspend()
                        if store.current and store.current.get("pausable"):
                            store.stop(keep=True)
                    elif op == "download":
                        store.start(msg.get("model"), intent=msg.get("precision"))
                    elif op == "importLegacy":
                        store.import_legacy(msg.get("folder"))
                    elif op == "importMLX":
                        store.import_mlx(msg.get("folder"))
                    elif op == "importModel":
                        store.start(msg.get("model"), sources={"model":msg.get("folder")}, intent=msg.get("precision"))
                    elif op == "importBank":
                        store.start(bank["id"], sources=msg.get("folders"), intent=msg.get("precision"))
                    elif op == "stopDownload":
                        store.stop()
                    elif op == "pauseDownload":
                        store.stop(keep=True)
                    elif op == "discardDownload":
                        store.discard(msg.get("model"))
                    elif op == "setPrecision":
                        control.change_precision(msg.get("model"), msg.get("mode"))
                    elif op == "removePrecision":
                        control.remove_precision(msg.get("model"), msg.get("bits"))
                    elif op == "removeModel":
                        store.remove(msg.get("model"))
                        save(data,control.settings({}))
                    elif op == "notes":
                        control.notebook.handle(msg)
                    elif op == "apiJob":
                        key=msg.get("key","")
                        action=msg.get("action")
                        if not isinstance(key,str) or not key.startswith("job_") or action not in ("cancel","delete","resume","export"):
                            raise RunError("无效的作业操作。")
                        try:
                            if action=="export":
                                control.api_jobs.export(key[4:])
                            else:
                                control.api_jobs.action(key[4:],action)
                        except Problem as exc:
                            raise RunError(str(exc)) from None
                    elif op == "api":
                        emit(api.switch(msg.get("enabled"), msg.get("port", DEFAULT_PORT)))
                    elif op == "rotateKey":
                        emit(api.rotate())
                    elif op == "resume":
                        control.resume()
                    elif op == "settings":
                        save(data, control.settings(msg))
                    elif op == "reserveRestart":
                        ticket = msg.get("ticket")
                        emit({"event": "restartChecked", "ticket": ticket,
                              "allowed": control.reserve_restart(ticket, store)})
                    elif op == "releaseRestart":
                        control.release_restart(msg.get("ticket"))
                    elif op == "status":
                        emit({"event": "state", **control.snapshot()})
                        emit(control.voices.snapshot())
                        emit(store.describe())
                        control.recovery.publish()
                        control.quality.publish()
                        emit(api.status())
                    elif op == "pressure":
                        if msg.get("level") in ("normal", "warning", "critical"):
                            with control.condition:
                                control.pressure_hint = msg["level"]
                                control.condition.notify_all()
                    elif op == "shutdown":
                        break
                    else:
                        raise RunError("未知操作。")
                except (RunError, ValueError, TypeError, OSError) as e:
                    emit({"event": "failed" if task_id else "error", "id": task_id,
                          "message": str(e) if isinstance(e, RunError) else "无法完成本次操作。"})
        finally:
            control.suspend()
            api.close()
            store.stop(closing=True)
            control.close()


if __name__ == "__main__":
    main()
