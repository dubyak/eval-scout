---
name: eval-scout
description: Use when starting eval work on an AI or LLM project, or when asked to add evals, find LLM call sites, or write an LLM judge. Scans Python and TypeScript repos for AI sites, ranks blast radius, and requires a look at traces before writing evals.
---

# Eval Scout

Scan first. Rank the risky sites. Write failure hypotheses as guesses. Then look at real traces and label them. Only after that, write one eval per confirmed failure mode, check every judge against a held-out split, and export runnable tests.

Do not write evals from code review alone. Do not generate a generic helpfulness or coherence suite. Do not invent production traces.

## When to use this skill

Use it when the user wants to start evals on an LLM or agent project, find call sites, add an LLM judge, or "write some evals" for a prompt or tool.

## Required order

1. **Scan.** Run `scan` to find LLM calls, prompts, tools, parsers, and retrieval calls across Python and TypeScript/JavaScript.
2. **Rank.** Put user-facing, state-writing, parsed, unpinned-model, and untested sites first. Show the reason in plain words.
3. **Hypothesize.** List 3 to 5 concrete ways each top site could fail. Tag each as `code` (a rule can check it) or `judge` (needs a human-like read). Every hypothesis starts `confirmed: false` until a labeled dev trace supports it.
4. **Collect or import traces.** Prefer existing traces. Import JSONL or Arize Phoenix / OpenInference spans (from file or a local Phoenix server). If the app has no tracing yet, run `instrument` to print a copy-paste snippet without modifying app files. If traces are synthesized, set `meta.synthetic` to true and say so. Never call synthetic traces production data.
5. **Sample.** Draw a deterministic stratified sample across sites, over-sampling errors, retries, and long traces.
6. **Annotate.** Launch the local web annotator (`annotate`) so the user can triage traces with keyboard shortcuts (`p`/`f`, `1-6` tags, note, `j`/`k`). The annotator auto-saves to `.eval-scout/labels.jsonl` and assigns an 80/20 `dev`/`holdout` split at labeling time. Cap the ask at about 60 traces.
7. **Cluster (dev only).** Group failed **dev** trace notes into named failure modes. Never read holdout labels during clustering. Each definition is one binary sentence. Record counts. The user chooses which modes to eval. Do not bundle several failures into one mode.
8. **Holdout mode check.** Before validating multiple modes, use the annotator's **Holdout Mode Check** tab (`y`/`n` per chosen mode on holdout traces) so each eval has clean per-mode binary ground truth without cross-mode contamination.
9. **Draft (dev only).** One eval per chosen mode. Prefer a `code_assert` when a rule can decide. Otherwise write a binary `llm_judge` prompt grounded only in **dev** pass/fail examples. Refuse `count == 0` unless `horizon == "frontier"`, and label frontier evals explicitly.
10. **Validate (holdout only).** Run each detector or LLM judge on **holdout** labels only using per-mode ground truth. Report TPR, TNR, class counts, and disagreeing trace IDs. Default bar: TPR >= 0.8, TNR >= 0.8, and at least 20 examples per class. Never validate a judge on the labels used to write it.
11. **Export and report.** Export to runnable `pytest` tests and `promptfooconfig.yaml`, stamping `# NOT VALIDATED` on any eval below bar. Write `.eval-scout/EVALS.md` and `.eval-scout/report.html`.

## CLI commands

From the Eval Scout repository root, with zero external dependencies:

```sh
PYTHONPATH=src python3 -m eval_scout --repo PATH scan
PYTHONPATH=src python3 -m eval_scout --repo PATH rank
PYTHONPATH=src python3 -m eval_scout --repo PATH hypothesize --llm auto
PYTHONPATH=src python3 -m eval_scout --repo PATH instrument
PYTHONPATH=src python3 -m eval_scout --repo PATH import --file PATH/traces.jsonl
PYTHONPATH=src python3 -m eval_scout --repo PATH import --phoenix-url http://localhost:6006 --project default
PYTHONPATH=src python3 -m eval_scout --repo PATH sample --n 60 --seed 42
PYTHONPATH=src python3 -m eval_scout --repo PATH annotate
PYTHONPATH=src python3 -m eval_scout --repo PATH cluster --llm auto
PYTHONPATH=src python3 -m eval_scout --repo PATH draft --llm auto
PYTHONPATH=src python3 -m eval_scout --repo PATH validate --llm auto
PYTHONPATH=src python3 -m eval_scout --repo PATH export --to pytest,promptfoo
PYTHONPATH=src python3 -m eval_scout --repo PATH report
```

`PATH` is the target project. Artifacts land in `PATH/.eval-scout/`. LLM stages shell out to your local `codex` or `claude` CLI with prompt-hash disk caching under `.eval-scout/.cache/`, or use `--llm fake` for offline dry-runs.

## Hard rules

- Do not skip traces. If the user has no traces, import or record some, or label a clearly synthetic set, and stop at annotation until labels exist.
- Do not use helpfulness, coherence, or other generic quality scores as the eval.
- Hypotheses stay guesses until a dev trace confirms them.
- One failure mode per eval. Binary definitions only. No 1 to 5 scales.
- Never read holdout labels in `cluster` or `draft`. Never validate a judge on `dev` labels.
- No paid API keys required. Default LLM stages use local `codex` or `claude` CLI.
- `instrument` is print-only. Never mutate application files unless the user explicitly asks.

## Deferred for later

DeepEval export, Langfuse importer, GitHub Action PR comments, and tree-sitter AST scanning.
