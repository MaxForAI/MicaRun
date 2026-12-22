"""Picking between background owners must not change admission or leak credentials."""
import itertools
import json
from types import SimpleNamespace
import unittest

from micarun.planner import BackgroundTurns, Task


def task(name, *, owner=None, client="", kind="chat", live=False, created=1):
    t=Task(name,kind,{},not live,created=created)
    t.client=client
    if owner is not None:
        t.record=SimpleNamespace(queue_owner=owner,warned=False)
    return t


class TurnTests(unittest.TestCase):
    def setUp(self):
        self.turns=BackgroundTurns()

    def order(self, jobs, busy=None):
        return self.turns.order(jobs,busy or {},5)

    def drain(self, pending):
        result=[]
        pending=list(pending)
        while pending:
            selected=self.order(pending)[0]
            self.turns.started(selected)
            pending.remove(selected)
            result.append(selected.id)
        return result

    def test_three_active_owners_take_turns_and_keep_internal_fifo(self):
        for names in itertools.permutations("abc"):
            jobs=[task(owner+str(i),client=owner) for owner in names for i in range(3)]
            self.assertEqual(self.drain(jobs),[n+str(i) for i in range(3) for n in names])
            self.assertEqual(self.order([]),[])

    def test_last_owner_stays_behind_peer_who_arrived_during_execution(self):
        running=task("doing",owner="a")
        self.turns.started(running)
        self.order([],{"chat":running})
        a,b=task("a",owner="a"),task("b",owner="b")
        self.assertEqual(self.order([a,b]),[b,a])
        # A skip under memory pressure or while releasing a worker costs no turn.
        self.assertEqual(self.order([a,b]),[b,a])
        self.turns.started(b)
        self.assertEqual(self.order([a,b,task("c",owner="c")])[0],a)

    def test_an_oncoming_stream_of_fresh_keys_does_not_bypass_waiting_peers(self):
        jobs=[task("old"+str(i),owner=str(i)) for i in range(5)]
        chosen=[]
        for i in range(10):
            jobs.append(task("new"+str(i),owner="new"+str(i)))
            selected=self.order(jobs)[0]
            self.turns.started(selected)
            jobs.remove(selected)
            chosen.append(selected.id)
        self.assertEqual(chosen[:5],["old"+str(i) for i in range(5)])

    def test_live_foreground_and_other_lane_slots_unchanged(self):
        a1,a2=task("a1",owner="a"),task("a2",owner="a")
        b=task("b",owner="b")
        audio=task("sound",client="x",kind="asr")
        live=task("live",client="live",live=True)
        live.interactive=True
        before=[a1,a2,audio,b,live]
        self.assertEqual(self.order(before),[live,a1,b,audio,a2])
        self.assertEqual(before,[a1,a2,audio,b,live])
        self.turns.started(audio)
        self.turns.started(live)
        self.assertEqual(self.order(before),[live,a1,b,audio,a2])

    def test_keys_never_become_public_client_names_or_remain_after_idle(self):
        secret="e"*64
        jobs=[task("a",owner=secret),task("b",owner=secret),
              task("local"),task("native",client="local")]
        self.assertEqual(self.drain(jobs),["a","local","native","b"])
        self.assertNotIn(secret,json.dumps(jobs[0].view()))
        self.order([])
        self.assertEqual(self.turns._waiting,{})
        self.assertEqual(self.turns._last,{})

    def test_missing_or_cancelled_owner_leaves_no_empty_slot(self):
        jobs=[task("a",client="aa"),task("b",client="bb"),task("c",client="cc")]
        self.order(jobs)
        self.turns.started(jobs[0])
        self.assertEqual(self.order([jobs[0],jobs[2]]),[jobs[2],jobs[0]])
        self.assertEqual(self.order([jobs[0]]),[jobs[0]])
