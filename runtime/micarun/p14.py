"""The optional, locally built P14 bank is never fetched from an invented URL."""
import json
from pathlib import Path
import subprocess

from .catalog import matches, Cancelled
from .elastic import ELASTIC_ID


def descriptor():
    metadata = json.loads(Path(__file__).with_name("p14_manifest.json").read_text())
    return dict(metadata, id=ELASTIC_ID, title="Qwen3.6 35B A3B · P14", kind="chat",
                repository="Qwen/Qwen3.6-35B-A3B", sizeB=35, bits="2–4", context=4096,
                license="apache-2.0", planes=True, layerSavings=[0,650,1300], localOnly=True, bundled=False, manualOnly=True,
                estimateMiB=15100, bytes=sum(i["bytes"] for i in metadata["files"]))


def import_bank(model, stage, progress, cancel, sources):
    folders = {k:Path(sources[k]) for k in ("tokenizer","bank")}
    if any(not d.is_absolute() or not d.is_dir() or d.is_symlink() for d in folders.values()):
        raise RuntimeError("请选择本机的分片目录和分词器目录。")
    copy_sources(model, stage, progress, cancel, folders)


def copy_sources(model, stage, progress, cancel, folders):
    """Only import the exact catalog files. Store hashes the copy before use."""
    stage.mkdir(mode=0o700)
    n = 0
    for spec in model["files"]:
        if cancel.is_set():
            raise Cancelled
        name = spec["name"]
        file = folders[spec.get("source","model")]/name
        if not matches(file,spec,full=False):
            family="原始 P14" if model.get("localOnly") else model["title"]
            raise RuntimeError(f"需要 {family} 对应版本的 {name}，已保留源文件。")
        # APFS clones have independent data and metadata. Cross-volume import
        # falls back to a bounded cancellable copy. Store checks every SHA-256.
        dst = stage/name
        cloned = subprocess.run(["/bin/cp","-c",str(file),str(dst)],
                                stderr=subprocess.DEVNULL).returncode==0
        if not cloned:
            with file.open("rb") as src, dst.open("wb") as out:
                while data := src.read(2**20):
                    if cancel.is_set():
                        raise Cancelled
                    out.write(data)
        n += spec["bytes"]
        progress(n,model["bytes"])
