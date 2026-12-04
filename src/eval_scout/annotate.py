"""Zero-dependency local web annotator for Eval Scout traces."""

from __future__ import annotations

import hashlib
import json
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from eval_scout.types import AISite, FailureMode, Hypothesis, Label, Trace, to_dict
from eval_scout.workspace import Workspace


def assign_split(trace_id: str, holdout_ratio: float = 0.2) -> str:
    """Deterministically assign 80/20 dev/holdout split at annotation time."""
    digest = int(hashlib.sha256(trace_id.encode("utf-8")).hexdigest()[:8], 16)
    threshold = int(holdout_ratio * 1000)
    return "holdout" if (digest % 1000) < threshold else "dev"


class AnnotatorStore:
    """Thread-safe backing store reading/writing <repo>/.eval-scout/ artifacts."""

    def __init__(self, ws: Workspace, annotator: str = "reviewer", traces_path: Path | None = None):
        self.ws = ws
        self.annotator = annotator
        self.traces_path = traces_path
        self._lock = threading.Lock()

    def _load_traces(self) -> list[Trace]:
        if self.traces_path and self.traces_path.exists():
            from eval_scout.traces import import_traces_file

            return import_traces_file(self.traces_path)
        if self.ws.exists("sample.jsonl"):
            return self.ws.load("sample.jsonl", Trace)
        if self.ws.exists("traces.jsonl"):
            return self.ws.load("traces.jsonl", Trace)
        fallback = self.ws.repo / "traces.jsonl"
        if fallback.exists():
            from eval_scout.traces import import_traces_file

            return import_traces_file(fallback)
        return []

    def _load_labels(self) -> dict[str, Label]:
        labels = self.ws.optional("labels.jsonl", Label)
        return {label.trace_id: label for label in labels}

    def _save_labels(self, labels_by_id: dict[str, Label]) -> None:
        ordered = [labels_by_id[k] for k in sorted(labels_by_id)]
        self.ws.write("labels.jsonl", ordered)

    def state(self) -> dict[str, Any]:
        with self._lock:
            traces = self._load_traces()
            labels_by_id = self._load_labels()
            hypotheses = self.ws.optional("hypotheses.json", Hypothesis)
            modes = self.ws.optional("failure_modes.json", FailureMode)
            sites = self.ws.optional("sites.json", AISite)

            tag_counts: dict[str, int] = {}
            pass_count = 0
            fail_count = 0
            dev_count = 0
            holdout_count = 0
            for label in labels_by_id.values():
                if label.passed:
                    pass_count += 1
                else:
                    fail_count += 1
                if label.split == "holdout":
                    holdout_count += 1
                else:
                    dev_count += 1
                for tag in label.tags:
                    tag_counts[tag] = tag_counts.get(tag, 0) + 1

            suggested_tags: list[str] = []
            for mode in modes:
                if mode.id not in suggested_tags:
                    suggested_tags.append(mode.id)
            for tag in sorted(tag_counts, key=lambda k: (-tag_counts[k], k)):
                if tag not in suggested_tags:
                    suggested_tags.append(tag)
            for hyp in hypotheses:
                slug = "_".join(
                    w for w in "".join(ch if ch.isalnum() else " " for ch in hyp.failure.lower()).split()[:3]
                )
                if slug and slug not in suggested_tags:
                    suggested_tags.append(slug)

            return {
                "repo": self.ws.repo.name,
                "annotator": self.annotator,
                "traces": to_dict(traces),
                "labels": {k: to_dict(v) for k, v in labels_by_id.items()},
                "hypotheses": to_dict(hypotheses),
                "modes": to_dict(modes),
                "sites": {s.id: to_dict(s) for s in sites},
                "suggested_tags": suggested_tags[:12],
                "stats": {
                    "total": len(traces),
                    "labeled": sum(1 for t in traces if t.id in labels_by_id),
                    "pass_count": pass_count,
                    "fail_count": fail_count,
                    "dev_count": dev_count,
                    "holdout_count": holdout_count,
                    "tag_counts": tag_counts,
                },
            }

    def save_label(self, payload: dict[str, Any]) -> dict[str, Any]:
        trace_id = str(payload.get("trace_id", "")).strip()
        if not trace_id:
            raise ValueError("trace_id is required")
        passed = bool(payload.get("passed"))
        note = str(payload.get("note") or "").strip()
        raw_tags = payload.get("tags") or []
        tags = sorted({str(t).strip() for t in raw_tags if str(t).strip()})

        with self._lock:
            labels_by_id = self._load_labels()
            existing = labels_by_id.get(trace_id)
            split = existing.split if existing else str(payload.get("split") or assign_split(trace_id))
            if split not in {"dev", "holdout"}:
                split = assign_split(trace_id)
            mode_labels = dict(existing.mode_labels) if existing else {}
            if isinstance(payload.get("mode_labels"), dict):
                for k, v in payload["mode_labels"].items():
                    mode_labels[str(k)] = bool(v)
            annotator = str(payload.get("annotator") or (existing.annotator if existing else self.annotator))

            label = Label(
                trace_id=trace_id,
                passed=passed,
                note=note,
                tags=tags,
                split=split,
                annotator=annotator,
                mode_labels=mode_labels,
            )
            labels_by_id[trace_id] = label
            self._save_labels(labels_by_id)
        return self.state()

    def save_mode_label(self, payload: dict[str, Any]) -> dict[str, Any]:
        trace_id = str(payload.get("trace_id", "")).strip()
        mode_id = str(payload.get("mode_id", "")).strip()
        if not trace_id or not mode_id:
            raise ValueError("trace_id and mode_id are required")
        present = bool(payload.get("present"))

        with self._lock:
            labels_by_id = self._load_labels()
            existing = labels_by_id.get(trace_id)
            if existing is None:
                existing = Label(
                    trace_id=trace_id,
                    passed=not present,
                    note="",
                    tags=[mode_id] if present else [],
                    split=assign_split(trace_id),
                    annotator=self.annotator,
                    mode_labels={mode_id: present},
                )
            else:
                existing.mode_labels[mode_id] = present
                if present and mode_id not in existing.tags:
                    existing.tags = sorted(set(existing.tags) | {mode_id})
            labels_by_id[trace_id] = existing
            self._save_labels(labels_by_id)
        return self.state()


