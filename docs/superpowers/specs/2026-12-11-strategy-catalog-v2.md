# NATSForge Strategy Catalog v2 — Design Spec

> **Status:** approved (2026-12-11). The operator approved the v2
> plan on 2026-12-11; the decisions below are settled and are
> documented here, not reopened. Amends
> `2026-12-11-strategy-triage-design.md` (v1): §3 deferred
> `refactor`/`test-only` to this spec, and §10 carries the
> cross-reference back.

**Goal:** Add the `refactor` and `test-only` strategies next to the
v1 catalog (`implement`, `research-only`, `docs`, `reject`) and
close the remaining prompt gaps the v1 slice left open.

**Architecture:** The catalog stays closed data in
`orchestrator/strategies.py`. `refactor` reuses the existing
plan/build_gate/review/sealed stages with a new `baseline` gate
mode; `test-only` reuses plan/test with an `output` terminal.
Selection logic is unchanged in kind: deterministic triage (layer 1)
never suggests the semantic strategies, the planner (layer 2) may
adopt them over the `implement` default.

**Tech Stack:** Python 3.11, existing pytest suite, NATS JetStream
evidence only. No new agent process, no new stage type, no
Gate/Reviewer isolation change, `SCHEMA_VERSION` stays 2, and no
new event subjects — additive payload/catalog values only.

---

## 1. Goal

Two ticket shapes still fit the v1 catalog badly:

- **Refactor tickets** ask for behaviour-preserving restructuring.
  Under `implement` they would first burn a tester run inventing
  RED tests for behaviour that already works, and the gate cannot
  tell "suite stayed green" from "suite was rewritten to pass".
- **Test-only tickets** ask for a failing test suite as the
  deliverable itself. Under `implement` the factory insists on
  building the feature afterwards, which the ticket does not want.

Success for this slice:

1. `refactor` runs start from a proven-green baseline and the gate
   proves the pre-existing suite survived the builder unchanged.
2. `test-only` runs end after a confirmed RED tester stage with the
   suite as published output artifacts — never applied.
3. The planner prompt states selection criteria for every catalog
   id and every planner reason code; the researcher empty-output
   fallback stops echoing the ticket; builder/tester receive the
   run's strategy; per-role turn budgets are explicit.
4. The default path (`implement`, no hint) behaves as in v1: same
   events, same exit codes, same resume semantics — subject only
   to the catalog-version bump in §2.

## 2. Rulings

- `CATALOG_VERSION` moves 1 → 2. Resume consequence: a v1
  checkpoint fails closed through the existing
  `ensure_strategy_matches` version check (`StateError`); affected
  runs must be restarted. Legacy version-0 checkpoints still may
  finish only as `implement` (v1 §9 backwards compatibility,
  unchanged).
- No new agent process, no new stage type, no new event subject.
  `SCHEMA_VERSION` stays 2. The only new payload/checkpoint key is
  `baselineExitCode` (§9).
- Gate and Reviewer isolation is unchanged: neither receives the
  ticket, the plan path, or the research path through strategy
  selection. The verifier code (`decide_gate`, `lock_intact`) is
  unchanged in v2.
- Hard rejection stays deterministic only; the planner's `reject`
  still escalates to `needs_human` and is never terminal (§6).
- Chat German, agent files and UI strings English.
- No Host / Wave 5 / Commit / Push / Merge without GO.

## 3. Catalog v2 (layer 0)

`orchestrator/strategies.py` grows by two entries and one gate
mode. `GATE_MODES` becomes
`("tester-red", "contract", "baseline", "none")`.

| id | stages | gate_mode | terminal | researcher | repair | apply |
| --- | --- | --- | --- | --- | --- | --- |
| `implement` | plan, test, build_gate, review, sealed | `tester-red` | `merge` | optional | yes | yes |
| `research-only` | research, plan | `none` | `output` | required | no | no |
| `docs` | plan, build_gate, review, sealed | `contract` | `merge` | optional | yes | yes |
| `refactor` | plan, build_gate, review, sealed | `baseline` | `merge` | optional | yes | yes |
| `test-only` | plan, test | `none` | `output` | optional | no | no |
| `reject` | — | `none` | `reject` | — | — | — |

Rules carried over from v1 §3, unchanged:

- `STAGES` stays the resume/checkpoint vocabulary; a strategy's
  `stages` is a subsequence of `STAGES` minus `created`/`done`.
  The existing import-time catalog validation (stage order, review
  needs a preceding gate stage, sealed needs review, merge needs
  sealed) covers both new entries without modification.
- `refactor` differs from `docs` only in gate semantics (§4): same
  stage list, but the declared command must be green before the
  builder starts and again at the gate, with the baseline lock
  protecting the existing tests. `docs` keeps the plain
  `contract` green check without a lock.
