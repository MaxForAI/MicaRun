from pathlib import Path
import hashlib
import json
import plistlib
import tempfile
import threading
import unittest
from unittest.mock import patch

from test_core import MODELS
from launch import config
from micarun import migration
from micarun.catalog import Cancelled
from micarun.engines import RunError
from micarun.store import Store


class LegacyBundle(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.app, self.data = root/"MicaRun.app", root/"support"
        self.engine = self.app/"Contents/Resources/engine"
        self.target = self.data/"models"
        self.target.mkdir(parents=True)
        self.registry = {}
        for name, kind in (("a", "chat"), ("b", "asr")):
            src = self.engine/"models"/name
            src.mkdir(parents=True)
            (src/"data.bin").write_bytes(name.encode())
            spec = dict(name="data.bin", bytes=1, sha256=hashlib.sha256(name.encode()).hexdigest())
            self.registry[name] = dict(id=name, kind=kind, revision=name*40,
                                      bytes=1, files=[spec], bundled=False)
        (self.engine/"catalog.json").write_text(json.dumps(
            [dict(m, bundled=True) for m in self.registry.values()]))
        (self.app/"Contents/Info.plist").write_bytes(plistlib.dumps(
            dict(CFBundleIdentifier="app.micarun.desktop", CFBundleShortVersionString="0.12.1")))

    def copy(self, **kwargs):
        return migration.migrate(self.app, self.data, self.registry, **kwargs)

    def test_repeated_and_partial(self):
        cache = self.target/".partial-a"
        cache.mkdir()
        (cache/"data.bin.part").write_bytes(b"ours")
        self.assertEqual(self.copy(), dict(added=["a", "b"], retained=[], bytes=2))
        self.assertTrue(Store.owned(self.registry["a"], self.target/"a"))
        original = (self.target/"a/data.bin").stat().st_ino
        self.assertEqual(self.copy(), dict(added=[], retained=["a", "b"], bytes=0))
        self.assertEqual((self.target/"a/data.bin").stat().st_ino, original)
        self.assertEqual((cache/"data.bin.part").read_bytes(), b"ours")
        (self.engine/"models/a/data.bin").write_bytes(b"x")
        self.assertEqual((self.target/"a/data.bin").read_bytes(), b"a")

    def test_invalid_source_or_conflicting_destination(self):
        bad = self.engine/"models/b/data.bin"
        bad.write_bytes(b"c")
        with self.assertRaises(RunError):
            self.copy()
        self.assertFalse(list(self.target.iterdir()))
        bad.unlink()
        bad.symlink_to(self.engine/"models/a/data.bin")
        with self.assertRaises(ValueError):
            self.copy()
        (self.target/"a").mkdir()
        mine = self.target/"a/data.bin"
        mine.write_bytes(b"X")
        with self.assertRaises(RunError):
            self.copy()
        self.assertEqual(mine.read_bytes(), b"X")

    def test_newer_bundle_and_different_revision_rejected(self):
        self.registry["b"]["revision"] = "1"*40
        with self.assertRaises(ValueError):
            self.copy()
        self.registry["b"]["revision"] = "b"*40
        (self.app/"Contents/Info.plist").write_bytes(plistlib.dumps(
            dict(CFBundleIdentifier="app.micarun.desktop", CFBundleShortVersionString="0.13.0")))
        with self.assertRaises(ValueError):
            self.copy()
        self.assertFalse(list(self.target.iterdir()))

    def test_cancel_and_rollback(self):
        stop = threading.Event()
        with self.assertRaises(Cancelled):
            self.copy(progress=lambda n,total:stop.set(), cancel=stop)
        self.assertFalse(list(self.target.iterdir()))
        real = migration._publish
        def conflict(src, dst):
            if dst == self.target/"b":
                dst.mkdir()
                (dst/"keep").write_bytes(b"my file")
            real(src, dst)
        with patch.object(migration, "_publish", conflict):
            with self.assertRaises(OSError):
                self.copy()
        self.assertEqual(list(self.target.iterdir()), [self.target/"b"])
        self.assertEqual((self.target/"b/keep").read_bytes(), b"my file")

    def test_one_stale_route_does_not_reset_settings(self):
        (self.data/"settings.json").write_text(json.dumps(dict(
            idle=300, preference="speed", adaptive=False, deep="yes",
            routes={"chat":"qwen3-06-4bit","api:chat":"missing","asr":"whisper-base"})))
        self.assertEqual(config(self.data, MODELS), dict(idle=300, preference="speed",
                         adaptive=False, routes={"chat":"qwen3-06-4bit","asr":"whisper-base"}))
