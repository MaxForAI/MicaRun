import hashlib
from pathlib import Path
import tempfile
import threading
import unittest

from test_core import Simulation, Machine, MODELS, DEFAULT_MODEL, PROMPT
from micarun.catalog import valid, Cancelled
from micarun.controller import Controller
from micarun.engines import IntegrityError, RunError, signature
from micarun.speech import VoiceProcess
from micarun.store import Store
from micarun.routing import FASTMETAL, FASTWAN, FISH, VOX
from micarun.precision import PrecisionBank

LARGE = "qwen3-06-8bit"
WEIGHT = "model.safetensors"
SAMPLE = dict(MODELS[LARGE], bytes=4,
              files=[dict(name=WEIGHT, bytes=4, sha256=hashlib.sha256(b"test").hexdigest())])


def fetch(model, folder, progress, cancel):
    folder.mkdir()
    (folder / WEIGHT).write_bytes(b"test")
    progress(4, 4)


class ModelLibrary(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        self.events = []
        self.e = Simulation()
        self.e.models = dict(MODELS, **{LARGE:dict(SAMPLE)})
        self.e.paths = {i:self.home / "models" / i for i in MODELS}
        self.dest = self.e.paths[LARGE]
        self.c = Controller(Machine(), self.e, self.events.append)
        self.addCleanup(self.c.close)
        self.s = Store(self.c, fetch)
        self.addCleanup(self.s.stop, closing=True)

    def install(self, result="installed"):
        self.s.start(LARGE)
        self.s.thread.join(timeout=3)
        self.assertFalse(self.s.thread.is_alive())
        matches = [e for e in self.events if "result" in e]
        self.assertEqual(matches[-1]["result"], result)
        self.assertFalse(list(self.dest.parent.glob(".install-*")))

    def test_restart_reservation_does_not_cancel_or_steal_work(self):
        with self.c.condition:
            job = self.c.submit("before-upgrade", "chat", PROMPT)
            self.assertFalse(self.c.reserve_restart("new", self.s))
            self.assertFalse(job.cancel.is_set())
            self.assertFalse(self.c.paused)
            self.c.cancel(job.id)
            self.s.current = {"name": LARGE}
            self.assertFalse(self.c.reserve_restart("new", self.s))
            self.s.current = None
            self.assertFalse(self.c.reserve_restart("", self.s))
            self.assertTrue(self.c.reserve_restart("new", self.s))
            self.assertFalse(self.c.reserve_restart("other", self.s))
            self.c.release_restart("stale")
            with self.assertRaisesRegex(RunError, "重启"):
                self.c.submit("during-upgrade", "chat", PROMPT)
            with self.assertRaisesRegex(RunError, "重启"):
                self.s.start(LARGE)
            self.c.release_restart("new")
            self.assertFalse(self.c.paused)
            self.c.submit("retry", "chat", PROMPT)
            self.c.cancel("retry")

    def test_restart_waits_for_busy_lane_without_changing_settings(self):
        self.c.settings({"idle": 30, "preference": "balanced"})
        with self.c.condition:
            self.c.busy["chat"] = object()
            try:
                self.assertFalse(self.c.reserve_restart("still-busy", self.s))
            finally:
                self.c.busy.clear()
            self.assertTrue(self.c.reserve_restart("ready", self.s))
            self.c.release_restart("ready")
            self.assertEqual(self.c.idle, 30)

    def test_publish_rediscovery_and_remove(self):
        self.install()
        self.assertIn(LARGE, self.c.installed)
        self.assertIn(LARGE, self.c.discover())
        self.assertEqual(self.s.describe()["items"][LARGE], "managed")
        with self.assertRaises(RunError):
            self.s.start(LARGE)
        self.s.remove(LARGE)
        self.assertFalse(self.dest.exists())
        self.assertNotIn(LARGE, self.c.installed)

    def test_parallel_voice_check_still_requires_all_files_and_honors_cancellation(self):
        self.dest.mkdir(parents=True)
        specs = [dict(SAMPLE["files"][0],name=name) for name in ("language","codec","config")]
        row = dict(SAMPLE,files=specs)
        for f in specs:
            (self.dest / f["name"]).write_bytes(b"test")
        self.assertTrue(valid(row,self.dest,parallel=True))
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(Cancelled):
            valid(row,self.dest,parallel=True,cancel=cancel)
        for f in specs:
            (self.dest / f["name"]).write_bytes(b"oops")
            self.assertFalse(valid(row,self.dest,parallel=True))
            (self.dest / f["name"]).write_bytes(b"test")
        (self.dest / "extra").write_bytes(b"x")
        self.assertFalse(valid(row,self.dest,parallel=True))

    def test_cancel_does_not_publish(self):
        entered = threading.Event()

        def stall(model, folder, progress, cancel):
            fetch(model, folder, progress, cancel)
            entered.set()
            cancel.wait(2)
            raise Cancelled

        self.s.fetch = stall
        self.s.start(LARGE)
        self.assertTrue(entered.wait(2))
        with self.assertRaises(RunError):
            self.s.start(LARGE)
        self.assertFalse(self.dest.exists())
        self.assertNotIn(LARGE, self.c.discover())
        self.s.stop()
        self.assertFalse(self.dest.exists())
        self.assertFalse(list(self.dest.parent.iterdir()))
        self.assertTrue(any(e.get("result") == "cancelled" for e in self.events))

    def test_bad_data_and_repair(self):
        def damaged(*args):
            fetch(*args)
            (args[1] / WEIGHT).write_bytes(b"oops")
        self.s.fetch = damaged
        self.install("failed")
        self.assertFalse(self.dest.exists())
        self.s.fetch = fetch
        self.install()
        (self.dest / WEIGHT).write_bytes(b"oops")
        self.c.installed = self.c.discover()
        self.assertNotIn(LARGE, self.c.installed)
        self.s.fetch = damaged
        self.install("failed")
        self.assertEqual((self.dest / WEIGHT).read_bytes(), b"oops")
        self.s.fetch = fetch
        self.install()
        self.assertTrue(valid(SAMPLE, self.dest))

    def test_foreign_or_extra_files_are_never_removed(self):
        self.install()
        custom = self.dest / "custom.py"
        custom.write_text("do not load")
        self.assertNotIn(LARGE, self.c.discover())
        self.assertFalse(valid(SAMPLE, self.dest, full=False))
        with self.assertRaises(RunError):
            self.s.remove(LARGE)
        self.assertTrue(custom.is_file())
        custom.unlink()
        (self.dest / ".micarun").unlink()
        with self.assertRaises(RunError):
            self.s.remove(LARGE)
        self.assertTrue(self.dest.is_dir())

    def test_import_only_copies_catalog_files_and_applies_mode(self):
        source = self.home/"weights"
        source.mkdir()
        (source/WEIGHT).write_bytes(b"test")
        (source/"other").write_bytes(b"keep")
        self.c.bank=self.e.bank=PrecisionBank(self.home,self.e.models)
        self.s.start(LARGE,sources={"model":str(source)},intent={"mode":"8"})
        self.s.thread.join(timeout=3)
        self.assertTrue(valid(SAMPLE,self.dest))
        self.assertEqual(self.c.bank.selected[LARGE],"8")
        self.assertFalse((self.dest/"other").exists())
        self.s.remove(LARGE)
        self.assertEqual((source/WEIGHT).read_bytes(),b"test")

    def test_local_media_import_checks_bytes_and_keeps_original(self):
        source = self.home / "input"
        source.mkdir()
        (source / "ignored").write_bytes(b"extra")
        for name in (VOX, FISH, "whisper-tiny", FASTMETAL, FASTWAN):
            with self.subTest(name=name):
                row = self.e.models[name] = dict(MODELS[name], bytes=4, files=SAMPLE["files"])
                dest = self.e.paths[name]
                for data, ok in [(b"bad!", False), (b"test", True)]:
                    (source / WEIGHT).write_bytes(data)
                    self.s.start(name, sources={"model":str(source)})
                    self.s.thread.join(timeout=3)
                    self.assertFalse(self.s.thread.is_alive())
                    self.assertEqual(dest.exists(), ok)
                    self.assertEqual(name in self.c.installed, ok)
                self.assertTrue(valid(row, dest))
                self.assertFalse((dest / "ignored").exists())
                self.s.remove(name)
                self.assertFalse(dest.exists())
                self.assertEqual((source / WEIGHT).read_bytes(), b"test")

    def test_voice_reuses_published_checks_only_for_unchanged_files(self):
        voice = self.e.voice = VoiceProcess(self.e)
        for key in (VOX, FISH):
            row = self.e.models[key] = dict(MODELS[key], bytes=4, files=SAMPLE["files"])
            folder = self.e.paths[key]
            self.s.start(key)
            self.s.thread.join(timeout=3)
            stamp = signature(row, folder)
            self.assertEqual(voice.verified[key], stamp)
            self.assertIsNone(voice.pid)
            self.s.remove(key)
            self.assertNotIn(key, voice.verified)
            folder.mkdir()
            (folder / WEIGHT).write_bytes(b"oops")
            voice.installed(row, folder, stamp)
            self.assertNotIn(key, voice.verified)
            changed = signature(row, folder)
            (folder / WEIGHT).write_bytes(b"test")
            voice.installed(row, folder, changed)
            self.assertNotIn(key, voice.verified)
            checked = signature(row, folder)
            (folder / "unexpected").write_bytes(b"file")
            voice.installed(row, folder, checked)
            self.assertNotIn(key, voice.verified)

    def test_reuse_only_matching_video_components(self):
        for name in (FASTMETAL, FASTWAN):
            self.e.models[name] = dict(MODELS[name], bytes=4, files=SAMPLE["files"])
        source = self.e.paths[FASTMETAL]
        source.mkdir(parents=True)
        (source / WEIGHT).write_bytes(b"test")
        self.c.installed.append(FASTMETAL)
        stage = self.home / "stage"
        cancel = threading.Event()
        row = self.e.models[FASTWAN]
        (source / WEIGHT).write_bytes(b"oops")
        self.s._reuse_video(row, stage, cancel)
        self.assertFalse((stage / WEIGHT).exists())
        (source / WEIGHT).write_bytes(b"test")
        self.s._reuse_video(row, stage, cancel)
        if (stage / WEIGHT).exists():  # APFS supports clonefile, not every volume does.
            self.assertTrue(valid(row, stage))
            (stage / WEIGHT).write_bytes(b"copy")
            self.assertEqual((source / WEIGHT).read_bytes(), b"test")
        cancel.set()
        with self.assertRaises(Cancelled):
            self.s._reuse_video(row, stage, cancel)

    def test_deferred_import_does_not_immediately_generate_files(self):
        self.compatible_source_fixture()
        self.c.bank=self.e.bank=PrecisionBank(self.home,self.e.models)
        self.s.start(LARGE,intent={"mode":"auto4"})
        self.s.thread.join(timeout=3)
        self.assertTrue(valid(SAMPLE,self.dest))
        self.assertEqual(PrecisionBank(self.home,self.e.models).selected[LARGE],"auto4")
        self.assertFalse(self.c.busy or self.c.queue)
        self.s.remove(LARGE)
        self.assertEqual(PrecisionBank(self.home,self.e.models).selected[LARGE],"auto")

    def compatible_source_fixture(self):
        # The four-byte dummy used to exercise the install transaction has
        # no tensors. Format rejection and real headers have separate tests.
        from unittest.mock import patch
        probe=patch("micarun.store.inspect")
        probe.start()
        self.addCleanup(probe.stop)

    def test_composite_install_validation_and_preparation(self):
        self.compatible_source_fixture()
        self.c.bank=self.e.bank=PrecisionBank(self.home,self.e.models)
        for intent in ({"mode":"16"},{"mode":"auto","prepare":2},
                       {"mode":"4","prepare":3},{"mode":"auto","prepare":True}):
            with self.assertRaises(RunError):
                self.s.start(LARGE,intent=intent)
        self.s.start(LARGE,intent={"mode":"auto","prepare":4})
        self.s.thread.join(timeout=3)
        with self.c.condition:
            self.assertTrue(self.c.condition.wait_for(lambda:"quantize" in self.c.busy,2))
            task=self.c.busy["quantize"]
            self.assertEqual(task.args,dict(model=LARGE,bits=4,useAuto=True))
            self.assertNotIn(LARGE,self.c.bank.selected)
            with self.assertRaises(RunError):
                self.s.remove(LARGE)
            self.c.cancel(task.id)
            self.e.allow.set()
            self.assertTrue(self.c.condition.wait_for(lambda:not self.c.busy,2))
        self.assertTrue(valid(SAMPLE,self.dest))

    def test_busy_then_unload(self):
        self.install()
        self.c.submit("active", "chat", dict(PROMPT, model=LARGE))
        with self.assertRaises(RunError):
            self.s.remove(LARGE)
        self.e.allow.set()
        with self.c.condition:
            self.assertTrue(self.c.condition.wait_for(lambda: not self.c.busy and not self.c.queue, 2))
        self.assertEqual(self.e.model, LARGE)
        self.s.remove(LARGE)
        self.assertFalse(self.e.model)

    def test_integrity_failure_excludes_from_automatic_routing(self):
        self.install()
        def broken(task, emit):
            raise IntegrityError(LARGE)
        self.e.run = broken
        self.c.submit("invalid", "chat", PROMPT)
        with self.c.condition:
            self.assertTrue(self.c.condition.wait_for(lambda: LARGE not in self.c.installed, 2))

    def test_immutable_and_symlink_protection(self):
        for key in ["whisper-base", "qwen3-06-4bit"]:
            model, path = self.s.model(key)
            self.assertFalse(model["bundled"])
            self.assertEqual(path, self.e.paths[key])
        for model in [DEFAULT_MODEL, "unknown", "../escape", None]:
            with self.assertRaises(RunError):
                self.s.start(model)
            with self.assertRaises(RunError):
                self.s.remove(model)
        self.dest.parent.symlink_to(self.home)
        with self.assertRaises(RunError):
            self.s.start(LARGE)
        self.assertFalse((self.home / LARGE).exists())

    def test_pause_blocks_download(self):
        self.c.pause()
        with self.assertRaises(RunError):
            self.s.start(LARGE)
