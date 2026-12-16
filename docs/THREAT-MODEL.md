# Threat Model

[Documentation](README.md) · [Operations](OPERATIONS.md) · [Monitor](MONITOR.md)

NATSForge is a local factory on the operator laptop. It is **not** a
complete security sandbox and does not claim one.

## Trust boundaries

**Trusted**

- The operator laptop and the operator who starts the pipeline
- NATS JetStream bound to `127.0.0.1` (see `compose.yaml`)
- The Docker daemon, if `FACTORY_SANDBOX=docker` or the NATS container is used

**Untrusted**

- Model output (plans, tests, code, shell, review text)
- Ticket text
- Contents of the target repository copied into the worktree

Treat model output and ticket text as hostile input. Hooks, regex
guards, and prompts are policy. They are not confinement.

## Optional target development files

**New project → mise** renders fixed, stack-specific local tool and task
configuration. The monitor does not install, trust or execute it. The factory
continues to use the target test contract. Local mise tasks execute host code
and may download dependencies; review target changes before trusting or
running them, including after Apply. In a clean shell set `MISE_CEILING_PATHS`
to the absolute `targets` directory before entering a nested target. This
prevents loading the factory's parent config, not inheritance of exported
secrets. Skipping known ignored root caches during a plain-directory source
copy is an optimization, not symlink confinement or secret filtering.

## Process policy versus sandbox

Default `FACTORY_SANDBOX=process`:

- Each agent and the frozen test command run as a host process in a new
  session, with a timeout that kills the process group
- The environment is an explicit allowlist (`PATH`, `HOME`, `PYTHONPATH`,
  a non-secret `FACTORY_*` subset, `FAKE_*` test controls, and for LLM
  roles only the provider key variables bound to that role in
  `models.toml`, plus the global `ANTHROPIC_*` environment when the role
  has no provider binding or uses a `FACTORY_MODEL_<ROLE>` override).
  `AWS_*`, `GITHUB_TOKEN`, `SSH_AUTH_SOCK`, unrelated `*_API_KEY`
  variables, operator secrets such as `FACTORY_NOTIFY_WEBHOOK`, and —
  for LLM roles — `NATS_URL` are dropped. Agents do not load `.env`; only
  CLI/worker entry points do, before the per-role filter runs
  (`orchestrator/sandbox.py`, `orchestrator/models.py`)
- Builder and Tester policies are default-deny: unknown tools, web tools,
  and worktree escapes are refused. `Read`/`Glob`/`Grep` are path-bounded
  for every role, writes stay in the worktree, Builder stays off Tester
  `write_roots`, and Tester writes only under its roots. The normalised
  Bash command policy denies `git` write subcommands beyond
  `commit/push/merge` (including `clean`, `reset`, `checkout`, `restore`,
  `update-index`, `rebase` and similar), tracks `cd`/`pushd` across
  segments, rejects unexpanded variable redirects, and checks common
  file-writing commands (`tee`, `cp`, `mv`, `rm`, `touch`, `dd`, `sed -i`)
  plus `cd`/redirects out of the worktree or the tester's write roots
- Each agent sets the SDK `tools` allowlist (not only the auto-approve
  `allowed_tools` list), uses `permission_mode="dontAsk"`,
  `setting_sources=[]`, empty `mcp_servers`, and
  `strict_mcp_config=True`, so project/user MCP servers cannot add tools.
  The PreToolUse hook evaluates the policy first, denies on policy errors,
  and returns `deny` if publishing `factory.tool.call` fails — the SDK's
  `can_use_tool` callback never sees `allowed_tools`, so it is not used
- The Researcher's `WebFetch` is limited to public HTTP(S) URLs; `file://`,
  credentials in URLs, loopback, private, link-local, `.local` and
  `.internal` targets are denied

Host Bash can still write outside the worktree, follow absolute paths,
and use the network. That is a known limit, covered by negative tests
that document the gap.

## Docker test confinement (opt-in)

`FACTORY_SANDBOX=docker` wraps **only** the frozen test command:

- `docker run --network=none --read-only` plus a worktree bind mount.
  The built-in pytest RED check also mounts a single writable temporary
  report file outside the worktree.
- `--cap-drop ALL`, `no-new-privileges`, non-root uid/gid
- Image default `python:3.11-slim` (`FACTORY_SANDBOX_IMAGE`)

Agents stay on the host. The factory itself is not containerized. The
host `.venv` is not copied into Docker Desktop's Linux VM.

