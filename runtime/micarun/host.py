"""The private SDK and the optional desktop console use the same model owner."""
from contextlib import contextmanager
import fcntl
import json
import os

from .catalog import read_catalog
from .capabilities import inspect_installed
from .imported import discover as local_models
from .controller import Controller
from .engines import Engines, RunError
from .machine import Mac
from .precision import PrecisionBank
from .p14 import descriptor
from .planner import IDLE, PRESETS
from .routing import updated_routes
from .selection import Timings
from .voices import Voices


class LibraryBusy(RunError):
    pass


@contextmanager
def library(data):
    """Exclusive per-directory lease. Aliases resolve to the same inode.

    There is no persistent lock file or stale PID to clean up after a crash.
    The descriptor isn't inherited by model workers.
    """
    data.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(data, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise LibraryBusy("资料库已由另一个运行实例使用，请选择独立的资料目录。") from None
        yield
    finally:
        os.close(fd)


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
                                       "conserve", "keepTasks", "ssdCache") if type(settings.get(k)) is bool}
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


def create(root, data, temp, emit, *, settings=None):
    registry = read_catalog(root / "catalog.json")
    row = descriptor()
    registry[row["id"]] = row
    from . import native_chat, memory_plan
    memory_plan.catalog_facts(registry.values())
    local_models(data, registry)
    if (root/"bin/gguf-worker").is_file():
        native_chat.discover(data, registry)
    foundation_status=native_chat.foundation(root,registry)
    paths = {key: (root if m["bundled"] else data) / "models" / key
             for key, m in registry.items()}
    if native_chat.APPLE in registry:
        paths[native_chat.APPLE]=root/"bin"
    inspect_installed(registry, paths)
    engines = Engines(root, temp, registry, paths)
    engines.foundation_status=foundation_status
    engines.bank = PrecisionBank(data, registry)
    machine = Mac()
    timings = Timings(data, machine, registry)
    voices = Voices(data, root / "bin/voice-worker")
    control = Controller(machine, engines, emit, settings=(
        config(data, registry) if settings is None else settings))
    control.timings = timings
    control.voices = voices
    return control, row
