import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from eval_scout.llm import FakeLLM
from eval_scout.types import EvalSpec, Label, Trace
from eval_scout.validate import validate


DETECTOR = '''
def detects_a(trace):
    return bool(trace.get("output", {}).get("bad_a"))

def detects_b(trace):
    return bool(trace.get("output", {}).get("bad_b"))
'''


class ValidateTest(unittest.TestCase):
    def test_tpr_tnr_and_small_n_flag(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            (repo / "detect.py").write_text(DETECTOR, encoding="utf-8")
            traces = [
                Trace(id="t1", site_id="s", input={}, output={"bad_a": True}, meta={}),
                Trace(id="t2", site_id="s", input={}, output={"bad_a": False}, meta={}),
                Trace(id="t3", site_id="s", input={}, output={"bad_a": True}, meta={}),
                Trace(id="t4", site_id="s", input={}, output={"bad_a": False}, meta={}),
            ]
            labels = [
                Label("t1", False, "", ["mode_a"], "holdout", "riley"),
                Label("t2", True, "", [], "holdout", "riley"),
                Label("t3", False, "", ["mode_a"], "dev", "riley"),
                Label("t4", True, "", [], "dev", "riley"),
            ]
            spec = EvalSpec(
                id="bad_a_assert",
                failure_mode_id="mode_a",
                kind="code_assert",
                horizon="regression",
                assert_code="detect.py:detects_a",
                judge_prompt=None,
                cases=["t1", "t2", "t3", "t4"],
            )
            results = validate([spec], labels, traces, repo)
            self.assertEqual(len(results), 1)
            result = results[0]
            self.assertEqual(result.n, 2)
            self.assertEqual(result.tpr, 1.0)
            self.assertEqual(result.tnr, 1.0)
            self.assertTrue(result.below_n)
            self.assertFalse(result.passes_bar)
            self.assertIn("too small", result.note.lower())
            self.assertEqual(result.disagreements, [])

    def test_multi_mode_holdout_does_not_cross_contaminate(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            (repo / "detect.py").write_text(DETECTOR, encoding="utf-8")
            traces = [
                Trace(id="t1", site_id="s", input={}, output={"bad_a": True, "bad_b": False}, meta={}),
                Trace(id="t2", site_id="s", input={}, output={"bad_a": False, "bad_b": True}, meta={}),
                Trace(id="t3", site_id="s", input={}, output={"bad_a": False, "bad_b": False}, meta={}),
            ]
            # Notice: all 3 traces are in holdout and cases=[] evaluates ALL holdout traces.
            # t2 failed for mode_b, NOT mode_a. detects_a must NOT be penalized as FN on t2!
            labels = [
                Label("t1", False, "A broke", ["mode_a"], "holdout", "riley"),
                Label("t2", False, "B broke", ["mode_b"], "holdout", "riley"),
                Label("t3", True, "All good", [], "holdout", "riley"),
            ]
            specs = [
                EvalSpec("a_assert", "mode_a", "code_assert", "regression", "detect.py:detects_a", None, []),
                EvalSpec("b_assert", "mode_b", "code_assert", "regression", "detect.py:detects_b", None, []),
            ]
            results = validate(specs, labels, traces, repo, min_class_n=1)
            self.assertEqual(len(results), 2)
            for res in results:
                self.assertEqual(res.tpr, 1.0)
                self.assertEqual(res.tnr, 1.0)
                self.assertTrue(res.passes_bar)
                self.assertEqual(res.disagreements, [])

    def test_llm_judge_validation_and_disagreements(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            traces = [
                Trace(id="t1", site_id="s", input={"q": "hours"}, output={"reply": "open until 9pm"}, meta={}),
                Trace(id="t2", site_id="s", input={"q": "hours"}, output={"reply": "open until 6pm"}, meta={}),
                Trace(id="t3", site_id="s", input={"q": "hours"}, output={"reply": "open until 6pm"}, meta={}),
            ]
            labels = [
                Label("t1", False, "invented", ["invented_hours"], "holdout", "riley", {"invented_hours": True}),
                Label("t2", True, "ok", [], "holdout", "riley", {"invented_hours": False}),
                # Deliberate FN: FakeLLM says False for 6pm, but label says True
                Label("t3", False, "subtle", ["invented_hours"], "holdout", "riley", {"invented_hours": True}),
            ]
            spec = EvalSpec(
                id="invented_hours_judge",
                failure_mode_id="invented_hours",
                kind="llm_judge",
                horizon="regression",
                assert_code=None,
                judge_prompt="Check for invented closing hours.",
                cases=[],
            )
            results = validate([spec], labels, traces, repo, min_class_n=1, llm=FakeLLM(), max_workers=2)
            self.assertEqual(len(results), 1)
            res = results[0]
            self.assertEqual(res.n_positive, 2)
            self.assertEqual(res.n_negative, 1)
            self.assertAlmostEqual(res.tpr, 0.5)
            self.assertAlmostEqual(res.tnr, 1.0)
            self.assertFalse(res.passes_bar)
            self.assertEqual(res.disagreements, ["t3 (FN)"])


if __name__ == "__main__":
    unittest.main()
