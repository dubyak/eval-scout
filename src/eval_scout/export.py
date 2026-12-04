"""Export EvalSpecs to runnable pytest tests and Promptfoo config."""

from __future__ import annotations

import json
import re
from pathlib import Path

from eval_scout.types import EvalSpec, JudgeValidation, Label, Trace
from eval_scout.validate import failure_present_for_mode


def _safe_ident(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", text).strip("_")
    return cleaned or "eval_case"


def _yaml_scalar(value: str) -> str:
    return json.dumps(value, ensure_ascii=True)


def export_pytest(
    specs: list[EvalSpec],
    validations: list[JudgeValidation],
    traces: list[Trace],
    labels: list[Label],
    out_dir: str | Path,
) -> Path:
    """Write a runnable test_eval_scout.py (works with both pytest and unittest)."""
    dest_dir = Path(out_dir).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / "test_eval_scout.py"

    val_by_id = {v.eval_id: v for v in validations}
    traces_by_id = {t.id: t for t in traces}
    multi_mode = len({s.failure_mode_id for s in specs}) > 1 or len({t for l in labels for t in l.tags}) > 1

    lines = [
        '"""Exported by Eval Scout. Run with `pytest` or `python3 -m unittest`."""',
        "",
        "from __future__ import annotations",
        "",
        "import importlib.util",
        "import os",
        "import unittest",
        "from pathlib import Path",
        "",
        "REPO_ROOT = Path(__file__).resolve().parents[1]",
        "",
        "",
        "def _load_detector(assert_code: str):",
        '    rel, fn_name = assert_code.rsplit(":", 1)',
        "    path = Path(rel)",
        "    if not path.is_absolute():",
        "        path = REPO_ROOT / rel",
        '    spec = importlib.util.spec_from_file_location("exported_detector", path)',
        "    module = importlib.util.module_from_spec(spec)",
        "    spec.loader.exec_module(module)",
        "    return getattr(module, fn_name)",
        "",
        "",
        "class ExportedEvalScoutTests(unittest.TestCase):",
    ]

    if not specs:
        lines.append("    def test_placeholder_no_specs(self):")
        lines.append("        self.assertTrue(True)")
    else:
        for spec in specs:
            val = val_by_id.get(spec.id)
            validated = bool(val and val.passes_bar)
            fn_name = f"test_{_safe_ident(spec.id)}"
            if not validated:
                lines.append("    # NOT VALIDATED: judge or detector has not cleared the holdout TPR/TNR bar.")
            if spec.kind == "code_assert" and spec.assert_code:
                # Prefer dev labels so holdout stays strictly reserved for `eval_scout validate`
                dev_labels = [l for l in labels if l.split == "dev"]
                source_labels = dev_labels if dev_labels else labels
                case_set = set(spec.cases) if spec.cases else set(traces_by_id)
                cases_data = []
                for label in source_labels:
                    if label.trace_id not in case_set or label.trace_id not in traces_by_id:
                        continue
                    tr = traces_by_id[label.trace_id]
                    expected = failure_present_for_mode(label, spec.failure_mode_id, multi_mode)
                    cases_data.append(
                        (
                            tr.id,
                            {
                                "id": tr.id,
                                "site_id": tr.site_id,
                                "input": tr.input,
                                "output": tr.output,
                                "meta": tr.meta,
                            },
                            expected,
                        )
                    )
                lines.append(f"    def {fn_name}(self):")
                lines.append(f'        """Failure mode: {spec.failure_mode_id} ({spec.horizon})."""')
                lines.append(f"        detect = _load_detector({spec.assert_code!r})")
                if not cases_data:
                    lines.append("        self.assertTrue(callable(detect))")
                else:
                    lines.append(f"        cases = {cases_data!r}")
                    lines.append("        for trace_id, trace_payload, expected_failure in cases:")
                    lines.append("            with self.subTest(trace_id=trace_id):")
                    lines.append("                self.assertEqual(bool(detect(trace_payload)), expected_failure)")
                lines.append("")
            else:
                lines.append(
                    '    @unittest.skipUnless(os.environ.get("EVAL_SCOUT_RUN_JUDGES") == "1", '
                    '"Set EVAL_SCOUT_RUN_JUDGES=1 to execute LLM judges.")'
                )
                lines.append(f"    def {fn_name}(self):")
                lines.append(f'        """LLM judge for failure mode: {spec.failure_mode_id} ({spec.horizon})."""')
                lines.append("        from eval_scout.llm import resolve_llm")
                lines.append("        from eval_scout.validate import _run_llm_judge")
                lines.append('        llm = resolve_llm(os.environ.get("EVAL_SCOUT_LLM", "auto"))')
                lines.append(f"        judge_prompt = {spec.judge_prompt!r}")
                sample_trace = next((traces_by_id[tid] for tid in spec.cases if tid in traces_by_id), None)
                sample_payload = (
                    {
                        "id": sample_trace.id,
                        "site_id": sample_trace.site_id,
                        "input": sample_trace.input,
                        "output": sample_trace.output,
                        "meta": sample_trace.meta,
                    }
                    if sample_trace
                    else {"id": "sample", "input": {}, "output": {}, "meta": {}}
                )
                lines.append(f"        verdict = _run_llm_judge(judge_prompt, {sample_payload!r}, llm)")
                lines.append("        self.assertIsInstance(verdict, bool)")
                lines.append("")

    lines.extend(['if __name__ == "__main__":', "    unittest.main()", ""])
    target.write_text("\n".join(lines), encoding="utf-8")
    return target


def export_promptfoo(
    specs: list[EvalSpec],
    validations: list[JudgeValidation],
    traces: list[Trace],
    out_dir: str | Path,
) -> Path:
    """Write a valid promptfooconfig.yaml with # NOT VALIDATED markers on uncalibrated judges."""
    dest_dir = Path(out_dir).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / "promptfooconfig.yaml"

    val_by_id = {v.eval_id: v for v in validations}
    traces_by_id = {t.id: t for t in traces}

    lines = [
        "# Generated by Eval Scout",
        'description: "Eval Scout exported suite"',
        "prompts:",
        '  - "{{input}}"',
        "providers:",
        "  - echo",
        "tests:",
    ]

    if not specs:
        lines.append("  []")
    else:
        for spec in specs:
            val = val_by_id.get(spec.id)
            validated = bool(val and val.passes_bar)
            sample_ids = [tid for tid in spec.cases if tid in traces_by_id][:4]
            if not sample_ids and traces:
                sample_ids = [traces[0].id]

            for tid in sample_ids or ["sample"]:
                tr = traces_by_id.get(tid)
                inp = json.dumps(tr.input, ensure_ascii=True) if tr else "{}"
                lines.append(f"  - description: {_yaml_scalar(f'{spec.id} ({spec.failure_mode_id}) - {tid}')}")
                lines.append("    vars:")
                lines.append(f"      input: {_yaml_scalar(inp)}")
                lines.append("    assert:")
                if not validated:
                    lines.append("      # NOT VALIDATED: below holdout TPR/TNR bar or sample too small")
                if spec.kind == "code_assert" and spec.assert_code:
                    rel_path = spec.assert_code.split(":", 1)[0]
                    lines.append("      - type: python")
                    lines.append(f"        value: {_yaml_scalar(f'file://{rel_path}')}")
                else:
                    rubric = (spec.judge_prompt or f"Fail if {spec.failure_mode_id} is present.").replace("\n", " ")
                    lines.append("      - type: llm-rubric")
                    lines.append(f"        value: {_yaml_scalar(rubric)}")

    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def export_all(
    specs: list[EvalSpec],
    validations: list[JudgeValidation],
    traces: list[Trace],
    labels: list[Label],
    targets: list[str],
    out_dir: str | Path,
) -> list[Path]:
    written: list[Path] = []
    for raw in targets:
        name = raw.strip().lower()
        if not name:
            continue
        if name == "pytest":
            written.append(export_pytest(specs, validations, traces, labels, out_dir))
        elif name == "promptfoo":
            written.append(export_promptfoo(specs, validations, traces, out_dir))
        else:
            raise ValueError(f"Unsupported export target: {raw} (supported: pytest, promptfoo)")
    return written