## Evidence log (JetStream)

Stream `FACTORY` is a **best-effort local log**:

- Retention `LIMITS`, discard old, defaults 500,000 messages, 2 GiB, 30 days.
  Limits are stream-wide, not per task. The first limit reached can remove
  parts of active runs and pending approvals. See [operations](OPERATIONS.md#jetstream).
- Localhost, no authentication, no signatures, no WORM archive
- New streams set `duplicate_window=120s` and publishers send
  `Nats-Msg-Id` = `eventId`. An existing stream is left as-is; a
  mismatch logs a warning. `mise run nats:limits` previews retention
  changes only. It never changes the duplicate window; a reset destroys
  the Compose volume and is **not** a migration.
- The monitor follows from the sequence after its retained snapshot. It
  reconciles with the stream periodically and before decisions and apply.
  The in-memory cache is not evidence. Missing task origins or dangling gate
  and review references on a retained seal block these monitor actions.
  This detects common truncation, not arbitrary interior deletions. The
  standalone receipt-based apply path is independent of the monitor.
- Cold monitor rebuilds on limits-retention streams may use an ephemeral
  push consumer with bounded outstanding messages. Cumulative batch ACKs
  grant delivery credit only, not task approval. Other retention modes
  keep the pull path. A partial snapshot never replaces the live index.
- CLI follow uses one ordered consumer (`DeliverPolicy.ALL` or `NEW`)
- New events are scoped as task subjects such as `factory.abc.gate.passed` for task `abc`; the payload
  `type` stays authoritative. Verifier, reviewer, and orchestrator
  replay only `factory.<taskId>.>`. Legacy events under global
  `factory.*` subjects are read only as a fallback when no scoped
  events exist. `factory.command.requested` stays global

For `docs`, the verifier receives the effective strategy and frozen path
constraint, not the ticket. Its check covers the reported filesystem changes,
not the truth of the prose or every free-form instruction in the ticket.

This is not a signed audit chain. Optional `NATS_TOKEN`, signed hash
chains, and an external immutable archive are documented extensions,
not this tree.

## Evidence deletion

The operator can delete a settled task from the Monitor UI
(`POST /tasks/{id}/delete`, CSRF control token). Deletion purges the
task's JetStream evidence (`orchestrator/nats_client.py` `purge_task`,
including sequence-precise removal of global
`factory.command.requested`) plus local artifacts (`_meta/<taskId>`,
`_runs/<taskId>.*`, `_tickets/`). Only settled (completed, failed,
cancelled) runs can be deleted; an active run or one that exists only
as a CLI process is refused, and without NATS the endpoint answers
503. Deleting does not undo an already applied receipt. The stream is
therefore a local log the operator can erase — it is not a WORM
archive, and an erased task leaves no tombstone.

Project deletion (`POST /projects/{name}/delete`) additionally erases the entire
local target directory, including Git history and untracked files. It requires the
control token, an exact typed name and the current preview revision (directory
identity and task list). Only direct, non-symlink local targets qualify. Ownership
is checked against full paths from the event projection, run registers and
checkpoints, never the active dashboard filter or a project basename alone.
Unsettled runs, conflicting ownership and unfinished apply journals block deletion.
Monitor writes are serialized within one process. Do not start concurrent CLI
runs, external writes or a second monitor during removal. No cross-system atomicity
is claimed: evidence is purged before local removal; errors can leave a partial
purge. External repos, backups and artifacts with no surviving ownership record
are outside the deletion scope. Worker ledger edits share a process lock with
worker writes to preserve unrelated entries.

## Monitor

- Ticket sidecars are read only from `{worktree_root}`,
  `FACTORY_ROOT/examples`, and `FACTORY_TICKET_ROOTS`; `ticketPath`
  equality alone is not enough. Plan and research stay under
  `{worktree_root}`
- `TrustedHostMiddleware` allows `127.0.0.1`, `localhost`, `[::1]`, and
  `testserver` by default, configurable via `FACTORY_ALLOWED_HOSTS`
  (DNS rebinding). `testserver` is the FastAPI TestClient host used by
  the test suite (`monitor/app.py`)
- Per-process tokens on apply/command/control endpoints are CSRF
  protection, not authentication. There is no login and no role model

## Apply

Apply copies a sealed worktree into `--repo`. It is not a git merge.

