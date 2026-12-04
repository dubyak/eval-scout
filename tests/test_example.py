import subprocess
import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import run_case_study  # type: ignore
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

    def test_case_study_pipeline_and_exported_tests(self):
        code = run_case_study.main([])
        self.assertEqual(code, 0)
        cs_dir = ROOT / "case-studies" / "openai-cs-agents-demo"
        ws = Workspace(cs_dir)
        results = ws.load("judge_validation.json", JudgeValidation)
        ghost = next(r for r in results if r.eval_id == "ghost_baggage_handoff_assert")
        self.assertEqual(ghost.disagreements, ["cs44 (FN)"])
        self.assertFalse(ghost.passes_bar)
        self.assertTrue(ws.path("EVALS.md").exists())
        self.assertTrue(ws.path("report.html").exists())
        exported_test = cs_dir / "evals" / "test_eval_scout.py"
        exported_pf = cs_dir / "evals" / "promptfooconfig.yaml"
        self.assertTrue(exported_test.exists())
        self.assertTrue(exported_pf.exists())
        self.assertIn("# NOT VALIDATED", exported_test.read_text(encoding="utf-8"))
        self.assertIn("# NOT VALIDATED", exported_pf.read_text(encoding="utf-8"))

        proc = subprocess.run(
            [sys.executable, "-m", "unittest", str(exported_test)],
            cwd=str(cs_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)

        # Deterministic second run
        report1 = ws.path("EVALS.md").read_text(encoding="utf-8")
        self.assertEqual(run_case_study.main([]), 0)
        self.assertEqual(report1, ws.path("EVALS.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
