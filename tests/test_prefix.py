import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_core import Task  # loads local runtime
from micarun.prefix import prefix_keys, PrefixCache, Snapshot, Turn
from micarun.prefix_store import Disk, model_key, LIFETIME, RESERVE


class PrefixTests(unittest.TestCase):
    def test_adaptive_disk_requires_a_repeated_costly_prefix(self):
        bank=PrefixCache()
        turn=Turn(bank)
        turn.adaptive=True
        turn.disk=self.disk
        turn.capture=Snapshot(self.key,512,{},[],42,1000)
        with patch.object(self.disk,"write",return_value=True) as write:
            self.assertEqual(turn.finish(True,300,600)["diskDecision"],"firstUse")
            write.assert_not_called()
            turn.offset=512
            self.assertEqual(turn.finish(True,1,600)["diskDecision"],"stored")
            write.assert_called_once()
            self.assertEqual(turn.finish(True,1,600)["diskDecision"],"cached")
            write.assert_called_once()

    def test_growing_prefix_keeps_observed_cost_but_requires_reuse(self):
        turn=Turn(PrefixCache())
        turn.adaptive=True
        turn.disk=self.disk
        turn.offset=256
        turn.restored_ms=40
        turn.capture=Snapshot(self.key,512,{},[],42,1000)
        with patch.object(self.disk,"write",return_value=True) as write:
            self.assertEqual(turn.finish(True,200,768)["diskDecision"],"firstUse")
            self.assertEqual(turn.capture.prefill_ms,140)
            write.assert_not_called()
            turn.offset=512
            self.assertEqual(turn.finish(True,1,768)["diskDecision"],"stored")
            write.assert_called_once()

    def test_cancelled_short_or_cheap_prefix_stays_off_disk(self):
        turn=Turn(PrefixCache())
        turn.adaptive=True
        turn.disk=self.disk
        for offset,cost,decision in ((256,900,"shortPrefix"),(512,2,"cheapPrefill")):
            turn.offset=offset
            turn.capture=Snapshot(self.key,offset,{},[],42,1000,prefill_ms=cost)
            self.assertEqual(turn.finish(True)["diskDecision"],decision)
        turn.capture=Snapshot(self.key,512,{},[],42,1000,prefill_ms=800)
        self.assertFalse(turn.finish(False)["diskSaved"])
        self.assertFalse(self.disk.root.exists())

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

    def test_failed_commit_retains_previous_value_and_other_keys(self):
        with patch("micarun.prefix_store.DISK_LIMIT", 256):
            self.assertTrue(self.store(self.key))
            self.assertTrue(self.store("b"*64))
            before = {p.name: p.read_bytes() for p in self.disk.root.iterdir()}
            with patch("micarun.prefix_store.os.replace", side_effect=OSError("disk busy")):
                for key in (self.key, "c"*64):
                    with self.assertRaises(OSError):
                        self.disk.write(key, 128, lambda f: f.write(b"x"*128))
                    self.assertEqual(before, {p.name: p.read_bytes() for p in self.disk.root.iterdir()})

    def test_space_consumed_during_save_keeps_old_value(self):
        self.assertTrue(self.store(self.key))
        free = [SimpleNamespace(free=RESERVE * 2), SimpleNamespace(free=RESERVE - 1)]
        with patch("micarun.prefix_store.shutil.disk_usage", side_effect=free):
            self.assertFalse(self.disk.write(self.key, 128, lambda f: f.write(b"x"*128)))
        self.assertEqual(1, len(list(self.disk.root.iterdir())))
        self.assertEqual(b"q"*128, self.disk.read({self.key: 256}, lambda f, *_: f.read()))

    def test_recover_interrupted_pruning_after_successful_rename(self):
        self.assertTrue(self.store(self.key))
        older = next(self.disk.root.iterdir())
        os.utime(older, (time.time()-60, time.time()-60))
        with patch.object(self.disk, "entries", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                self.disk.write(self.key, 128, lambda f: f.write(b"x"*128))
        self.assertEqual(2, len(list(self.disk.root.iterdir())))
        reopened = Disk(self.disk.root)
        self.assertEqual(1, reopened.status()["count"])
        self.assertEqual(b"x"*128, reopened.read({self.key: 256}, lambda f, *_: f.read()))
        self.assertFalse(older.exists())

    def test_replacement_uses_one_slot_even_when_full(self):
        with patch("micarun.prefix_store.MAX_ENTRIES", 2):
            self.assertTrue(self.store(self.key))
            self.assertTrue(self.store("b"*64))
            self.assertTrue(self.disk.write(self.key, 128, lambda f: f.write(b"x"*128)))
            self.assertEqual(2, self.disk.status()["count"])
            self.assertEqual(b"x"*128, self.disk.read({self.key: 256}, lambda f, *_: f.read()))
            self.assertEqual(b"q"*128, self.disk.read({"b"*64: 256}, lambda f, *_: f.read()))
