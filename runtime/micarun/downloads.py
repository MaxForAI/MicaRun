"""Private per-model staging. A partial file is never a selectable weight."""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

from .catalog import expected_files


def key(model):
    source = [model["id"], model["revision"], model["files"]]
    return hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()


class Download:
    def __init__(self, model, dest):
        self.model = model
        self.root = dest.parent / (".partial-" + model["id"])
        self.stage = self.root / "files"
        self.marker = self.root / "download.json"

    def read(self):
        try:
            if (self.root.parent.is_symlink() or self.root.is_symlink()
                    or self.marker.is_symlink() or not self.marker.is_file()
                    or self.marker.stat().st_size > 1024):
                return {}
            record = json.loads(self.marker.read_text())
            if not isinstance(record, dict) or record.get("owner") != self.model["id"]:
                return {}
            size = record.get("received")
            if type(size) is not int or not 0 <= size <= self.model["bytes"]:
                return {}
            return record
        except (ValueError, OSError):
            return {}

    def begin(self, intent):
        if self.root.parent.is_symlink() or self.root.is_symlink():
            raise ValueError("Unsafe staging location")
        if self.root.exists():
            state = self.read()
            if not state:
                raise ValueError("Unmanaged staging directory")
            if state.get("key") != key(self.model):
                # The catalog changed. Never mix chunks from different revisions.
                self.discard()
        self.root.mkdir(mode=0o700, exist_ok=True)
        self.record = dict(owner=self.model["id"], key=key(self.model), intent=intent)
        self.save(0)
        self.stage.mkdir(mode=0o700, exist_ok=True)
        if not expected_files(self.model, self.stage):
            raise ValueError("Unexpected file")

    def save(self, received):
        with tempfile.NamedTemporaryFile(mode="w", dir=self.root, delete=False) as tmp:
            json.dump(dict(self.record, received=received), tmp)
        Path(tmp.name).replace(self.marker)

    def discard(self):
        if self.read():
            # Never delete the destination, even on integrity failure or cancellation.
            shutil.rmtree(self.root)
