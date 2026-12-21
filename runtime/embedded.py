"""On-demand, local-only MicaRunKit service. No GUI or TCP listener."""
import argparse
from contextlib import ExitStack
import os
import select
import signal
from pathlib import Path
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from micarun.engines import RunError
from micarun.host import create, library, LibraryBusy
from micarun.kit_config import load
from micarun.peers import Hub, Writer
from micarun.rejoin import read_key, relay, Rendezvous
from micarun.planner import IDLE, PRESETS
from micarun.session import MAX_LINE, check_id, decode_line


def requests(reader, lost):
    """Watch the outbound pipe too. Never wait on half a frame from a dead client."""
    buf = bytearray()
    while True:
        readable, _, _ = select.select([reader, lost], [], [])
        if lost in readable:
            return
        chunk = os.read(reader.fileno(), 64 * 1024)
        if not chunk:
            return
        buf.extend(chunk)
        while (end := buf.find(b"\n")) >= 0:
            yield decode_line(buf[:end+1])
            del buf[:end+1]
        if len(buf) > MAX_LINE:
            raise RunError("请求超过长度限制。")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--idle", type=int, choices=IDLE, default=30)
    parser.add_argument("--preference", choices=PRESETS, default="balanced")
    parser.add_argument("--cap-mib", type=int)
    parser.add_argument("--shared", action="store_true")
    parser.add_argument("--owner-key", action="store_true")
    args = parser.parse_args()
    if args.shared:
        # A terminal exit must not revoke unrelated, already connected clients.
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        if os.getpgrp() != os.getpid():
            os.setsid()
    lost, wake = os.pipe()
    writer = Writer(sys.stdout.buffer, lambda: os.write(wake, b"x"))
    hub = None

    def event(snap):
        if hub:
            hub.update(snap)

    try:
        profile = load(ROOT)
        name = check_id(args.name)
        data = args.data.resolve()
        if not args.data.is_absolute() or args.data.is_symlink() or data == Path.home():
            raise RunError("请为运行组件指定独立的本地目录。")
        if args.cap_mib is not None and not 256 <= args.cap_mib <= 1024 * 1024:
            raise RunError("无效的资源上限。")
        settings = dict(idle=args.idle, preference=args.preference, keepTasks=False)
        if args.owner_key and not args.shared:
            raise RunError("只有共享模式需要恢复密钥。")
        key = read_key(0) if args.owner_key else None
        join = Rendezvous(data, profile, args, key) if args.shared else None
        with ExitStack() as stack:
            for attempt in range(9):
                try:
                    stack.enter_context(library(data))
                    break
                except LibraryBusy:
                    if not join:
                        raise
                    try:
                        peer = join.connect()
                    except (OSError, KeyError, ValueError, TypeError, RecursionError):
                        peer = None
                    if peer:
                        relay(peer)
                        return 0
                    if attempt == 8:
                        raise
                    time.sleep(0.05)
            temp = stack.enter_context(tempfile.TemporaryDirectory(prefix="MicaRunKit-"))
            marker = data / ".micarunkit"
            if marker.is_symlink() or (not marker.exists() and any(data.iterdir())):
                raise RunError("该资料库未由 MicaRunKit 创建。为保护已有数据，请另选空目录。")
            if not marker.exists():
                marker.write_text("MicaRunKit-1\n")
            if not marker.is_file() or marker.stat().st_size > 64 or marker.read_text() != "MicaRunKit-1\n":
                raise RunError("无法验证运行组件资料目录。")
            if join:
                join.remove()
            c, _ = create(ROOT, data, Path(temp), event, settings=settings)
            try:
                if args.cap_mib:
                    c.cap = min(c.cap, args.cap_mib * 1024**2)
                with c.condition:
                    c.empty_interval = 3.0
                    hub = Hub(c, name, writer, shared=args.shared, profile=profile, data=data, join=join)
                    hub.owner.ready()
                # Discover additional installed voices off the startup path.
                # Only public macOS voices are accepted by the native helper.
                if "tts" in hub.components:
                    threading.Thread(target=c.voices.refresh, daemon=True).start()
                try:
                    for msg in requests(sys.stdin.buffer, lost):
                        if not hub.owner.handle(msg):
                            break
                except (OSError, RunError):
                    # A truncated final frame belongs only to the departing client.
                    pass
                if args.shared:
                    # Retire the pipe so that the SDK reader can finish even
                    # if the caller closed the runtime but kept its UI open.
                    hub.retire()
                    writer.close()
                    with open(os.devnull, "wb") as null:
                        os.dup2(null.fileno(), sys.stdout.fileno())
                    hub.detach()
            finally:
                if hub:
                    hub.close()
                    hub.library.store.stop(closing=True)
                c.close()
    except (OSError, ValueError, RunError) as exc:
        writer(dict(event="failed", code=getattr(exc, "code", "startup"), message=str(exc) if isinstance(exc, RunError)
                    else "无法启动本地运行组件，请检查目录和权限。"))
        return 2
    finally:
        writer.close()
        os.close(lost)
        os.close(wake)
    return 0


if __name__ == "__main__":
    sys.exit(main())
