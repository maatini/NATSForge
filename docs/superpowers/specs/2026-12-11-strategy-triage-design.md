# NATSForge Strategy Triage — Design Spec

> **Status:** proposal (2026-12-11). Decision draft; implementation
> starts only after approval of this spec (§13) and a written plan.
> Amends `2026-12-05-multi-agent-pipeline-design.md`; builds on
> `2026-12-05-target-test-contract-design.md` (preflight).

**Goal:** Before the first LLM turn, a deterministic triage decides
whether a ticket fits the factory and which execution strategy runs
it. Every decision, including every rejection, lands as evidence on
the FACTORY stream. The catalog of strategies is fixed in code before
any selection logic exists.

**Architecture:** A closed strategy registry in
`orchestrator/strategies.py`. `Pipeline.__init__` resolves an operator
hint and a deterministic preflight decision before any NATS connection.
The planner confirms or contradicts the semantic fit inside the
existing plan schema. `_run_stages` walks the stage list of the chosen
strategy instead of the global `STAGES` tuple. Gate, Reviewer and
Apply stay isolation-separated and unchanged in their contracts.

**Tech Stack:** Python 3.11, existing pytest suite, NATS JetStream
evidence only. No new agent process in v1.

---

## 1. Goal

Today every run executes one fixed sequence — Planner, Tester,
Builder, Gate, Reviewer, with an optional Researcher prepended by a
CLI flag. A ticket that cannot pass a test gate (an open research
question, documentation without a declared check) still burns planner
and tester turns and ends in a gate reject with a misleading reason.
A preflight failure today raises before any NATS connection exists,
so the rejection leaves no evidence and stays invisible in the
monitor.

Success for this slice:

1. Every started run carries a `strategyId` and `strategyCatalogVersion`
   in `factory.task.created` and in the durable checkpoint.
2. A deterministic rejection is a published event chain
   (`task.created` → `triage.rejected` → `task.completed`) with a
   machine-readable reason code, visible in the monitor, with zero
   agent turns spent.
3. The four v1 strategies run end to end with the fake agents:
   `implement`, `research-only`, `docs`, `reject`.
4. The default path (`implement`, no hint, Python target) behaves
   byte-for-byte as today: same events, same exit codes, same resume
   semantics.

## 2. Rulings

- NATS JetStream remains the only evidence source. A triage decision
  that is not an event does not exist.
- Hard rejection is deterministic only. An LLM never produces the
  terminal `reject` outcome in v1 (§7).
- Gate and Reviewer still receive no ticket, no plan path, no
  research path. Strategy selection never widens their inputs.
- The strategy catalog is closed in code. Unknown strategy ids are a
  contract error, never a fallback to `implement`.
- Merge = print + exit 0/1/2 as today; no git merge/commit/push by
  the factory. `research-only` never applies (§3, §6).
- Chat German, agent files and UI strings English.
- No Host / Wave 5 / Commit / Push / Merge without GO.

## 3. Strategy catalog (layer 0)

New module `orchestrator/strategies.py`. The catalog is data, not
behavior scattered across stages.

```python
CATALOG_VERSION = 1

@dataclass(frozen=True)
class Strategy:
    id: str
    stages: tuple[str, ...]        # subset of STAGES, in run order
    gate_mode: str                  # "tester-red" | "contract" | "none"
    terminal: str                   # "merge" | "output" | "reject"
    allow_researcher: bool = False
    allow_repair: bool = True
    allow_apply: bool = True
```

Catalog v1:

| id | stages | gate_mode | terminal | researcher | repair | apply |
| --- | --- | --- | --- | --- | --- | --- |
| `implement` | plan, test, build_gate, review, sealed | `tester-red` | `merge` | optional | yes | yes |
| `research-only` | research, plan | `none` | `output` | required | no | no |
| `docs` | plan, build_gate, review, sealed | `contract` | `merge` | optional | yes | yes |
| `reject` | — | `none` | `reject` | — | — | — |

Rules:

- `STAGES` stays the resume/checkpoint vocabulary. A strategy's
  `stages` is a subsequence of `STAGES` minus `created`/`done`;
  `_run_stages` iterates the strategy list and checkpoints with the
  same `_advance` mechanism.
- `docs` differs from `implement` in exactly two places: the Tester
  stage is skipped, and the Gate runs with the target's declared
  command as a plain green check (`gate_mode="contract"`), without
  the tester lock. The lock file is not written; the verifier's
  lock check is skipped for this mode. Everything else (changeset
  publication, review hash binding, sealing, apply) is shared code.
- `research-only` terminates after the plan stage. Its output is the
  published research/plan sidecar pair; the terminal event carries
  the artifact references (§6). No worktree change is expected, but
  none is forbidden either — the changeset hash is still
  checkpointed.
