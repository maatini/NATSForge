# Gitignored `targets/` directory Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Target trees live in gitignored `targets/`; tickets stay under `examples/*.md`; deleting a target folder is permanent.

**Architecture:** Switch `allowed_repo_roots` and New project from `examples/` to `targets/`. Write the unsolved Python starter via `write_sample_target` so tests and `mise run seed` never read a live tree. Then `git rm` the four committed example apps.

**Tech Stack:** Python 3.11, existing monitor scaffold, `.gitignore`, mise.

**Spec:** `docs/superpowers/specs/2026-12-14-targets-directory-design.md`

## Global Constraints

- Python 3.11; `mise run lint && mise run typecheck && mise run test` before calling a task done.
- No new event types, agent roles, launch paths, or UI Delete-project control.
- Chat German; agent files, UI strings, stderr, doctor lines English.
- Factory never commits; `targets/` stays gitignored except `.gitkeep` and `targets/README.md`.
- No silent scaffold on monitor start, poll, or delete.
- `mise run seed` never overwrites existing files.
- Commit steps in this plan need an explicit operator GO; skip them until then.

## Review Focus

- Deleting `targets/<name>` on disk does not come back via Git (folder is ignored).
- `GET /examples/sample_ticket.md` still serves ticket markdown.
- `FACTORY_UI_REPOS` still adds extra allowlisted roots.
- `mise run seed` does not clobber an existing `targets/target/utils.py`.
- Worker/CLI refuse a path under `examples/` unless it is in `FACTORY_UI_REPOS`.

---

## File map

- Create: `targets/.gitkeep`, `targets/README.md`, `monitor/seed.py`
- Modify: `.gitignore`, `orchestrator/policy.py`, `orchestrator/main.py`, `monitor/scaffolding.py`, `monitor/runs.py`, `monitor/routes/tasks.py`, `monitor/templates/partials/new_project.html`, `mise.toml`, `scripts/doctor.py`
- Tests: `tests/test_policy.py`, `tests/test_monitor_runs.py`, `tests/test_worktree.py`, `tests/test_target_contract.py`, `tests/test_orchestrator.py`, `tests/test_pipeline_resume.py`, `tests/test_triage.py`, `tests/test_prompt_harness.py`, `tests/test_worker.py`, `tests/test_worker_handle.py`, `tests/test_core_units.py`, `tests/test_monitor_triage.py`, `tests/test_monitor_delete.py`, new `tests/test_seed.py`
- Docs/tickets: `README.md`, `AGENTS.md`, `docs/TARGET-CONTRACT.md`, `docs/MONITOR.md`, `docs/cheatsheet.html`, `docs/cheatsheet-verwendung.html`, `examples/*.md`
- Remove from Git: `examples/invaders-go/`, `examples/pomodoro/`, `examples/target/`, `examples/web-app/`

---

### Task 1: Allowlist `targets/`

**Files:**
- Modify: `orchestrator/policy.py` (`allowed_repo_roots`)
- Modify: `.gitignore`
- Create: `targets/.gitkeep`, `targets/README.md`
- Test: `tests/test_policy.py`

**Interfaces:**
- Consumes: `allowed_repo_roots(factory_root: Path, repo_extra: str | None = None) -> list[Path]`
- Produces: same signature; lists `{factory_root}/targets/*` (non-hidden dirs) plus extra, not `examples/*`

- [ ] **Step 1: Write the failing test**

In `tests/test_policy.py` rename `test_allowed_repo_roots_lists_examples_and_extra` to `test_allowed_repo_roots_lists_targets_and_extra`. Create dirs under `factory/targets/` (and a decoy `factory/examples/old`). Assert roots are the `targets/` dirs plus extra, never `examples/old`. Keep `test_allowed_repo_roots_without_examples_or_extra` (empty factory still `[]`).

- [ ] **Step 2: Run test to verify it fails**

Run: `mise exec -- python -m pytest tests/test_policy.py::test_allowed_repo_roots_lists_targets_and_extra -q`

Expected: FAIL because roots still come from `examples/`.

- [ ] **Step 3: Implement allowlist + gitignore placeholder**

