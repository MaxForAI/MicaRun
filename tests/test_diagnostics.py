from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_core import Task
from micarun.diagnostics import observe


class Diagnostics(unittest.TestCase):
    def test_layer_summary_and_first_new_visible_fragment_only(self):
        task=Task("test","chat",{},created=1,window={"engine":"mlx","kvBits":8})
        task.transitions=[None,{"scope":"mlp","layers":[],"bits":"private"}]
        task.kv_started=2
        with patch("micarun.diagnostics.time",SimpleNamespace(monotonic=lambda:2.1)):
            observe(task,"delta",dict(text="prior"))
            self.assertNotIn("kvResumeMs",task.metrics)
            task.kv_change=dict(kvBeforeBits=16)
            observe(task,"delta",dict(text=""))
            self.assertNotIn("kvResumeMs",task.metrics)
            observe(task,"delta",dict(text="next"))
        low=dict(scope="mlp",baseBits=4,bits=3,layerCount=28,layers=[12,13,14,15],label="private")
        task.transitions.extend([low,dict(low,layers=[],bits=4)])
        event={}
        observe(task,"delta",dict(text="later"))
        observe(task,"done",event)
        d=event["diagnostics"]
        self.assertEqual((d["mlpAdjustedLayers"],d["mlpTotalLayers"],d["mlpRestored"]),(4,28,True))
        self.assertEqual((d["mlpBaseBits"],d["mlpLowBits"],d["kvResumeMs"]),(4,3,100))
        self.assertNotIn("private",str(d))

    def test_no_content_or_external_event_fields(self):
        task = Task("clientSecret","chat",{},created=1)
        observe(task,"started",dict(waitMs=11))
        observe(task,"stage",dict(cold=True, loadMs=300, verifyMs=12, label="sensitive"))
        with patch("micarun.diagnostics.time", SimpleNamespace(monotonic=lambda:1.5)):
            observe(task,"delta",dict(text="secret"))
        with patch("micarun.diagnostics.time", SimpleNamespace(monotonic=lambda:1.8)):
            observe(task,"delta",dict(text="more"))
            data = dict(timing=dict(private="secret", importsMs=-1),prefillMs=125.16)
            observe(task,"done",data)
        self.assertEqual(data["diagnostics"],dict(outcome="done",totalMs=800,queueMs=11,cold=True,
                       loadMs=300,verifyMs=12,firstTextMs=500,prefillMs=125.16,resumes=0))

    def test_fallback_and_failure_remain_visible(self):
        task = Task("test","tts",{},created=0)
        observe(task,"stage",dict(cold=True,setupMs=21))
        observe(task,"stage",dict(retryReason="firstPacketTimeout",retryAfterMs=1630))
        data = {}
        observe(task,"failed",data)
        self.assertEqual(data["diagnostics"]["outcome"],"failed")
        self.assertEqual(data["diagnostics"]["retries"],1)
        self.assertEqual(data["diagnostics"]["retryAfterMs"],1630)
        self.assertNotIn("firstAudioMs",data["diagnostics"])