- `reject` has no stages. It exists so the triage layer can name the
  outcome in the same vocabulary as every other run.
- A strategy may not declare `review` without a gate stage before
  it, and may not declare `sealed` without `review`. The registry
  validates the catalog at import time; a malformed catalog is a
  programming error that fails fast in tests.

Deferred to v2 (own spec, touches tester-lock semantics):
`refactor` (baseline-green instead of tester-RED) and `test-only`
(tester without builder).

## 4. Deterministic triage (layer 1)

`preflight()` in `orchestrator/target_contract.py` already returns
`(errors, warnings)`. It grows a typed decision; the plain tuple
stays for existing callers during the slice.

```python
@dataclass(frozen=True)
class TriageDecision:
    outcome: str                    # "run" | "reject" | "needs_human"
    reason_code: str | None         # §8 taxonomy; None when outcome == "run"
    reason: str                     # human-readable, English
    suggested_strategy: str | None  # "implement" | "research-only" | "docs"
    warnings: tuple[str, ...] = ()
```

Resolution order in `Pipeline.__init__` (before any NATS connection,
exactly where `load_contract`/`preflight` run today):

1. **Operator hint wins.** `--strategy <id>` (catalog id or `auto`,
   default `auto`) is recorded verbatim. An explicit id skips the
   deterministic reject — except `missing_contract` structural
   errors, which still abort (§8 note). The    hint wins over the `missing_contract`, `empty_repo` and
   `stack_mismatch_hint` outcomes; `repo_missing`,
   `invalid_contract` and `gate_binary_missing` still abort (§8
   note). The hint is evidence, not trust: it lands in
   `task.created`.
2. **`auto` runs the deterministic checks:**

   | Check | Outcome | Reason code |
   | --- | --- | --- |
   | repo does not exist | reject | `repo_missing` |
   | `factory.toml` invalid | reject | `invalid_contract` |
   | non-Python stack marker, no `factory.toml` | reject | `missing_contract` |
   | gate binary missing | reject | `gate_binary_missing` |
   | empty repo, no `factory.toml` | needs_human | `empty_repo` |
   | ticket names a non-Python stack, no match in repo | needs_human | `stack_mismatch_hint` |

   The first four rows are today's hard errors, mapped 1:1. The last
   two rows are today's warnings, promoted to a human decision
   because the run would otherwise test the wrong thing silently.
3. **Default suggestion.** `outcome == "run"` suggests `implement`
   unless the operator hint names another strategy. Deterministic
   triage never suggests `docs` or `research-only` in v1; those
   arrive via hint or planner confirmation (§5). This keeps the
   no-LLM layer free of semantic guessing.

Reject and needs_human decisions do **not** raise. `Pipeline`
connects to NATS, creates the worktree checkpoint as today, publishes
`task.created` (with `strategyId="reject"` and the decision fields),
then the terminal event (§6), and returns. A run that is rejected
before `task.created` exists stays impossible by construction: the
worktree/state creation order in `_create_worktree` already
publishes `task.created` before any stage runs.

Resume rule: `strategyId` and `strategyCatalogVersion` are stored in
`PipelineState`. A resume whose stored catalog version differs from
the running code's `CATALOG_VERSION` fails closed with a
`StateError`, reusing the checkpoint-mismatch pattern in
`ensure_checkpoint_matches`. A resume with a different `--strategy`
hint is likewise refused; the hint was part of the run's evidence.

## 5. Planner confirmation (layer 2)

No new agent process in v1. The planner already emits a `Task type`
section; the section body becomes structured.

- `PLANNER_SYSTEM` gains one line: the first line of `## Task type`
  must start with `strategy: <id>` where `<id>` is one of the
  catalog ids, followed by the existing one-sentence why. The
  remainder of the body stays free text.
- `validate_plan()` learns `strategy_line` extraction. A missing or
  unknown strategy id is a plan-schema error (`unknown strategy:
  <value>`), rejected exactly like today's missing-section errors.
  This is a mechanical check; it does not judge the choice.
- The orchestrator compares the planner's id against the resolved
  strategy after `_plan` completes:

  | Planner says | Run resolved | Result |
  | --- | --- | --- |
  | same id | same | continue |
  | `docs` or `research-only` | `implement` (default suggestion) | **adopt** the planner's id: from the next stage onward the run follows the planner's strategy; the adoption is published as `factory.triage.decided` with `source="planner"`. Adopting `docs` skips the tester; adopting `research-only` ends the run after the plan stage (the research sidecar exists only when the operator enabled the researcher; for a pure planner-answered question the plan sidecar is the output artifact). |
  | `reject` | `implement` | publish `factory.triage.decided` with `outcome="needs_human"`, `reason_code` from the plan if present else `ambiguous_ticket`; end the run as a human decision (§6). The planner's reject is never terminal on its own. |
  | anything | explicit operator hint | hint wins; planner deviation is recorded in the plan sidecar only (already evidence via `plan.published`) and a warning is printed. No second event. |

