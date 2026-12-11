# NATSForge Autonomous Classification — Design Spec

> **Status:** approved plan implementation (2026-12-11). The operator
> approved the autonomous-classification plan on 2026-12-11; the
> decisions below are settled and are documented here, not reopened.
> Amends `2026-12-11-strategy-triage-design.md` (v1) at the planner
> adoption point (§5) and the catalog-version points, and
> `2026-12-11-strategy-catalog-v2.md` (v2) at the catalog-version
> point (§2). v1 §9 backwards compatibility (§6) stands unchanged.

**Goal:** Replace manual, hint-driven workflow selection with an
autonomous classification: a dedicated triage agent classifies every
ticket *before* researcher and planner run, and derives the execution
workflow (from the existing closed catalog), an architecture profile,
and an effort class. The planner stops choosing the strategy;
architecture stops being free text in the plan; effort stops being
global.

**Architecture:** Three layers. Layer 0 is the unchanged deterministic
triage in `orchestrator/target_contract.py` (hard rejects + the
`implement` default suggestion). Layer 1 is the new triage-agent
stage (`agents/triage.py`, catalog v3): read-only classification of
ticket + repository into the closed record defined in
`orchestrator/classification.py`. Layer 2 is the planner, demoted
from strategy choice to planning *within* the classified workflow and
architecture profile. The catalog stays closed data in
`orchestrator/strategies.py`; `triage` becomes the first stage of
every executable strategy.

**Tech Stack:** Python 3.11, existing pytest suite, NATS JetStream
evidence only. One new agent process (`agents/triage.py`), one new
stage (`triage`), one new event subject
(`factory.triage.assessed`). No Gate/Reviewer isolation change,
`SCHEMA_VERSION` stays 2.

---

## 1. Goal

Today the operator picks the workflow by hand: an explicit
`--strategy` hint or the planner's adoption after the plan is already
written. `auto` effectively always means `implement`, the architecture
is free text in the plan sidecar, and effort/budgets are global
constants. Every ticket therefore pays for the wrong shape until a
human notices.

Success for this slice:

1. Every run starts with a recorded classification (work intent,
   artifact type, scope, risk, confidence, architecture profile) as
   `triage.json` evidence, before any researcher/planner turn.
2. The workflow follows deterministically from the work intent via
   the catalog mapping (§5); an explicit operator hint still wins the
   workflow, but the classification, its budgets, and its research
   duty are recorded either way.
3. The architecture profile is structured data (shape, layout,
   organization, alternatives considered, rationale) rendered to a
   human-readable `architecture.md` decision record the planner
   consumes instead of inventing an architecture in free text.
4. Budgets (per-role turns, timeout, repairs, model-effort floors)
   resolve from the derived effort class (§7); explicit operator
   values always win.
5. Research runs when the classification says so (§8) — no separate
   operator flag dance for the common case.
6. The default path (`implement`, small, low risk) behaves as in v2:
   same events, same exit codes, same resume semantics — subject only
   to the catalog-version bump in §2.

## 2. Rulings

- `CATALOG_VERSION` moves 2 → 3. Resume consequence: a v2 checkpoint
  fails closed through the existing `ensure_strategy_matches` version
  check (`StateError`); affected runs must be restarted. Legacy
  version-0 checkpoints still may finish only as `implement` with the
  `standard` effort class and an `existing-tree` architecture profile
  as defaults (v1 §9 backwards compatibility, unchanged).
- The `triage` stage is first in every executable strategy
  (`implement`, `research-only`, `docs`, `refactor`, `test-only`);
  `reject` keeps an empty stage list. `STAGES` becomes
  `("created", "triage", "research", "plan", "test", "build_gate",
  "review", "sealed", "done")`; the import-time catalog validation
  (subsequence rule, review-needs-gate, sealed-needs-review,
  merge-needs-sealed) covers the new stage without modification.
- One new event subject, `factory.triage.assessed` (§9).
  `SCHEMA_VERSION` stays 2: the new subject and the additive payload
  keys are the whole schema change.
- No LLM terminal reject (§10): a `reject` intent or a `low`
  confidence classifies *and escalates* to `needs_human`; it never
  terminates the run.