HTML_PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Eval Scout Annotator</title>
<style>
  :root {
    --bg: #f6f4ef;
    --surface: #ffffff;
    --ink: #1a1917;
    --muted: #656058;
    --border: #e1dcd1;
    --pass: #1b6b42;
    --pass-bg: #e7f4ec;
    --fail: #b42318;
    --fail-bg: #fcebe9;
    --accent: #224488;
    --accent-bg: #ebf1fa;
    --warn: #8a5300;
    --warn-bg: #fff4df;
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; background: var(--bg); color: var(--ink);
    font-family: var(--sans); line-height: 1.45;
  }
  header {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
    gap: 16px; padding: 14px 24px; background: var(--surface);
    border-bottom: 1px solid var(--border); position: sticky; top: 0; z-index: 10;
  }
  .brand { display: flex; align-items: baseline; gap: 12px; }
  .brand h1 { font-size: 16px; margin: 0; font-weight: 700; letter-spacing: -0.01em; }
  .brand span { font-size: 13px; color: var(--muted); font-family: var(--mono); }
  .tabs { display: flex; gap: 6px; flex-wrap: wrap; }
  .tab {
    border: 1px solid var(--border); background: var(--bg); color: var(--ink);
    padding: 6px 12px; border-radius: 6px; font-size: 13px; font-weight: 600; cursor: pointer;
    white-space: nowrap;
  }
  .tab.active { background: var(--ink); color: #fff; border-color: var(--ink); }
  .stats { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; font-size: 12px; font-family: var(--mono); }
  .pill { padding: 3px 8px; border-radius: 999px; border: 1px solid var(--border); background: var(--bg); white-space: nowrap; }
  .pill.pass { color: var(--pass); background: var(--pass-bg); border-color: #b7dfc7; }
  .pill.fail { color: var(--fail); background: var(--fail-bg); border-color: #f3c1bc; }
  .progress-wrap { height: 4px; background: var(--border); width: 100%; }
  .progress-bar { height: 100%; background: var(--pass); width: 0%; transition: width 160ms ease; }
  main {
    display: grid; grid-template-columns: minmax(0, 1fr) 360px;
    gap: 20px; max-width: 1320px; margin: 20px auto; padding: 0 24px 48px;
  }
  .card {
    background: var(--surface); border: 1px solid var(--border);
    border-radius: 10px; padding: 18px 20px; margin-bottom: 16px;
  }
  .trace-meta {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
    gap: 10px; margin-bottom: 14px; padding-bottom: 12px; border-bottom: 1px solid var(--border);
  }
  .trace-id { font-family: var(--mono); font-size: 15px; font-weight: 700; }
  .badges { display: flex; gap: 6px; flex-wrap: wrap; }
  .badge {
    font-size: 11px; font-family: var(--mono); padding: 2px 7px; border-radius: 4px;
    background: var(--bg); border: 1px solid var(--border); color: var(--muted);
  }
  .badge.holdout { background: var(--accent-bg); color: var(--accent); border-color: #c5d7f2; }
  .badge.warn { background: var(--warn-bg); color: var(--warn); border-color: #f2d59b; }
  .section-label {
    font-size: 11px; text-transform: uppercase; letter-spacing: 0.06em;
    color: var(--muted); font-weight: 700; margin: 14px 0 6px;
  }
  .kv-box {
    background: var(--bg); border: 1px solid var(--border); border-radius: 8px;
    padding: 12px 14px; font-size: 14px; white-space: pre-wrap; word-break: break-word;
  }
  .kv-row { margin-bottom: 8px; }
  .kv-row:last-child { margin-bottom: 0; }
  .kv-key { font-family: var(--mono); font-size: 12px; color: var(--muted); font-weight: 700; margin-right: 6px; }
  details { margin-top: 12px; font-size: 12px; color: var(--muted); }
  details pre {
    background: #1d1c1a; color: #f1eee8; padding: 12px; border-radius: 8px;
    overflow-x: auto; font-family: var(--mono); font-size: 12px; margin-top: 8px;
  }
  .verdict-row { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-bottom: 14px; }
  .btn {
    border: 1px solid var(--border); background: var(--surface); color: var(--ink);
    padding: 10px 14px; border-radius: 8px; font-size: 14px; font-weight: 700;
    cursor: pointer; display: inline-flex; align-items: center; justify-content: center; gap: 8px;
  }
  .btn:hover { background: var(--bg); }
  .btn.pass.selected, .btn.pass:hover { background: var(--pass-bg); color: var(--pass); border-color: var(--pass); }
  .btn.fail.selected, .btn.fail:hover { background: var(--fail-bg); color: var(--fail); border-color: var(--fail); }
  .btn.primary { background: var(--ink); color: #fff; border-color: var(--ink); }
  .kbd {
    font-family: var(--mono); font-size: 11px; padding: 1px 5px; border-radius: 4px;
    border: 1px solid currentColor; opacity: 0.7;
  }
  textarea, input[type="text"], select {
    width: 100%; font-family: var(--sans); font-size: 14px; padding: 9px 11px;
    border: 1px solid var(--border); border-radius: 8px; background: var(--surface); color: var(--ink);
  }
  textarea { min-height: 82px; resize: vertical; }
  .tag-grid { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0 10px; }
  .tag-chip {
    font-family: var(--mono); font-size: 12px; padding: 4px 8px; border-radius: 6px;
    border: 1px solid var(--border); background: var(--bg); cursor: pointer;
  }
  .tag-chip.active { background: var(--accent-bg); border-color: var(--accent); color: var(--accent); font-weight: 700; }
  .nav-row { display: flex; gap: 8px; justify-content: space-between; margin-top: 12px; }
  .tally-item {
    display: flex; justify-content: space-between; font-size: 13px;
    padding: 4px 0; border-bottom: 1px dashed var(--border); font-family: var(--mono);
  }
  .tally-item:last-child { border-bottom: none; }
  .hint-bar { font-size: 12px; color: var(--muted); margin-top: 10px; }
  .status-msg { font-size: 12px; color: var(--pass); min-height: 18px; margin-top: 6px; font-family: var(--mono); }
  .mode-banner {
    background: var(--accent-bg); border: 1px solid #c5d7f2; border-radius: 8px;
    padding: 12px 14px; margin-bottom: 14px; font-size: 13px;
  }
  .empty { text-align: center; padding: 48px 20px; color: var(--muted); }
  @media (max-width: 900px) { main { grid-template-columns: 1fr; } }
</style>
</head>
<body>
<header>
  <div class="brand">
    <h1>Eval Scout Annotator</h1>
    <span id="repo-name">loading...</span>
  </div>
  <div class="tabs">
    <button class="tab active" id="tab-triage" onclick="setView('triage')">1. Triage (p/f)</button>
    <button class="tab" id="tab-holdout" onclick="setView('holdout')">2. Holdout Mode Check (y/n)</button>
  </div>
  <div class="stats" id="stats-bar"></div>
</header>
<div class="progress-wrap"><div class="progress-bar" id="progress-bar"></div></div>

<main>
  <section id="trace-pane"></section>
  <aside>
    <div class="card" id="action-card"></div>
    <div class="card" id="tally-card"></div>
  </aside>
</main>

<script>
let STATE = null;
let VIEW = "triage";
let IDX = 0;
let ACTIVE_MODE_ID = "";
let DRAFT_TAGS = new Set();

function esc(str) {
  return String(str ?? "").replace(/[&<>"']/g, c => (
    {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]
  ));
}

function visibleTraces() {
  if (!STATE) return [];
  if (VIEW === "holdout") {
    return STATE.traces.filter(t => {
      const lbl = STATE.labels[t.id];
      return lbl && lbl.split === "holdout";
    });
  }
  return STATE.traces;
}

function renderKV(obj) {
  if (!obj || typeof obj !== "object") return `<div class="kv-box">${esc(obj)}</div>`;
  const entries = Object.entries(obj);
  if (!entries.length) return `<div class="kv-box">(empty)</div>`;
  return `<div class="kv-box">${entries.map(([k, v]) => {
    const val = typeof v === "object" ? JSON.stringify(v, null, 2) : String(v);
    return `<div class="kv-row"><span class="kv-key">${esc(k)}:</span><span>${esc(val)}</span></div>`;
  }).join("")}</div>`;
}

async function fetchState() {
  const res = await fetch("/api/state");
  STATE = await res.json();
  if (!ACTIVE_MODE_ID && STATE.modes && STATE.modes.length) {
    const chosen = STATE.modes.find(m => m.chosen) || STATE.modes[0];
    ACTIVE_MODE_ID = chosen.id;
  }
  render();
}

function setView(v) {
  VIEW = v;
  IDX = 0;
  document.getElementById("tab-triage").classList.toggle("active", v === "triage");
  document.getElementById("tab-holdout").classList.toggle("active", v === "holdout");
  render();
}

function currentTrace() {
  const list = visibleTraces();
  if (!list.length) return null;
  IDX = Math.max(0, Math.min(IDX, list.length - 1));
  return list[IDX];
}

function render() {
  if (!STATE) return;
  document.getElementById("repo-name").textContent = STATE.repo;
  const s = STATE.stats;
  const pct = s.total ? Math.round((s.labeled / s.total) * 100) : 0;
  document.getElementById("progress-bar").style.width = pct + "%";
  document.getElementById("stats-bar").innerHTML = `
    <span class="pill">${s.labeled}/${s.total} labeled</span>
    <span class="pill pass">pass ${s.pass_count}</span>
    <span class="pill fail">fail ${s.fail_count}</span>
    <span class="pill">dev ${s.dev_count} / holdout ${s.holdout_count}</span>
  `;

  const list = visibleTraces();
  const trace = currentTrace();
  const pane = document.getElementById("trace-pane");
  const action = document.getElementById("action-card");

  if (!trace) {
    pane.innerHTML = `<div class="card empty">${
      VIEW === "holdout"
        ? "No holdout traces labeled yet. Triage traces first so 20% are assigned to holdout."
        : "No traces found in sample.jsonl or traces.jsonl."
    }</div>`;
    action.innerHTML = `<div class="empty">Nothing to annotate here yet.</div>`;
    renderTally();
    return;
  }

  const label = STATE.labels[trace.id] || null;
  DRAFT_TAGS = new Set(label ? label.tags : []);
  const site = trace.site_id && STATE.sites[trace.site_id];
  const siteName = site ? `${site.loc.symbol || site.loc.path} (${site.kind})` : (trace.site_id || "unknown site");
  const meta = trace.meta || {};

  pane.innerHTML = `
    <div class="card">
      <div class="trace-meta">
        <div>
          <span class="trace-id">${esc(trace.id)}</span>
          <span style="color:var(--muted);font-size:13px;margin-left:8px;">${IDX + 1} of ${list.length}</span>
        </div>
        <div class="badges">
          <span class="badge">${esc(siteName)}</span>
          ${label ? `<span class="badge ${label.split === 'holdout' ? 'holdout' : ''}">${esc(label.split)}</span>` : `<span class="badge">unlabeled</span>`}
          ${meta.error ? `<span class="badge warn">error</span>` : ""}
          ${meta.retry ? `<span class="badge warn">retry</span>` : ""}
          ${meta.long ? `<span class="badge warn">long</span>` : ""}
          ${meta.synthetic ? `<span class="badge">synthetic</span>` : ""}
        </div>
      </div>

      <div class="section-label">Input</div>
      ${renderKV(trace.input)}

      <div class="section-label">Output</div>
      ${renderKV(trace.output)}

      <details>
        <summary>Raw trace JSON</summary>
        <pre>${esc(JSON.stringify(trace, null, 2))}</pre>
      </details>
    </div>
  `;

  if (VIEW === "triage") {
    renderTriageAction(trace, label);
  } else {
    renderHoldoutAction(trace, label);
  }
  renderTally();
}

function renderTriageAction(trace, label) {
  const action = document.getElementById("action-card");
  const tags = STATE.suggested_tags || [];
  const passed = label ? label.passed : null;
  action.innerHTML = `
    <div class="section-label" style="margin-top:0;">Verdict</div>
    <div class="verdict-row">
      <button id="btn-pass" class="btn pass ${passed === true ? 'selected' : ''}" onclick="saveVerdict(true)">
        Pass <span class="kbd">P</span>
      </button>
      <button id="btn-fail" class="btn fail ${passed === false ? 'selected' : ''}" onclick="saveVerdict(false)">
        Fail <span class="kbd">F</span>
      </button>
    </div>

    <div class="section-label">Failure tags (1-6 toggle)</div>
    <div class="tag-grid" id="tag-grid">
      ${tags.slice(0, 8).map((tag, i) => `
        <button class="tag-chip ${DRAFT_TAGS.has(tag) ? 'active' : ''}" onclick="toggleTag('${esc(tag)}')">
          ${i < 6 ? `<span style="opacity:.6;margin-right:3px;">${i + 1}</span>` : ""}${esc(tag)}
        </button>
      `).join("")}
    </div>
    <input type="text" id="custom-tag" placeholder="Add custom tag + Enter" onkeydown="onCustomTagKey(event)">

    <div class="section-label">Note (what actually happened)</div>
    <textarea id="note-box" placeholder="Short factual note...">${esc(label ? label.note : "")}</textarea>

    <div class="nav-row">
      <button class="btn" onclick="step(-1)"><span class="kbd">K</span> Prev</button>
      <button class="btn" onclick="jumpUnlabeled()"><span class="kbd">U</span> Next unlabeled</button>
      <button class="btn primary" onclick="step(1)">Next <span class="kbd">J</span></button>
    </div>
    <div class="status-msg" id="status-msg"></div>
    <div class="hint-bar">Keys: P pass, F fail, 1-6 tags, N note, J/K prev/next, U next unlabeled. Auto-saves on verdict.</div>
  `;
}

function renderHoldoutAction(trace, label) {
  const action = document.getElementById("action-card");
  const modes = STATE.modes || [];
  if (!modes.length) {
    action.innerHTML = `<div class="empty">No failure_modes.json yet. Run <code>eval_scout cluster</code> on dev labels first.</div>`;
    return;
  }
  const mode = modes.find(m => m.id === ACTIVE_MODE_ID) || modes[0];
  ACTIVE_MODE_ID = mode.id;
  const val = label && label.mode_labels ? label.mode_labels[mode.id] : undefined;
  const holdoutTraces = visibleTraces();
  const checked = holdoutTraces.filter(t => {
    const l = STATE.labels[t.id];
    return l && l.mode_labels && Object.prototype.hasOwnProperty.call(l.mode_labels, mode.id);
  }).length;

  action.innerHTML = `
    <div class="section-label" style="margin-top:0;">Failure mode (${checked}/${holdoutTraces.length} checked)</div>
    <select id="mode-select" onchange="ACTIVE_MODE_ID=this.value;render()">
      ${modes.map(m => `<option value="${esc(m.id)}" ${m.id === mode.id ? 'selected' : ''}>${esc(m.id)} (n=${m.count})</option>`).join("")}
    </select>
    <div class="mode-banner" style="margin-top:10px;">
      <strong>${esc(mode.name)}</strong><br>${esc(mode.definition)}
    </div>
    <div class="section-label">Is this failure present in this holdout trace?</div>
    <div class="verdict-row">
      <button id="btn-mode-yes" class="btn fail ${val === true ? 'selected' : ''}" onclick="saveModeCheck(true)">
        Yes, failure <span class="kbd">Y</span>
      </button>
      <button id="btn-mode-no" class="btn pass ${val === false ? 'selected' : ''}" onclick="saveModeCheck(false)">
        No, absent <span class="kbd">N</span>
      </button>
    </div>
    <div class="nav-row">
      <button class="btn" onclick="step(-1)"><span class="kbd">K</span> Prev</button>
      <button class="btn primary" onclick="step(1)">Next <span class="kbd">J</span></button>
    </div>
    <div class="status-msg" id="status-msg"></div>
  `;
}

function renderTally() {
  const card = document.getElementById("tally-card");
  const counts = Object.entries(STATE.stats.tag_counts || {}).sort((a, b) => b[1] - a[1]);
  card.innerHTML = `
    <div class="section-label" style="margin-top:0;">Live failure tag counts</div>
    ${counts.length ? counts.map(([t, c]) => `<div class="tally-item"><span>${esc(t)}</span><strong>${c}</strong></div>`).join("")
      : `<div style="font-size:13px;color:var(--muted);">No tags yet.</div>`}
  `;
}

function toggleTag(tag) {
  if (DRAFT_TAGS.has(tag)) DRAFT_TAGS.delete(tag); else DRAFT_TAGS.add(tag);
  const trace = currentTrace();
  const label = trace && STATE.labels[trace.id];
  if (label) {
    saveVerdict(label.passed, false);
  } else {
    render();
  }
}

function onCustomTagKey(ev) {
  if (ev.key !== "Enter") return;
  ev.preventDefault();
  const val = ev.target.value.trim().toLowerCase().replace(/[^a-z0-9_-]+/g, "_");
  if (!val) return;
  DRAFT_TAGS.add(val);
  ev.target.value = "";
  const trace = currentTrace();
  const label = trace && STATE.labels[trace.id];
  if (label) saveVerdict(label.passed, false);
  else render();
}

async function saveVerdict(passed, advance = false) {
  const trace = currentTrace();
  if (!trace) return;
  const noteEl = document.getElementById("note-box");
  const note = noteEl ? noteEl.value : "";
  const res = await fetch("/api/label", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({
      trace_id: trace.id,
      passed,
      note,
      tags: Array.from(DRAFT_TAGS),
    }),
  });
  STATE = await res.json();
  if (advance) {
    const list = visibleTraces();
    if (IDX < list.length - 1) IDX += 1;
  }
  render();
  const msg = document.getElementById("status-msg");
  if (msg) msg.textContent = `Saved ${trace.id} (${passed ? "pass" : "fail"})`;
}

async function saveModeCheck(present) {
  const trace = currentTrace();
  if (!trace || !ACTIVE_MODE_ID) return;
  const res = await fetch("/api/mode-label", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({ trace_id: trace.id, mode_id: ACTIVE_MODE_ID, present }),
  });
  STATE = await res.json();
  const list = visibleTraces();
  if (IDX < list.length - 1) IDX += 1;
  render();
  const msg = document.getElementById("status-msg");
  if (msg) msg.textContent = `Saved ${trace.id}: ${ACTIVE_MODE_ID}=${present}`;
}

function step(delta) {
  const list = visibleTraces();
  if (!list.length) return;
  IDX = Math.max(0, Math.min(list.length - 1, IDX + delta));
  render();
}

function jumpUnlabeled() {
  const list = visibleTraces();
  const next = list.findIndex((t, i) => i > IDX && !STATE.labels[t.id]);
  if (next !== -1) { IDX = next; render(); return; }
  const first = list.findIndex(t => !STATE.labels[t.id]);
  if (first !== -1) { IDX = first; render(); }
}

document.addEventListener("keydown", (ev) => {
  const tag = (ev.target && ev.target.tagName) || "";
  if (tag === "TEXTAREA" || tag === "INPUT" || tag === "SELECT") {
    if (ev.key === "Escape") ev.target.blur();
    return;
  }
  const key = ev.key.toLowerCase();
  if (VIEW === "triage") {
    if (key === "p") { ev.preventDefault(); saveVerdict(true, false); }
    else if (key === "f") { ev.preventDefault(); saveVerdict(false, false); }
    else if (key === "n") { ev.preventDefault(); const el = document.getElementById("note-box"); if (el) el.focus(); }
    else if (key === "j" || ev.key === "ArrowRight") { ev.preventDefault(); step(1); }
    else if (key === "k" || ev.key === "ArrowLeft") { ev.preventDefault(); step(-1); }
    else if (key === "u") { ev.preventDefault(); jumpUnlabeled(); }
    else if (key >= "1" && key <= "6") {
      const idx = parseInt(key, 10) - 1;
      const tags = (STATE && STATE.suggested_tags) || [];
      if (tags[idx]) { ev.preventDefault(); toggleTag(tags[idx]); }
    }
  } else {
    if (key === "y") { ev.preventDefault(); saveModeCheck(true); }
    else if (key === "n") { ev.preventDefault(); saveModeCheck(false); }
    else if (key === "j" || ev.key === "ArrowRight") { ev.preventDefault(); step(1); }
    else if (key === "k" || ev.key === "ArrowLeft") { ev.preventDefault(); step(-1); }
  }
});

fetchState();
</script>
</body>
</html>
"""


def create_server(
    ws: Workspace,
    host: str = "127.0.0.1",
    port: int = 8765,
    annotator: str = "reviewer",
    traces_path: Path | None = None,
) -> ThreadingHTTPServer:
    store = AnnotatorStore(ws, annotator=annotator, traces_path=traces_path)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(data, ensure_ascii=True).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path in {"/", "/index.html"}:
                body = HTML_PAGE.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/api/state":
                self._send_json(store.state())
                return
            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8") if length else "{}"
            try:
                payload = json.loads(raw)
                if self.path == "/api/label":
                    self._send_json(store.save_label(payload))
                    return
                if self.path == "/api/mode-label":
                    self._send_json(store.save_mode_label(payload))
                    return
                self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)

    return ThreadingHTTPServer((host, port), Handler)


def serve_annotator(
    ws: Workspace,
    host: str = "127.0.0.1",
    port: int = 8765,
    annotator: str = "reviewer",
    traces_path: Path | None = None,
    open_browser: bool = True,
) -> None:
    server = create_server(ws, host=host, port=port, annotator=annotator, traces_path=traces_path)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}"
    print(f"Eval Scout annotator running at {url} (Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped annotator.")
    finally:
        server.server_close()