Adoption after the plan stage is safe because no stage before `plan`
mutates the worktree, and the checkpoint at `plan` is rewritten under
the adopted strategy before advancing.

Out of scope v1: a dedicated `agents/triage.py` process with its own
stage. It becomes a candidate only if measurements show the planner
misclassifies often enough to matter (§10).

## 6. Events and terminal outcomes

Two new subjects join the closed set in `events/schema.py`:

- `factory.triage.decided` — payload: `strategyId`,
  `strategyCatalogVersion`, `source` (`operator` | `deterministic` |
  `planner`), `outcome` (`run` | `reject` | `needs_human`),
  `reasonCode` (string or null), `reason`, `suggestedStrategy`
  (string or null), `warnings` (list of strings).
- `factory.triage.rejected` — published only on the deterministic
  reject path. Payload: `reasonCode`, `reason`, `strategyId`
  (`"reject"`), `strategyCatalogVersion`.

`factory.task.created` gains `strategyId`, `strategyCatalogVersion`,
`strategyHint` (the raw operator value, `auto` by default) and, on
the reject/needs_human paths, `triageOutcome`, `triageReasonCode`,
`triageReason`. Existing consumers ignore unknown payload keys.

Terminal mapping in `PipelineResult` / `_result()`:

| Strategy terminal | Exit | `factory.task.completed` payload adds |
| --- | --- | --- |
| `merge` (gate passed + review passed) | 0 | `strategyId` |
| `merge` (any failure) | 1 | `strategyId` |
| `output` (research + plan published) | 0 | `strategyId`, `outputArtifacts` (role, path, sha256 per artifact) |
| `reject` | 1 | `strategyId`, `triageOutcome="reject"`, `reasonCode`, `reason` |
| planner `reject` → human decision | 1 | `strategyId`, `triageOutcome="needs_human"`, `reasonCode`, `reason` |

Exit-code contract (public, documented in README at implementation
time): `0` = the strategy reached its terminal success state; `1` =
run failed or was rejected by triage; `2` = contract error before a
run could start (unchanged). `research-only` exit 0 makes no merge
promise; the printed result says `Merge allowed: no` and names the
output artifacts. `--apply` with `research-only` or `reject` is a
usage error surfaced before stages run (exit 2, reason printed);
applying an output terminal would copy unreviewed work.

`needs_human` from triage mirrors the existing review `needs_human`
shape (`awaitingHuman: true` in `task.completed`) so the monitor's
human-decision surface works unchanged; the decision form stays
bound to review events for apply, so a triage needs_human can be
acknowledged in the UI but never releases an apply.

## 7. Why the LLM cannot reject (v1)

A false deterministic reject costs one operator retry with
`--strategy implement`. A false LLM reject on a valid ticket looks
identical to a correct one — silently dropped work. The planner's
semantic view is therefore advisory in exactly one place: it may
downgrade `implement` to `docs`/`research-only` (both still produce
evidence and a visible terminal state) and it may escalate to
`needs_human`. It may never produce the terminal `reject`. If triage
accuracy data later justifies it, an LLM reject with a mandatory
human-confirm step is a v2 spec of its own.

## 8. Rejection reason taxonomy

Closed set, defined once in `orchestrator/strategies.py`, used by
preflight mapping, planner escalation and events:

| Code | Layer | Meaning |
| --- | --- | --- |
| `repo_missing` | deterministic | target repo path does not exist |
| `invalid_contract` | deterministic | `factory.toml` present but invalid |
| `missing_contract` | deterministic | non-Python stack marker without `factory.toml` |
| `gate_binary_missing` | deterministic | declared gate command not found |
| `empty_repo` | deterministic → human | empty repo without `factory.toml` |
| `stack_mismatch_hint` | deterministic → human | ticket/stack hint mismatch without contract |
| `no_testable_acceptance` | planner → human | ticket states no checkable outcome |
| `scope_too_large` | planner → human | ticket needs decomposition into several runs |
| `requires_external_state` | planner → human | needs prod data, secrets or credentials |
| `forbidden_action` | planner → human | asks for commit/push/merge or prod writes |
| `ambiguous_ticket` | planner → human | planner cannot classify; fallback code |

Note on the operator hint: an explicit `--strategy implement`
overrides `missing_contract`, `stack_mismatch_hint` and `empty_repo`
(the operator asserts the Python default is intended). It never
overrides `repo_missing`, `invalid_contract` or
`gate_binary_missing` — those runs cannot start regardless of hint.

