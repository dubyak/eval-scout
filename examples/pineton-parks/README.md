# Pineton Parks example

Pineton Parks is a fictional small-town parks department. This assistant classifies resident messages and drafts a reply about picnic shelters, hours, permits, and cancellations.

The OpenAI-style client is a stub. It never calls a model. `traces.jsonl` and `labels.jsonl` are synthetic. Labels were written with the traces, not from production traffic.

From the repository root:

```sh
PYTHONPATH=src python3 scripts/run_example.py
```

That scan, ranks the draft-reply site first or near first, samples the traces, validates the invented-hours and missed-permit detectors on the holdout labels, and writes `examples/pineton-parks/.eval-scout/EVALS.md`.
