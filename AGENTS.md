# NATSForge — guidance for coding agents

NATSForge runs a deterministic preflight followed by read-only triage.
Classification selects the workflow and budgets in `orchestrator/classification.py`
and `orchestrator/strategies.py` (catalog v3). The implement workflow continues
through optional research, planning, testing, building, a deterministic gate,
review, a sealed receipt and optional apply. Output workflows end earlier.
Agents run as separate processes. NATS JetStream (stream `FACTORY`) records
evidence. The pipeline also passes files such as plans between stages.
Entry points include `orchestrator/` (pipeline, worker, gate, apply), `agents/`
(six model roles, deterministic verifier and shared guards in `harness.py`),
`events/schema.py` (closed event schema) and `monitor/` (FastAPI, Jinja2, HTMX).
The monitor projects evidence and can request runs via subprocess or queue.

Read `README.md` for setup, `docs/README.md` for the operator guides and printable sheets, `docs/THREAT-MODEL.md` for the security
model, and `docs/superpowers/specs/` for design specs. `HANDOFF.md` is a
local, gitignored session log — it may not exist in your clone and is never
committed; do not rely on it.

## Environment — always via mise

System `python3` has no pytest. Use the project venv through mise:

```bash
mise trust && mise install
mise run install     # uv pip install -r requirements.txt
mise run test        # fast suite, no NATS needed (~20 s)
mise run lint        # ruff check .
mise run typecheck   # mypy (agents, events, orchestrator, monitor)
mise run coverage    # fast suite with the 85 % floor
mise run test:all    # + integration tests against an isolated live NATS
mise run bench:stream # optional, separate load matrix (up to 1M messages)
```

`requirements.txt` is the single dependency source (exact `==` pins).
`pyproject.toml` holds only tool config (ruff/mypy/coverage) — there is no
`[project]` table and no build; do not add packaging. Code targets Python
3.11; UI strings are English, chat/docs may be German.

## Working rules

- **Scope freeze (MVP hardening plan `docs/superpowers/plans/2026-12-11-mvp-plan-punkte-4-8.md`):** until Phase 4 lands, no new strategies, agent roles, event types, or UI features — bugfixes and plan tasks only. New event types/roles/launch paths require a spec in `docs/superpowers/specs/` plus a Threat Model entry. Launch entry points are frozen at three (CLI, worker, monitor subprocess), all building runs through `orchestrator/run_spec.py`.

- **Test first, run the fast suite before you finish.** During local iteration
  `mise run test:changed` selects only the affected fast tests from the
  working-tree diff via the import graph (`-- --list`, `--base REF`); shared
  config, fixtures or unknown paths fall back to the full fast suite. Before
  finishing still run `mise run test`. Tests requesting the
  `nats_url` fixture are auto-marked `integration` (`tests/conftest.py`) —
  keep new unit tests NATS-free using the fakes in `tests/fakes/` and the
  `create_app(index=...)` injection for monitor tests.
- **Keep policy in one place.** Shared guards live in `agents/harness.py`
  and `orchestrator/policy.py`; gate/verifier logic in `agents/verifier.py`
  + `orchestrator/changeset.py`. Do not copy a guard into a second agent —
  security fixes must land once. `tests/test_harness.py` is the canonical
  policy matrix; guard tests keep only entry-point-unique cases.
- **Model routing.** Keep local `models.toml` and provider keys out of Git.
  `orchestrator/models.py` resolves role settings. Class floors can raise
  effort after triage. Check real agent parsers in `tests/test_agent_effort.py`
  when changing pipeline arguments, since the fakes have their own parsers.
- **Fail closed.** Reviewer verdicts other than an explicit `passed` are
  `unavailable`; pytest exit 5 never passes the gate; unknown strategy ids
  raise instead of falling back (`orchestrator/strategies.py`).
- **Evidence rules:** new event types need a closed-schema entry in
  `events/schema.py`; `event_subject()` inserts the task ID after `factory.` with the
  payload `type` authoritative. Monitor evidence views are pure projections — no new
  store, no new evidence source, no schema invention there.
- **No git writes from agents.** Builder bash must never run
  `git commit/push/merge`; the factory itself never commits. Apply copies a
  sealed changeset into the target repo — it is not a merge.
- **Monitor UI:** HTMX served locally, no SPA/build step/npm/CDN. Polling
  partials (`hx-swap="outerHTML"`) must have exactly one root element
  matching the swap target, or siblings accumulate on every poll.
- **Size budgets:** `scripts/check_ratchets.py` checks 900 lines per module
  and 180 per function, including subdirectories. Prefer
  extracting pure helpers (as in `monitor/status.py`, `monitor/flow.py`)
  over growing them further.
- Do not commit `targets/` working copies (gitignored; only `.gitkeep`
  and `README.md` are tracked), `.factory-worktrees/`, `.nats-store/`, or a
  stray `uv.lock` (requirements.txt is canonical; `uv.lock` is gitignored
  on purpose). `examples/` holds ticket markdown only.

## Before committing

Run `mise run lint && mise run typecheck && mise run test`, then check
`git status` — the working tree often carries unrelated session changes;
stage only your own files. Never start the host UI, run Wave 5, or
commit/push/merge without an explicit operator GO.