- Bound to `_meta/{taskId}/receipt.json` (hash, gate/review event ids,
  baseline). CLI requires `--task-id` or `--receipt`
- `reviewChangesetHash` is mandatory and must equal the receipt's
  `changesetHash`; receipts from older builds without the field are
  refused
- A `needs_human` receipt is accepted only with an approved
  `factory.human.decision` whose `reviewEventId` and `changesetHash`
  match the receipt. A decision with mismatched references is refused. This does not
  authenticate the publisher. Standalone CLI apply cannot supply this decision
- Re-hashes immediately before copy; aborts on mutation, missing
  checks, target conflicts versus baseline, or symlink escape
- Staging under `{target}/.factory-apply-staging/{taskId}/` with a
  per-file journal (`journal.json`): originals are moved to backups,
  never unlinked, before commit replaces them via `os.replace`
- Apply is **not** crash-atomic across many files (that is impossible
  without filesystem transactions), but it is crash-recoverable: a
  crash leaves a journal that `orchestrator.apply --recover <taskId>`
  rolls back to the pre-apply tree from the backups. Recovery is
  restartable: installation intent and original existence are durable before
  installation, and rollback records restore intent before consuming a backup.
  A second apply of the same task recovers leftovers before conflict checks.
  Missing or unreadable journals block recovery rather than discarding backups.
  A `done` journal needs cleanup only. This assumes one writer per target and
  a functioning filesystem; see [operating procedure](OPERATIONS.md).
- `--dry-run` validates and prints actions without writing

## Review

Verdicts: `passed`, `rejected`, `unavailable`, `needs_human`.

- Default `FACTORY_REVIEW_MODE=strict` (`--review-mode strict`): only a
  conducted `factory.review.passed` releases the run. Missing API key,
  timeout, crash, or a missing/invalid verdict → `unavailable` → exit 1
- With an acceptance contract, `FACTORY_REVIEW_MODE=demo` still attempts
  live review if the reviewer has a key; without one it reports `unavailable`.
  The simulated pass requires both a missing key and no acceptance contract.
  It cannot release a contract-bound run.
- Verdict is the last JSON line:
  `{"verdict":"passed|rejected|needs_human","reason":"...","changesetHash":"..."}`.
  For `passed` and `needs_human` with a contract, the object must also
  include `results` mapping every criterion ID to `VERIFIED`, `FAILED` or
  `NOT_VERIFIED`. Missing or invalid results block approval.
- The reviewer has no `Bash`. `Read`/`Glob`/`Grep` are bounded to the
  worktree. With a contract, the reviewer process replays task events but
  sends only the last gate pass from that history to the model, along with
  the diff, architecture shape and criteria. The literal criteria can
  contain the full ticket text even though no ticket file is passed.
- The verdict hash must equal the last `factory.gate.passed` hash; a
  mismatch -> `unavailable`. Receipts store gate and review hashes;
  apply refuses receipts without `reviewChangesetHash`
- The prompt is capped at 256K characters of diff (head+tail kept, the
  middle is elided), 200 events, and 64K characters of event text;
  diff and event text are marked as untrusted data, and closing fence
  tags inside them are escaped
- Prompt injection remains a residual risk: the hash binds the verdict
  to the reviewed state, not to the honesty of the model

`needs_human` is not a pass. The orchestrator seals the changeset
(`factory.run.sealed` with `awaitingHuman: true`) but writes nothing to
the target. A human records `factory.human.decision` (approved or
rejected) with a required reason, the review event id, and the sealed
changeset hash. Only an approved, correctly bound decision releases the
receipt-bound apply. The monitor's decision endpoint requires the
per-process control token and binds the payload to the receipt.