- Gate and Reviewer isolation is unchanged: neither receives the
  ticket, the plan path, the research path, or the classification
  through workflow selection. The verifier code (`decide_gate`,
  `lock_intact`) is unchanged.
- Hard rejection stays deterministic only (layer 0, §3). The triage
  agent may escalate, never reject.
- Chat German, agent files and UI strings English.
- No Host / Wave 5 / Commit / Push / Merge without GO.

## 3. Layer 0 — deterministic triage (unchanged)

`orchestrator/target_contract.py` and its `triage()` mapping are not
touched by this slice: the first four outcomes (`repo_missing`,
`invalid_contract`, `missing_contract`, `gate_binary_missing`) stay
hard rejects, the two hint outcomes (`empty_repo`,
`stack_mismatch_hint`) stay `needs_human`, and a runnable run still
suggests `implement`. Layer 0 never classifies semantically; it only
decides whether a run may start and with which default suggestion.

The one ordering consequence: when layer 0 rejects or escalates, no
triage agent runs at all (zero agent turns, v1 §6 evidence chain
unchanged). The classification stage runs only on the `run` path —
plus the operator-hint override of the hint-overridable codes exactly
as in v1/v2.

## 4. The classification record (layer 1)

New module `orchestrator/classification.py` is the single home for
the enums, the record validation, the mapping, and the budget
resolution. Agents already import from `orchestrator`, so the module
lives there; no second home for the vocabulary is allowed.

```python
WORK_INTENTS = ("implement", "docs", "refactor", "test-only",
                "research-only", "reject")
ARTIFACT_TYPES = ("function", "library", "cli", "web-app", "service",
                  "game", "script", "existing-change")
SCOPES = ("trivial", "small", "medium", "large")
RISKS = ("low", "medium", "high")
CONFIDENCES = ("high", "medium", "low")
ARCH_SHAPES = ("existing-tree", "modular-monolith", "vertical-slice",
               "library-package", "cli-package", "single-module",
               "microservices")
ARCH_LAYOUTS = ("existing-tree", "single-repo", "monorepo")
ARCH_ORGANIZATIONS = ("layered", "vertical-slice", "none")
EFFORT_CLASSES = ("lean", "standard", "thorough")
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")  # mirrors models.py

@dataclass(frozen=True)
class ArchitectureProfile:
    shape: str; layout: str; organization: str
    alternatives: tuple[str, ...]; rationale: str

@dataclass(frozen=True)
class Classification:
    work_intent: str; artifact_type: str; scope: str
    risk: str; confidence: str
    needs_research: bool; research_reason: str
    architecture: ArchitectureProfile; rationale: str
    reason_code: str | None = None

@dataclass(frozen=True)
class RepoSignals:
    repo_empty: bool = False
    has_test_suite: bool = False
    has_write_roots: bool = True
```

JSON on the wire (`triage.json`, checkpoint, events) is camelCase:
`workIntent`, `artifactType`, `scope`, `risk`, `confidence`,
`needsResearch`, `researchReason`, `rationale`, `reasonCode`,
`architecture{shape, layout, organization, alternatives, rationale}`.

**Parsing** (`parse_classification`) is mechanical: structural checks
plus enum membership, error tokens stable and grep-able —
`missing workIntent`, `unknown scope: x`, `empty rationale`,
`needsResearch requires researchReason`,
`unknown architecture shape: x`,
`alternatives must be a list of shapes`, and
`classification must be an object` for a non-dict. The `reasonCode`
type is checked structurally; its validity against
`PLANNER_REASON_CODES` is a cross-field rule (§6) — an invalid code
on a `reject`/`low` record is kept by the parser and falls back in
the escalation (§5), so checkpoint loading never loses the evidence
of what the agent actually said.

**Validation** (`validate_classification`) takes the mechanical
`RepoSignals` (derived by the pipeline from the worktree and the
contract: emptiness, test-suite presence, write roots) and enforces
the cross-field rules of §6. `classification_from_dict` is the strict
structural loader for checkpoints (raises `ValueError`); cross-field
checks are the pipeline's job at classification time, where the
signals exist.

