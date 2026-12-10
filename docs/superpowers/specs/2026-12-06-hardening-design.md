# NATSForge Hardening — Design Note

> **Status:** implementation (2026-12-06). Companion to the session plan.

**Goal:** Technical controls for Apply binding, Gate evidence, Review fail-closed, and process policy. Do not claim a complete security sandbox.

## What this is

- **Process policy:** agents run on the host in a new session, with an env allowlist and a timeout that kills the process group.
- **Test confinement (opt-in):** `FACTORY_SANDBOX=docker` wraps the frozen test command in `docker run --network=none` with the worktree mounted. Agents stay on the host.
- **Changeset:** canonical relative paths + sha256 of file bytes (symlink: raw target). Published after Tester and each Builder. Gate compares the live snapshot to that hash.
- **Tester lock:** hashes of files under `write_roots` after Tester. Gate rejects if they change. Builder Write/Edit under those roots is denied.
- **Receipt:** `_meta/{taskId}/receipt.json` plus `factory.run.sealed`. Apply refuses work without it and re-hashes immediately before copy.
- **Review:** `passed` | `rejected` | `unavailable`. Default strict: only a conducted pass releases. `FACTORY_REVIEW_MODE=demo` is opt-in and labeled.

## What this is not

- Not an OS sandbox. Host Bash can still write outside the worktree and use the network. Hooks and regex are policy, not confinement.
- Agents are not containerized. The host `.venv` is not portable into Docker Desktop's Linux VM.
- JetStream FACTORY is a best-effort local log (LIMITS, discard old, no auth, no signatures). It is not a WORM audit vault.
- Apply staging is not crash-atomic across many files.

## Events (schemaVersion 2)

`make_event` sets `eventId` (uuid4) and `schemaVersion` (2). v1 messages without those fields still parse.

New subjects: `factory.changeset`, `factory.run.sealed`, `factory.review.unavailable`.

## Review modes

- `strict` (default): missing API key, missing REVIEW line, timeout, crash → `unavailable` → pipeline exit 1.
- `demo`: publishes `review.passed` with `payload.mode="demo"`. Printed as `passed (demo)`.
- Fake reviewer processes used in tests publish a real `review.passed` and remain valid under strict mode.

## Apply

CLI requires `--task-id` or `--receipt`. Hash mismatch, missing required checks, target conflicts vs baseline, and symlink escape abort with no copy. `--dry-run` prints actions.

## Incompatibilities

- Standalone Apply without a receipt fails.
- Live pipeline without an API key fails in strict mode.
- Python default Gate green exits are `(0,)` only; Tester-RED still treats pytest exit `5` as green.