The review mode does not affect other roles. They can still use live
providers. A fully model-free run needs the explicit fake agents in the
[quick start](../README.md#3-testlauf-ohne-ki).

## Gate and tester lock

- Gate compares a canonical changeset (relative paths + sha256) to the
  last `factory.changeset` after the last builder start
- Files under Tester `write_roots` are frozen; the builder cannot
  `Write`/`Edit` them (except `write_roots="."`, which locks only the
  tester changeset so product source stays editable)
- After the Tester stage the orchestrator compares full worktree snapshots
  and rejects any change outside Tester `write_roots` (ignoring ephemeral
  caches and `[gate].ignored_allow` patterns), independent of the Bash
  heuristic
- Apply deletes are journaled like writes: the original is moved to
  the backup area first and only dropped when the journal reaches
  `done`; until then `--recover` restores it
- The Python default requires pytest exit `0` for Gate and refactor baseline.
  Tester RED requires a fresh hook report linking a failed call (exit `1`),
  a missing local symbol during collection (exit `2`), or a missing module
  explicitly named as a planned new source file in the bound plan (exit `2`)
  to new tests. The plan only supplies an allowlist for collection-time
  missing modules; missing third-party packages and mixed collection errors
  remain rejected. The report runs in the test process. Its invocation ID
  rejects stale reports, but target code in that process can tamper with the
  report.
- A builder crash or timeout cannot produce a Gate pass: if Gate would
  otherwise pass, the orchestrator publishes `factory.gate.rejected`
  with reason `builder failed`
- Ignored worktree files fail closed: `git status --ignored=matching`
  reports them and the gate rejects, except ephemeral caches and
  `[gate].ignored_allow` patterns (e.g. a Spring target may allow
  `target/`). `snapshot_changes` is unchanged; ignored files stay out
  of the changeset
- `factory.gate.rejected` is still published by the orchestrator for
  planner/tester failures as well as by the verifier. Do not treat every
  `gate.rejected` as a verifier decision

## Resume and checkpoint

`_meta/<taskId>/state.json` stores the last completed stage and the
changeset hash. Version 1 binds the original ticket copy, target, base commit,
resolved contract, role settings, stage files and retained evidence prefix.
The origin event contains a digest of the order. The pipeline requires the
same order on restart. A crash inside a stage can block resume until the
worktree is restored. Older checkpoints are kept for inspection.

Local checksums detect accidental changes. They provide no authentication
against a writer who can replace local state and evidence. The ticket copy
and the resolved test command may contain sensitive project data. Protect
the metadata directory accordingly. Provider credentials and the runtime
environment stay outside the checkpoint.

The completion event is stored before publishing. Reconciliation checks its
identity and content against retained events. Local acknowledgement, seal
verification and apply recovery are separate checks. An interrupted apply
requires a matching target and no unfinished journal. Ambiguity stops
automatic copying and cleanup. This protocol assumes a single writer per
task and target. Concurrent orchestrators are outside its guarantees.

## Out of scope (extensions)

- Containerized agents / a factory Docker image
- NATS auth tokens
- Signed hash chains or external WORM archive
- Updating `duplicate_window` on an existing stream in place
- OS-level Bash confinement (Landlock, Seatbelt, gVisor)
- Automatic git commit or merge

## Ticket acceptance v1

The operator reviews the original ticket **before** submitting it. This is a
local trust assumption, not authentication of the ticket author. Only literal
requirements from that snapshot can enter the [contract](superpowers/specs/2026-12-13-acceptance-v1.md).
They are untrusted data even after selection. The reviewer now sees those
statements as well as diff and gate evidence. Never include secrets: contract
arguments may be visible in process listings and reviewer transcripts. Neither a
model-generated plan nor a matching literal proves correctness. Path limits only
narrow permissions; mechanical checks cannot run ticket-supplied commands. A
human may settle an inconclusive review but never override a failed gate.

## Optional live quality suite

The [live suite](LIVE-TESTS.md) is a serial test client of the existing CLI,
not a fourth factory entry point. The operator trusts the selected Docker
images, daemon and dedicated budget-enforcing gateway. The runner receives a
short-lived gateway token, never the upstream key. It has no host mounts, no
Docker socket, and a private JetStream. The network preflight checks topology,
not the gateway's forwarding or billing policy. The runner can read and misuse
its token; never grant it general network or account access. The separate
assessment container has no network or credentials. Both are disposable,
non-root and resource limited. They are not a hostile-code or kernel boundary.

`FACTORY_LIVE_METER=1` enables numeric SDK usage diagnostics on stderr for this
experiment. These diagnostics, the replayed snapshots and local reports are
not authenticated evidence and never affect a factory gate, receipt or apply.
Logs and counts can be incomplete or spoofed within a runner. Keep the hard
spending limit outside the runner, protect the report directory and use only
reviewed first-party fixtures. A live benchmark does not grant authorization
for Wave 5, a host monitor or a production rollout.

## Offline review calibration bundles

`scripts.quality review-freeze` repeats only built-in trusted controls and
writes local operator reports, never JetStream evidence, receipts or approvals.
The manifest pins actual source bytes and both copies of each report; it always
states that production is not ready. `review-verify` checks file integrity only,
not authorship. An attacker who can replace both reports and manifest can forge
a consistent bundle. Keep the manifest digest separately and keep the whole
bundle outside agent worktrees: `operator.json` contains the answer key.
These visible fixtures are not a held-out benchmark. Host execution of the
trusted controls does not establish a sandbox for untrusted submissions.
Neither command grants a model budget or activates split production reviews.

## Split review protocol (`split-v1`)

New orders freeze two independent review perspectives within the existing
reviewer process. Each uses a fresh SDK query and the shared read-only tool
policy (`Read`, `Glob`, `Grep`, no Bash/MCP/settings); neither receives the other
review's transcript or tool evidence. The total turn and stage-time budgets
are shared, not doubled. Gate identity, base revision and changeset are checked
before each query and afterwards; sealing and apply recheck the baseline.

Both conducted verdicts are embedded atomically in one existing review event.
No partial pass can release a run. Their bindings cover task, round, gate,
base, changeset, contract and mandatory criterion IDs. A pure common aggregator
fails closed for missing evidence and prioritizes rejection over escalation.
New receipts retain both verdicts; seals hash the entire pair. Resume, monitor
projection and receipt-only apply validate them. Human approval cannot substitute
for a missing review. Legacy checkpoints cannot resume under the new protocol;
already sealed legacy receipts remain explicitly legacy.

This is not OS confinement or evidence authentication. Hash checks cannot detect
a transient mutation restored between checks. A local attacker who can rewrite
a receipt entirely as legacy can bypass the distinction in offline apply, just
as they can forge existing receipts or publish events. Two model opinions do
not prove correctness or independence of their errors. The operator approved
activation without a real paired model-benefit experiment; the offline doubles
do not establish that benefit. See the split-review v1 specification.

## Test-contract integrity before execution

New orders freeze `testContractVersion: 1`. A bounded, non-executing AST check
rejects contradictory literal string-membership assertions in straight-line
Python test blocks before RED and again before locking. It assumes ordinary
stable string values; it is not a general proof of test correctness and does not
validate arbitrary Python semantics, other languages or browser behaviour.

The shared guard checks protected tests before and after each builder and before
and after verification. Missing/invalid locks fail closed; the orchestrator binds
lock bytes to the checkpoint. Narrow declared test roots also reject newly added
files, including injected `conftest.py`, while allowing newly generated ephemeral
caches. The verifier accepts these roots via `--protected-test-root`; without
roots it can check only the supplied lock entries. Broad `.` roots retain the
existing selective-lock behaviour. Integrity violations stop repair immediately.
A repeated failure on an identical changeset also stops the repair loop.

This detects persistent mutations; it does not prevent all writes by a host
interpreter or make tests OS-read-only. Transient mutations between checks,
changes outside protected roots and hostile production code remain outside this
guarantee. No tests are automatically unlocked or rewritten, no failed contract
is manually approvable as a passed gate, and no new model or launch path is added.

## Bounded recovery v1

[Recovery v1](superpowers/specs/2026-12-16-recovery-v1.md) binds new orders to
finite role budgets. A local task lock prevents cooperating launchers using the
same root from concurrently consuming a checkpoint. Reservations precede side
effects; an interrupted reservation is not permission to replay. Local time,
filesystem locks and a single protected metadata root are trusted; this is not
distributed fencing or authentication. Never infer a safe retry from a dead PID,
missing ledger record, free-text error, or absence of persistent writes alone.
Provider replay after a potentially mutating tool is forbidden. An evidenced
product finding can only spend existing builder budget, never relax the lock,
release a rejected pair, or change the ticket. No automatic test rewrite under
contract v1. A fresh gate and two new reviews are mandatory before sealing;
recovery cannot reopen a receipt, override a human decision or repeat an apply.

## Bounded recovery v2

[Recovery v2](superpowers/specs/2026-12-16-recovery-v2.md) binds the comparison
policy to new orders only. The optional gate observer runs in the untrusted
pytest process. Its invocation-scoped report can be suppressed or forged by
host code. It may narrow retries and suggest locations, never authorize a
retry, modify the command, or prove success. Do not copy raw output, parameter
values, or review prose into repair context or the handoff. Treat even bounded
identifiers as untrusted data. A completion report is descriptive, not a seal,
a new evidence source or permission to replay. Lost acknowledgements must not
produce a second build or apply. Existing isolation and local trust limits hold.