The human-readable decision record is `render_architecture_md`: a
deterministic markdown document (classification table, chosen
shape/layout/organization, alternatives considered, both rationales,
consequences/next-steps checklist) written next to `triage.json` as
the `architecture.md` sidecar. Same record in, byte-identical
document out — a test pins this.

## 5. Workflow mapping and the demoted planner

The work intent maps 1:1 onto a catalog id (`workflow_for`):
`implement → implement`, `docs → docs`, `refactor → refactor`,
`test-only → test-only`, `research-only → research-only`,
`reject → reject`. No new workflow ids are invented; the catalog
stays the closed set of v2 plus the `triage` stage (§2).

Selection order (v1 §5 amended at the planner-adoption point):

| Situation | Result |
| --- | --- |
| Explicit operator hint | Hint wins the workflow. The classification (and its budgets/research duty) is still recorded as evidence; a deviation is visible in `triage.decided`, not silent. |
| No hint, valid classification | The mapped workflow is adopted from the classification; published as `factory.triage.decided` with `source="triage-agent"`. |
| `reject` intent or `low` confidence | Escalate: `factory.triage.decided` with `outcome="needs_human"`, reason code from the record when it names a valid planner code, else `ambiguous_ticket`; the run ends as a human decision. Never a terminal reject. |
| Invalid/unreadable classification after retries | The triage agent exits 1; the pipeline rejects fail-closed (existing crash/timeout path). No workflow is guessed. |

The planner's strategy line loses its adoption power: no planner
choice can change the workflow anymore (this amends v1 §5 and v2 §6).
The plan schema keeps the `strategy:` line as a consistency echo —
the planner states the workflow it was handed — but a mismatch is a
plan-schema/evidence concern, not an adoption. Adopting an output
terminal from the classification clears `--apply` for the run with
evidence in `triage.decided` (mirroring the v2 planner-`test-only`
rule), instead of the usage error an operator hint would raise.

## 6. Validation rules (cross-field)

`validate_classification(cls, signals)` returns stable error tokens;
any error fails the classification closed (after the agent's
correction retry, `needs_human`):

- `microservices` shape requires a non-empty `alternatives` list and
  `scope` in (`medium`, `large`).
- A new shape (anything but `existing-tree`) on a non-empty
  repository requires a non-empty `alternatives` list: the agent must
  name what it rejected, not only what it picked.
- `existing-tree` shape on an empty repository is an error: there is
  nothing to keep.
- `monorepo` layout cannot combine with the `existing-tree` shape.
- `refactor` requires a non-empty repository and an existing test
  suite — the baseline gate (§4 of the v2 spec) has nothing to prove
  against otherwise.
- `test-only` requires write roots (the suite is the deliverable).
- `research-only` requires `needsResearch` to be true.
- A present `reasonCode` must be in `PLANNER_REASON_CODES`.

Deliberately absent: a `multi-repo` layout does not exist (it is not
an `ARCH_LAYOUTS` value, so parsing rejects it as unknown). One run
still maps to one target repository; decomposition into several runs
is the escalation answer (`scope_too_large`), not a layout.

## 7. Effort classes and budgets

`effort_class_for` derives the class deterministically:

- **thorough** — `risk == "high"`, or `scope == "large"`, or a
  greenfield `web-app`/`service` of medium-or-larger scope (shape
  other than `existing-tree`).
- **lean** — `scope` in (`trivial`, `small`) and `risk == "low"`.
- **standard** — everything else.

Per-role turn floors (`BUDGET_FLOORS`), stage timeout factors
(`TIMEOUT_FACTORS` over `BASE_TIMEOUT_SECONDS = 600`), and repair
caps (`MAX_REPAIRS_BY_CLASS`):

| Role | lean | standard | thorough |
| --- | --- | --- | --- |
| triage | 12 | 12 | 12 |
| researcher | 20 | 30 | 40 |
| planner | 12 | 20 | 30 |
| tester | 12 | 20 | 30 |
| builder | 12 | 20 | 40 |
| reviewer | 8 | 12 | 20 |

