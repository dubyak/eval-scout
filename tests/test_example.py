import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import run_example  # type: ignore
from eval_scout.types import JudgeValidation
from eval_scout.workspace import Workspace


class ExampleTest(unittest.TestCase):
    def test_example_pipeline(self):
        code = run_example.main()
        self.assertEqual(code, 0)
        example = ROOT / "examples" / "pineton-parks"
        ws = Workspace(example)
        sites = ws.load("sites.json", __import__("eval_scout.types", fromlist=["AISite"]).AISite)
        ranked = ws.load("ranked.json", __import__("eval_scout.types", fromlist=["RankedSite"]).RankedSite)
        self.assertGreaterEqual(len(sites), 3)
        llm = [item for item in ranked if item.site.kind == "llm_call"]
        self.assertTrue(llm)
        self.assertEqual(llm[0].site.loc.symbol, "draft_reply")
        results = ws.load("judge_validation.json", JudgeValidation)
        invented = next(item for item in results if item.eval_id == "invented_hours_assert")
        self.assertIsInstance(invented.tpr, float)
        self.assertIsInstance(invented.tnr, float)
        report = ws.path("EVALS.md").read_text(encoding="utf-8")
        self.assertTrue("invented hours" in report.lower() or "invented_hours" in report)
        # Second run is deterministic
        code2 = run_example.main()
        self.assertEqual(code2, 0)
        report2 = ws.path("EVALS.md").read_text(encoding="utf-8")
        self.assertEqual(report, report2)


if __name__ == "__main__":
    unittest.main()
