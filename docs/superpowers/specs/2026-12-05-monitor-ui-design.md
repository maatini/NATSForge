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
- The UI is read-only on NATS. It does not publish, ack in a way that deletes, or create streams other than the existing `ensure_stream` on connect (same helper as the CLI).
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
  sidecars.py            # sandboxed ticket/plan/research reads
  templates/
    base.html
    index.html
    task.html
    not_found.html
    partials/
      task_table.html
      event_row.html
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
| GET | `/tasks/{task_id}/events` | Concatenated `event_row.html` for the task |
| GET | `/tasks/{task_id}/events/live` | `text/event-stream` |
| GET | `/static/*` | HTMX, SSE extension, CSS |

No JSON API. No POST/PUT/DELETE.

List: short id (first 8 chars of `taskId`), stage, gate, review, repairs, event count, created timestamp, link. Newest `created_at` first. Polling every 2s. Empty copy: `No factory tasks yet.`

Detail: full id, badges, ticket/worktree paths, pipeline strip, collapsible Ticket/Plan/Research, chronological event log with expandable JSON. Research block omitted without `factory.research.published`.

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
