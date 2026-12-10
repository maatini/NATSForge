# NATSForge Monitor UI — Design Spec

> **Status:** lock (2026-12-05). Conversational design lock (sections 1–5).
> Implementation plan lived in the session `plan.md`; this file is Part A only.

**Goal:** A localhost HTMX UI that lists factory tasks from JetStream, shows one run in detail (pipeline, events, sidecars), and follows live events, without becoming a second evidence store.

**Architecture:** FastAPI + Jinja2 + HTMX inside the existing `monitor/` package. An in-memory `EventIndex` is a rebuildable projection of stream `FACTORY`. The CLI monitor stays. The UI never publishes to NATS and never starts agents.

**Tech Stack:** Python 3.11, FastAPI, Uvicorn, Jinja2, HTMX 2 (vendored) + SSE extension, existing `nats.py` / `events.schema` / `orchestrator.nats_client`.

---

## 1. Goal

An operator on the same machine as NATS and the orchestrator can:

1. Open `http://127.0.0.1:8765/` and see every task currently in stream `FACTORY`.
2. Open a task and see derived pipeline status, the event chain, and Ticket / `plan.md` / `research.md` when those files still exist on disk.
3. Watch a running task: new events appear without a full page reload.
4. Retrieve a finished task the same way (replay from the index).

Success for the first slice: with a fake pipeline run on the test NATS, the list shows the task, the detail page shows the event types in order plus a readable ticket/plan when files exist, and a live SSE connection appends a new event row when one is published.

## 2. Rulings

- NATS JetStream remains the only evidence source. `EventIndex` is a projection: discarded on process exit, rebuilt from a full replay, then followed with `DeliverPolicy.NEW`.
- The UI publishes run-control and human-decision events. An explicit **Delete** is irreversible operator hygiene: it purges `factory.<taskId>.>` plus matching `factory.command.requested`, drops the in-memory index immediately, and removes local `_runs` / `_tickets` / `_meta` / worktree artifacts. It does not un-apply a receipt in the target repo. Active and queued runs must be cancelled first. `mise run nats:reset` remains the whole-stream hammer. The UI still does not ack in a way that deletes, and it does not create streams other than the existing `ensure_stream` on connect.
- CLI `python -m monitor.cli` is unchanged in flags and output.
- Bind `127.0.0.1` only. No authentication.
- Agent isolation is unchanged. Gate and Reviewer still do not receive the ticket. The UI shows ticket/plan to the human operator.
- Sidecar and ticket bodies are **plain text**, HTML-escaped. No Markdown render.
- No worktree file browser, no git diffs, no starting a run from the UI.
- UI copy is English (same language as the CLI monitor).
- Chat German, agent files and UI strings English.
- No Host / Wave 5 / Commit / Push / Merge without GO.

## 3. Architecture

```text
monitor/
  cli.py                 # unchanged behaviour
  app.py                 # FastAPI app, lifespan, routes
  index.py               # EventIndex: replay + follow + queries
  status.py              # pure TaskSummary derivation from a task's events
  flow.py                # stage segmentation of one task's event chain
  render.py              # event lines and stage cards for the templates
  sidecars.py            # sandboxed ticket/plan/research reads
  templates/
    base.html
    index.html
    task.html
    not_found.html
    partials/
      task_table.html
      event_row.html
      event_line.html
      flow.html
      run_context.html
      stage_card.html
      nats_banner.html
  static/
    htmx.min.js          # HTMX 2.0.8, vendored
    sse.js               # htmx-ext-sse 2.2.4, vendored
    app.css
```

Start: `mise run ui` → `uvicorn monitor.app:app --host 127.0.0.1 --port 8765`.
Port override: `MONITOR_PORT` (default `8765`). NATS URL: existing `NATS_URL`.

Lifespan:

1. `connect_js(NATS_URL)` (creates stream if missing, same as today).
2. Construct `EventIndex`, `await index.rebuild()`, start `index.follow()` as a background task.
3. On shutdown: cancel follow, close NATS.

If connect fails at startup, the app still serves HTML with `nats_ok=False`. A background retry reconnects and then rebuilds.

`orchestrator.nats_client` stays the only NATS I/O module. `replay_all_events(js) -> list[dict]` sits next to `replay_task_events`. `follow_task_events` stays for the CLI.

Factory for tests:

```python
def create_app(
    *,
    nats_url: str | None = None,
    worktree_root: Path | None = None,
    index: EventIndex | None = None,
) -> FastAPI: ...
```

When `index` is passed, lifespan does not connect to NATS.

## 4. Pages and routes

| Method | Path | Response |
| --- | --- | --- |
| GET | `/` | Full list page (`index.html`) |
| GET | `/partials/tasks` | `task_table.html` fragment (polling target) |
| GET | `/tasks/{task_id}` | Full detail page, 404 if unknown |
| GET | `/tasks/{task_id}/flow` | `flow.html` fragment, 404 if unknown |
| GET | `/tasks/{task_id}/events` | Concatenated `event_row.html` for the task |
| GET | `/tasks/{task_id}/events/live` | `text/event-stream` |
| GET | `/static/*` | HTMX, SSE extension, CSS |

No JSON API. No POST/PUT/DELETE.

List: short id (first 8 chars of `taskId`), stage, gate, review, repairs, event count, created timestamp, link. Newest `created_at` first. Polling every 2s. Empty copy: `No factory tasks yet.`