- `test-only` differs from `implement` by stopping after the tester
  stage and terminating as `output` (§5). It has no builder, gate,
  review, or sealed stage.

## 4. Baseline semantics (`refactor`)

The existing suite is the test asset for a refactor; there is no
tester stage. The pipeline proves the suite green before the
builder touches the tree, and proves it still green — with the
tests themselves unchanged — at the gate.

**Baseline run.** Before the first builder round, the pipeline runs
the frozen contract command on the pristine worktree. Green means
the exit code is in the contract's `green_exit_codes`, with the
pytest exit-5 special case applied exactly as the verifier applies
it (exit 5 with a pytest command is never green). A non-green
baseline rejects the run with
`baseline suite is not green: ...` (exit code and output tail in
the reason) and the builder never starts. A red pre-existing suite
blocks the refactor by design: the failure cannot be attributed to
the builder, so no repair round is spent on it.

**Persistence.** The baseline exit code is stored as
`baselineExitCode` in `PipelineState` and saved *before* the
builder runs. A resume after a builder crash therefore does not
recompute the baseline on a mutated tree; the checkpoint-hash
fail-closed behaviour for a tree changed without a checkpoint is
unchanged.

**Baseline lock.** Before the first builder, digests of the files
under the contract's `write_roots` are written as a lock dict to
the new sidecar `baseline.lock.json` (analogous to
`tester.lock.json`, reusing the same digest helper). The pipeline
passes that file to the verifier as `--tester-lock`. Verifier code
is unchanged, so a builder-modified or deleted existing test
surfaces as `tester lock violated: <path>` from the existing
`decide_gate`/`lock_intact` checks and feeds the existing repair
loop like any tester-lock violation.

**Known limitation.** With `write_roots == (".",)` no baseline lock
is written — it would freeze the whole tree. The pipeline prints a
stderr warning instead, and protection of the existing tests rests
on the reviewer checklist only for that contract shape.

## 5. `test-only` terminal

- Entry: `plan`, `test`; `gate_mode="none"`; terminal `output`;
  researcher optional; repair and apply forbidden.
- Success is the existing `_test` RED check: after the tester run,
  the frozen command must be RED against `tester_red_exit_codes`
  (falling back to `green_exit_codes` inside the existing helper).
  A green tester run rejects with the existing
  `tester did not leave failing tests` path — confirmed RED is the
  success criterion, exactly as the prompt tells the tester (§8).
- The `test` stage already publishes the tester changeset and
  writes `tester.lock.json`; the run terminates as `output` with
  `outputArtifacts` carrying the plan sidecar, the tester changeset
  files including their hash, and the lock digests. Exit 0, printed
  result `Merge allowed: no`, mirroring `research-only` (v1 §6).
- `--apply` with `test-only` is a usage error surfaced before any
  stage runs (exit 2), via the existing terminal check in
  `Pipeline.__init__` (`terminal != "merge"`). No new check is
  added; the catalog entry's `allow_apply=False` and
  `terminal="output"` make the existing check fire.

## 6. Layer 2 planner adoption

Layer 1 (deterministic `triage()`) is unchanged: it never suggests
`docs`, `research-only`, `refactor`, or `test-only`. Those ids
arrive only via operator hint or planner adoption.

Adoption extends the v1 table: the planner may adopt `refactor` or
`test-only` over an `implement` default suggestion when no explicit
operator hint is set. The adoption event and checkpoint rewrite
follow the v1 §5 mechanism (`factory.triage.decided`,
`source="planner"`). Adopting `test-only` clears `--apply` for the
run (output terminal, §5); adopting `refactor` leaves the
operator's apply choice untouched (merge terminal).

Everything else from v1 §5 stands: an explicit operator hint still
wins over any planner deviation (recorded in the plan sidecar plus
a printed warning, no second event), and a planner `reject` still
escalates to `needs_human` — never terminal. The LLM cannot reject
in v2 either.

## 7. Tester existing-test protection

The tester prompt already says "Leave existing tests unchanged";
v2 enforces it in the orchestrator. Before the tester run the
pipeline snapshots digests of the files under the contract's
`write_roots`. After the run, any pre-existing file whose digest
changed or that vanished rejects the run with
`tester modified existing tests: <path>`. New files are allowed —
they are the tester's deliverable. The prompt sentence remains;
enforcement now sits in the orchestrator next to the existing RED
check in `_test`, and applies to every strategy that runs the
tester stage (`implement`, `test-only`).

## 8. Prompts and per-role turns

**(a) Planner.** `PLANNER_SYSTEM` gains one line of selection
criteria per catalog id (`implement`, `research-only`, `docs`,
`refactor`, `test-only`, `reject`) and one line giving the meaning
of each of the five `PLANNER_REASON_CODES`
(`no_testable_acceptance`, `scope_too_large`,
`requires_external_state`, `forbidden_action`, `ambiguous_ticket`).
Ids and codes appear verbatim, pinned by the prompt sync test (§10).

