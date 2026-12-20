import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from threading import Barrier

import mediator as m
from test_support import install_profiles


class FileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        install_profiles(self, self.root)
        self.config = json.loads(Path("example-4-files.json").read_text())
        self.config.update(public=True, approved="proposal evaluate chair produce check review revise".split(),
                           check=[sys.executable, "-c", "print('local-only')"])
        self.prompts = {}
        self.final = {"index.html": "修正版"}
        self.deny = [{"action": "*", "resource": "*", "effect": "deny"}]

    def fake(self, path, config, seconds):
        _, stage, who = path.name.split("-")
        self.assertEqual(config["permissions"], self.deny)
        self.prompts[stage, who] = (path / "prompt.txt").read_text()
        if stage == "chair":
            return m.dump(dict.fromkeys(m.FIELDS, "要件"))
        if stage == "produce":
            return m.dump({"index.html": "初稿"})
        if stage == "revise":
            self.assertEqual((self.root / "work/index.html").read_text(), "初稿")
            return m.dump(self.final)
        return "指摘あり"

    def execute(self, **changes):
        return m.run(self.config | changes, self.root, self.fake)

    def test_four(self):
        r = self.execute()
        self.assertEqual((r["status"], r["calls"]), ("completed", 14))
        self.assertEqual(r["files"], {"index.html": hashlib.sha256("修正版".encode()).hexdigest()})
        self.assertEqual((self.root / "work/index.html").read_text(), "修正版")
        self.assertEqual((self.root / "inspection/index.html").read_text(), "初稿")
        self.assertNotIn("初稿", m.dump(r))
        for (stage, who), prompt in self.prompts.items():
            if stage in ("review", "revise"):
                self.assertIn("初稿", prompt)
                self.assertIn("passed", prompt)
                self.assertNotIn("local-only", prompt)

    def test_discuss(self):
        c = json.loads(Path("example-4-discuss.json").read_text())
        c.update(public=True, approved=["proposal", "evaluate", "chair"])
        r = m.run(c, self.root, self.fake)
        self.assertEqual((r["status"], r["calls"]), ("completed", 9))
        self.assertNotIn("artifact", r)

    def test_failure_copy(self):
        cmd = [sys.executable, "-c", "open('index.html','w').write('changed'); raise SystemExit(7)"]
        r = self.execute(mode="review", check=cmd)
        self.assertEqual(r["status"], "completed")
        self.assertEqual(r["check"], dict(status="failed", exit_code=7))
        for prompt in [self.prompts["review", "zai"], self.prompts["revise", "gemini"]]:
            self.assertIn('"exit_code": 7', prompt)
            self.assertNotIn("changed", prompt)

    def test_missing_command(self):
        r = self.execute(mode="review", check=["./missing"])
        self.assertEqual(r["check"]["error"], "FileNotFoundError")
        self.assertEqual(r["status"], "completed")

    def test_approval(self):
        r = self.execute(mode="review", approved=["produce", "review", "revise"])
        self.assertEqual(r["incomplete"], ["check:approval_required"])
        self.assertEqual(r["calls"], 1)
        self.assertFalse((self.root / "inspection").exists())

    def test_invalid_paths(self):
        for name in ("../a", "/a", "dir/a", ".env", "a\\b"):
            with self.assertRaises(ValueError):
                self.execute(files=[name])
        self.assertFalse(self.prompts)

    def test_extra_revision_file(self):
        self.final["../escape"] = "x"
        r = self.execute(mode="review", check=None)
        self.assertEqual(r["incomplete"], ["files:invalid_output"])
        self.assertFalse((self.root / "escape").exists())
        self.assertEqual((self.root / "work/index.html").read_text(), "初稿")

    def test_parallel_loss(self):
        both = Barrier(2)
        launched = []
        def fail(path, config, seconds):
            launched.append(path.name)
            both.wait(timeout=2)
            raise TimeoutError()
        r = m.run(self.config | dict(participants=["gemini", "zai"], chair="zai"),
                  self.root, fail)
        self.assertEqual(len(launched), 2)
        self.assertFalse(both.broken)
        self.assertEqual(r["incomplete"], ["proposal/gemini:TimeoutError",
                                          "proposal/zai:TimeoutError", "proposal:quorum_lost"])

    def test_multiple_files_without_review(self):
        files = {"index.html": "初稿", "style.css": "body {}"}
        r = m.run(self.config | dict(files=list(files), review=False, check=None),
                  self.root, lambda path, config, seconds: m.dump(files)
                  if "produce" in path.name else self.fake(path, config, seconds))
        self.assertEqual(r["status"], "completed")
        self.assertEqual(r["files"], {k: hashlib.sha256(v.encode()).hexdigest()
                                      for k, v in files.items()})
        self.assertEqual((self.root / "work/style.css").read_text(), "body {}")


    def test_selected_review_without_evaluation(self):
        trial = dict(mode="discuss", public=False, approved=[],
                     task="公開用の短い作例を制作する。",
                     participants=["nim", "zai", "gemini", "typhoon"],
                     chair="typhoon", call_limit=16, produce=True,
                     output="files", files=["index.html"], author="nim",
                     evaluate=False, reviewers=["typhoon"])
        trial.update(public=True, approved="proposal chair produce review revise".split(), check=None)
        r = self.execute(**trial)
        self.assertEqual((r["status"], r["calls"]), ("completed", 8))
        self.assertEqual({p for stage, p in self.prompts if stage == "proposal"}, set(m.PORTS))
        self.assertEqual([p for stage, p in self.prompts if stage == "review"], ["typhoon"])
        self.assertFalse(any(stage == "evaluate" for stage, p in self.prompts))
        self.assertFalse((self.root / "evaluate-map.json").exists())
        chair = self.prompts["chair", "typhoon"]
        self.assertNotIn("匿名評価", chair)
        self.assertEqual(chair.count("指摘あり"), 4)
        self.assertNotIn("final_check", r)

    def test_two_inspections(self):
        cmd = [sys.executable, "-c", """from pathlib import Path
p = Path("index.html")
text = p.read_text()
print(text)
p.write_text("modified")
raise SystemExit({"初稿": 0, "修正版": 7}[text])"""]
        r = self.execute(mode="review", check=cmd, reviewers=["typhoon"])
        self.assertEqual(r["calls"], 3)
        summary = json.loads((self.root / "summary.json").read_text())
        self.assertEqual(summary["check"], dict(status="passed", exit_code=0))
        self.assertEqual(summary["final_check"], dict(status="failed", exit_code=7))
        self.assertEqual((self.root / "check.log").read_text().strip(), "初稿")
        self.assertEqual((self.root / "final/check.log").read_text().strip(), "修正版")
        self.assertEqual((self.root / "work/index.html").read_text(), "修正版")

    def test_draft_only_check(self):
        r = self.execute(review=False)
        self.assertEqual(r["check"]["status"], "passed")
        self.assertNotIn("final_check", r)
        self.assertFalse((self.root / "final").exists())

    def test_limits_and_dropout(self):
        times = {}
        def timed(path, config, seconds):
            _, stage, name = path.name.split("-")
            times[stage, name] = seconds
            if stage == "evaluate" and name == "nim":
                raise m.subprocess.TimeoutExpired("fake", seconds)
            return self.fake(path, config, seconds)
        c = self.config | dict(call_seconds={"evaluate": 180}, check=None)
        r = m.run(c, self.root, timed)
        self.assertEqual(r["status"], "partial")
        self.assertIn("evaluate/nim:TimeoutExpired", r["incomplete"])
        self.assertNotIn(("review", "nim"), times)
        self.assertEqual(times["proposal", "nim"], 360)
        self.assertEqual(times["evaluate", "nim"], 180)
        self.assertIn("各案1行80字以内", self.prompts["evaluate", "gemini"])
        self.assertIn("匿名評価", self.prompts["chair", "typhoon"])
        self.assertIn(("revise", "gemini"), times)

    def test_invalid_options(self):
        for key, values in [
            ("evaluate", [0, "false", None]),
            ("reviewers", [[], ["gemini"], ["typhoon"]*2, ["unknown"], {"nim": True}, [[]]]),
            ("call_seconds", [True, {"unknown": 5}, {"evaluate": -1}, {"default": False}]),
        ]:
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    self.execute(**{key: value})
        self.assertFalse(self.prompts)

    def test_file_author_dropout(self):
        def timed(path, config, seconds):
            _, stage, name = path.name.split("-")
            if stage == "proposal" and name in ("nim", "zai"):
                raise m.subprocess.TimeoutExpired("fake", seconds)
            return self.fake(path, config, seconds)

        c = self.config | dict(author="nim", reviewers=["gemini", "typhoon"])
        r = m.run(c, self.root, timed)
        self.assertEqual((r["status"], r["author"]), ("partial", "typhoon"))
        self.assertIn(("produce", "typhoon"), self.prompts)
        self.assertIn(("revise", "typhoon"), self.prompts)
        self.assertEqual(r["final_check"]["status"], "passed")
        self.assertEqual((self.root / "final/inspection/index.html").read_text(), "修正版")

    def test_chair_and_review_timeouts(self):
        trial = dict(mode="discuss", public=False, approved=[],
                     task="公開用の短い作例を制作する。",
                     participants=["nim", "zai", "gemini", "typhoon"],
                     chair="typhoon", call_limit=16, produce=True,
                     output="files", files=["index.html"], author="nim",
                     evaluate=False, reviewers=["typhoon"])
        trial.update(public=True, approved="proposal chair produce check review revise".split(),
                     check=self.config["check"])

        def timed(path, config, seconds):
            _, stage, name = path.name.split("-")
            if name == "typhoon" and stage in ("chair", "review"):
                raise m.subprocess.TimeoutExpired("fake", seconds)
            return self.fake(path, config, seconds)

        r = m.run(trial, self.root, timed)
        self.assertEqual((r["status"], r["calls"], r["chair"]), ("partial", 9, "zai"))
        self.assertEqual(r["incomplete"], ["chair/typhoon:TimeoutExpired",
                                           "review/typhoon:TimeoutExpired", "review:all_timed_out"])
        self.assertEqual(r["final_check"]["status"], "passed")
        self.assertEqual((self.root / "final/inspection/index.html").read_text(), "修正版")

    def test_file_production_retry(self):
        def timed(path, config, seconds):
            if path.name.endswith("-produce-nim"):
                raise m.subprocess.TimeoutExpired("fake", seconds)
            return self.fake(path, config, seconds)

        c = self.config | dict(author="nim", reviewers=["gemini", "typhoon"])
        r = m.run(c, self.root, timed)
        self.assertEqual((r["status"], r["author"]), ("partial", "typhoon"))
        self.assertEqual(r["author_retry"]["status"], "completed")
        self.assertNotIn(("review", "typhoon"), self.prompts)
        self.assertIn(("revise", "typhoon"), self.prompts)
        self.assertEqual(r["final_check"]["status"], "passed")
        self.assertEqual((self.root / "work/index.html").read_text(), "修正版")
