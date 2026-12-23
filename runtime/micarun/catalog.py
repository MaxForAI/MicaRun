"""Curated weights. No repository code or arbitrary URLs are executed."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading


class Cancelled(Exception):
    pass


def read_catalog(path):
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    models = {}
    for row in rows:
        if (row["id"] in models or not re.fullmatch(r"[a-z0-9][a-z0-9-]+", row["id"])
                or not re.fullmatch(r"[a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+", row["repository"])
                or not re.fullmatch(r"[0-9a-f]{40}", row["revision"])):
            raise ValueError("Invalid manifest entry")
        if "upstream" in row and (
                not re.fullmatch(r"[a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+", row["upstream"])
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9. -]{0,47}", row["publisher"])
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", row["architecture"])
                or row["kind"] != "chat" or row["bundled"]
                or not row.get("manualOnly") or not row.get("optional")
                or type(row.get("sizeB")) not in (float, int) or not 0 < row["sizeB"] < 1e6):
            raise ValueError("Invalid downloadable chat model")
        names = set()
        for spec in row["files"]:
            name = spec["name"]
            source = spec.get("remote", name)
            if (any(not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", part)
                    for part in source.split("/"))
                    or not re.fullmatch(r"[a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+",
                                        spec.get("repository", row["repository"]))
                    or not re.fullmatch(r"[0-9a-f]{40}", spec.get("revision", row["revision"]))
                    or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]+", name)
                    or name in names or spec["bytes"] <= 0
                    or not (re.fullmatch(r"[a-f0-9]{64}", spec.get("sha256", ""))
                            or re.fullmatch(r"[a-f0-9]{40}", spec.get("gitBlob", "")))):
                raise ValueError("Invalid model file")
            names.add(name)
        if not names:
            raise ValueError("Empty model")
        row["bytes"] = sum(f["bytes"] for f in row["files"])
        models[row["id"]] = row
    return models


def matches(file, spec, *, full=True, cancel=None):
    try:
        if file.is_symlink() or not file.is_file() or file.stat().st_size != spec["bytes"]:
            return False
        if not full:
            return True
        if "sha256" in spec:
            digest = hashlib.sha256()
        else:
            digest = hashlib.sha1(usedforsecurity=False)
            digest.update(f"blob {spec['bytes']}\0".encode())
        with file.open("rb") as source:
            while chunk := source.read(1024 * 1024):
                if cancel and cancel.is_set():
                    raise Cancelled
                digest.update(chunk)
        return digest.hexdigest() == spec.get("sha256", spec.get("gitBlob"))
    except OSError:
        return False


def expected_files(model, folder):
    """The loader may pick up extra weights, templates, or tokenizer overrides."""
    try:
        if folder.is_symlink() or folder.parent.is_symlink() or not folder.is_dir():
            return False
        allowed = {spec["name"] for spec in model["files"]} | {".DS_Store", ".micarun"}
        return all(f.name in allowed and not f.is_symlink() and f.is_file()
                   for f in folder.iterdir())
    except OSError:
        return False


def valid(model, folder, *, parallel=False, **kwargs):
    if model.get("engine")=="foundation" and model.get("system"):
        return model["id"]=="apple-foundation" and (folder/"foundation-worker").is_file()
    if not expected_files(model, folder):
        return False

    def check(spec):
        return matches(folder / spec["name"], spec, **kwargs)

    if parallel and len(model["files"]) > 1:
        # Fish has separate language and codec weights. Each file keeps its
        # original digest, cancellation checks and bounded read buffer.
        from concurrent.futures import ThreadPoolExecutor
        files = sorted(model["files"], key=lambda spec: -spec["bytes"])
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="verify") as pool:
            return all(pool.map(check, files))
    return all(map(check, model["files"]))


def fetch_files(model, folder, progress, cancel, *, cache=None):
    """Download only missing or invalid files. Never expose partial files."""
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not expected_files(model, folder):
        raise ValueError("Refusing symlink")
    completed = 0
    total = model["bytes"]
    for file in model["files"]:
        if cancel.is_set():
            raise Cancelled
        dst = folder / file["name"]
        if not matches(dst, file, cancel=cancel):
            ledger = cache / (file["name"]+".map") if cache else None
            piece = cache / (file["name"]+".part") if cache else None
            if piece and (piece.is_symlink() or ledger.is_symlink()):
                raise ValueError("Unsafe partial file")
            retained = min(file["bytes"], piece.stat().st_blocks*512) if piece and piece.is_file() else 0
            if shutil.disk_usage(folder).free + retained < file["bytes"] + 128 * 1024**2:
                raise RuntimeError("磁盘空间不足，请释放空间后重试。")
            url = ("https://huggingface.co/" + file.get("repository", model["repository"])
                   + "/resolve/" + file.get("revision", model["revision"])
                   + "/" + file.get("remote", file["name"]))
            with tempfile.NamedTemporaryFile(dir=cache or folder, delete=False, prefix=".fetch-") as tmp:
                temp = Path(tmp.name)
            try:
                # Smaller speech packs can also exceed a single connection's
                # lifetime. Keep their retries local to the affected ranges.
                if file["bytes"] >= 32 * 1024**2:
                    from micarun.transfer import ranges
                    partial = piece or temp
                    ok = ranges(url, partial, file["bytes"], cancel,
                                lambda n:progress(completed+n,total), journal=ledger)
                    if cancel.is_set():
                        raise Cancelled
                    if ok:
                        if not matches(partial,file,cancel=cancel):
                            if ledger:
                                ledger.unlink(missing_ok=True)
                            partial.unlink(missing_ok=True)
                            raise RuntimeError(f"分段校验失败 · {file['name']}")
                        os.replace(partial,dst)
                        if ledger:
                            ledger.unlink(missing_ok=True)
                        completed += file["bytes"]
                        progress(completed,total)
                        continue
                    if ledger:
                        ledger.unlink(missing_ok=True)
                    if piece:
                        piece.unlink(missing_ok=True)
                # curl also applies its transfer limit to HTTPS redirect responses.
                # Their body may be larger than the tiny final JSON configuration.
                transfer_limit = max(file["bytes"], 64 * 1024)
                with subprocess.Popen(
                    ["/usr/bin/curl", "--disable", "--fail", "--silent", "--location",
                     "--proto", "=https", "--proto-redir", "=https", "--retry", "2",
                     "--retry-all-errors", "--retry-max-time", "120", "--max-time", "3600",
                     "--connect-timeout", "15", "--speed-limit", "1024", "--speed-time", "45",
                     "--max-filesize", str(transfer_limit), "--output", str(temp), url],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                ) as p:
                    try:
                        while p.poll() is None:
                            if cancel.wait(.2):
                                raise Cancelled
                            progress(completed + min(file["bytes"], temp.stat().st_size), total)
                    finally:
                        if p.poll() is None:
                            p.kill()
                            p.wait()
                if p.returncode or not matches(temp, file, cancel=cancel):
                    raise RuntimeError(f"下载或校验失败 · {file['name']} · curl {p.returncode}")
                os.replace(temp, dst)
            finally:
                temp.unlink(missing_ok=True)
        completed += file["bytes"]
        progress(completed, total)


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    registry = read_catalog(sys.argv[1])
    for entry in registry.values():
        if entry["id"] in sys.argv[3:] or (len(sys.argv) == 3 and entry["bundled"]):
            target = Path(sys.argv[2]) / entry["id"]
            print(entry["id"], flush=True)
            fetch_files(entry, target, lambda n, d: print(f"\r{n}/{d}", end="", flush=True),
                        threading.Event())
            print(" OK")
