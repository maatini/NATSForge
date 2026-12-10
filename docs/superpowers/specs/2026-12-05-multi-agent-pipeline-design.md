# NATSForge Multi-Agent Pipeline — Design Spec

> **Status:** lock (2026-12-05). Repo copy of the conversational design lock.
> Implementation plan lived in the session `plan.md`; this file is Part A only.

**Goal:** Extend NATSForge from Builder→Verifier into Planner→Tester→Builder→Gate→Reviewer, with optional Researcher, stream-only repair, and sidecar plan/research.

**Architecture:** New agent processes as sibling modules. Orchestrator runs a stage list. Plan/research live under `{worktree_root}/_meta/{taskId}/`, never in the git worktree. Gate is deterministic. Reviewer may only reject. Repair re-runs only Builder+Gate.

**Tech Stack:** Python 3.11, pytest, nats.py, Claude Agent SDK, mise.

---

## 1. Goal

One ticket run with fakes (no API key) produces the new event chain on JetStream `FACTORY` and exit 0. Live `mise run run` uses the new default pipeline. Isolation rulings stay intact.

## 2. Rulings

- NATS JetStream is the only evidence source.
- Gate and Reviewer receive no ticket, no plan path, no research path.
- Merge = print + exit 0/1; `--apply` copies the gated worktree diff into `--repo` without a commit; no git merge/commit/push by the factory.
- Builder Bash allowed in the worktree; `git commit|push|merge` denied.
- Researcher is the only agent with WebSearch/WebFetch.
- Chat German, agent files English.
- No Host / Wave 5 / Commit / Push / Merge without GO.

## 3. Pipeline

Default: Planner → Tester → Builder → Gate → Reviewer.

`--researcher [module]` prepends Researcher. Default off.

Repair (`--max-repairs` default 2, `FACTORY_MAX_REPAIRS`): only on `factory.gate.rejected` **after at least one Builder attempt**. Re-runs Builder then Gate. Publishes `factory.repair.started` (`attempt` 1-based, `reason`). Reviewer-Reject ends the run. Tester-RED failure publishes `factory.gate.rejected` and skips Builder (no repair).

Sidecars: `{worktree_root}/_meta/{taskId}/plan.md` and optional `research.md`. `--cleanup` also removes `_meta/{taskId}` and `_sources/{taskId}`.

## 4. Agents

**Researcher** (`agents/researcher.py`, optional): `--task-id --worktree --ticket --nats-url --max-turns --output`. Tools: Read, Glob, Grep, WebSearch, WebFetch. Writes `--output` in-process. Events: started, tool.call, `research.published`, finished. `agentId=researcher`.

**Planner** (always): `--task-id --worktree --ticket --nats-url --max-turns --output [--research]`. Tools: Read, Glob, Grep. Writes `--output` in-process. Events: started, tool.call, `plan.published`, finished. Missing plan or crash → reject, no Tester.

**Tester** (always): `--task-id --worktree --ticket --nats-url --max-turns --plan [--research]`. Tools: Read, Glob, Grep, Write, Edit, Bash. Write/Edit only under the `write_roots` from `factory.toml` (see `2026-12-05-target-test-contract-design.md`). Same Bash git/cwd guard as Builder. Orchestrator requires the frozen test command to be non-green after Tester; default pytest greens are `0` and `5`. A green exit → reject, no Builder. Collection errors (for example missing `add()`, exit 2) count as red.

**Builder:** add `--plan` (required), `--research` optional, `--repair-reason` optional. Tools unchanged.

**Gate** (`agents/verifier.py`): LLM path removed. Pass iff the frozen test command is green **and** non-empty diff **and** every diff path has a `factory.file.changed` (path suffix match). The command and green exits come from `factory.toml` (see `2026-12-05-target-test-contract-design.md`). No ticket/plan/research. Does not import builder.

**Reviewer:** `--task-id --worktree --nats-url --max-turns`. Tools: Read, Glob, Grep, Bash. `REVIEW: PASSED|REJECTED`. Missing line → pass. No API key → pass. Crash / no review event → orchestrator reject. Does not import builder/tester/planner.

## 5. New subjects

`factory.research.published`, `factory.plan.published`, `factory.repair.started`, `factory.review.passed`, `factory.review.rejected`. Closed set: unknown types still invalid.

## 6. Orchestrator CLI

`--planner` default `agents.planner`; `--tester` `agents.tester`; `--reviewer` `agents.reviewer`; `--researcher` nargs=`?` const=`agents.researcher` default off; `--max-repairs` default 2. Exit 0 iff latest gate passed **and** `factory.review.passed` exists. Print `review:` and `repairs:`. `--timeout` per stage including repair Builders.

## 7. Fakes

- `fake_researcher.py` — canned `--output`, `research.published`
- `fake_planner.py` — plan from ticket first line, `plan.published`
- `fake_tester.py` — `tests/test_utils.py` with `add(2,3)==5`
- `fake_builder.py` — only `add()` in `utils.py`. `FAKE_BUILDER_SKIP=1`: first run writes `{worktree}/.repaired` stamp and skips impl; second run implements
- `fake_verifier.py` — unchanged; `FAKE_GATE=reject`
- `fake_reviewer.py` — `review.passed`; `FAKE_REVIEW=reject` → `review.rejected`

## 8. Out of scope

Automatic merge (the explicit `--apply` copy is in scope), queue, parallel worktrees, scribe, social preview, `.nats-store` delete, Host, Wave 5, commit/push unless later GO.
