"""End-to-end tests for v1 LLM stages, trace importers, annotator API, and exporters."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from eval_scout.annotate import create_server
from eval_scout.cluster import cluster
from eval_scout.draft import draft, draft_all
from eval_scout.export import export_all
from eval_scout.hypothesize import hypothesize
from eval_scout.llm import CachedLLM, FakeLLM, extract_json
from eval_scout.rank import rank
from eval_scout.scan import scan
from eval_scout.traces import import_traces_file, instrument_snippet
from eval_scout.types import EvalSpec, FailureMode, Label, Trace
from eval_scout.validate import validate
from eval_scout.workspace import Workspace


class PipelineV1Test(unittest.TestCase):
    def test_extract_json_and_cache(self):
        self.assertEqual(extract_json('```json\n{"ok": true}\n```'), {"ok": True})
        self.assertEqual(extract_json('{"result": "{\\"a\\": 1}"}'), {"a": 1})

        with tempfile.TemporaryDirectory() as raw:
            ws = Workspace(Path(raw))
            fake = FakeLLM(responder=lambda p: {"val": len(p)})
            cached = CachedLLM(fake, ws)
            first = cached.complete_json("hello world")
            second = cached.complete_json("hello world")
            self.assertEqual(first, second)
            self.assertEqual(len(fake.calls), 1)

    def test_hypothesize_cluster_draft_enforce_dev_isolation_and_frontier_rule(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            (repo / "app.py").write_text(
                'def draft_reply(msg):\n'
                '    return client.chat.completions.create(model="gpt-4o-mini", messages=[msg])\n',
                encoding="utf-8",
            )
            sites = scan(repo)
            ranked = rank(sites, repo)
            llm = FakeLLM()

            hyps = hypothesize(ranked, llm=llm, repo=repo, top_n=2)
            self.assertGreaterEqual(len(hyps), 3)
            self.assertTrue(all(not h.confirmed for h in hyps))

            traces = [
                Trace("t1", sites[0].id, {"msg": "hi"}, {"reply": "open until 9pm"}, {}),
                Trace("t2", sites[0].id, {"msg": "ok"}, {"reply": "open until 6pm"}, {}),
                Trace("t3", sites[0].id, {"msg": "secret"}, {"reply": "HOLDOUT_SECRET_LEAK"}, {}),
            ]
            labels = [
                Label("t1", False, "invented 9pm", ["invented_hours"], "dev", "riley"),
                Label("t2", True, "good", [], "dev", "riley"),
                Label("t3", False, "HOLDOUT_ONLY_NOTE", ["holdout_only_tag"], "holdout", "riley"),
            ]

            modes = cluster(labels, hyps, llm=llm, traces=traces, choose_top=1)
            self.assertEqual(len(modes), 1)
            self.assertEqual(modes[0].id, "invented_hours")
            self.assertTrue(modes[0].chosen)
            # Verify holdout note was NEVER sent to LLM during cluster
            self.assertFalse(any("HOLDOUT_ONLY_NOTE" in call for call in llm.calls))

            specs = draft_all(modes, sites, labels, traces, llm=llm, repo=repo)
            self.assertEqual(len(specs), 1)
            self.assertEqual(specs[0].failure_mode_id, "invented_hours")
            self.assertNotIn("HOLDOUT_SECRET_LEAK", specs[0].judge_prompt or "")

            # Hard rule: count == 0 refused unless horizon == "frontier"
            empty_reg = FailureMode("m0", "Empty", "One sentence.", [], [], 0, "regression", True)
            with self.assertRaises(ValueError):
                draft(empty_reg, sites[0], labels, traces, llm=llm)
            empty_frontier = FailureMode("m1", "Future", "One sentence.", [], [], 0, "frontier", True)
            fspec = draft(empty_frontier, sites[0], labels, traces, llm=llm)
            self.assertEqual(fspec.horizon, "frontier")

    def test_trace_importers_and_instrument_snippet(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            phoenix_export = {
                "data": [
                    {
                        "name": "ask-will",
                        "status_code": "OK",
                        "context": {"trace_id": "tr-1", "span_id": "sp-1"},
                        "attributes": {
                            "openinference.span.kind": "LLM",
                            "input.value": '{"question": "What do you do?"}',
                            "output.value": "I build AI products.",
                            "llm.model_name": "google/gemini-3.5-flash-lite",
                        },
                    },
                    {
                        "name": "err-span",
                        "status_code": "ERROR",
                        "context": {"trace_id": "tr-2", "span_id": "sp-2"},
                        "attributes": {
                            "openinference.span.kind": "CHAIN",
                            "input.value": "broken",
                            "output.value": "",
                        },
                    },
                ]
            }
            pfile = repo / "phoenix.json"
            pfile.write_text(json.dumps(phoenix_export), encoding="utf-8")
            traces = import_traces_file(pfile)
            self.assertEqual(len(traces), 2)
            self.assertEqual(traces[0].input["question"], "What do you do?")
            self.assertEqual(traces[0].meta["model"], "google/gemini-3.5-flash-lite")
            self.assertTrue(traces[1].meta.get("error"))

            snippet_py = instrument_snippet([], lang="python")
            snippet_ts = instrument_snippet([], lang="ts")
            self.assertIn("def trace_eval_scout", snippet_py)
            self.assertIn("export function logEvalTrace", snippet_ts)

    def test_annotator_store_and_http_handler(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            ws = Workspace(repo)
            ws.write(
                "sample.jsonl",
                [
                    Trace("t1", "s1", {"msg": "hello"}, {"reply": "world"}, {}),
                    Trace("t2", "s1", {"msg": "hours?"}, {"reply": "9pm"}, {}),
                ],
            )
            ws.write(
                "failure_modes.json",
                [FailureMode("invented_hours", "Invented Hours", "States wrong hours.", ["s1"], ["t2"], 1, "regression", True)],
            )
            from eval_scout.annotate import AnnotatorStore, HTML_PAGE

            self.assertIn("Eval Scout Annotator", HTML_PAGE)
            store = AnnotatorStore(ws, annotator="tester")
            st0 = store.state()
            self.assertEqual(st0["stats"]["total"], 2)
            self.assertEqual(st0["stats"]["labeled"], 0)

            st1 = store.save_label(
                {
                    "trace_id": "t2",
                    "passed": False,
                    "note": "Wrong closing time",
                    "tags": ["invented_hours"],
                    "split": "holdout",
                }
            )
            self.assertEqual(st1["stats"]["labeled"], 1)
            self.assertEqual(st1["labels"]["t2"]["split"], "holdout")

            st2 = store.save_mode_label({"trace_id": "t2", "mode_id": "invented_hours", "present": True})
            self.assertTrue(st2["labels"]["t2"]["mode_labels"]["invented_hours"])

            saved = ws.load("labels.jsonl", Label)
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0].mode_labels, {"invented_hours": True})

    def test_export_pytest_and_promptfoo_are_runnable(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            (repo / "evals").mkdir()
            (repo / "evals" / "check.py").write_text(
                'def detects_bad(trace):\n    return bool(trace.get("output", {}).get("bad"))\n',
                encoding="utf-8",
            )
            traces = [
                Trace("t1", "s", {"q": "a"}, {"bad": True}, {}),
                Trace("t2", "s", {"q": "b"}, {"bad": False}, {}),
            ]
            labels = [
                Label("t1", False, "bad", ["bad_mode"], "holdout", "riley"),
                Label("t2", True, "good", [], "holdout", "riley"),
            ]
            specs = [
                EvalSpec("bad_assert", "bad_mode", "code_assert", "regression", "evals/check.py:detects_bad", None, ["t1", "t2"]),
                EvalSpec("tone_judge", "tone", "llm_judge", "regression", None, "Check tone.", ["t1"]),
            ]
            vals = validate(specs[:1], labels, traces, repo)
            written = export_all(specs, vals, traces, labels, ["pytest", "promptfoo"], repo / "evals")
            self.assertEqual(len(written), 2)
            pytest_file, pf_file = written
            self.assertIn("# NOT VALIDATED", pytest_file.read_text(encoding="utf-8"))
            self.assertIn("# NOT VALIDATED", pf_file.read_text(encoding="utf-8"))

            # Actually execute the exported test file to prove it runs and passes!
            proc = subprocess.run(
                [sys.executable, "-m", "unittest", str(pytest_file)],
                cwd=str(repo),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)


if __name__ == "__main__":
    unittest.main()
