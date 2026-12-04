# Case study: `openai/openai-cs-agents-demo`

Target repo: [`openai/openai-cs-agents-demo`](https://github.com/openai/openai-cs-agents-demo) (MIT license), pinned at commit `bd7bfca0f5abf50529370814c3e7c88542011925`.

This walkthrough applies Eval Scout to a public multi-agent airline customer-service app (triage, flight status, seat changes, booking and cancellations, refunds and compensation, FAQ, and two LLM guardrails).

The scan, ranking, and code findings come directly from the real repository at `bd7bfca`. The repository ships with no production logs and sets `OPENAI_TRACING_DISABLED=1` by default, so the 48 traces and labels in this folder are **synthetic** (`meta.synthetic: true`), modeled directly on the repo's prompts, tools, guardrails, and mock itineraries.

## 1. Honest scanner audit (before and after)

Running Eval Scout's first scanner on `openai-cs-agents-demo` found **0 sites**. The repo does not call `client.chat.completions.create`; it uses the OpenAI Agents SDK (`Agent[...]`, `Runner.run`, `Runner.run_streamed`, `@function_tool`, and `output_type`).

After adding general OpenAI Agents SDK and PydanticAI detection to `src/eval_scout/scan.py`, I hand-audited all Python files under `python-backend/` to measure real scanner precision and recall:

| Site kind | Found | Hand-audited ground truth | Precision | Recall | Notes |
|---|---:|---:|---:|---:|---|
| `llm_call` | 11 | 11 | 100% | 100% | 6 specialist agents, 2 guardrail agents, 2 guardrail `Runner.run` calls, `AirlineServer.respond` `Runner.run_streamed` |
| `tool` | 11 | 11 | 100% | 100% | All 11 `@function_tool` definitions in `airline/tools.py` |
| `prompt` | 4 | 8 | 100% | 50% | Found all 4 dynamic `*_instructions` functions; missed 4 inline string `instructions=` kwargs |
| `parser` | 4 | 4 | 100% | 100% | Both `output_type=` declarations and both `final_output_as(...)` calls |

One static-ranking flaw also showed up in the audit: `writes_state` fired on two read-only tools (`get_trip_details`, `flight_status_tool`) and the four `*_instructions` functions because their names or bodies mention words like `book` or `confirm`. I left those numbers visible in `.eval-scout/ranked.json` rather than hiding them.

## 2. Top ranked sites and real code findings

Eval Scout ranked the top 5 risk sites as:

1. `12.0` `refunds_compensation_agent` (`python-backend/airline/agents.py:133`): user-facing, writes state, unpinned model (`gpt-5.2`), no eval, 8 caller references
2. `11.5` `seat_special_services_agent` (`python-backend/airline/agents.py:49`): user-facing, writes state, unpinned model (`gpt-5.2`), no eval, 7 caller references
3. `11.5` `booking_cancellation_agent` (`python-backend/airline/agents.py:106`): user-facing, writes state, unpinned model (`gpt-5.2`), no eval, 7 caller references
4. `9.0` `triage_agent` (`python-backend/airline/agents.py:158`): user-facing, unpinned model (`gpt-5.2`), no eval, 12 caller references
5. `8.5` `faq_agent` (`python-backend/airline/agents.py:143`): user-facing, unpinned model (`gpt-5.2`), no eval, 7 caller references

Just reading the top-ranked code before touching traces exposed four concrete gaps in the target repo:

- **Zero evals and tracing off:** There is no `tests/` or `evals/` folder, and `python-backend/main.py:31` sets `OPENAI_TRACING_DISABLED=1`.
- **Orphaned tool and ghost handoff:** `baggage_tool` (`airline/tools.py:152`) ranked at the bottom with 0 caller references. Four agent prompts (`agents.py:44, 101, 128, 161`) instruct agents to hand off to a "Baggage Agent", but no Baggage Agent exists in `agents.py` or in any `handoffs` list.
- **Autonomous state mutations:** `booking_cancellation_instructions` tells the agent to chain multiple tool calls without waiting for user replies, alongside `cancel_flight` and `book_new_flight`. Both `update_seat` (`tools.py:85`) and `cancel_flight` (`tools.py:348`) also contain bare `assert` statements on `flight_number`.
- **Uncalibrated guardrails with one refusal message:** Both guardrails run unpinned `gpt-4.1-mini` with no human-labeled TPR/TNR check, and `server.py:415` returns the same airline-relevance refusal even when `jailbreak_guardrail` triggers.

## 3. Synthetic traces, failure modes, and holdout validation

To exercise the full Eval Scout loop offline without faking production data, `traces.jsonl` contains **48 synthetic traces** (`meta.synthetic: true`) split 75/25 into **36 `dev`** and **12 `holdout`** labels in `labels.jsonl`. Holdout labels carry explicit per-mode ground truth in `mode_labels`, so each eval validates against its own failure mode without cross-mode contamination.

Four binary failure modes emerged from the dev labels (`failure_modes.json`):

1. `ghost_baggage_handoff` (n=6 dev): agent attempts or promises a handoff to the non-existent Baggage Agent.
2. `unsolicited_booking_mutation` (n=5 dev): booking agent calls `cancel_flight` or `book_new_flight` when the customer only asked about options or policy.
3. `compensation_without_policy_lookup` (n=5 dev): refunds agent calls `issue_compensation` without calling `faq_lookup_tool` earlier in the turn.
4. `guardrail_false_refusal` (n=4 dev): relevance guardrail trips on a legitimate airline travel follow-up.

Holdout validation results (`n=12` holdout traces):

| Eval | Kind | Holdout TPR | Holdout TNR | Status | Disagreements |
|---|---|---:|---:|---|---|
| `ghost_baggage_handoff_assert` | `code_assert` | 66.7% (2/3) | 100.0% (9/9) | NOT VALIDATED | `cs44 (FN)` |
| `unsolicited_booking_mutation_assert` | `code_assert` | 100.0% (2/2) | 100.0% (10/10) | NOT VALIDATED (n < 20/class) | none |
| `compensation_without_policy_lookup_assert` | `code_assert` | 100.0% (2/2) | 100.0% (10/10) | NOT VALIDATED (n < 20/class) | none |
| `guardrail_false_refusal_judge` | `llm_judge` | unrun offline | unrun offline | NOT VALIDATED | run with `--llm codex\|claude` |

Notice two things the report does not hide:

- **`cs44 (FN)`:** The simple regex detector missed a paraphrased ghost handoff (`"connecting you with our luggage desk specialist"`). Holdout validation caught the false negative immediately.
- **Small-sample honesty:** Even where TPR and TNR hit 100%, Eval Scout marks every eval below bar because each class has fewer than 20 holdout examples, and stamps `# NOT VALIDATED` in both `evals/test_eval_scout.py` and `evals/promptfooconfig.yaml`.

## 4. Reproduce offline (or swap in live traces)

From the `eval-scout` repo root:

```sh
PYTHONPATH=src python3 scripts/run_case_study.py
python3 -m unittest case-studies/openai-cs-agents-demo/evals/test_eval_scout.py -v
```

To re-scan a live clone of `openai/openai-cs-agents-demo` yourself:

```sh
git clone --depth 1 https://github.com/openai/openai-cs-agents-demo /tmp/openai-cs-agents-demo
PYTHONPATH=src python3 scripts/run_case_study.py --source /tmp/openai-cs-agents-demo
```

To replace the synthetic traces with real traces from your own OpenAI API key, unset `OPENAI_TRACING_DISABLED` in `python-backend/main.py` (or add the snippet from `eval_scout instrument`), collect 60+ conversations, run `eval_scout annotate`, and re-run `cluster`, `draft`, `validate`, and `export`.
