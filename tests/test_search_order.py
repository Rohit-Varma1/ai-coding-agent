"""Search results in time order (Rohit, 2026-12-09: "search results dont look sorted right ?"). His "worker" search
showed nine 16-day-old archived chats above messages from 20 minutes ago, the chats matching by name came in their
groups' order (Pinned, Needs you, Today...) with no headings, archived chats' messages came after every listed chat's
whatever their age, and finished jobs came best match first with their dates out of order.
Run: .venv/bin/python -m unittest tests.test_search_order -v   (from the claude-agent folder)"""

import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import ai  # noqa: E402
import webapp  # noqa: E402

PAGE = (ROOT / "web" / "app.html").read_text()
NOW = time.time()


def view(chat, age_h, archived=False, name=None):
    return {"chat": chat, "folder": "/p/Proj", "kind": "ai", "session": chat, "updated": NOW - age_h * 3600,
            "archived": archived, "name": name or chat}


class TheServer(unittest.TestCase):
    def run_search(self, listed, archived, jobs=()):
        with mock.patch.object(ai, "chat_views", return_value=listed), \
                mock.patch.object(ai, "archived_views", return_value=archived), \
                mock.patch.object(ai, "job_name", side_effect=lambda v: v["name"]), \
                mock.patch.object(ai.chats, "session_file", side_effect=lambda s: Path("/x/" + s)), \
                mock.patch.object(webapp, "_said", return_value=[("claude", "the worker said hello")]), \
                mock.patch.object(webapp, "_engine", return_value="claude"), \
                mock.patch.object(ai.search, "find", return_value=list(jobs)):
            return webapp.search_payload(ai, "worker")

    def test_archived_and_listed_chats_share_one_time_order(self):
        d = self.run_search([view("old-listed", 360), view("new-listed", 1)], [view("mid-archived", 2, True)])
        self.assertEqual([h["chat"] for h in d["said"]], ["new-listed", "mid-archived", "old-listed"])

    def test_a_listed_chat_still_wins_a_finished_job_over_an_archived_one_of_the_same_name(self):
        rec = {"project": "Proj", "topic": "Same", "when": NOW - 99999, "task": "t"}
        # the listed one is older, so the archived one's hits come first: the job must still point at the listed chat
        listed, arch = view("listed", 50, name="Same"), view("arch", 1, True, name="Same")
        with mock.patch.object(ai, "chat_views", return_value=[listed]), \
                mock.patch.object(ai, "archived_views", return_value=[arch]), \
                mock.patch.object(ai, "job_name", side_effect=lambda v: v["name"]), \
                mock.patch.object(ai.chats, "session_file", side_effect=lambda s: Path("/x/" + s)), \
                mock.patch.object(webapp, "_said", return_value=[]), \
                mock.patch.object(ai.search, "find", return_value=[(rec, "snip")]):
            d = webapp.search_payload(ai, "worker")
        self.assertEqual(d["jobs"][0]["chat"], "listed")

    def test_finished_jobs_come_newest_first(self):
        recs = [({"project": "Gone", "topic": f"t{i}", "when": NOW - age * 86400, "task": "x"}, "s")
                for i, age in enumerate([5, 1, 9, 3])]  # find's order: best match first
        d = self.run_search([], [], recs)
        self.assertEqual([j["name"] for j in d["jobs"]], ["t1", "t3", "t0", "t2"])

    def test_a_running_archived_chat_is_searched_once(self):
        v = view("both", 1)
        d = self.run_search([v], [dict(v, archived=True)])
        self.assertEqual([h["chat"] for h in d["said"]], ["both"])


class ThePage(unittest.TestCase):
    def test_name_matches_sort_by_time_while_searching(self):
        self.assertIn('if (F === "today" || q) shown.sort((x, y) => (y.c.state === "running") - (x.c.state === "running") || (y.c.at || 0) - (x.c.at || 0));', PAGE)

    def test_messages_come_before_archived_chats(self):
        a = PAGE.index("html += saidHtml(q);")
        self.assertLess(a, PAGE.index("html += archivedHtml(q);"))


if __name__ == "__main__":
    unittest.main()
