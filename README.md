# Eval Scout

Eval Scout is a CLI and coding-agent skill I use when I want to start eval work on an AI project. It scans Python and TypeScript repos for LLM call sites, ranks the ones most likely to hurt, and walks you through looking at real traces before you write any evals.

Other tools jump from your code to a generated eval suite. I want the opposite order. Read a sample of traces, name the failures you actually see, write one scoped eval per failure, check every judge against a human on a held-out split, and export runnable tests.

A longer worked example of that method is in my [evals case study](https://github.com/dubyak/evals-case-study). My site is [will-kendall.dev](https://will-kendall.dev).

![Eval Scout local web annotator](docs/images/annotator.png)

## What v1 does

Everything runs on Python 3.12+ using only the standard library, with no install step and no paid API keys required.

- **Scan and rank (Python + TypeScript/JS):** Finds OpenAI, Anthropic, LiteLLM, Google GenAI, LangChain, Vercel AI SDK, OpenRouter, and CLI model wrappers, along with prompts, tools, parsers, retrieval spans, and unpinned models. Ranks sites by static blast radius with plain-English reasons.
- **Hypothesize, cluster, and draft:** Shells out to your local `codex` or `claude` CLI (cached by prompt hash under `.eval-scout/.cache/`). Hypotheses start unconfirmed. Clustering and drafting strictly read `dev` labels only.
- **Import traces and instrument:** Imports plain JSONL or Arize Phoenix / OpenInference traces (from file or a local Phoenix server). `instrument` prints a copy-paste Python or TypeScript logging snippet without editing your code.
- **Local web annotator:** Zero-dependency `http.server` UI with two modes: keyboard-driven Triage (`p`/`f`, `1-6` tag toggles, notes, automatic 80/20 `dev`/`holdout` split, live failure counts) and Holdout Mode Check (`y`/`n` per failure mode so validation has clean per-mode ground truth).
- **Per-mode validation:** Runs both `code_assert` detectors and parallel `llm_judge` prompts on `holdout` labels only, reporting TPR, TNR, sample-size flags, and disagreeing trace IDs.
- **Export and report:** Exports runnable `pytest` tests and `promptfooconfig.yaml` (stamping `# NOT VALIDATED` on any eval below bar), and writes `.eval-scout/EVALS.md` plus `.eval-scout/report.html`.

A fictional Pineton Parks reservation assistant ships with synthetic traces and labels so you can run the deterministic path end to end offline.

## Install the skill

Copy the `skills/eval-scout/` folder, which contains `SKILL.md`, into your tool's skills directory.

- Claude Code, project: `.claude/skills/eval-scout/`
- Claude Code, user: `~/.claude/skills/eval-scout/`
- Cursor, project: `.cursor/skills/eval-scout/`
- Codex: `.agents/skills/eval-scout/`, or point `AGENTS.md` at `skills/eval-scout/SKILL.md`

## Run tests and the example

Use Python 3 from the repository root. No virtualenv or package install is required.

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 scripts/run_example.py
```

The example writes artifacts under `examples/pineton-parks/.eval-scout/`, including `EVALS.md` and `report.html`. Running the script twice with the same seed produces identical output. The Pineton Parks traces and labels are synthetic. Nothing in the tests or example calls a live model.

## Run stages on your own repo

```sh
PYTHONPATH=src python3 -m eval_scout --repo /path/to/repo scan
PYTHONPATH=src python3 -m eval_scout --repo /path/to/repo rank
PYTHONPATH=src python3 -m eval_scout --repo /path/to/repo hypothesize --llm auto
PYTHONPATH=src python3 -m eval_scout --repo /path/to/repo import --file traces.jsonl
PYTHONPATH=src python3 -m eval_scout --repo /path/to/repo sample --n 60 --seed 42
PYTHONPATH=src python3 -m eval_scout --repo /path/to/repo annotate
PYTHONPATH=src python3 -m eval_scout --repo /path/to/repo cluster --llm auto
PYTHONPATH=src python3 -m eval_scout --repo /path/to/repo draft --llm auto
PYTHONPATH=src python3 -m eval_scout --repo /path/to/repo validate --llm auto
PYTHONPATH=src python3 -m eval_scout --repo /path/to/repo export --to pytest,promptfoo
PYTHONPATH=src python3 -m eval_scout --repo /path/to/repo report
```

To pull spans from a local Arize Phoenix instance:

```sh
PYTHONPATH=src python3 -m eval_scout --repo /path/to/repo import --phoenix-url http://localhost:6006 --project default
```

## Case study on a public repo

A worked case study against [`openai/openai-cs-agents-demo`](https://github.com/openai/openai-cs-agents-demo) (commit `bd7bfca`) lives in [`case-studies/openai-cs-agents-demo/README.md`](case-studies/openai-cs-agents-demo/README.md). It includes a hand-audited scanner precision/recall table (including the 0-site baseline miss before adding OpenAI Agents SDK support), real code bugs surfaced by ranking, 48 clearly labeled synthetic traces, holdout validation with a real false-negative disagreement, and exported `pytest` and Promptfoo files.

```sh
PYTHONPATH=src python3 scripts/run_case_study.py
python3 -m unittest case-studies/openai-cs-agents-demo/evals/test_eval_scout.py -v
```

## Repo layout

```text
skills/eval-scout/SKILL.md          Skill you copy into a coding agent
src/eval_scout/                     Python+TS scanner, ranker, LLM port, trace importers,
                                    web annotator, cluster/draft/validate, exporters, report, CLI
examples/pineton-parks/             Fictional reservation assistant and synthetic fixtures
case-studies/openai-cs-agents-demo/ Public OSS repo audit, synthetic traces, and exported evals
scripts/run_example.py              Offline end-to-end run of Pineton Parks
scripts/run_case_study.py           Offline end-to-end run of the airline case study
tests/                              Scanner, ranker, sampler, validator, and v1 pipeline tests
LICENSE                             MIT, copyright Will Kendall, 2026
```

## Deferred for later

DeepEval export, Langfuse importer, GitHub Action PR comments, and tree-sitter AST scanning for TypeScript.

The [MIT license](LICENSE) covers the code and documents.
