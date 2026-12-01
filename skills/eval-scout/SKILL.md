---
name: eval-scout
description: Use when starting eval work on an AI or LLM project, or when asked to add evals, find LLM call sites, or write an LLM judge. Scans a repo for AI sites, ranks blast radius, and requires a look at traces before writing evals.
---

# Eval Scout

Scan first. Rank the risky sites. Write failure hypotheses as guesses. Then look at traces and labels. Only after that, write one eval per confirmed failure mode and check any judge against a held-out split.

Do not write evals from code review alone. Do not generate a generic helpfulness or coherence suite. Do not invent production traces.

## When to use this skill

Use it when the user wants to start evals on an LLM or agent project, find call sites, add an LLM judge, or "write some evals" for a prompt or tool.

## Required order

1. **Scan.** Find LLM calls, prompts, tools, parsers, and retrieval calls. If this repo's helpers are available, run them. If the target project is TypeScript, v1 helpers will not scan it. Search the repo for model SDK calls yourself, write a site list, and still follow the rest of this order.
2. **Rank.** Put user-facing, state-writing, parsed, and untested sites first. Show the reason in plain words.
3. **Hypothesize.** List 3 to 6 concrete ways each top site could fail. Tag each as `code` (a rule can check it) or `judge` (it needs a human-like read). Mark every hypothesis as a guess until a labeled trace confirms it.
4. **Collect traces.** Prefer existing traces. Plain JSONL is enough. Each trace needs `id`, `site_id` if known, `input`, `output`, and `meta`. If traces are synthesized, set `meta.synthetic` to true and say so. Do not call them production data. Aim for 50 to 100 traces later. A smaller labeled set is fine to start, and validation must flag a class with fewer than 20 examples.
5. **Sample.** Draw a stratified sample across sites. Over-sample errors, retries, and long traces when those flags exist. Use a fixed seed so the sample is reproducible.
6. **Annotate.** There is no web UI in v1. Help the user write a `labels.jsonl` file. Each row needs `trace_id`, `passed`, `note`, `tags`, `split` (`dev` or `holdout`), and `annotator`. Assign the split at labeling time, about 80/20. Cap the ask at about 60 traces. A pass/fail plus a short note is enough. Suggested tags may come from hypotheses, but the note should describe what actually happened.
7. **Cluster.** Group notes into named failure modes. Each definition is one binary sentence. Record counts. The user chooses which modes to eval. Do not bundle several failures into one mode.
8. **Draft.** One eval per chosen mode. Prefer a code assert when a rule can decide (schema, missing field, hours mismatch, forbidden tool arg). Otherwise write a binary judge prompt with a couple of pass and fail examples from the **dev** labels only. Tag `regression` when traces show the failure. Tag `frontier` only when you are writing ahead of evidence, and say so.
9. **Validate.** Run each detector or judge on the **holdout** labels only. Report TPR and TNR, not accuracy alone. The default bar is TPR >= 0.8 and TNR >= 0.8. If either class has fewer than 20 examples, still report the rates, but mark the eval below the bar because the sample is too small. Never validate a judge on the labels used to write it.
10. **Report.** Write `.eval-scout/EVALS.md` with sites, ranks, hypotheses (guess vs confirmed), failure modes, evals, validation, and gaps.

## Helpers in this repo

From the Eval Scout repository root, with no install step:

```sh
PYTHONPATH=src python3 -m eval_scout scan --repo PATH
PYTHONPATH=src python3 -m eval_scout rank --repo PATH
PYTHONPATH=src python3 -m eval_scout sample --repo PATH --traces PATH/traces.jsonl --n 60 --seed 42
PYTHONPATH=src python3 -m eval_scout validate --repo PATH --labels PATH/labels.jsonl --traces PATH/traces.jsonl
PYTHONPATH=src python3 -m eval_scout report --repo PATH
```

`PATH` is the target project, not necessarily this repo. Artifacts land in `PATH/.eval-scout/`.

When this repo is available, use the helpers for scan, rank, sample, validate, and report. You still write hypotheses, help with labels, cluster notes, and draft evals. Those steps are yours. The helpers do not call a model.

A worked offline example lives at `examples/pineton-parks`. Run it with `PYTHONPATH=src python3 scripts/run_example.py`.

## Hard rules

- Do not skip traces. If the user has no traces, help them import or record some, or label a clearly synthetic set. Then stop at annotation if they have not labeled yet.
- Do not use helpfulness, coherence, or other generic quality scores as the eval.
- Hypotheses stay guesses until a trace confirms them.
- One failure mode per eval. Binary definitions only. No 1 to 5 scales.
- Never validate a judge on the labels used to write it.
- The default helper path does not need a paid API. Do not add one.
- Do not edit the user's application code unless they ask. v1 has no `instrument --apply`.

## What this skill does not do yet

No annotator UI, TypeScript scan, Phoenix or Langfuse importer, Promptfoo or DeepEval export, GitHub Action, or model-backed drafting. You can still follow the order without those features.
