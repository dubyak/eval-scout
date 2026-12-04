# Eval Scout

A zero-dependency CLI and coding-agent skill for starting eval work on an AI project. It scans Python and TypeScript repos for LLM call sites, ranks the ones most likely to hurt, and walks you through reading real traces before writing a single eval.

Most eval tools jump straight from source code to a generated eval suite. Eval Scout enforces the opposite order: read a sample of traces, name the failures you actually see, write one scoped eval per failure, validate every detector against human labels on a held-out split, and export runnable tests.

For a longer worked example of this method, see [evals-case-study](https://github.com/dubyak/evals-case-study). More of my work lives at [will-kendall.dev](https://will-kendall.dev).

![Eval Scout local web annotator](docs/images/annotator.png)

## What it does

Everything runs on Python 3.12+ using only the standard library: no virtualenv, no package install, and no paid API keys required.

- **Scan and rank (Python + TypeScript/JS):** Finds OpenAI, OpenAI Agents SDK, Anthropic, LiteLLM, Google GenAI, LangChain, Vercel AI SDK, OpenRouter, and CLI model wrappers, along with prompts, tools, parsers, retrieval spans, and unpinned models. Ranks sites by static blast radius with plain-English reasons.
- **Import traces and instrument:** Imports plain JSONL or Arize Phoenix / OpenInference traces (from file or a local Phoenix server). `instrument` prints a copy-paste Python or TypeScript logging snippet without modifying your repo.
- **Local web annotator:** Zero-dependency `http.server` UI with keyboard Triage (`p`/`f`, `1-6` tag toggles, notes, automatic 80/20 `dev`/`holdout` split, live failure counts) and Holdout Mode Check (`y`/`n` per failure mode).
- **Hypothesize, cluster, and draft:** Shells out to your local `codex` or `claude` CLI (cached by prompt hash under `.eval-scout/.cache/`). Hypotheses stay marked unconfirmed; clustering and drafting strictly read `dev` labels only.
- **Per-mode holdout validation:** Runs `code_assert` detectors and parallel `llm_judge` prompts against `holdout` labels only, reporting TPR, TNR, sample-size flags, and disagreeing trace IDs.
- **Export and report:** Exports runnable `pytest` tests and `promptfooconfig.yaml` (explicitly stamping `# NOT VALIDATED` on any eval below bar), plus `.eval-scout/EVALS.md` and `.eval-scout/report.html`.

## How it works

![Eval Scout trace-first eval pipeline](docs/images/workflow.svg)

```mermaid
flowchart LR
  code["Python / TS Repo"] --> scan["scan &amp; rank<br/>Blast-radius risk score"]
  traces["JSONL or Arize Phoenix"] --> ann["sample &amp; annotate<br/>Local web UI (80/20 split)"]
  scan --> ann
  ann -->|dev 80%| draft["cluster &amp; draft<br/>code_assert + llm_judge"]
  ann -->|holdout 20%| val["validate<br/>TPR / TNR + disagreements"]
  draft --> val
  val --> exp["export &amp; report<br/>pytest, Promptfoo, EVALS.md, HTML"]
```

## Quick start (offline example)

A fictional Pineton Parks reservation assistant ships with synthetic traces and labels so you can test the deterministic pipeline end to end without calling a live model:

```sh
git clone https://github.com/dubyak/eval-scout.git
cd eval-scout
PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 scripts/run_example.py
```

`scripts/run_example.py` writes deterministic artifacts under `examples/pineton-parks/.eval-scout/`, including `EVALS.md` and `report.html`. Running it twice with the same seed produces identical output.

## Worked case study on a public repo

[`case-studies/openai-cs-agents-demo/README.md`](case-studies/openai-cs-agents-demo/README.md) runs Eval Scout against [`openai/openai-cs-agents-demo`](https://github.com/openai/openai-cs-agents-demo) (commit `bd7bfca`). It includes a hand-audited scanner precision/recall table (including the initial 0-site baseline miss before adding OpenAI Agents SDK support), real code bugs surfaced by ranking, 48 labeled synthetic traces, holdout validation with a real false-negative disagreement (`cs44`), and exported `pytest` and Promptfoo configs.

```sh
PYTHONPATH=src python3 scripts/run_case_study.py
python3 -m unittest case-studies/openai-cs-agents-demo/evals/test_eval_scout.py -v
```

## Install as an agent skill

Copy `skills/eval-scout/` (which contains `SKILL.md`) into your coding agent's skills directory:

- **Claude Code (project):** `.claude/skills/eval-scout/`
- **Claude Code (user):** `~/.claude/skills/eval-scout/`
- **Cursor (project):** `.cursor/skills/eval-scout/`
- **Codex:** `.agents/skills/eval-scout/` (or point `AGENTS.md` at `skills/eval-scout/SKILL.md`)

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

To pull spans directly from a local Arize Phoenix instance:

```sh
PYTHONPATH=src python3 -m eval_scout --repo /path/to/repo import --phoenix-url http://localhost:6006 --project default
```

## Repo layout

```text
skills/eval-scout/SKILL.md          Skill you copy into Claude Code, Codex, or Cursor
src/eval_scout/                     Python+TS scanner, ranker, LLM port, trace importers,
                                    web annotator, cluster/draft/validate, exporters, report, CLI
examples/pineton-parks/             Fictional reservation assistant and synthetic fixtures
case-studies/openai-cs-agents-demo/ Public OSS repo audit, synthetic traces, and exported evals
scripts/run_example.py              Offline end-to-end run of Pineton Parks
scripts/run_case_study.py           Offline end-to-end run of the airline case study
docs/images/                        Local web annotator screenshot and pipeline visual
tests/                              Scanner, ranker, sampler, validator, and v1 pipeline tests
LICENSE                             MIT, copyright Will Kendall, 2026
```

## Deferred for later

DeepEval export, Langfuse importer, GitHub Action PR comments, and tree-sitter AST scanning for TypeScript.

Licensed under the [MIT license](LICENSE).