**(b) Researcher fallback.** The empty-output fallback currently
writes the raw ticket text under a `# Research` heading. It becomes
a correctly labelled three-heading note — `## Findings`,
`## Sources`, `## Uncertainties`, each stating no research
returned — capped at 8000 characters, with no ticket text in the
output. Downstream stages keep receiving the three headings the
researcher system prompt promises.

**(c) Builder/Tester strategy flag.** The pipeline passes
`--strategy <id>` to the builder and tester processes. Each agent
adds strategy-specific instructions: for `refactor` the builder is
told to preserve behaviour, add no features, and leave existing
tests green and unchanged; for `test-only` the tester is told the
deliverable is the failing suite and a confirmed RED is success.
Other strategies keep today's wording. The builder's test command
in its prompt is escaped and clipped like the other fenced inputs
instead of interpolated raw.

**(d) Per-role `max_turns`.** The harness carries explicit per-role
defaults — researcher 30, planner 20, tester 20, reviewer 12 — and
the pipeline passes the role's value with each stage invocation.
The builder keeps the operator's `--max-turns` value (CLI default
20): builder budget stays an operator decision, the other roles
get fixed, role-sized defaults.

## 9. Events and checkpoint notes

- No new event subjects; `SCHEMA_VERSION` stays 2 (v1 §6 subject
  set unchanged, additive payload keys only).
- `baselineExitCode` may appear as an additive key in the durable
  checkpoint (`PipelineState`) and in task payloads derived from
  it. Existing consumers ignore unknown payload keys, as with the
  v1 strategy fields.
- `baseline.lock.json` is a sidecar file next to
  `tester.lock.json`; it is evidence by reference through the gate
  events, not a new subject. The stderr warning for the
  `write_roots == (".",)` case (§4) is printed output only.
- Baseline rejection (§4) ends the run through the existing
  failed-terminal mapping with the
  `baseline suite is not green: ...` reason; no builder events
  exist for such a run.
- Resume: stored `strategyCatalogVersion` 1 against running code 2
  fails closed via `ensure_strategy_matches` (`StateError`); the
  run must be restarted from scratch. Version-0 legacy checkpoints
  keep the v1 rule (finish only as `implement`).

## 10. Testing sketch (for the implementation plan)

- `tests/test_strategies.py`: catalog v2 validity (both new
  entries pass import-time validation), `CATALOG_VERSION == 2`,
  `baseline` in `GATE_MODES`, unknown-id rejection unchanged.
- Adoption table: planner line `refactor`/`test-only` over an
  `implement` default adopts (with `source="planner"`); explicit
  hint still wins; planner `reject` still escalates to
  `needs_human` and never terminates the run.
- Pipeline integration with fakes: `refactor` happy path (baseline
  green → builder → gate green with baseline lock → sealed);
  baseline-red rejects before any builder run with
  `baseline suite is not green`; builder-modified existing test
  surfaces `tester lock violated` and enters the repair loop;
  `write_roots == (".",)` refactor writes no baseline lock and
  warns. `test-only` happy path (confirmed RED → exit 0 `output`
  terminal with artifacts, no gate events); green tester run
  rejects. Tester modifying a pre-existing test rejects with
  `tester modified existing tests: <path>`; new files pass.
- Prompt sync: every catalog id and every planner reason code
  appears in `PLANNER_SYSTEM`; researcher fallback output has the
  three headings, no ticket text, ≤ 8000 chars.
- Monitor stepper: `refactor` shows no Tester step; `test-only`
  shows Planner + Tester and no Apply step. Worker forwards
  `refactor`/`test-only` strategy hints like the v1 ids.
- Resume: v1 checkpoint (catalog version 1) fails closed with
  `StateError`; legacy version-0 checkpoint still finishes only
  as `implement`.

## 11. Risks and non-goals

Accepted costs and explicit non-goals:

- A `refactor` run executes the frozen command twice (baseline +
  gate). Accepted: the baseline is what makes the gate result
  attributable to the builder.
- No deterministic semantic detection in layer 1: `triage()` still
  never suggests `refactor`/`test-only` (or `docs`/`research-only`).
  Selection stays hint-or-planner.
- No LLM terminal reject in v2 either (§6); planner `reject`
  remains a `needs_human` escalation.
- No new agent process (`agents/triage.py` stays out of scope), no
  new stage type, no Gate/Reviewer isolation change, no verifier
  change, no `SCHEMA_VERSION` bump, no new event subjects.
- The `write_roots == (".",)` baseline-lock gap (§4) is a known
  limitation of v2, not silently papered over: warning printed,
  reviewer checklist is the only protection.
