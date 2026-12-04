"""Core artifact types for Eval Scout v1."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields, is_dataclass
from typing import Any, Literal, get_args, get_origin, get_type_hints

SiteKind = Literal["llm_call", "prompt", "tool", "retrieval", "parser"]
CheckKind = Literal["code", "judge"]
EvalKind = Literal["code_assert", "llm_judge"]
Horizon = Literal["regression", "frontier"]
Split = Literal["dev", "holdout"]


def site_id(path: str, symbol: str | None, kind: str) -> str:
    import hashlib

    raw = f"{path}|{symbol or ''}|{kind}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def to_dict(item: Any) -> Any:
    if is_dataclass(item) and not isinstance(item, type):
        return {name: to_dict(value) for name, value in asdict(item).items()}
    if isinstance(item, list):
        return [to_dict(value) for value in item]
    return item


def from_dict(model: type, data: Any) -> Any:
    if data is None:
        return None
    origin = get_origin(model)
    if origin is list:
        inner = get_args(model)[0]
        if not isinstance(data, list):
            raise ValueError("Expected a list")
        return [from_dict(inner, item) for item in data]
    if origin is dict:
        if not isinstance(data, dict):
            raise ValueError("Expected an object")
        args = get_args(model)
        if len(args) == 2:
            key_t, val_t = args
            return {from_dict(key_t, k): from_dict(val_t, v) for k, v in data.items()}
        return dict(data)
    if origin is not None and type(None) in get_args(model):
        present = [arg for arg in get_args(model) if arg is not type(None)]
        return from_dict(present[0], data) if present else data
    if is_dataclass(model):
        if not isinstance(data, dict):
            raise ValueError(f"Expected an object for {model.__name__}")
        hints = get_type_hints(model)
        values = {}
        for item in fields(model):
            if item.name in data:
                values[item.name] = from_dict(hints.get(item.name, item.type), data[item.name])
        return model(**values)
    return data


@dataclass
class CodeLoc:
    path: str
    line: int
    symbol: str | None = None


@dataclass
class AISite:
    id: str
    kind: str
    loc: CodeLoc
    sdk: str | None = None
    prompt_ref: CodeLoc | None = None
    has_eval: bool = False
    evidence: list[str] = field(default_factory=list)
    model: str | None = None


@dataclass
class RiskSignals:
    fan_in: int
    user_facing: bool
    writes_state: bool
    output_parsed: bool
    untested: bool
    unpinned_model: bool = False


@dataclass
class RankedSite:
    site: AISite
    score: float
    signals: RiskSignals
    reason: str


@dataclass
class Hypothesis:
    site_id: str
    failure: str
    check_kind: str
    confirmed: bool = False


@dataclass
class Trace:
    id: str
    site_id: str | None
    input: dict
    output: dict
    meta: dict = field(default_factory=dict)


@dataclass
class Label:
    trace_id: str
    passed: bool
    note: str
    tags: list[str]
    split: str
    annotator: str
    mode_labels: dict[str, bool] = field(default_factory=dict)


@dataclass
class FailureMode:
    id: str
    name: str
    definition: str
    site_ids: list[str]
    trace_ids: list[str]
    count: int
    horizon: str
    chosen: bool = False


@dataclass
class EvalSpec:
    id: str
    failure_mode_id: str
    kind: str
    horizon: str
    assert_code: str | None
    judge_prompt: str | None
    cases: list[str]


@dataclass
class JudgeValidation:
    eval_id: str
    n: int
    tpr: float
    tnr: float
    passes_bar: bool
    n_positive: int = 0
    n_negative: int = 0
    below_n: bool = False
    note: str = ""
    disagreements: list[str] = field(default_factory=list)
