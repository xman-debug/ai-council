import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import mediator as m
from test_support import install_profiles


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        install_profiles(self, self.folder)
        self.c = json.loads(Path("example.json").read_text())
        self.c.update(public=True, approved="proposal evaluate chair produce review revise search".split())
        self.fail = set()
        self.times = {}
        self.errors = {}
        self.trace = []
        self.queries = []
        self.brief = m.dump(dict.fromkeys(m.FIELDS, "入力順保持"))

    def fake(self, path, config, seconds):
        _, stage, name = path.name.split("-")
        self.trace.append((stage, name))
        self.times[stage, name] = seconds
        if (stage, name) in self.errors:
            raise self.errors[stage, name]
        if (stage, name) in self.fail:
            raise TimeoutError()
        if stage == "chair":
            return self.brief
        return config["model"] + " Gemini Z.ai " + stage + " 非要約本文"

    def execute(self, **changes):
        def profile(p):
            return m.profile(p) if p in ("gemini", "zai") else dict(model=p+"/fake")
        return m.run(self.c | changes, self.folder, self.fake,
                     lambda port, q, t: self.queries.append(q), profile)

    def test_chain(self):
        result = self.execute()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["calls"], 8)
        self.assertNotIn("非要約本文", m.dump(result))
        self.assertIn("revise", (self.folder/"final.txt").read_text())
        self.assertIn("入力順保持", next(self.folder.glob("*produce*/prompt.txt")).read_text())
        for path in self.folder.glob("0[345]-*/prompt.txt"):
            prompt = path.read_text()
            self.assertNotRegex(prompt.lower(), r"gemini|zai|z\.ai|glm|proxy")
            self.assertIn('"A"', prompt)
            self.assertIn('"B"', prompt)

    def test_review(self):
        self.assertEqual(self.execute(mode="review")["calls"], 3)
        self.assertEqual([s for s, _ in self.trace], ["produce", "review", "revise"])

    def test_quorum(self):
        self.fail.add(("proposal", "gemini"))
        r = self.execute()
        # Parallel proposals: both launch before the dropout is known.
        self.assertEqual(r["calls"], 2)
        self.assertIn("proposal:quorum_lost", r["incomplete"])

    def test_survive(self):
        self.fail.add(("chair", "zai"))
        r = self.execute(participants=list(m.PORTS), produce=False, call_limit=12)
        self.assertEqual(r["status"], "partial")
        self.assertIn("chair/zai:TimeoutError", r["incomplete"])
        self.assertTrue((self.folder/"brief.json").exists())

    def test_missing_reviewer(self):
        self.fail.add(("review", "zai"))
        r = self.execute(mode="review", participants=["gemini","zai","nim"])
        self.assertEqual(r["status"], "partial")
        self.assertEqual(r["artifact"], "final.txt")

    def test_approval(self):
        r = self.execute(approved=["proposal","evaluate","chair"])
        self.assertIn("produce:approval_required", r["incomplete"])
        self.assertEqual(r["calls"], 5)

    def test_scope(self):
        self.brief = "OUT_OF_SCOPE"
        self.assertIn("chair:scope_approval_required", self.execute()["incomplete"])

    def test_invalid(self):
        self.brief = "{}"
        self.assertIn("chair:invalid_brief", self.execute()["incomplete"])

    def test_limit(self):
        self.assertEqual(self.execute(call_limit=2)["calls"], 2)

    def test_time(self):
        self.assertEqual(self.execute(seconds=0)["calls"], 0)

    def test_search(self):
        self.execute(queries=["a","b","c"], search_port=1234)
        self.assertEqual(self.queries, ["a","b"])

    def test_text(self):
        self.execute(queries=["a"], tools="text", search_port=1234)
        self.assertFalse(self.queries)

    def test_denied(self):
        self.assertEqual(self.execute(public=False)["calls"], 0)
        self.assertEqual(m.profile("gemini")["permissions"],
                         [dict(action="*", resource="*", effect="deny")])

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            self.execute(participants=["gemini","gemini"])

    def test_driver_timeout(self):
        (self.folder/"prompt.txt").write_text("test")
        config = m.profile("gemini")
        with patch.object(m, "ROOT", self.folder.resolve()):
            (self.folder/"driver.py").write_text("import time; time.sleep(5)")
            with self.assertRaises(m.subprocess.TimeoutExpired):
                m.drive(self.folder.resolve(), config, .1)

    def test_text_final_check(self):
        cmd = [m.sys.executable, "-c", "print(open('draft.txt').read())"]
        r = self.execute(mode="review", check=cmd, approved=["produce","check","review","revise"])
        self.assertEqual(r["final_check"]["status"], "passed")
        self.assertIn("produce", (self.folder / "check.log").read_text())
        self.assertIn("revise", (self.folder / "final/check.log").read_text())

    def test_evaluation_timeout_quorum(self):
        self.fail.add(("evaluate", "zai"))
        r = self.execute(call_seconds={"default": 90, "evaluate": 10})
        self.assertEqual(r["incomplete"], ["evaluate/zai:TimeoutError", "evaluate:quorum_lost"])
        self.assertEqual(r["calls"], 4)

    def test_chair_fallback_summary(self):
        self.errors["chair", "zai"] = m.subprocess.TimeoutExpired("fake", 120)
        self.execute(participants=list(m.PORTS), produce=False, evaluate=False)
        r = json.loads((self.folder/"summary.json").read_text())
        self.assertEqual((r["status"], r["chair"]), ("partial", "nim"))
        self.assertEqual(r["chair_fallback"], dict(previous="zai", reason="chair/zai:TimeoutExpired"))
        self.assertEqual(self.trace[-2:], [("chair", "zai"), ("chair", "nim")])

    def test_chair_only_one_retry(self):
        self.errors["chair", "zai"] = RuntimeError("fake")
        self.fail.add(("chair", "nim"))
        r = self.execute(participants=list(m.PORTS), evaluate=False, call_limit=15)
        self.assertEqual((r["status"], r["calls"]), ("stopped", 6))
        self.assertEqual(r["incomplete"][-1], "chair:no_result")
        self.assertFalse((self.folder/"brief.json").exists())

    def test_author_as_last_chair(self):
        self.fail.add(("chair", "zai"))
        r = self.execute(produce=False)
        self.assertEqual((r["status"], r["chair"]), ("partial", "gemini"))

    def test_chair_already_unavailable(self):
        self.fail.add(("proposal", "zai"))
        r = self.execute(participants=list(m.PORTS), produce=False, evaluate=False)
        self.assertEqual((r["chair"], r["calls"]), ("nim", 5))
        self.assertEqual(r["chair_fallback"]["reason"], "chair/zai:unavailable")

    def test_chair_limit(self):
        self.fail.add(("chair", "zai"))
        r = self.execute(call_limit=5)
        self.assertEqual(r["incomplete"][-1], "chair/gemini:call_limit")
        self.assertEqual(r["chair"], "zai")

    def test_review_check_only(self):
        self.fail.add(("review", "zai"))
        self.errors["review", "nim"] = m.subprocess.TimeoutExpired("fake", 180)
        cmd = [m.sys.executable, "-c", "raise SystemExit(int('produce' in open('draft.txt').read()))"]
        r = self.execute(mode="review", participants=["gemini","zai","nim"],
                         check=cmd, approved=["produce","check","review","revise"])
        self.assertEqual((r["status"], r["artifact"]), ("partial", "final.txt"))
        self.assertEqual(r["incomplete"], ["review/zai:TimeoutError", "review/nim:TimeoutExpired",
                                           "review:all_timed_out"])
        self.assertEqual((r["check"]["exit_code"], r["final_check"]["exit_code"]), (1, 0))
        prompt = next(self.folder.glob("*revise*/prompt.txt")).read_text()
        self.assertIn("レビュー未完了", prompt)
        self.assertIn("failed", prompt)

    def test_no_review_no_check(self):
        self.fail.add(("review", "zai"))
        r = self.execute(mode="review")
        self.assertEqual((r["status"], r["calls"]), ("stopped", 2))
        self.assertIn("review:quorum_lost", r["incomplete"])

    def test_missing_check_no_review(self):
        self.fail.add(("review", "zai"))
        r = self.execute(mode="review", check=["./missing"], approved=["produce","check","review","revise"])
        self.assertEqual((r["status"], r["calls"]), ("stopped", 2))

    def test_review_driver_failure(self):
        self.errors["review", "zai"] = RuntimeError()
        r = self.execute(mode="review", check=[m.sys.executable, "-c", "pass"],
                         approved=["produce","check","review","revise"])
        self.assertEqual((r["status"], r["calls"]), ("stopped", 2))

    def test_author_dropout_with_two_survivors(self):
        self.fail.update({("proposal", "nim"), ("proposal", "zai")})
        self.execute(participants=list(m.PORTS), author="nim", chair="typhoon",
                     evaluate=False, call_limit=8)
        r = json.loads((self.folder/"summary.json").read_text())
        self.assertEqual((r["status"], r["calls"], r["artifact"]), ("partial", 8, "final.txt"))
        self.assertEqual(r["author"], "typhoon")
        self.assertEqual(r["author_fallback"], dict(previous="nim", replacement="typhoon",
                                                   stage="produce", reason="nim:unavailable"))
        self.assertEqual(self.trace[-3:], [("produce", "typhoon"), ("review", "gemini"),
                                           ("revise", "typhoon")])
        self.assertNotIn("非要約本文", m.dump(r))

    def test_author_uses_acting_chair(self):
        self.fail.update({("evaluate", "gemini"), ("chair", "zai")})
        r = self.execute(participants=list(m.PORTS), call_limit=15)
        self.assertEqual((r["chair"], r["author"]), ("nim", "nim"))
        self.assertEqual(self.trace[-1], ("revise", "nim"))
        self.assertNotIn(("review", "nim"), self.trace)

    def test_replacement_failure_stops(self):
        self.fail.update({("proposal", "nim"), ("produce", "zai")})
        r = self.execute(participants=list(m.PORTS), author="nim", evaluate=False)
        self.assertEqual(r["status"], "stopped")
        self.assertEqual([p for s, p in self.trace if s == "produce"], ["zai"])

    def test_replacement_cannot_self_review(self):
        self.fail.add(("proposal", "nim"))
        r = self.execute(participants=list(m.PORTS), author="nim", evaluate=False,
                         reviewers=["zai"])
        self.assertEqual(r["incomplete"][-1], "review:no_result")
        self.assertEqual(self.trace[-1], ("produce", "zai"))

    def test_stage_defaults(self):
        r = self.execute()
        self.assertEqual(r["chair"], "zai")
        self.assertNotIn("chair_fallback", r)
        self.assertNotIn("author_fallback", r)
        self.assertEqual({s:t for (s,p),t in self.times.items()},
                         dict(proposal=180, evaluate=180, chair=120, review=180, produce=420, revise=420))

    def test_scalar_limit(self):
        self.execute(call_seconds=37)
        self.assertEqual(set(self.times.values()), {37})

    def test_mapping_limit(self):
        self.execute(call_seconds={"default": 42, "chair": 11})
        self.assertEqual(self.times.pop(("chair", "zai")), 11)
        self.assertEqual(set(self.times.values()), {42})

    def test_produce_timeout_retry(self):
        self.errors["produce", "gemini"] = m.subprocess.TimeoutExpired("fake", 420)
        self.execute(participants=list(m.PORTS), chair="typhoon", evaluate=False)
        r = json.loads((self.folder / "summary.json").read_text())
        self.assertEqual((r["status"], r["calls"]), ("partial", 10))
        self.assertEqual(r["author_fallback"], dict(previous="gemini", replacement="typhoon",
                                                   stage="produce", reason="produce/gemini:TimeoutExpired"))
        self.assertEqual(r["author_retry"], dict(stage="produce", author="typhoon", status="completed"))
        self.assertEqual(self.times["produce", "typhoon"], 420)
        self.assertNotIn(("review", "typhoon"), self.trace)
        self.assertEqual(self.trace[-1], ("revise", "typhoon"))
        self.assertNotIn("非要約本文", m.dump(r))

    def test_revise_retry_last_participant(self):
        self.errors["revise", "gemini"] = RuntimeError("private detail")
        r = self.execute(mode="review")
        self.assertEqual((r["status"], r["artifact"]), ("partial", "final.txt"))
        self.assertEqual(self.trace[-2:], [("revise", "gemini"), ("revise", "zai")])
        self.assertEqual(r["author_retry"], dict(stage="revise", author="zai", status="completed"))
        self.assertNotIn("private detail", m.dump(r))
        prompts = [p.read_text() for p in self.folder.glob("*-revise-*/prompt.txt")]
        self.assertEqual(prompts[0], prompts[1])

    def test_retry_failure_no_third_author(self):
        self.fail.update({("produce", "gemini"), ("produce", "typhoon")})
        r = self.execute(mode="review", participants=list(m.PORTS), chair="typhoon")
        self.assertEqual(self.trace, [("produce", "gemini"), ("produce", "typhoon")])
        self.assertEqual((r["status"], r["author_retry"]["status"]), ("stopped", "failed"))
        self.assertNotIn("artifact", r)

    def test_retry_shared_between_stages(self):
        self.fail.update({("produce", "gemini"), ("revise", "zai")})
        r = self.execute(mode="review", participants=list(m.PORTS))
        self.assertEqual((r["status"], r["artifact"]), ("stopped", "draft.txt"))
        self.assertEqual(r["author_retry"]["stage"], "produce")
        self.assertEqual([p for s,p in self.trace if s == "revise"], ["zai"])

    def test_retry_call_limit(self):
        self.fail.add(("produce", "gemini"))
        r = self.execute(mode="review", call_limit=1)
        self.assertEqual(self.trace, [("produce", "gemini")])
        self.assertEqual(r["author_retry"]["status"], "blocked")
        self.assertEqual(r["incomplete"][-1], "produce/zai:call_limit")

    def test_retry_when_author_is_chair(self):
        self.fail.add(("produce", "gemini"))
        r = self.execute(chair="gemini", review=False)
        self.assertEqual((r["status"], r["author"], r["artifact"]), ("partial", "zai", "draft.txt"))
        self.assertEqual(self.trace[-1], ("produce", "zai"))

    def test_no_survivors(self):
        self.fail.update({("produce", "gemini"), ("produce", "zai")})
        r = self.execute(mode="review")
        self.assertEqual((r["status"], r["calls"]), ("stopped", 2))
        self.assertEqual(r["author_retry"]["status"], "failed")

    def test_retry_cannot_expand_reviewer_list(self):
        self.fail.add(("produce", "gemini"))
        r = self.execute(mode="review", participants=list(m.PORTS), reviewers=["zai"])
        self.assertEqual((r["status"], r["artifact"]), ("stopped", "draft.txt"))
        self.assertEqual(self.trace, [("produce", "gemini"), ("produce", "zai")])
        self.assertEqual(r["incomplete"][-1], "review:no_result")

    def test_retry_respects_deadline(self):
        self.fail.add(("produce", "gemini"))
        with patch.object(m.time, "monotonic", side_effect=[0, 1, 11]):
            r = self.execute(mode="review", seconds=10)
        self.assertEqual(self.trace, [("produce", "gemini")])
        self.assertEqual(r["author_retry"]["status"], "blocked")
        self.assertEqual(r["incomplete"][-1], "produce/zai:deadline")