Detail: full id, badges, run context with path scope, derived stage cards, collapsible Ticket/Plan/Research, chronological raw event table with expandable JSON. Research block omitted without `factory.research.published`. While the task runs, the stage-card block polls `/tasks/{task_id}/flow` every 2s and stops after `factory.task.completed`.

## 5. TaskSummary derivation

Pure functions in `monitor/status.py`. See `RoleState`, `TaskSummary`, `summarize` in that module.

`stage`: `done` if completed; else last open role (`verifier`→`gate`); else `queued`.

`roles` always includes planner, tester, builder, gate, reviewer; prepend researcher only when that task has at least one researcher event.

Defaults: `gate=pending`, `review=missing`, `repairs=0`.

## 6. EventIndex

In-memory map `task_id -> list[event]`. `rebuild` from `replay_all_events`. `follow` appends parsed live messages. `wait_for_event` wakes SSE generators.

## 7. SSE protocol

`Last-Event-ID` or query `after`: send events with index `>` that value, then live. After `factory.task.completed`, send `event: done` and close. HTML fragments are single-line `data:` fields.

## 8. Sidecar sandbox

`read_sidecar(kind, events, worktree_root)` for `ticket|plan|research`. Allow only ticketPath equality (ticket) or path inside `FACTORY_WORKTREE_ROOT` (plan/research). Cap 256 KiB. Missing/denied → `None`.

## 9. Errors and HTML safety

Jinja autoescape on. NATS down: HTTP 200, banner `NATS disconnected`. Malformed stream messages skipped. No stack traces in HTML.

## 10. Look

One `app.css`. System UI font, badge colors. No npm, no Tailwind, no CDN at runtime. English strings.

## 11. Out of scope

Auth, LAN bind, Markdown rendering, worktree/diff browser, start/stop factory from the UI, replacing the CLI, Playwright, OpenTelemetry, Host, Wave 5, commit/push unless later GO, GitHub social preview, deleting `.nats-store`.

## 12. Flow view (derived stage history)

Added after the first slice. Pure derivation in `monitor/flow.py` + `monitor/render.py`; no event-schema change.

`build_flow(events, worktree_root=...)` walks the stream in order and cuts it into `StageRun`s. A run opens on `factory.agent.started` (or `factory.verifier.started`), on `factory.repair.started` as a synthetic `repair` run, and on a stage event without a start. The next start closes the open run. `factory.task.completed` closes all open runs as `incomplete`. Stream order is authoritative; no sorting by timestamp.

Stage cards are `<details>` elements. They start closed. The compact flow list stays visible; a list number opens the matching card. Inside a card the Work lines show event type, full detail text, toolUseId, and JSON. Gate and Reviewer cards state that they do not receive the ticket or plan.

Each stage card answers five questions:

| Block | Question | Source |
| --- | --- | --- |
| Order | What was the stage told? | `plan.published`, ticket use, `research.published` |
| Work | What did it actually do? | `tool.call`, `file.changed` in stream order |
| Artifacts | What did it leave? | `file.changed` path, `diffSize`, `diffHash` |
| Result | How did it end? | `agent.finished`, `gate.*`, `review.*` |
| Header | When, how long, which attempt? | first/last event of the run |

Path scopes: a path inside the task worktree is labelled `git worktree`, a path inside `_meta/{taskId}` is labelled `sidecar (inside worktree)`, everything else is `outside worktree`. Displayed paths are shortened with a middle ellipsis; the full path stays in the `title` and in the copy button.

Honesty markers: every tool line carries the hint that `factory.tool.call` fires in PreToolUse, so a denied call looks like an executed one. A reviewer pass without `agent.finished` is labelled as a fallback pass without model review.

The raw event table stays below the flow, inside a horizontal scroll container. It remains the unrendered ground truth.

## 13. Operator guidance improvements (2026-12-10, P0–P2)

Pure projections over existing evidence; no schema change, no new store:

- **Next-action bar** at the top of the task page: one derived next step (decide / apply / repair / watch) with anchor links. Derived in `monitor/app.py` from summary + run handle + changes view.
- **Pipeline stepper** above the flow list plus per-stage waterfall bars (offset/duration share of the run). Deliberately a flat stepper, not a DAG graph: the pipeline is linear with repair loops, so a graph would invent structure.
- **Apply checklist** (gate, review/human binding, sealed receipt, worktree, receipt target) replaces the single reason sentence; the reason stays as the fallback line.
- **Human-decision context**: repo, sealed changeset short hash and file count are shown *before* deciding, with a diff anchor.
- **Diff ergonomics**: +/- line classification and totals in `monitor/files.py`, expand/collapse all, no-wrap toggle.
- **Attention inbox** on the dashboard (waiting humans, long-running, recent failures), status sort (newest/oldest/longest), relative ages, repair action in the list for known finished runs.
- **Filters** for flow lines (mode + text) and raw events (text + failures only).
- **Live transparency**: `updated` stamps, NATS status in the header, polling paused while the tab is hidden (`document.visibilityState` trigger condition), `aria-live` announcements plus optional browser notifications and a title badge when a human decision is pending.
- **New-run presets**: example tickets from `examples/*.md`, detected test-command hint per repo, last-used values in `localStorage`, example CTA in the empty dashboard state. Dashboard filter state is mirrored into the URL via `history.replaceState`.
- **Sources**: line numbers and copy-text buttons (plain text stays unrendered).

Explicit non-goals (considered, rejected): SPA framework / build step, DAG graph view, side-by-side diff, xterm console, and per-stage cost/token badges — usage data is not part of the event schema, so the UI must not invent it.