| | lean | standard | thorough |
| --- | --- | --- | --- |
| Timeout factor | 0.5 (300 s) | 1.0 (600 s) | 1.5 (900 s) |
| Max repairs | 1 | 2 | 3 |
| Model-effort floor (`EFFORT_FLOOR`) | `medium` | none | `high` |

Resolution rules (`resolve_role_turns`, `resolve_timeout`,
`resolve_max_repairs`, `effort_at_least`): floors are minimums, never
ceilings. An explicit operator value wins — for turns by
`max(operator, floor)`, for timeout/repairs whenever set. Unknown
roles fall back to the operator value or 20; unknown effort classes
fall back to the `standard` row. `effort_at_least` raises a configured
per-role model effort to the class floor and is lenient about unknown
levels (an unknown configured level yields the floor; an unknown
floor leaves the configured level unchanged) — model config errors
stay where they belong, in `orchestrator/models.py`.

Sentinel semantics: the pipeline carries unset operator budgets as
`None` ("the classification profile (or the historical default) fills
in"); the classification stage resolves the effective values into the
checkpoint. Roles without a configured agent process (e.g. no
researcher binary) keep today's behaviour.

## 8. Researcher automation

`needsResearch` on the record (with its mandatory `researchReason`)
drives the optional research stage; the operator keeps an override
via `--research-mode auto|on|off` (default `auto`):

- `auto` — research runs iff the classification asks for it, or the
  adopted workflow is `research-only` (the strategy itself requires
  research; the mode only governs the optional stage).
- `on` — research always runs (when a researcher process is wired).
- `off` — research never runs for the optional stage; a
  `research-only` workflow still researches, because its terminal
  output *is* the research.

`research-only` therefore implies `needsResearch` in validation (§6)
*and* in resolution: belt and braces, so a hand-written record that
somehow passes parsing cannot silently skip its own deliverable.

## 9. Events and checkpoint notes

- New subject `factory.triage.assessed`: published by the triage
  agent with the camelCase summary (`classification_summary`:
  `workIntent`, `artifactType`, `scope`, `risk`, `confidence`,
  `effortClass`, `needsResearch`, `architectureShape`,
  `architectureLayout`, `architectureOrganization`) plus the
  `triage.json` path/hash evidence. Scoped subject
  `factory.<taskId>.triage.assessed`; the payload `type` stays
  authoritative, as everywhere.
- `factory.triage.decided` gains the classification summary as
  additive payload keys (existing consumers ignore unknown keys);
  `source` gains the value `"triage-agent"`. The deterministic
  `triage.rejected` path is unchanged — layer 0 never classifies.
- `factory.task.completed` gains the same additive summary keys on
  classified runs, so the terminal state carries the effort class
  and architecture shape without a sidecar read.
- `SCHEMA_VERSION` stays 2. The new subject joins the closed
  `SUBJECTS` set; no other subject changes.
- Checkpoint (`PipelineState`) gains additive keys: the full
  classification record (the `classification_to_dict` shape above),
  `effortClass`, and the resolved effective budgets. Loading parses
  the record strictly (`classification_from_dict`); a corrupt record
  fails the resume closed.
- Resume: stored `strategyCatalogVersion` 2 against running code 3
  fails closed via `ensure_strategy_matches` (`StateError`); the run
  must be restarted from scratch. Version-0 legacy checkpoints keep
  the v1 rule and finish only as `implement`, with `standard` /
  `existing-tree` defaults (§2).
- The classification re-runs only when the stage actually runs: a
  resume past `triage` loads the record from the checkpoint and never
  re-asks the agent, so budgets and workflow cannot drift between
  checkpoint and resume.

## 10. Prompts and schema changes

**(a) Triage system prompt (`agents/triage.py`).** States the closed
vocabularies verbatim (every enum value, like the planner prompt
sync in v2), the JSON-only output contract, and the field rules:
`microservices` needs alternatives, `reject` needs a reason code,
`needsResearch` needs a reason, low confidence instead of guessing.
The agent reads ticket + repository read-only (Read/Glob/Grep; no
Bash, no web, no writes in the SDK session) and writes `triage.json`
outside the worktree. An invalid reply gets one correction retry
with the stable error tokens; a second failure exits 1 and the
pipeline escalates to `needs_human`.

**(b) Planner prompt.** Loses the strategy-selection criteria (v2 §8a
is superseded): the planner is told the classified workflow and the
architecture profile, and plans within them. The `strategy:` echo
line stays in the plan schema (§5). The planner receives
`architecture.md` (or the profile fields) instead of inventing the
architecture section from scratch; deviations from the profile are
recorded in the plan sidecar, not enacted silently.

**(c) Researcher/Tester/Builder/Reviewer.** Unchanged in inputs
(Gate/Reviewer isolation, §2). Per-role turns and model effort are
resolved by the pipeline from §7 and passed with each stage
invocation; the `--strategy` flag (v2 §8c) continues to name the
adopted workflow.

**(d) Checkpoint/sidecar schema.** `triage.json` (machine record) and
`architecture.md` (decision record) are sidecar evidence next to the
plan/research sidecars — never worktree files, never changeset
content.

## 11. Testing sketch (for the implementation plan)

- `tests/test_classification.py` (unit, NATS-free): parse happy path
  and every structural error class (`missing …`, `unknown …`,
  `empty rationale`, `needsResearch requires researchReason`,
  `alternatives must be a list of shapes`, non-dict); validation
  rules (§6) one by one; `effort_class_for` table including greenfield
  `web-app`; escalation (`reject` valid/invalid code, `low`
  confidence, normal → `None`); budget resolution (floors, operator
  wins, timeout factors, repair caps, `effort_at_least` matrix);
  `to_dict`/`from_dict` round-trip; summary keys;
  `render_architecture_md` contents and determinism.
- Catalog v3 (`tests/test_strategies.py`): `CATALOG_VERSION == 3`,
  `triage` first in every executable strategy, empty stages for
  `reject`, import-time validation passes.
- Pipeline integration with fakes: classification resolves workflow,
  budgets, and research duty; operator hint still wins the workflow
  with the classification recorded; `reject`/`low` escalates to
  `needs_human` with `awaitingHuman`; invalid `triage.json` fails
  closed; `--research-mode` matrix (`auto` follows the record, `on`
  forces, `off` suppresses optional research but not `research-only`);
  adopted output terminal clears `--apply` with evidence.
- Resume: v2 checkpoint fails closed with `StateError`; legacy
  version-0 checkpoint finishes only as `implement` with
  `standard`/`existing-tree` defaults; a checkpoint past `triage`
  resumes without re-running the agent.
- Monitor: stepper shows the Triage step for v3 runs (§2 stage
  lists); legacy events without classification fields project as
  `implement` (v1 §9 unchanged).
- Prompt sync: every enum value appears verbatim in
  `TRIAGE_SYSTEM`; the planner prompt no longer instructs strategy
  selection.

## 12. Risks and non-goals

Accepted costs and explicit non-goals:

- One extra agent stage on every run (12 turns floor, read-only).
  Accepted: the classification is what makes workflow, architecture,
  and budgets evidence instead of operator folklore; the lean class
  keeps trivial runs cheap.
- A misclassification is now louder, not impossible: the record is
  evidence (sidecar + events), the operator hint overrides the
  workflow, and `low` confidence escalates instead of guessing.
- No multi-repo runs: `ARCH_LAYOUTS` has no `multi-repo` value and
  parsing rejects it (§6). One run still targets one repository;
  oversized tickets escalate with `scope_too_large`.
- No LLM terminal reject (§5, §10): the triage agent's `reject` is an
  escalation to a human, never a terminal outcome — a valid ticket
  looks exactly like a rejected one, so the human decides.
- No invented stages or workflows: the mapping (§5) reuses the v2
  catalog ids verbatim; this slice adds exactly one stage (`triage`)
  and no gate mode.
- No Gate/Reviewer isolation change, no verifier change, no
  `SCHEMA_VERSION` bump (§2).
- Architecture is recommended, not enforced byte-for-byte: the
  profile binds the planner's documented deviation (§10b), but no
  gate checks the builder's tree against the shape — that check, if
  ever wanted, is its own spec with its own evidence rules.
