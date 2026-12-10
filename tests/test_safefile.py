"""safefile.py and the inbox: nothing lost to two writers or a crash (2026-11-18)."""

import json
import multiprocessing as mp
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent  # noqa: E402
import safefile  # noqa: E402


def _append(path, n, who):
    for i in range(n):
        safefile.append_line(Path(path), f"{who}-{i}")


def _bump(path, n):
    for _ in range(n):
        safefile.update_json(Path(path), lambda d: d.__setitem__("n", d.get("n", 0) + 1))


class SafeFile(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def test_a_dict_file_is_never_replaced_by_a_list(self):
        # 2026-11-24: a callback that returned the entries it popped replaced his whole team-picks.json with a list
        f = self.dir / "team-picks.json"
        before = {"_last": {"chatgpt": {"model": "gpt-6.2-astra"}}, "c1": {"_engine": "chatgpt"}, "c2": {}}
        f.write_text(json.dumps(before))
        raised = None
        try:
            safefile.update_json(f, lambda d: [d.pop(c, None) for c in ("c1", "c2")])
        except Exception as exc:  # noqa: BLE001  (the old code raised nothing and wrote the list)
            raised = exc
        self.assertEqual(json.loads(f.read_text()), before)  # nothing written, not even the pops
        self.assertEqual(type(raised).__name__, "TypeChange")

    def test_a_list_file_is_never_replaced_by_a_dict(self):
        f = self.dir / "asides.json"
        f.write_text(json.dumps([{"id": "a"}]))
        raised = None
        try:
            safefile.update_json(f, lambda d: {"id": "a"})
        except Exception as exc:  # noqa: BLE001
            raised = exc
        self.assertEqual(json.loads(f.read_text()), [{"id": "a"}])
        self.assertEqual(type(raised).__name__, "TypeChange")

    def test_same_kind_and_new_files_still_work(self):
        f = self.dir / "pushed.json"
        f.write_text(json.dumps({"old": 1}))
        self.assertEqual(safefile.update_json(f, lambda d: {"new": 2}), {"new": 2})  # (remote.mark_pushed: a new dict)
        g = self.dir / "fresh.json"
        self.assertEqual(safefile.update_json(g, lambda d: ["x"], default=[]), ["x"])  # nothing held yet
        h = self.dir / "mended.json"
        h.write_text(json.dumps({"broken": True}))  # aside.py mends a wrong kind of file on purpose
        self.assertEqual(safefile.update_json(h, lambda d: [], retype=True), [])

    def test_parallel_updates_are_all_kept(self):
        f = self.dir / "state.json"
        ps = [mp.Process(target=_bump, args=(str(f), 50)) for _ in range(4)]
        [p.start() for p in ps]
        [p.join() for p in ps]
        self.assertEqual(json.loads(f.read_text())["n"], 200)

    def test_appends_while_taking_lose_nothing(self):
        inbox = self.dir / "job.inbox"
        ps = [mp.Process(target=_append, args=(str(inbox), 200, w)) for w in "ab"]
        [p.start() for p in ps]
        got = []
        while any(p.is_alive() for p in ps):
            got += agent.take_messages(inbox)
        [p.join() for p in ps]
        got += agent.take_messages(inbox)
        self.assertEqual(sorted(got), sorted([f"{w}-{i}" for w in "ab" for i in range(200)]))

    def test_a_batch_taken_by_a_job_that_died_is_handed_to_the_next(self):
        inbox = self.dir / "job2.inbox"
        safefile.append_line(inbox, "please also fix the header")
        self.assertEqual(agent.take_messages(inbox), ["please also fix the header"])
        agent._TAKEN_HERE.discard(str(inbox))  # as if this process died here, before handing it over
        safefile.append_line(inbox, "and the footer")
        self.assertEqual(agent.take_messages(inbox), ["please also fix the header", "and the footer"])
        self.assertEqual(agent.take_messages(inbox), [])  # handed over: never twice
        self.assertFalse(inbox.with_suffix(".taking").exists())

    def test_a_normal_end_leaves_nothing_to_repeat(self):
        inbox = self.dir / "job3.inbox"
        safefile.append_line(inbox, "one")
        agent.take_messages(inbox)
        agent.done_taking(inbox)
        self.assertFalse(inbox.with_suffix(".taking").exists())

    def test_rewrite_lines(self):
        f = self.dir / "box"
        for x in ("keep 1", "drop me", "keep 2"):
            safefile.append_line(f, x)
        safefile.rewrite_lines(f, lambda l: "drop" not in l)
        self.assertEqual(f.read_text(), "keep 1\nkeep 2\n")
        safefile.rewrite_lines(f, lambda l: False)
        self.assertFalse(f.exists())


class Queue(unittest.TestCase):
    def test_item_stays_queued_until_its_job_started(self):
        import ai
        folder = Path(tempfile.mkdtemp())
        with unittest.mock.patch.object(ai, "queue_file", return_value=folder / "q"), \
                unittest.mock.patch.object(ai, "has_session", return_value=True):
            ai.change_queue(folder, lambda q: q + [{"task": "a"}, {"task": "b"}])
            seen = []

            def fake_start(*a, **k):
                seen.append([i["task"] for i in ai.read_queue(folder)])  # still there while it starts
                return {"chat": "c"}
            with unittest.mock.patch.object(ai, "start", side_effect=fake_start):
                ai.start_next_in_queue(folder)
            self.assertEqual(seen, [["a", "b"]])
            self.assertEqual([i["task"] for i in ai.read_queue(folder)], ["b"])


import unittest.mock  # noqa: E402

if __name__ == "__main__":
    unittest.main()
