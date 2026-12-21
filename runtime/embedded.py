"""Private process entry point for MicaRunKit. No GUI, network port, or store."""
import argparse
import os
from pathlib import Path
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from micarun.engines import RunError
from micarun.host import create, library
from micarun.peers import Hub, Writer
from micarun.planner import IDLE, PRESETS
from micarun.session import check_id, lines


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--idle", type=int, choices=IDLE, default=30)
    parser.add_argument("--preference", choices=PRESETS, default="balanced")
    parser.add_argument("--cap-mib", type=int)
    args = parser.parse_args()
    writer = Writer(sys.stdout.buffer, lambda: os._exit(1))
    hub = None

    def event(snap):
        if hub:
            hub.update(snap)

    try:
        name = check_id(args.name)
        data = args.data.resolve()
        if not args.data.is_absolute() or args.data.is_symlink() or data == Path.home():
            raise RunError("请为运行组件指定独立的本地目录。")
        if args.cap_mib is not None and not 256 <= args.cap_mib <= 1024 * 1024:
            raise RunError("无效的资源上限。")
        settings = dict(idle=args.idle, preference=args.preference, keepTasks=False)
        with library(data), tempfile.TemporaryDirectory(prefix="MicaRunKit-") as temp:
            marker = data / ".micarunkit"
            if marker.is_symlink() or (not marker.exists() and any(data.iterdir())):
                raise RunError("该资料库未由 MicaRunKit 创建。为保护已有数据，请另选空目录。")
            if not marker.exists():
                marker.write_text("MicaRunKit-1\n")
            if not marker.is_file() or marker.stat().st_size > 64 or marker.read_text() != "MicaRunKit-1\n":
                raise RunError("无法验证运行组件资料目录。")
            c, _ = create(ROOT, data, Path(temp), event, settings=settings)
            try:
                if args.cap_mib:
                    c.cap = min(c.cap, args.cap_mib * 1024**2)
                with c.condition:
                    hub = Hub(c, name, writer)
                    hub.owner.ready()
                # Discover additional installed voices off the startup path.
                # Only public macOS voices are accepted by the native helper.
                threading.Thread(target=c.voices.refresh, daemon=True).start()
                for msg in lines(sys.stdin.buffer):
                    if not hub.owner.handle(msg):
                        break
            finally:
                if hub:
                    hub.close()
                c.close()
    except (OSError, ValueError, RunError) as exc:
        writer(dict(event="failed", message=str(exc) if isinstance(exc, RunError)
                    else "无法启动本地运行组件，请检查目录和权限。"))
        return 2
    finally:
        writer.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
