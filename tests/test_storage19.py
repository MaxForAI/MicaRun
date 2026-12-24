"""Run on artificial model directories only. No automatic removal of user data."""
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import threading
import unittest
from unittest.mock import patch

from test_core import MIB, MODELS, RunError
from micarun.downloads import Download
from micarun.store import Store
from micarun.storage import FULL, STALE, Storage, scan


class LibraryUsage(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name)/"data"
        self.root=self.home/"models"
        self.root.mkdir(parents=True)
        self.names=["qwen3-06-4bit","qwen3-4b-4bit"]
        self.models={k:dict(id=k,files=[dict(name="model.bin",bytes=4*MIB)],bytes=4*MIB,
                           revision="rev1",kind="chat",bundled=False) for k in self.names}
        self.events=[]
        engine=SimpleNamespace(models=self.models,paths={k:self.root/k for k in self.names})
        self.c=SimpleNamespace(engines=engine,condition=threading.Condition(),emit=self.events.append,
             installed=[],stopping=False,paused=False,queue=[],busy={},quality=None,restart_ticket=None)
        self.store=Store(self.c,data=self.home)
        self.disk=self.store.storage

    def pause(self,index=0):
        name=self.names[index]
        d=Download(self.models[name],self.root/name)
        d.begin(None)
        (d.root/"model.bin.part").write_bytes(b"x"*7000)
        (d.root/"model.bin.map").write_bytes(b"range")
        d.save(7000)
        return d

    def delete(self,snap,names=None,approved=True):
        return self.disk.request("storageClean",dict(models=names or [self.names[0]],
                                approved=approved,ticket=snap["ticket"]))

    def test_inventory_and_individual_cleanup(self):
        first,second=self.pause(),self.pause(1)
        paths={"models/ready":"models","precisions/copy":"copies","unfinished/a/content":"unfinished",
               "api-jobs/b/result":"jobs","jobs-a/api-jobs/job/input":"jobs",
               "notes/c/audio":"media","calibration/d":"cache","settings.json":"other"}
        for item in paths:
            path=self.home/item
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(b"safe")
        snap=self.disk.preview()
        for group in paths.values():
            self.assertEqual(snap["sizes"][group],list(paths.values()).count(group)*4)
        self.assertEqual(len(snap["candidates"]),2)
        self.assertNotIn(str(self.home),json.dumps(snap))
        with self.assertRaises(RunError):
            self.delete(snap,approved=False)
        result=self.delete(snap)
        self.assertFalse(first.root.exists())
        self.assertTrue(second.root.exists())
        self.assertEqual(result["removedBytes"],snap["totalBytes"]-result["totalBytes"])
        for item in paths:
            self.assertEqual((self.home/item).read_bytes(),b"safe")
        with self.assertRaisesRegex(RunError,STALE):
            self.delete(snap,self.names[1:])

    def test_invalid_record_extra_file_symlink_and_hardlink_are_protected(self):
        d=self.pause()
        other=self.home/"keep"
        other.write_bytes(b"keep")
        child=d.stage/"model.bin"
        child.symlink_to(other)
        self.assertEqual(self.disk.preview()["candidates"],[])
        child.unlink()
        os.link(other,child)
        self.assertEqual(self.disk.preview()["candidates"],[])
        child.unlink()
        (d.stage/"readme").write_text("not managed")
        self.assertEqual(self.disk.preview()["candidates"],[])
        (d.stage/"readme").unlink()
        d.marker.write_text("{}")
        self.assertEqual(self.disk.preview()["candidates"],[])
        self.assertEqual(other.read_bytes(),b"keep")

    def test_changed_or_reused_paths_rejected_as_a_batch(self):
        first,second=self.pause(),self.pause(1)
        snap=self.disk.preview()
        (second.root/"model.bin.part").write_bytes(b"changed")
        with self.assertRaisesRegex(RunError,STALE):
            self.delete(snap,self.names)
        self.assertTrue(first.root.exists())
        self.assertTrue(second.root.exists())
        fresh=self.disk.preview()
        first.root.rename(self.root/"original")
        first.root.symlink_to(self.root/"original",target_is_directory=True)
        with self.assertRaisesRegex(RunError,STALE):
            self.delete(fresh)
        self.assertTrue((self.root/"original"/"download.json").exists())

    def test_transfer_lock_expiry_and_busy_model(self):
        d=self.pause()
        snap=self.disk.preview()
        self.store.current=dict(name=self.names[0],total=200,bytes=10)
        with self.assertRaisesRegex(RunError,STALE):
            self.delete(snap)
        self.assertEqual(self.disk.preview()["pendingBytes"],190)
        self.assertFalse(self.disk.preview()["candidates"])
        self.store.current=None
        fresh=self.disk.preview()
        with patch("micarun.storage.time.monotonic",return_value=10**12):
            with self.assertRaisesRegex(RunError,STALE):
                self.delete(fresh)
        snap=self.disk.preview()
        self.c.queue.append(SimpleNamespace(kind="chat",args=dict(model=self.names[0])))
        with self.assertRaisesRegex(RunError,STALE):
            self.delete(snap)
        self.assertTrue(d.root.exists())

    def test_budget_persists_and_prevents_network_start_without_auto_deletion(self):
        d=self.pause()
        for v in (True,-1,1.5,2**53):
            with self.assertRaises(RunError):
                self.disk.request("storageBudget",dict(limitMiB=v,approved=True))
        self.disk.request("storageBudget",dict(limitMiB=1,approved=True))
        self.assertEqual(Storage(self.store,self.home).limit,1)
        with self.assertRaisesRegex(RunError,FULL):
            self.store.start(self.names[0])
        self.assertIsNone(self.store.thread)
        self.assertTrue(d.marker.exists())
        self.disk.request("storageBudget",dict(limitMiB=0,approved=True))
        self.disk.admit(10*MIB)
        self.assertTrue(d.marker.exists())

    def test_sparse_transfers_and_active_quantization_are_counted_once(self):
        d=self.pause()
        fragment=d.root/"model.bin.part"
        with fragment.open("r+b") as f:
            f.truncate(4*MIB)
        stat=fragment.stat()
        expected=min(stat.st_size,stat.st_blocks*512)+d.marker.stat().st_size+5
        report=self.disk.request("storageBudget",dict(limitMiB=5,approved=True))
        self.assertEqual(report["modelBytes"],expected)
        self.assertEqual(report["candidates"][0]["bytes"],expected)
        self.assertEqual(self.disk.remaining(),5*MIB-expected)
        if expected<MIB:
            self.disk.admit(4*MIB-7000)
        self.delete(report)
        stage=self.home/"precisions"/".prepare-xyz"/"model"
        stage.mkdir(parents=True)
        (stage/"weights").write_bytes(bytes(MIB))
        self.c.queue=[SimpleNamespace(kind="quantize",checkpoint=SimpleNamespace(stage=stage),
                                      args=dict(model=self.names[0],bits=3))]
        with patch("micarun.storage.estimate",return_value=3*MIB):
            self.assertEqual(self.disk.remaining(),2*MIB)
            self.disk.admit(2*MIB)
            with self.assertRaisesRegex(RunError,FULL):
                self.disk.admit(2*MIB+1)
        # A durable checkpoint outside the library will still need a full reservation.
        self.c.queue[0].checkpoint.stage=self.home/"unfinished"/"job"
        with patch("micarun.storage.estimate",return_value=3*MIB):
            self.assertEqual(self.disk.remaining(),MIB)

    def test_invalid_settings_prevent_growth_until_explicit_repair(self):
        self.disk.file.write_text('{"limitMiB":true}')
        disk=Storage(self.store,self.home)
        self.assertTrue(disk.preview()["budgetInvalid"])
        self.assertEqual(disk.remaining(),0)
        with self.assertRaises(RunError):
            disk.admit(1)
        disk.request("storageBudget",dict(limitMiB=8,approved=True))
        disk.admit(MIB)
        self.assertEqual(disk.remaining(),8*MIB)

    def test_hidden_external_link_is_never_counted_or_traversed(self):
        outside=self.home.parent/"unrelated"
        outside.mkdir()
        (outside/"weight").write_bytes(b"x"*8192)
        (self.root/"external").symlink_to(outside,target_is_directory=True)
        snap=scan(self.home)
        self.assertEqual((snap["modelBytes"],snap["skipped"]),(0,1))
