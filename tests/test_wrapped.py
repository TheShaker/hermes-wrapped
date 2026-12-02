"""End-to-end tests on a synthetic Hermes home. Run: python3 -m unittest discover -s tests -v"""
import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import demo_home  # noqa: E402
from wrapped_core import engine  # noqa: E402

HAS_GIT = shutil.which("git") is not None


def args(home, out, *extra):
    return engine.add_args(argparse.ArgumentParser()).parse_args(["--home", home, "--out", out, "--no-png", *extra])


class WrappedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="hw-test-")
        cls.demo = demo_home.make(os.path.join(cls.tmp, "demo"), days=60, seed=3, git=HAS_GIT)
        cls.home = cls.demo["home"]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_wrapped(self, *extra):
        out = tempfile.mkdtemp(dir=self.tmp)
        return engine.run(args(self.home, out, *extra)), out

    def read_all(self, out):
        text = ""
        for dirpath, _, files in os.walk(out):
            for f in files:
                if f.endswith((".html", ".json")):
                    with open(os.path.join(dirpath, f), encoding="utf-8") as fh:
                        text += fh.read()
        return text

    def test_counts_and_dedup(self):
        res, _ = self.run_wrapped()
        T = res["stats"]["totals"]
        # the demo copies one session into a second profile DB; it must be counted once
        self.assertEqual(T["sessions"], self.demo["sessions"])
        self.assertGreater(T["tokens"], 0)
        self.assertGreater(T["active_days"], 10)
        self.assertLessEqual(T["active_days"], 61)

    def test_never_leaks_titles_or_prompts(self):
        res, out = self.run_wrapped("--show-names")
        text = self.read_all(out)
        self.assertFalse("SECRET-TITLE" in text, "session title leaked")
        self.assertFalse("SECRET-PROMPT" in text, "message text leaked")

    def test_names_hidden_by_default(self):
        res, out = self.run_wrapped()
        S = res["stats"]
        names = [n for n, _ in S["profiles"]]
        self.assertIn("default", names)
        self.assertNotIn("alphabot", names)
        self.assertTrue(all(n == "default" or n.startswith("agent #") for n in names))
        self.assertEqual(S["skills"], [])
        text = self.read_all(out)
        for secret in ("alphabot", "rocket-blog", "drone-telemetry", "Ada Demo", "Ada@Example.com"):
            self.assertFalse(secret in text, f"{secret!r} leaked into the output")

    def test_show_names_and_redact(self):
        res, _ = self.run_wrapped("--show-names", "--redact", "alphabot")
        names = [n for n, _ in res["stats"]["profiles"]]
        self.assertIn("***", names)
        self.assertNotIn("alphabot", names)
        self.assertTrue(res["stats"]["skills"])

    @unittest.skipUnless(HAS_GIT, "git not installed")
    def test_git_discovered_from_session_cwd_and_bulk_skipped(self):
        res, _ = self.run_wrapped("--show-names")
        T = res["stats"]["totals"]
        self.assertGreater(T["commits"], 10)
        self.assertGreaterEqual(T["bulk"], 1)  # the 25k-line demo commit
        self.assertLess(T["adds"], T["commits"] * 200)
        repos = [n for n, _ in res["stats"]["repos"]]
        self.assertIn("rocket-blog", repos)

    @unittest.skipUnless(HAS_GIT, "git not installed")
    def test_only_your_commits_by_default(self):
        mine, _ = self.run_wrapped("--show-names")
        every, _ = self.run_wrapped("--show-names", "--all-authors")
        self.assertGreater(mine["stats"]["totals"]["commits"], 10)  # mixed-case email still matches
        self.assertLess(mine["stats"]["totals"]["commits"], every["stats"]["totals"]["commits"])
        self.assertNotIn("Agent Bot", [n for n, _ in mine["stats"]["authors"]])
        both, _ = self.run_wrapped("--show-names", "--author", "bot@example.com")
        self.assertEqual(both["stats"]["totals"]["commits"], every["stats"]["totals"]["commits"])

    @unittest.skipUnless(HAS_GIT, "git not installed")
    def test_exclude_repo(self):
        res, _ = self.run_wrapped("--show-names", "--exclude-repo", "rocket")
        self.assertNotIn("rocket-blog", [n for n, _ in res["stats"]["repos"]])

    def test_no_git(self):
        res, _ = self.run_wrapped("--no-git")
        self.assertEqual(res["stats"]["totals"]["commits"], 0)
        with open(res["story"], encoding="utf-8") as f:
            self.assertNotIn('data-slug="git"', f.read())

    def test_longest_session_is_active_time(self):
        res, _ = self.run_wrapped()
        L = res["stats"]["peaks"]["longest"]
        self.assertGreater(L["hours"], 0)
        self.assertLess(L["hours"], 24)

    def test_story_and_calendar_render(self):
        res, _ = self.run_wrapped()
        with open(res["story"], encoding="utf-8") as f:
            story = f.read()
        slugs = re.findall(r'data-slug="(\w+)"', story)
        self.assertEqual(len(slugs), res["cards"])
        for must in ("intro", "calendar", "tokens", "types", "hours", "summary"):
            self.assertIn(must, slugs)
        with open(res["calendar"], encoding="utf-8") as f:
            cal = f.read()
        data = json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', cal, re.S).group(1))
        self.assertTrue(data["days"])

    def test_from_json_rerender(self):
        res, _ = self.run_wrapped("--format", "story")
        a = engine.add_args(argparse.ArgumentParser()).parse_args(["--from-json", res["json"], "--no-png"])
        res2 = engine.run(a)
        self.assertTrue(os.path.exists(res2["story"]))
        self.assertTrue(os.path.exists(res2["calendar"]))

    def test_week_period_and_timezone(self):
        res, _ = self.run_wrapped("--period", "week", "--tz", "Asia/Tokyo")
        self.assertLessEqual(len(res["stats"]["days"]), 40)  # trimmed to the starting month at most

    def test_empty_home(self):
        empty = os.path.join(self.tmp, "empty")
        os.makedirs(empty, exist_ok=True)
        with self.assertRaises(SystemExit) as cm:
            engine.run(args(empty, os.path.join(self.tmp, "o2")))
        msg = str(cm.exception.code)
        self.assertIn("no state.db", msg)
        self.assertIn("remote backend", msg)  # the Desktop-to-VM case has to be named

    def test_db_without_sessions(self):
        bare = os.path.join(self.tmp, "bare")
        os.makedirs(bare, exist_ok=True)
        import sqlite3
        c = sqlite3.connect(os.path.join(bare, "state.db"))
        c.execute("create table sessions (id text, started_at real)")
        c.commit(); c.close()
        with self.assertRaises(SystemExit) as cm:
            engine.run(args(bare, os.path.join(self.tmp, "o3")))
        msg = str(cm.exception.code)
        self.assertIn("no sessions in them", msg)
        self.assertIn("--home", msg)

    def test_window_without_sessions_names_the_real_span(self):
        with self.assertRaises(SystemExit) as cm:
            self.run_wrapped("--period", "year", "--year", "2001")
        msg = str(cm.exception.code)
        self.assertIn("no Hermes sessions from Jan 1, 2001", msg)
        self.assertIn(f"{self.demo['sessions']:,} sessions from", msg)
        self.assertIn("--period all", msg)

    def test_story_readable_without_script(self):
        # Hermes Desktop previews a remote backend's HTML with every <script> stripped; the deck must still show.
        res, _ = self.run_wrapped("--format", "story")
        with open(res["story"], encoding="utf-8") as f:
            page = f.read()
        css = page[page.index("<style>"):page.index("</style>")]
        hiding = re.findall(r"([^{}]+)\{[^{}]*(?:opacity:0|visibility:hidden)[^{}]*\}", css)
        for sel in hiding:
            for part in sel.split(","):
                part = part.strip()
                if re.search(r"(^|\s)\.(card|rise)\b", part):
                    self.assertTrue(part.startswith(".js ") or ".still" in part, f"hides without script: {part}")
        self.assertIn('classList.add("js")', page[:page.index("<style>")])
        # DOMPurify (the Desktop preview's sanitizer) drops a whole <style> whose text looks like markup.
        self.assertIsNone(re.search(r"<[/\w!]", css[len("<style>"):]), "tag-like text inside <style>")

    def test_md_is_portable(self):
        self.assertEqual(engine.md("2026-11-06"), "Nov 6")
        self.assertEqual(engine.md("2026-11-06", year=True), "Nov 6, 2026")


if __name__ == "__main__":
    unittest.main()
