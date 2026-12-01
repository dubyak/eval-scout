# EVALS.md

This report was written by Eval Scout v1. Traces in the example are synthetic.

## Scanned sites

Found 8 sites.

- `caeb849ade13` prompt at `app.py:13` in `CLASSIFY_PROMPT` (no eval)
  - prompt template `CLASSIFY_PROMPT`
- `619c977949e8` prompt at `app.py:19` in `REPLY_PROMPT` (no eval)
  - prompt template `REPLY_PROMPT`
- `b5b74fc68587` tool at `app.py:28` in `TOOLS` (no eval)
  - tool schema dict with name and parameters
- `f0e1a4c8f915` llm_call, openai at `app.py:98` in `classify_intent` (no eval)
  - openai call `client.chat.completions.create`
- `86ed0a670f53` parser at `app.py:102` in `classify_intent` (no eval)
  - parses model output with `json.loads`
- `bb63c76fe1e6` llm_call, openai at `app.py:112` in `draft_reply` (has eval)
  - openai call `client.chat.completions.create`
- `61920bae1ea3` tool, openai at `app.py:112` in `draft_reply` (has eval)
  - call passes a tools= argument
- `beb1f06ca9b9` parser at `app.py:117` in `draft_reply` (has eval)
  - parses model output with `json.loads`

## Ranked sites

- 7.5 `draft_reply` (llm_call) at `app.py:112`: user-facing, output parsed as JSON, writes a confirmation, 1 caller reference
- 7.5 `draft_reply` (tool) at `app.py:112`: user-facing, output parsed as JSON, writes a confirmation, 1 caller reference
- 7.5 `draft_reply` (parser) at `app.py:117`: user-facing, output parsed as JSON, writes a confirmation, 1 caller reference
- 4.5 `classify_intent` (llm_call) at `app.py:98`: output parsed as JSON, no eval, 1 caller reference
- 4.5 `classify_intent` (parser) at `app.py:102`: output parsed as JSON, no eval, 1 caller reference
- 3.0 `CLASSIFY_PROMPT` (prompt) at `app.py:13`: no eval, 2 caller references
- 3.0 `REPLY_PROMPT` (prompt) at `app.py:19`: no eval, 2 caller references
- 3.0 `TOOLS` (tool) at `app.py:28`: no eval, 2 caller references

## Hypotheses

- (confirmed, code) `bb63c76fe1e6`: The reply states opening hours that were not returned by lookup_hours.
- (confirmed, code) `bb63c76fe1e6`: The reply confirms a booking that requires a permit without telling the resident.
- (confirmed, code) `bb63c76fe1e6`: When two parks are named, the reply books or describes the wrong one.
- (guess, code) `bb63c76fe1e6`: The reply invents a reservation number or confirmation id.
- (guess, judge) `bb63c76fe1e6`: The reply ignores a cancellation and treats it as a new booking.
- (confirmed, code) `f0e1a4c8f915`: The classifier picks book when the resident asked about hours, permits, or a cancellation.
- (guess, code) `f0e1a4c8f915`: The classifier drops the park name when two locations appear.

## Failure modes

- `invented_hours` (regression, chosen, n=6): The reply states opening hours that were not returned by lookup_hours.
- `missed_permit` (regression, chosen, n=4): The reply confirms a booking that requires a permit without telling the resident.
- `wrong_park` (regression, not chosen, n=2): The reply names or books a different park than the one the resident asked about.
- `wrong_intent` (regression, not chosen, n=3): The classifier assigns book when the resident asked about hours, a permit, or a cancellation.

## Evals and validation

- `invented_hours_assert (code_assert, failure mode `invented_hours`)`: below bar
  TPR 100.0% (2 labeled failures), TNR 100.0% (2 labeled passes), n=4.
  Sample too small to clear the bar (need 20 per class; got 2 failures and 2 passes).
- `missed_permit_assert (code_assert, failure mode `missed_permit`)`: below bar
  TPR 100.0% (1 labeled failure), TNR 100.0% (2 labeled passes), n=3.
  Sample too small to clear the bar (need 20 per class; got 1 failures and 2 passes).

## Gaps

- LLM site `classify_intent` at `app.py:98` has no linked eval.
- Eval `invented_hours_assert` is below the validation bar.
- Eval `missed_permit_assert` is below the validation bar.

Labeled traces: 30.