## 9. Worker, monitor and CLI surfaces

- **CLI:** `--strategy` on `orchestrator.main` (choices validated
  against the catalog plus `auto`), threaded through `run_pipeline`
  into `Pipeline`. Printed result gains one line:
  `strategy:      <id> (source: <source>)`.
- **Worker:** `factory.command.requested` payload may carry
  `strategy` (validated against catalog + `auto` in
  `parse_command`, else `CommandError`); `command_argv` appends
  `--strategy <id>` when set. The worker additionally treats
  `factory.triage.rejected` like `factory.task.created` for its
  acknowledge-after-start rule: a rejected run must still ack the
  command, else JetStream redelivers it forever. This is the one
  worker behavior change in the slice and needs its own test.
- **Monitor:** pure projection, no new store.
  - `RunContext` gains `strategy_id`, `strategy_hint`,
    `triage_outcome`, `triage_reason_code`, read from
    `task.created`/`triage.*` payloads.
  - The stepper (§3 stage lists) is derived from the run's strategy
    when present: `research-only` shows Researcher + Planner and no
    Apply step; `docs` shows no Tester step; a rejected run shows a
    single Triage card. `monitor/render.py:_stepper` already skips
    the researcher when absent — the same pattern extends to the
    tester. Progress twins (`monitor/status.py`,
    `render._flow_progress`) keep their "exclude Apply" rule and
    need no strategy input beyond the step list they receive.
  - Dashboard task rows show the strategy id and, for triage
    outcomes, the reason code as the status signal.
  - UI start form gains a strategy select (`auto` default) writing
    `strategy` into the command payload. UI strings English.
- **Backwards compatibility:** runs without strategy fields (old
  events, replay after upgrade) project as `implement` with
  `source="legacy"`. Old pipelines resume: a checkpoint without
  strategy fields loads with `strategyId="implement"`,
  `strategyCatalogVersion=0`, and the version check passes only
  against catalog v0 — i.e. a legacy checkpoint may finish under
  the current code only when the resolved strategy is `implement`;
  anything else fails closed. (This keeps in-flight runs finishable
  without trusting a strategy the run never recorded.)

## 10. Non-goals

- No `agents/triage.py` process, no new stage handler in v1.
- No `refactor`/`test-only` strategies (v2, §3).
  > **Update (v2):** `refactor` and `test-only` are specified in
  > `2026-12-11-strategy-catalog-v2.md` (operator-approved 2026-12-11).
- No LLM-produced terminal reject (§7).
- No change to Gate/Reviewer isolation, tester lock semantics for
  `implement`, apply binding, or the event schema version.
  `SCHEMA_VERSION` stays 2; new subjects are additive.

## 11. Testing sketch (for the implementation plan)

- `tests/test_strategies.py`: catalog validity (subsequence rule,
  review/sealed pairing), unknown id rejection, reason-code set.
- `tests/test_triage.py`: preflight→decision mapping for all six
  deterministic rows; operator-hint overrides and their limits;
  planner adoption table (§5) with fake planner emitting each
  strategy line; unknown strategy line is a plan-schema error.
- Pipeline integration (fakes): `research-only` ends after plan
  with exit 0 and output artifacts, no gate events; `docs` skips
  tester, gate passes without lock; deterministic reject publishes
  the three-event chain and spends zero agent turns;
  `needs_human` triage surfaces `awaitingHuman`.
- Resume: strategy/catalog-version mismatch fails closed; legacy
  checkpoint without fields finishes as `implement`.
- Worker: command with `strategy` validated and forwarded;
  triage-rejected run acks exactly once.
- Monitor: stepper step lists per strategy; rejected run renders a
  triage card and reason code; legacy events project as
  `implement`.

## 12. Open decisions for approval

1. `research-only` exit 0 with `Merge allowed: no` (§6) — or a
   distinct exit code? Recommendation: exit 0; the strategy defines
   its terminal success, and scripts keying on exit codes already
   branch on the printed strategy line.
2. Planner adoption of `docs`/`research-only` replacing an
   `implement` default suggestion (§5) — recommendation: adopt;
   the planner is the only semantic reader in v1, and both targets
   stay evidence-producing.
3. Promoting today's preflight warnings (`empty_repo`,
   `stack_mismatch_hint`) to `needs_human` instead of run-with-
   warning (§4) — recommendation: promote; a silently wrong test
   command is the failure this slice exists to prevent.
4. Catalog v1 scope (`implement`, `research-only`, `docs`,
   `reject`) with `refactor`/`test-only` deferred — recommendation:
   as proposed.

## 13. Approval gate

This spec is a decision draft. Implementation starts only after the
operator approves §12 or amends it, then a written implementation
plan follows. No code, commit or host start is authorized by this
document.
