import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from eval_scout.types import EvalSpec, Label, Trace
from eval_scout.validate import validate


DETECTOR = '''
def detects(trace):
    return bool(trace.get("output", {}).get("bad"))
'''


class ValidateTest(unittest.TestCase):
    def test_tpr_tnr_and_small_n_flag(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            (repo / "detect.py").write_text(DETECTOR, encoding="utf-8")
            traces = [
                Trace(id="t1", site_id="s", input={}, output={"bad": True}, meta={}),
                Trace(id="t2", site_id="s", input={}, output={"bad": False}, meta={}),
                Trace(id="t3", site_id="s", input={}, output={"bad": True}, meta={}),
                Trace(id="t4", site_id="s", input={}, output={"bad": False}, meta={}),
            ]
            labels = [
                Label("t1", False, "", ["x"], "holdout", "riley"),
                Label("t2", True, "", [], "holdout", "riley"),
                Label("t3", False, "", ["x"], "dev", "riley"),
                Label("t4", True, "", [], "dev", "riley"),
            ]
            spec = EvalSpec(
                id="bad_assert",
                failure_mode_id="x",
                kind="code_assert",
                horizon="regression",
                assert_code="detect.py:detects",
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


if __name__ == "__main__":
    unittest.main()
