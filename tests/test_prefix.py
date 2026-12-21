import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from test_core import Task  # loads local runtime
from micarun.prefix import prefix_keys, PrefixCache, Snapshot
from micarun.prefix_store import Disk, model_key, LIFETIME


class PrefixTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.disk = Disk(self.path / "kv-cache")
        self.key = "a" * 64

    def store(self, key, n=128):
        return self.disk.write(key, n, lambda f:f.write(b"q"*n))

    def test_exact_ids_app_precision_and_file_hash(self):
        row = dict(id="a", revision="main", files=[dict(name="w", bytes=1, sha256="aaa")])
        first = model_key(row, 4)
        self.assertNotEqual(first, model_key(row, 8))
        row["files"][0]["sha256"] = "bbb"
        self.assertNotEqual(first, model_key(row, 4))
        ids = list(range(513))
        self.assertEqual([256,512], list(prefix_keys("a", first, ids).values()))
        self.assertEqual([256], list(prefix_keys("a", first, ids[:-1]).values()))
        self.assertFalse(prefix_keys("a", first, ids[:256]))
        self.assertEqual(prefix_keys("a", first, ids), prefix_keys("a", first, ids[:-1]+[33]))
        self.assertNotEqual(prefix_keys("a", first, ids), prefix_keys("b", first, ids))
        self.assertNotEqual(prefix_keys("a", first, ids), prefix_keys("a", first, [88]+ids[1:]))

    def test_corruption_expiry_and_nonowned_files(self):
        self.assertEqual(0, self.disk.status()["count"])
        self.assertFalse(self.disk.root.exists())
        self.assertTrue(self.store(self.key))
        entry = next(self.disk.root.iterdir())
        self.assertEqual(0o600, entry.stat().st_mode & 0o777)
        self.assertEqual(0o700, self.disk.root.stat().st_mode & 0o777)
        entry.write_bytes(b"bad"*42)
        self.assertIsNone(self.disk.read({self.key:256}, lambda *_:self.fail("Corruption reached loader")))
        self.assertFalse(entry.exists())
        self.assertTrue(self.store(self.key))
        os.utime(entry, (time.time(), time.time()-LIFETIME-1))
        self.assertEqual(0, self.disk.status()["count"])
        self.assertFalse(entry.exists())
        other = self.disk.root / "unrelated.txt"
        other.write_text("mine")
        entry.symlink_to(other)
        self.assertEqual(0, self.disk.status(clear=True)["count"])
        self.assertEqual("mine", other.read_text())

    def test_drop_before_replacing_or_loading_under_pressure(self):
        bank = PrefixCache()
        snapshot = Snapshot(self.key, 256, {}, [], 256, time.monotonic()+10)
        bank.saved = snapshot
        # Even a short request may follow a budget cut.
        bank.begin(dict(budget=100), [1], [])
        self.assertIsNone(bank.saved)
        bank.saved = snapshot
        with patch("micarun.prefix.layout", return_value=[None]):
            turn = bank.begin(dict(budget=512, scope="guest", model="other"), range(513), [])
        self.assertEqual("none",turn.source)
        self.assertIsNone(bank.saved)
        turn.progress(256,513,[object()])
        self.assertIsNone(turn.key)

    def test_partial_restore_leaves_all_layers_empty(self):
        class Layer:
            state = None

        layers = [Layer(), Layer()]
        snap = Snapshot(self.key, 256, {"k0": [1], "v0": [2], "k1": [3]},
                        [[256], [256]], 4, time.monotonic()+10)
        with self.assertRaises(KeyError):
            snap.restore(layers)
        self.assertEqual([None, None], [c.state for c in layers])
        snap.tensors["v1"] = [4]
        snap.restore(layers)
        self.assertEqual([([1],[2],256), ([3],[4],256)], [c.state for c in layers])

    def test_reject_symlink_directory_and_insufficient_space(self):
        target = self.path/"elsewhere"
        target.mkdir()
        self.disk.root.symlink_to(target)
        with self.assertRaises(PermissionError):
            self.store(self.key)
        self.disk.root.unlink()
        with patch("micarun.prefix_store.shutil.disk_usage") as usage:
            usage.return_value.free = 64
            self.assertFalse(self.store(self.key))
        self.assertEqual([],list(self.disk.root.iterdir()))

    def test_lru_quota_and_atomic_failure(self):
        with patch("micarun.prefix_store.DISK_LIMIT", 224):
            self.assertTrue(self.store(self.key))
            self.assertTrue(self.store("b"*64))
            self.assertEqual(128,self.disk.status()["bytes"])
            self.assertEqual("b"*64, self.disk.entries()[0][3])
            with self.assertRaises(ValueError):
                self.disk.write(self.key, 32, lambda f: int("bad write"))
            self.assertEqual(1,len(list(self.disk.root.iterdir())))
            self.assertEqual(0,self.disk.status(clear=True)["bytes"])
