# Eval Scout

Eval Scout is a skill I drop into Claude Code, Codex, or Cursor when I want to start eval work on an AI project. It finds the LLM call sites in a repo, ranks the ones most likely to hurt, and makes me look at traces before I write any evals.

Other tools jump from your code to a generated eval suite. I want the opposite order. Read a sample of traces, name the failures you actually see, write one scoped eval per failure, and check any judge against a human.

A longer worked example of that method is in my [evals case study](https://github.com/dubyak/evals-case-study). My site is [will-kendall.dev](https://will-kendall.dev).

## What v1 does

v1 is the smallest useful slice. You copy the skill into your coding agent. Deterministic helpers scan a Python repo, rank sites, sample traces, validate detectors against a held-out label split, and write `EVALS.md`. None of that needs a model API.

The skill still does the judgment work: failure hypotheses, labeling help, clustering notes, and drafting evals. It is not allowed to skip the traces.

A fictional Pineton Parks reservation assistant ships with synthetic traces and labels so you can run the path end to end.

## Install the skill

Copy the `skills/eval-scout/` folder, which contains `SKILL.md`, into your tool's skills directory.

- Claude Code, project: `.claude/skills/eval-scout/`
- Claude Code, user: `~/.claude/skills/eval-scout/`
- Cursor, project: `.cursor/skills/eval-scout/`
- Codex: `.agents/skills/eval-scout/`, or point `AGENTS.md` at `skills/eval-scout/SKILL.md`

## Run the example

Use Python 3 from the repository root. The code uses only the standard library.

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 scripts/run_example.py
```

The example writes artifacts under `examples/pineton-parks/.eval-scout/`, including `EVALS.md`. Running the script twice with the same seed should produce the same report. The traces and labels are synthetic. Nothing here calls a live model.

Helpers can also be run one stage at a time:

```sh
PYTHONPATH=src python3 -m eval_scout scan --repo examples/pineton-parks
PYTHONPATH=src python3 -m eval_scout rank --repo examples/pineton-parks
PYTHONPATH=src python3 -m eval_scout sample --repo examples/pineton-parks --traces examples/pineton-parks/traces.jsonl --n 24 --seed 42
PYTHONPATH=src python3 -m eval_scout validate --repo examples/pineton-parks --labels examples/pineton-parks/labels.jsonl --traces examples/pineton-parks/traces.jsonl
PYTHONPATH=src python3 -m eval_scout report --repo examples/pineton-parks
```

## Repo layout

```text
skills/eval-scout/SKILL.md     Skill you copy into a coding agent
src/eval_scout/                Scan, rank, sample, validate, report, and CLI
examples/pineton-parks/        Fictional reservation assistant and fixtures
scripts/run_example.py         Offline end-to-end run of the example
tests/                         Scanner, ranker, sampler, validator, and example tests
LICENSE                        MIT, copyright Will Kendall, 2026
```

## What is not in v1

No annotator UI, TypeScript scan, Promptfoo or DeepEval export, GitHub Action, or model-backed drafting. The skill names those as later work. If the repo you are scanning is TypeScript, list likely sites by search and still follow the trace-first order.

The [MIT license](LICENSE) covers the code and documents.