`allowed_repo_roots`: replace `examples` with `targets` (directory name `"targets"`). Docstring: ``targets/*`` plus extra.

`.gitignore` append:

```
/targets/*
!/targets/.gitkeep
!/targets/README.md
```

`targets/.gitkeep` empty. `targets/README.md` English, short: local working copies; New project or `mise run seed`; do not commit; delete the folder to remove a project.

- [ ] **Step 4: Run tests**

Run: `mise exec -- python -m pytest tests/test_policy.py -q`

Expected: PASS.

- [ ] **Step 5: Commit** (GO only)

```bash
git add orchestrator/policy.py tests/test_policy.py .gitignore targets/.gitkeep targets/README.md
git commit -m "List factory target repos from gitignored targets/"
```

---

### Task 2: New project writes `targets/<name>`

**Files:**
- Modify: `monitor/scaffolding.py` (`scaffold_target_repo`, `validate_repo_name` docstring)
- Modify: `monitor/runs.py` (`create_project` docstring)
- Modify: `monitor/routes/tasks.py` (notice string)
- Modify: `monitor/templates/partials/new_project.html`
- Test: `tests/test_monitor_runs.py` (`_factory` and path assertions)
- Test: `tests/test_monitor_triage.py`, `tests/test_monitor_delete.py` (`_factory` helpers that mkdir `examples/`)

**Interfaces:**
- Consumes: `scaffold_target_repo(factory_root, name, stack="python") -> Path`
- Produces: `{factory_root}/targets/<name>` (same refuse-existing / additive rules)

- [ ] **Step 1: Write the failing tests**

Change `_factory` in `tests/test_monitor_runs.py` (and the mkdir helpers in `test_monitor_triage.py` / `test_monitor_delete.py`) to create `targets/target-a` and `targets/target-b` instead of `examples/`. Point every `factory / "examples" / ...` path in those files at `targets`. Assert scaffold path `factory / "targets" / "target-pomodoro"`. Assert page copy `Creates targets/` and `Created project targets/target-pomodoro`.

- [ ] **Step 2: Run a representative test to verify it fails**

Run: `mise exec -- python -m pytest tests/test_monitor_runs.py::test_scaffold_target_repo_writes_python_pytest_scaffold tests/test_monitor_runs.py::test_page_offers_new_project_form -q`

Expected: FAIL on path `examples/` vs `targets/`.

- [ ] **Step 3: Point scaffold and copy at `targets/`**

`scaffold_target_repo`: `examples_dir` → `targets_dir = factory_root / "targets"`. Error text: stay inside the targets folder. `create_project` docstring: `targets/<name>`. Notice: `Created project targets/{created}. Choose it under New run.` Template hint: `Creates targets/<name>.`

- [ ] **Step 4: Run tests**

Run: `mise exec -- python -m pytest tests/test_monitor_runs.py tests/test_monitor_triage.py tests/test_monitor_delete.py -q`

Expected: PASS.

- [ ] **Step 5: Commit** (GO only)

```bash
git add monitor/scaffolding.py monitor/runs.py monitor/routes/tasks.py monitor/templates/partials/new_project.html tests/test_monitor_runs.py tests/test_monitor_triage.py tests/test_monitor_delete.py
git commit -m "Create New project trees under targets/"
```

---

### Task 3: Sample-target writer and test fixtures

**Files:**
- Modify: `monitor/scaffolding.py` (add `write_sample_target`, `seed_sample_target`)
- Create: `monitor/seed.py`
- Create: `tests/test_seed.py`
- Modify: `tests/test_worktree.py`, `tests/test_orchestrator.py`, `tests/test_pipeline_resume.py`, `tests/test_triage.py`, `tests/test_prompt_harness.py` (stop copying `examples/target`)
- Modify: `tests/test_target_contract.py` (stop reading `examples/invaders-go`)
- Modify: `mise.toml`

**Interfaces:**
- Produces:
  - `write_sample_target(dest: Path) -> Path` — dest is the target root; creates dest; writes only missing files
  - `seed_sample_target(factory_root: Path) -> Path` — `write_sample_target(factory_root / "targets" / "target")`
- Exact files (must match today's committed `examples/target`):

```
.gitignore:     __pycache__/\n*.py[cod]\n.pytest_cache/\n
pytest.ini:     [pytest]\npythonpath = .\ntestpaths = tests\n
tests/__init__.py: # Sample target tests. The builder adds test_utils.py.\n
utils.py:       """Sample target module. The sample ticket asks the builder to add add(a, b)."""\n
```

No `factory.toml`. Not the New project Python `.gitignore` (that one has `.venv/`).

- [ ] **Step 1: Write the failing tests**

`tests/test_seed.py`:
- `test_write_sample_target_matches_unsolved_starter` — empty dest, assert the four files exact.
- `test_write_sample_target_does_not_overwrite` — pre-write `utils.py` with `def add`, call again, text unchanged.
- `test_seed_sample_target_uses_targets_target` — factory tmp, assert return path `…/targets/target`.

Replace `test_sample_target_has_bytecode_gitignore` to call `write_sample_target(tmp_path / "t")` instead of `Path("examples/target/.gitignore")`.

Replace `_copy_target` in orchestrator/resume/triage/prompt_harness tests with `write_sample_target(tmp_path / "target")` (keep the leftover `test_utils.py` unlink if present). Drop `SAMPLE_TARGET`.

Replace `test_example_invaders_go_contract` with a tmp dir that writes `factory.toml` `command = ["go", "test", "./..."]`, `green_exit_codes = [0]`, `write_roots = ["."]`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `mise exec -- python -m pytest tests/test_seed.py tests/test_worktree.py::test_sample_target_has_bytecode_gitignore tests/test_target_contract.py::test_example_invaders_go_contract -q`

Expected: FAIL (`write_sample_target` missing; live tree still required).

- [ ] **Step 3: Implement writer + `python -m monitor.seed`**

Add the two functions. `monitor/seed.py`: `load_dotenv` not required; `FACTORY_ROOT` from `orchestrator.pipeline.FACTORY_ROOT`; call `seed_sample_target`; print the path; exit 0. `mise.toml` task `seed`: `python -m monitor.seed`. Task `run`: `--repo targets/target`.

- [ ] **Step 4: Run tests**

Run: `mise exec -- python -m pytest tests/test_seed.py tests/test_worktree.py tests/test_target_contract.py tests/test_orchestrator.py tests/test_pipeline_resume.py tests/test_triage.py tests/test_prompt_harness.py -q`

Expected: PASS (integration tests still need NATS where marked). Fast subset without `-m integration` if those files mix markers.

- [ ] **Step 5: Commit** (GO only)

```bash
git add monitor/scaffolding.py monitor/seed.py tests/test_seed.py tests/test_worktree.py tests/test_target_contract.py tests/test_orchestrator.py tests/test_pipeline_resume.py tests/test_triage.py tests/test_prompt_harness.py mise.toml
git commit -m "Seed the unsolved sample target without a live examples tree"
```

---

### Task 4: CLI default and missing-repo hint

**Files:**
- Modify: `orchestrator/main.py` (`--repo` default; fail-closed if not a directory)
- Modify: `tests/test_orchestrator.py` (README command `--repo targets/target`; default path)
- Modify: `tests/test_worker.py`, `tests/test_worker_handle.py`, `tests/test_core_units.py` (`FACTORY_ROOT / "targets" / "target"`)
- Modify: `scripts/doctor.py` (warn if `targets/target` missing; do not create it)

**Interfaces:**
- Consumes: `parse_args` `--repo` default `str(FACTORY_ROOT / "targets" / "target")`
- Produces: if `Path(args.repo)` is not a directory, stderr exactly:

```
repository does not exist: {path}. Create it with New project or: mise run seed
```

Exit code `2`. No worktree, no NATS.

- [ ] **Step 1: Write the failing tests**

Assert `parse_args(["--ticket", "t.md"]).repo` ends with `/targets/target` (or equals `str(FACTORY_ROOT / "targets" / "target")`).

New test `test_main_exits_when_repo_missing` with a missing path, expect SystemExit 2 and the stderr sentence including `mise run seed`.

Worker default payload repo: `FACTORY_ROOT / "targets" / "target"`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `mise exec -- python -m pytest tests/test_worker.py::test_parse_command_accepts_ui_payload tests/test_orchestrator.py -q -k "parse_args or README or repo_missing or Testlauf" --collect-only`

Then the new missing-repo test once named.

Expected: FAIL on `examples/target`.

- [ ] **Step 3: Implement default + check + doctor note**

After parse, if repo is not a dir: print the spec line to stderr, `raise SystemExit(2)` before `Pipeline`. Doctor: if `(root / "targets" / "target")` missing, `_line("targets", "missing", "mise run seed")` as a note, not a problem.

- [ ] **Step 4: Run tests**

Run: `mise exec -- python -m pytest tests/test_worker.py tests/test_worker_handle.py tests/test_core_units.py tests/test_orchestrator.py -q -m "not integration"`

Expected: PASS.

- [ ] **Step 5: Commit** (GO only)

```bash
git add orchestrator/main.py scripts/doctor.py tests/test_orchestrator.py tests/test_worker.py tests/test_worker_handle.py tests/test_core_units.py
git commit -m "Default --repo to targets/target and fail closed if missing"
```

---

### Task 5: Remove committed trees, retarget tickets and docs

**Files:**
- `git rm -r` `examples/invaders-go` `examples/pomodoro` `examples/target` `examples/web-app`
- Modify: `examples/sample_ticket.md`, `examples/go-invaders.md`, `examples/go-invaders-v2.md`, `examples/pomodoro-timer.md`, `examples/web-app.md` (`examples/<dir>` → `targets/<dir>`; pomodoro-timer keeps `target-pomodoro` under `targets/`)
- Modify: `README.md`, `AGENTS.md`, `docs/TARGET-CONTRACT.md`, `docs/MONITOR.md`, `docs/cheatsheet.html`, `docs/cheatsheet-verwendung.html`
- Modify: `orchestrator/worktree.py` comments (`examples/target` → `targets/target`)
- Modify: `tests/test_monitor_render.py` fixture strings `/work/targets/target` (display only)
- Modify: `tests/test_docs_hardening.py` / README parser if it still requires `examples/target` in the bash sample

**Interfaces:** none beyond docs and ticket text.

- [ ] **Step 1: Write the failing checks**

Grep-based test in `tests/test_seed.py` or existing docs test: `git ls-files examples/` has no directory prefix `examples/invaders-go/`, `examples/pomodoro/`, `examples/target/`, `examples/web-app/`. README Testlauf command contains `--repo targets/target`. Skip this assertion until after `git rm` if it would fail on still-tracked files — then the test is the check in step 4.

Add `test_git_does_not_track_target_trees` that runs `git ls-files -- examples/` and asserts every path is a file under `examples/` whose remaining part has no extra `/` except none — i.e. only `examples/*.md` (and not `examples/<dir>/...`).

- [ ] **Step 2: Run test to verify it fails**

Run: `mise exec -- python -m pytest tests/test_seed.py::test_git_does_not_track_target_trees -q`

Expected: FAIL while the four trees are still tracked.

- [ ] **Step 3: git rm, rewrite tickets and docs**

`git rm -r examples/invaders-go examples/pomodoro examples/target examples/web-app`. Rewrite ticket and doc paths. AGENTS leftover rule: do not commit `targets/` leftovers. TARGET-CONTRACT table: demos are scaffolds under `targets/` after New project / seed, not in-repo apps. Note that `git archive HEAD:examples/pomodoro` is obsolete.

- [ ] **Step 4: Run tests**

Run: `mise run lint && mise run typecheck && mise run test`

Expected: lint/typecheck/fast suite PASS. `test_git_does_not_track_target_trees` PASS. `tests/test_monitor_operator_guidance.py` still serves `GET /examples/sample_ticket.md`.

- [ ] **Step 5: Commit** (GO only)

```bash
git add -A
git commit -m "Stop versioning generated target trees; keep tickets under examples/"
```

Do not stage `targets/<name>/` working copies, `.factory-worktrees/`, or `uv.lock`.

---

## Notes for executors

- Do not start the monitor or Wave 5.
- After Task 5 the live UI sidebar is empty until `mise run seed` or New project.
- `monitor/templates/partials/new_run.html` hint “Only existing projects…” stays valid; only the create path string changes.
- `scripts/quality/examples` is the quality-suite Python package, not the ticket folder — leave it alone.
