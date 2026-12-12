# Monitor: Activity status line ("What is happening right now?") — Proposal

> **Status:** Phase 1 implemented (2026-12-12, operator GO same day):
> `monitor/activity.py` + status line, event-line model chips, stage-card
> Model fact, compact dashboard line. Phase 2 (payload snapshot in
> `agents/harness.py`) remains a proposal and needs separate GO.
> This spec is the gate required
> by `AGENTS.md` (scope freeze) and `docs/THREAT-MODEL.md`: it uses
> **no new event type and no new agent role** in its recommended variant,
> so no schema entry is needed for Phase 1. Phase 2 (optional payload
> fields) is described separately and also needs GO.

**Goal:** The monitor answers, at a glance and without opening raw JSON:
*was wird gerade gemacht* — which agent, doing what, with which model,
since when — plus, per event line, the model used and a plain-language
description of the action.

**Architecture (recommended):** Pure projection in `monitor/` over the
existing FACTORY events. No new store, no new evidence source, no
schema change in Phase 1. The monitor stays a read-only projection
(`AGENTS.md`: "Monitor code is a pure projection — no new store, no new
evidence source, no schema invention there").

**Tech stack:** unchanged — Python 3.11, FastAPI + Jinja2 + HTMX,
vendored, no JS framework, no SSE change. UI strings stay English.

---

## 1. Ist-Zustand (verified in tree, 2026-12-12)

The data is almost all already in the stream; the UI just does not
surface it:

| Fact | Evidence in tree |
|---|---|
| Every real LLM agent already publishes `model`, `provider`, `effort` on `factory.agent.started` | `agents/planner.py`, `tester.py`, `builder.py`, `reviewer.py`, `researcher.py`, `triage.py` (all six) |
| Fake agents publish `agent.started` **without** a model | `tests/fakes/fake_*.py` |
| The gate/verifier has no model (deterministic) | `agents/verifier.py` publishes `verifier.started` with only `worktree`/`pid` |
| `factory.tool.call` payload is only `{tool, toolUseId, summary}` — no model | `agents/harness.py:make_pre_tool_hook` |
| `summary` is evidence-safe and capped: path + ≤80-char command, ≤200 chars total, never file contents | `events/schema.py:summarize_tool_input` |
| The rendered event line for `agent.started` **drops** model/provider/effort (shows only PID + path) | `monitor/render_lines.py:_lifecycle_line` |
| Tool lines already become sentences via `_TOOL_VERB` ("Reads …", "Runs …") | `monitor/render_lines.py:_tool_text` |
| The progress bar shows only the stage name, elapsed-in-stage, idle age and a stale flag (>120 s silence) | `monitor/status.py:progress_view`, `STALE_AFTER_S = 120.0`, `monitor/templates/partials/progress_bar.html` |
| Nothing tracks *the last action* or *the current model* | `monitor/status.py:TaskSummary` has no such field |
| Refresh is already in place: task header + progress poll every 2 s, flow polls every 2 s, dashboard every 2 s | `monitor/templates/partials/task_header.html`, `flow.html`, `index.html` — all `hx-trigger="every 2s [document.visibilityState==='visible']"`, `hx-swap="outerHTML"` |
| ⚠️ Cross-provider fallback can silently switch model/provider mid-stage **without any event** | `agents/harness.py:run_query_with_fallback` / `fallback_options` (worktree WIP at time of writing) |

**Consequences**

1. A monitor-only Phase 1 can already show model + last action for all
   real runs and for the gate — no producer change needed.
2. Any model derived by the monitor from `agent.started` can become
   wrong after a silent fallback replay. Phase 2 (Section 6) exists
   precisely to make attribution evidence-carried instead of inferred.
3. `factory.tool.call` fires in **PreToolUse** — it proves an attempted
   call at publish time, not its result (`monitor/templates/partials/stage_card.html`
   already carries this honesty hint). The status line must therefore
   say "last attempted action + age", never "is currently executing X"
   as a fact. Silence between tool calls is an agent thinking; it is
   not a state the UI can distinguish from "stuck" — the existing
   stale wording ("may be thinking or stuck") stays.

## 2. Ziel / Nicht-Ziele

Goal — three surfaces, one derivation:

1. **Status line** on the task detail page (primary): current actor,
   current/last action in plain language, model, attempt, ages.
2. **Event lines**: every rendered event shows its action in words and,
   for LLM stages, the model that produced it.
3. **Dashboard row** (compact): same derivation, shortened — so the
   list answers "what is running right now?" without opening each task.

Non-goals (explicitly rejected, see Section 8): new heartbeat/activity
event types, token/cost display (not in the schema — the 2026-12-05
monitor spec already ruled: "the UI must not invent it"), browser-side
derivation in JS, SPA/websocket work, prompt/content display.

## 3. Vorschlag: so sieht es aus

### 3.1 Task detail — status line under the badges/progress bar

```text
● Builder · Writes …/src/app.py · deepseek-flash (openrouter · effort high)
  attempt 2 · 0m 42s in stage · last event just now
```

Variants (all English UI copy, same derivation):

| Situation | Status line |
|---|---|
| Queued, no stage yet | `Queued — waiting for orchestrator` |
| Agent started, no tool call yet | `Planner started · llama-… (provider) · thinking — no action yet (0m 08s)` |
| Tool call recent (<120 s) | `Tester · Runs pytest -q · <model> · last event just now` |
| Tool call older (≥120 s, stale) | `Last action: Builder · Reads …/app.py · <model> · no new events for 3m 10s — may be thinking or stuck` |
| Gate running | `Gate · runs the configured test command · deterministic — no model · 1m 05s in stage` |
| Repair | `Repair attempt 2 · Builder · <model> · reworking after gate reject` |
| Paused | `Paused · last action: …` (never stale-flagged) |
| Awaiting human | `Waiting for human decision · review needs_human` (existing precedence kept) |
| Done / cancelled / failed | terminal label as today (`Done`/`Finished`/`Cancelled`), action line switches to past tense / disappears |

Tone/stale behaviour reuses `progress_view` exactly as today
(`tone`, `active`, `stale`, `elapsed`, `idle_label`); this proposal
adds *content*, not new states.

### 3.2 Event lines (stage cards + raw list)

- `agent.started` line gains chips: `model <model>` `provider <provider>`
  `effort <effort>` (omitted when absent — fakes, legacy events).
  Today `_lifecycle_line` silently drops these fields.
- `tool.call` / `file.changed` lines keep today's verb sentence and
  gain the stage's model as a compact chip **once per distinct model
  in the stage run** — and again on the first line after a model
  change (fallback), so a changed model is visible at the exact event
  where it changed instead of repeating the chip on every line.
- Stage card header gains one fact line:
  `Model: <model> (provider · effort high · attempt 2)` —
  `— (deterministic, no model)` for the gate, `— (fake agent)` when
  the payload carries no model. Never blank-and-guessed.
- Raw-events table: add the derived action sentence above the payload
  `<details>` (model chip included); the raw JSON stays the ground
  truth below it. No column reshuffle needed.

### 3.3 Dashboard (compact)

Under the existing stage badge / mini progress:

```text
Builder · Writes …/src/app.py · deepseek-flash
```

One truncated line (`title=` = full sentence), only for active runs.
Settled runs keep today's row unchanged.

## 4. Derivation: one pure helper

New file `monitor/activity.py` (pure helper, per `AGENTS.md` "prefer
extracting pure helpers over growing `status.py`/`render.py`").
It consumes the same event list `summarize()` already walks and
returns:

```python
@dataclass(frozen=True)
class Activity:
    role: str                 # canonical: verifier -> gate
    action_text: str          # plain-language, present/past tense as appropriate
    detail: str = ""          # raw summary/path, for title=""
    model: str | None = None
    provider: str | None = None
    effort: str | None = None
    event_type: str = ""      # source event, for tests/debugging
    at: str | None = None     # timestamp of the source event
    attempted: bool = False   # True for tool.call (PreToolUse)
```

**Rules** (stream order decides, never timestamps — same invariant as
`monitor/flow.py`; nothing is inferred that is not in the events):

1. Walk events; remember the last `agent.started`/`verifier.started`
   per open stage → current model triple for that stage.
2. The activity is the **last relevant event of the currently open
   stage** (open = same open-roles logic as `summarize()`):
   `agent.started` → "started · waiting for first action";
   `tool.call` → verb sentence via the existing `_TOOL_VERB` mapping
   (moved/shared, not copied — one place in `monitor/render_lines.py`);
   `file.changed` → "Changed `<path>` · diff …";
   `plan/research.published` → "… published";
   `output.published` → "captured test/agent output".
3. Terminal/paused/human precedence is **unchanged** from
   `progress_view`: cancelled > awaiting-human > output-terminal >
   settled > paused > running stage > queued. The activity only
   fills the running/paused/queued branches; it never overrides a
   terminal verdict.
4. Attempt/model-change: a second `agent.started` for the same role
   replaces the model triple and marks `model_changed=True` on the
   next activity (rendered as a "model changed → …" chip).
5. `summarize()`/`progress_view()` expose it additively
   (`progress["activity"]`), so existing templates/tests keep working;
   the dashboard and the detail page consume the identical dict.

**Placement:** the status line is rendered **inside**
`partials/task_header.html` (which already polls every 2 s with
`hx-swap="outerHTML"`), as part of the progress block — *not* as a new
polling target. If it ever gets its own partial/route, the
one-root-element rule applies (exactly one root matching the swap
target, or siblings accumulate on every poll).

## 5. Phase 1 — monitor-only (recommended first step)

No producer, schema, or orchestrator change. Files:

| File | Change |
|---|---|
| `monitor/activity.py` | **new** — pure derivation (Section 4) |
| `monitor/status.py` | `progress_view()` gains an `activity` entry; `TaskSummary` optionally carries the model triple of the open stage |
| `monitor/render_lines.py` | `_lifecycle_line`: `agent.started` chips for model/provider/effort; tool/file lines accept the stage model from the flow run |
| `monitor/flow_build.py` | `StageRun` gains `model/provider/effort` captured from its `agent.started` event (stage-card header fact) |
| `monitor/templates/partials/progress_bar.html` | status line markup (reuses `.progress-meta`, `.chip`, tone classes) |
| `monitor/templates/partials/stage_card.html` | Model fact in the header/`Order` facts |
| `monitor/templates/partials/task_table.html` | compact activity line for active runs |
| `monitor/static/app.css` | minimal: a `.activity` line style only; reuse existing chip/badge/progress classes |

Legacy/fake runs without a model render `—` (or omit the chip) —
missing fields stay missing (`monitor/flow.py` invariant).

## 6. Phase 2 — evidence-carried model (optional, needs GO)

Phase 1 *infers* the model of a `tool.call` from the preceding
`agent.started`. That inference breaks when the harness silently
replays a prompt on a fallback provider/model
(`run_query_with_fallback`). Two producer-side options, both
**without a new event type**:

- **Option A (preferred): model snapshot on tool events.**
  `agents/harness.py` — the single place that publishes
  `tool.call`/`file.changed` — adds optional `model`/`provider`/
  `effort` keys to those two payloads, threaded through
  `make_hooks(...)` and updated when `fallback_options()` swaps the
  session. `validate_event` does not restrict payload keys, so old
  events stay readable and no schemaVersion bump is needed. Monitor
  then *reads* attribution instead of inferring it, and a fallback
  becomes visible at the first tool call on the new model.
- **Option B: second `agent.started` on fallback** with
  `"fallback": true`, new model triple. Semantically clean, but every
  consumer counts `agent.started` (attempt counters in
  `monitor/status.py`, verifier expectations) — each must learn to
  ignore-or-handle the flag. More invasive than A.

A new event type (`factory.agent.fallback`) was considered and
rejected for now: it would need a closed-schema entry, a Threat Model
entry, checks in every consumer, and it still would not attribute
the tool calls between the original start and the fallback.

Phase 2 also covers the fakes: `tests/fakes/fake_*.py` publish
`agent.started` without a model; adding `"model": "fake"` there makes
demo runs show `fake` instead of `—` (nice-to-have, not a blocker).

## 7. Security / threat notes

- Model/provider/effort strings are **already** in the stream
  (`agent.started`) and the monitor is localhost-only
  (`127.0.0.1`, `TrustedHostMiddleware`); displaying them adds no new
  exposure category. Phase 2 must carry only those three strings —
  never keys, key-env values, or `base_url`. Provider *name* is
  already published today; keep it that way.
- Action text reuses the already-capped `summary`
  (`summarize_tool_input`: Bash command ≤80 chars, total ≤200, file
  contents never dumped) and the existing path shortening
  (`shorten_path`/`shrink_in_text`). No new text source enters NATS.
- Jinja autoescape stays on; model/action strings render as text,
  never HTML. No new endpoints, no new POSTs, monitor publish
  behaviour unchanged.

## 8. Rejected alternatives

| Alternative | Why not |
|---|---|
| New `factory.activity`/heartbeat event per thinking step | Stream is capped (10 000 msgs / 7 d); heartbeats would flood it, still cannot prove "is executing", and need schema + threat-model entries |
| Browser JS derives the line from SSE events | Duplicates the one derivation in a second place; the 2 s poll already re-renders it |
| Token/cost per stage or event | Not in the schema; existing spec ruling: UI must not invent usage data |
| Model of *every* line repeated in full | Noise; stage header + chip-at-change (Section 3.2) shows the same information with a third of the pixels |

## 9. Test plan (when implemented; NATS-free, per repo rules)

Extend — not duplicate — the canonical matrices:

- `tests/test_monitor_progress.py`: activity derivation per stage;
  stale → past-tense "Last action:"; paused/awaiting-human/done
  precedence unchanged; queued; gate shows "no model".
- `tests/test_monitor_render.py`: `agent.started` line carries
  model/provider/effort chips; legacy line without them unchanged;
  tool line chip appears once and again after a model change.
- `tests/test_monitor_flow.py`: `StageRun` model captured from
  `agent.started`; absent for fakes.
- `tests/test_monitor_app.py` (via `create_app(index=...)` injection):
  detail page contains the status line with model + action; dashboard
  row for an active run; polling partial keeps exactly one root.
- Phase 2 only: `tests/test_harness.py` (canonical policy matrix) —
  hook publishes the model snapshot; after a fallback swap the next
  `tool.call` carries the fallback model. `tests/test_schema.py`:
  events with the extra optional payload keys still validate.

## 10. Acceptance criteria

1. On a running task the operator reads, without expanding anything:
   who, doing what (last attempted action), with which model, since
   when — and whether the line is stale.
2. Every stage card names its model (or explicitly "no model" /
   "fake") without opening raw JSON.
3. A model change mid-stage is visible as such, at the event where
   it happened.
4. Legacy events and fake-agent runs render unchanged (no invented
   model, no crash on missing fields).
5. `mise run lint && mise run typecheck && mise run test` green;
   no new event type, role, launch path, store, or endpoint.

## 11. Offene Entscheidungen für den Operator

1. **Phase 1 jetzt, Phase 2 später?** (Empfehlung: ja — Phase 1 alone
   delivers the status line; Phase 2 only becomes *necessary* for
   correct attribution once the silent fallback in `agents/harness.py`
   lands un-evented.)
2. **Model chip on every tool line, or only stage header + at change?**
   (Empfehlung: header + at change, Section 3.2.)
3. **Dashboard line only for active runs** — or also the last action
   of settled runs? (Empfehlung: active only, keeps the list scannable.)

Effort estimate: Phase 1 ≈ ½–1 day including tests; Phase 2 ≈ ½ day
(additional, mostly `agents/harness.py` + hook threading).
