import hashlib
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from test_core import MODELS, Machine, Simulation
from micarun.transfer import ranges
from micarun.store import Store
from micarun.catalog import Cancelled
from micarun.controller import Controller

MODEL = "qwen3-06-8bit"


class DownloadResume(unittest.TestCase):
    def setUp(self):
        base = tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.home = Path(base.name)

    def test_reopen_check_corruption_and_skip_complete_ranges(self):
        dest = self.home/"data"
        journal = self.home/"ledger"
        data = b"abcdefghijklm"
        calls = []
        def sender(url, file, headers, lo, end, total, cancelled, abort):
            headers.touch()
            calls.append(lo)
            file.write_bytes(data[lo:end])
            return end-lo
        def run(interrupt):
            stop = threading.Event()
            def progress(n):
                if interrupt and n >= 8:
                    stop.set()
            with patch("micarun.transfer.request",side_effect=sender):
                return ranges("url",dest,len(data),stop,progress,chunk=4,lanes=1,journal=journal)
        self.assertFalse(run(True))
        with dest.open("r+b") as file:
            file.write(b"x")
        calls.clear()
        self.assertTrue(run(False))
        self.assertNotIn(4,calls)
        self.assertIn(0,calls)
        self.assertEqual(dest.read_bytes(),data)
        dest.unlink()
        dest.symlink_to(journal)
        with self.assertRaises((OSError,ValueError)):
            run(False)

    def controller(self):
        engine = Simulation()
        engine.paths={m:self.home/"models"/m for m in MODELS}
        engine.models=dict(MODELS)
        spec=dict(name="weights.bin",bytes=4,sha256=hashlib.sha256(b"data").hexdigest())
        engine.models[MODEL]=dict(MODELS[MODEL],bytes=4,files=[spec])
        c = Controller(Machine(),engine,lambda e:None)
        self.addCleanup(c.close)
        return c

    def test_close_pause_resume_and_delete(self):
        ready=threading.Event()
        def fetch(model,stage,progress,cancel,cache):
            file=stage/"weights.bin"
            if not file.exists():
                file.write_bytes(b"data")
                progress(4,4)
                ready.set()
                cancel.wait(4)
                raise Cancelled
            self.assertEqual(file.read_bytes(),b"data")
        with patch("micarun.store.fetch_files",fetch):
            for end in ("pause","delete","restart"):
                ready.clear()
                s=Store(self.controller(),fetch)
                s.start(MODEL)
                self.assertTrue(ready.wait(2))
                s.stop(closing=end=="restart",keep=end=="pause")
                next_store=Store(self.controller(),fetch)
                dest=next_store.control.engines.paths[MODEL]
                self.assertFalse(dest.exists())
                self.assertNotIn(MODEL,next_store.control.installed)
                if end=="delete":
                    self.assertEqual(next_store.describe()["partial"],{})
                    continue
                self.assertEqual(next_store.describe()["partial"],{MODEL:4})
                if end=="pause":
                    next_store.discard(MODEL)
                else:
                    next_store.start(MODEL)
                    next_store.thread.join(2)
                    self.assertIn(MODEL,next_store.control.installed)
                    self.assertTrue(next_store.owned(next_store.control.engines.models[MODEL],dest))
                self.assertEqual(next_store.describe()["partial"],{})
