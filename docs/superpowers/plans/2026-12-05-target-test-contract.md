# Target Test Contract Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A `--repo` may declare its test command and Tester write roots in `factory.toml`; the factory stays language-agnostic and keeps the Python pytest default when the file is absent.

**Architecture:** `orchestrator/target_contract.py` loads the contract from the source `--repo` (never the worktree). The orchestrator freezes it into CLI flags for Tester and Gate and into `factory.task.created`. Gate pass remains: tests green **and** non-empty diff **and** `file.changed`.

**Tech Stack:** Python 3.11 `tomllib`, argv `subprocess` (no shell), existing pytest / FastAPI monitor.

**Spec:** `docs/superpowers/specs/2026-12-05-target-test-contract-design.md`

## Global Constraints

- Chat German; agent files, UI strings, event reasons, and `ContractError` text are English.
- TDD: failing test first; no production code before that test fails.
- Do not git commit, push, merge, or start the host without an explicit GO. Commit steps below wait. Commits go to `main` as `maatini <martin.richardt@gmail.com>` with a sentence-case imperative subject plus a short why body.
- Do not mix this work with unrelated uncommitted changes already in the tree (bytecode gitignore / `git_diff` / flow-UI).
- Isolation unchanged: Gate and Reviewer receive no ticket, no plan, no research.
- No language enum, no toolchain install, no shell-string command, no new NATS subject.
- Factory pytest suite must not require a Go toolchain.
- Full suite before claiming a task done: `.venv/bin/python -m pytest tests/ -q`

## Review Focus

- Worktree `factory.toml` edited by Builder: this run still uses the frozen source contract / CLI flags — Task 3 Gate CLI + Task 4 `task.created` payload.
- Explicit `factory.toml` with only green exit `0`: pytest exit `5` is not green (the `5` is default-only) — Task 1 load + Task 4 Tester-RED.
- Missing binary: `run_command` returns `127` and the text `command not found: {name}` — Task 1.
- `write_roots = ["."]` allows `add_test.go`; `["internal"]` denies repo-root `add_test.go`; worktree escape still denied — Task 2.
- Invalid TOML: `ContractError`, stderr, process exit `2`, no NATS, no worktree — Task 4.

---

## File map

| File | Responsibility |
| --- | --- |
| Create `orchestrator/target_contract.py` | `TargetContract`, `ContractError`, `load_contract`, `run_command`, `is_green`, `write_allowed`, CLI flag helpers |
| Create `tests/test_target_contract.py` | Contract unit tests (no NATS, no Go) |
| Modify `agents/tester.py` | `--write-root`, `write_allowed` in the Write guard, prompt names the roots |
| Modify `tests/test_tester_guard.py` | Roots `tests`, `.`, `internal` |
| Modify `tests/fakes/fake_tester.py` | Accept `--write-root`; still write `tests/test_utils.py` |
| Modify `agents/verifier.py` | `--test-command` / `--green-exit`; `run_command` + `is_green`; reasons `tests failed` / `tests passed; events cover the diff`; payload `testCommand`, `exitCode` |
| Modify `tests/test_gate.py` | New reason strings |
| Modify `tests/test_verifier_isolation.py` | CLI still has no `--ticket`; pass `--test-command` |
| Modify `tests/fakes/fake_verifier.py` | Run `--test-command` with `--green-exit` |
| Modify `orchestrator/main.py` | Load before worktree/NATS; flags; Tester-RED via `is_green`; `task.created` payload; map `ContractError` to exit 2 |
| Modify `tests/test_orchestrator.py` | Payload, custom-command RED/not-RED, invalid TOML, `green_tester.py` accepts `--write-root` |
| Modify `monitor/flow.py` | `RunContext.test_command` from `task.created` |
| Modify `monitor/render.py` | Gate fact **Test command** |
| Modify `tests/test_monitor_render.py` / `tests/test_monitor_app.py` | Fact + HTML |
| Create `examples/target-go/*`, `examples/sample_ticket_go.md` | Documentary Go sample |
| Modify `README.md`, pipeline spec, this feature spec status | Docs |

---

### Task 1: `TargetContract` module

**Files:**
- Create: `orchestrator/target_contract.py`
- Test: `tests/test_target_contract.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class TargetContract: command: tuple[str, ...]; green_exit_codes: tuple[int, ...]; write_roots: tuple[str, ...]`
  - `class ContractError(ValueError)`
  - `def load_contract(repo: Path) -> TargetContract`
  - `def run_command(worktree: Path, command: Sequence[str]) -> tuple[int, str]`
  - `def is_green(exit_code: int, green_exit_codes: Sequence[int]) -> bool`
  - `def write_allowed(rel_posix: str, write_roots: Sequence[str]) -> bool`
  - `def gate_cli_flags(contract: TargetContract) -> list[str]`
  - `def tester_cli_flags(contract: TargetContract) -> list[str]`
- Consumes: stdlib `tomllib`, `subprocess`, `sys.executable` for the Python default

- [ ] **Step 1: Write the failing tests** in `tests/test_target_contract.py`

```python
def test_absent_file_is_python_default(tmp_path: Path):
    contract = load_contract(tmp_path)
    assert contract.command[1:] == ("-m", "pytest", "-q")
    assert "python" in Path(contract.command[0]).name
    assert contract.green_exit_codes == (0, 5)
    assert contract.write_roots == ("tests",)

def test_valid_toml_go_shape(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = ["go", "test", "./..."]\n'
        "green_exit_codes = [0]\n\n[tester]\nwrite_roots = [\".\"]\n"
    )
    contract = load_contract(tmp_path)
    assert contract.command == ("go", "test", "./...")
    assert contract.green_exit_codes == (0,)
    assert contract.write_roots == (".",)

def test_missing_green_exit_codes_defaults_to_zero(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = ["true"]\n\n[tester]\nwrite_roots = ["tests"]\n'
    )
    assert load_contract(tmp_path).green_exit_codes == (0,)

def test_invalid_toml_raises(tmp_path: Path):
    (tmp_path / "factory.toml").write_text("[[[")
    with pytest.raises(ContractError, match="invalid factory.toml"):
        load_contract(tmp_path)

def test_command_as_string_raises(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = "go test"\n\n[tester]\nwrite_roots = ["tests"]\n'
    )
    with pytest.raises(ContractError, match="invalid factory.toml"):
        load_contract(tmp_path)

def test_empty_command_raises(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = []\n\n[tester]\nwrite_roots = ["tests"]\n'
    )
    with pytest.raises(ContractError, match="invalid factory.toml"):
        load_contract(tmp_path)

def test_dotdot_write_root_raises(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = ["true"]\n\n[tester]\nwrite_roots = ["../x"]\n'
    )
    with pytest.raises(ContractError, match="invalid factory.toml"):
        load_contract(tmp_path)

def test_absolute_write_root_raises(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = ["true"]\n\n[tester]\nwrite_roots = ["/tmp"]\n'
    )
    with pytest.raises(ContractError, match="invalid factory.toml"):
        load_contract(tmp_path)

def test_write_allowed_prefix_and_dot():
    assert write_allowed("tests/test_utils.py", ("tests",)) is True
    assert write_allowed("utils.py", ("tests",)) is False
    assert write_allowed("add_test.go", (".",)) is True
    assert write_allowed("add_test.go", ("internal",)) is False
    assert write_allowed("internal/x_test.go", ("internal",)) is True

def test_run_command_missing_binary_is_127(tmp_path: Path):
    code, output = run_command(tmp_path, ["natsforge-no-such-bin"])
    assert code == 127
    assert "command not found: natsforge-no-such-bin" in output

def test_run_command_and_is_green_with_script(tmp_path: Path):
    script = tmp_path / "c.py"
    script.write_text("import sys; raise SystemExit(int(sys.argv[1]))\n")
    code0, _ = run_command(tmp_path, [sys.executable, str(script), "0"])
    code1, _ = run_command(tmp_path, [sys.executable, str(script), "1"])
    assert is_green(code0, (0,)) is True
    assert is_green(code1, (0,)) is False
    assert is_green(5, (0, 5)) is True
    assert is_green(5, (0,)) is False

def test_cli_flag_helpers():
    contract = TargetContract(("go", "test"), (0,), (".",))
    assert gate_cli_flags(contract) == [
        "--test-command", "go", "--test-command", "test", "--green-exit", "0",
    ]
    assert tester_cli_flags(contract) == ["--write-root", "."]
```

Also assert `tests/` in TOML normalizes to `tests`.

- [ ] **Step 2: Run tests, expect fail** (import / names missing)

Run: `.venv/bin/python -m pytest tests/test_target_contract.py -q`

- [ ] **Step 3: Implement `orchestrator/target_contract.py`**

`load_contract`: if `{repo}/factory.toml` missing → Python default (`sys.executable`, `-m`, `pytest`, `-q`; greens `(0, 5)`; roots `("tests",)`). If present: `tomllib.loads`; require `[gate].command` as non-empty list of non-empty strings; `[tester].write_roots` non-empty list of strings; `green_exit_codes` optional list of ints, empty list invalid, default `(0,)`. Wrap `TOMLDecodeError` and type errors as `ContractError(f"invalid factory.toml: {detail}")`. Ignore unknown keys.

`_normalize_write_root`: strip; `PurePosixPath`; reject absolute and `..` in parts; drop `.` segments; empty remaining parts → `"."`; strip a trailing `/` except `"."`.

`run_command`: `subprocess.run(list(command), cwd=worktree, text=True, capture_output=True)`; combine stdout+stderr; `FileNotFoundError` → `(127, f"command not found: {command[0]}")`. Do not truncate here.

`write_allowed`: if `"."` in roots → True; else `rel == root or rel.startswith(root + "/")`.

`is_green`: `exit_code in set(green_exit_codes)`.

- [ ] **Step 4: Run `tests/test_target_contract.py -q` — PASS**

- [ ] **Step 5: Commit** (GO only)

```bash
git add orchestrator/target_contract.py tests/test_target_contract.py
git commit -m "Add target test contract loader.

Repos may declare the gate command and tester write roots in factory.toml."
```

---

### Task 2: Tester write roots

**Files:**
- Modify: `agents/tester.py` (`tool_is_allowed`, `_make_guard`, `parse_args`, `TESTER_SYSTEM`, `run_tester`)
- Modify: `tests/test_tester_guard.py`
- Modify: `tests/fakes/fake_tester.py`

**Interfaces:**
- Consumes: `write_allowed` from Task 1
- Produces: `tool_is_allowed(worktree, tool_name, tool_input, write_roots: Sequence[str]) -> tuple[bool, str]`; deny reason `tester write outside write_roots denied: {rel}`; `--write-root` `action="append"` required

- [ ] **Step 1: Write the failing tests** — extend `tests/test_tester_guard.py`

Keep existing calls working by passing `write_roots=("tests",)` into every `tool_is_allowed`. Add:

```python
def test_write_utils_is_denied(tmp_path: Path):
    ...
    assert "write_roots" in reason.lower()

def test_dot_root_allows_add_test_go(tmp_path: Path):
    allowed, reason = tool_is_allowed(
        wt, "Write", {"file_path": str(wt / "add_test.go")}, write_roots=(".",)
    )
    assert allowed is True

def test_internal_root_denies_repo_root_test(tmp_path: Path):
    allowed, reason = tool_is_allowed(
        wt, "Write", {"file_path": str(wt / "add_test.go")}, write_roots=("internal",)
    )
    assert allowed is False

def test_write_still_denied_outside_worktree(tmp_path: Path):
    allowed, _ = tool_is_allowed(
        wt, "Write", {"file_path": str(tmp_path / "escape.py")}, write_roots=(".",)
    )
    assert allowed is False
```

- [ ] **Step 2: Run `tests/test_tester_guard.py -q` — FAIL** (arity / reason text)

- [ ] **Step 3: Implement**

`parse_args`: `--write-root` required append. `_make_guard(worktree, write_roots)` passes roots into `tool_is_allowed`. After `resolve_inside_worktree`, `rel = resolved.relative_to(worktree.resolve()).as_posix()` then `write_allowed(rel, write_roots)`. Replace `TESTER_SYSTEM` with `def tester_system(write_roots: Sequence[str]) -> str` whose first instruction line is `Write failing tests only, under: {', '.join(write_roots)}.` Keep “Do not implement production code.” / no commit-push-merge. `run_tester` uses `args.write_root`.

`fake_tester.parse_args`: `--write-root` append (required). `run` still writes `tests/test_utils.py`.

- [ ] **Step 4: Run `tests/test_tester_guard.py tests/test_fakes_cli.py -q` — PASS**

- [ ] **Step 5: Commit** (GO only)

```bash
git commit -m "Honor tester write_roots from the frozen contract."
```

---

### Task 3: Gate runs the frozen command

**Files:**
- Modify: `agents/verifier.py`
- Modify: `tests/test_gate.py`
- Modify: `tests/test_verifier_isolation.py`
- Modify: `tests/fakes/fake_verifier.py`

**Interfaces:**
- Consumes: `run_command`, `is_green` from Task 1
- Produces: Gate CLI `--test-command` append required, `--green-exit` append int optional (default `[0]`); `decide_gate` keep `(tests_ok, diff, events)`; fail reason `tests failed`; pass reason `tests passed; events cover the diff`; published payload adds `testCommand` (list) and `exitCode` (int)

- [ ] **Step 1: Write the failing tests**

In `tests/test_gate.py` change the pass/fail reason assertions:

```python
assert reason == "tests failed"          # when tests_ok is False
assert reason == "tests passed; events cover the diff"  # pass case
```

Rename `test_decide_gate_passes_when_pytest_diff_and_events_match` to `test_decide_gate_passes_when_tests_diff_and_events_match`.

In `tests/test_verifier_isolation.py`, `parse_args` must include `--test-command` (at least one). Still `assert not hasattr(args, "ticket")`. Add `--test-command /bin/true` (or `sys.executable`) so the call succeeds.

- [ ] **Step 2: Run those tests — FAIL** on reason text / missing flags

- [ ] **Step 3: Implement**

Delete `run_pytest`. `parse_args` as spec §5. `run_verifier`: `command = args.test_command`; `greens = args.green_exit or [0]`; `exit_code, output = run_command(worktree, command)`; `tests_ok = is_green(exit_code, greens)`; truncate `output[-2000:]` when composing `tests failed:\n{output}`. Gate payload: existing fields plus `"testCommand": list(command)`, `"exitCode": exit_code`. Docstring: tests + diff + `file.changed`; no pytest name.

`fake_verifier`: same flags; `tests_ok = is_green(run_command(...)[0], greens)`; `FAKE_GATE=reject` unchanged; pass reason may stay the fake string or become `tests passed; events and diff present` — keep the fake pass reason `pytest passed; events and diff present` **only if** existing orchestrator tests assert that substring; if they do not, use `tests passed; events and diff present`.

- [ ] **Step 4: Run `tests/test_gate.py tests/test_verifier_isolation.py -q` — PASS**

- [ ] **Step 5: Commit** (GO only)

```bash
git commit -m "Run the frozen test command in the gate."
```

---

### Task 4: Orchestrator freeze, Tester-RED, invalid TOML

**Files:**
- Modify: `orchestrator/main.py`
- Modify: `tests/test_orchestrator.py`

**Interfaces:**
- Consumes: `load_contract`, `run_command`, `is_green`, `gate_cli_flags`, `tester_cli_flags`, `ContractError`
- Produces: `factory.task.created` payload keys `testCommand`, `greenExitCodes`, `testerWriteRoots`; Tester argv `tester_cli_flags`; Gate argv `gate_cli_flags`; Tester-RED when `is_green(run_command(...), contract.green_exit_codes)`; `main` maps `ContractError` to stderr + exit `2`

- [ ] **Step 1: Write the failing tests** in `tests/test_orchestrator.py`

Update the inline `green_tester.py` argparse with `p.add_argument('--write-root', action='append')` so unknown-flag crashes do not mask Tester-RED. Existing `test_green_tester_skips_builder` must still see `"failing tests"` in `result.reason`.

Add:

```python
async def test_task_created_payload_includes_contract(nats_url, tmp_path):
    # copy examples/target; run fakes
    created = next(e for e in events if e["type"] == SUBJECTS["factory.task.created"])
    payload = created["payload"]
    assert payload["testCommand"][1:] == ["-m", "pytest", "-q"]
    assert payload["greenExitCodes"] == [0, 5]
    assert payload["testerWriteRoots"] == ["tests"]

async def test_custom_command_exit_1_does_not_red_reject(nats_url, tmp_path):
    repo = _copy_target(tmp_path)
    (repo / "fail.py").write_text("import sys; raise SystemExit(1)\n")
    cmd = json.dumps([sys.executable, "fail.py"])
    (repo / "factory.toml").write_text(
        f"[gate]\ncommand = {cmd}\ngreen_exit_codes = [0]\n\n"
        "[tester]\nwrite_roots = [\"tests\"]\n"
    )
    result = await run_pipeline(...)  # fakes, same timeouts as neighbors
    assert "failing tests" not in result.reason

async def test_custom_command_exit_0_is_tester_red(nats_url, tmp_path):
    repo = _copy_target(tmp_path)
    (repo / "factory.toml").write_text(
        "[gate]\n"
        f"command = [{sys.executable!r}, \"-c\", \"raise SystemExit(0)\"]\n"
        "green_exit_codes = [0]\n\n[tester]\nwrite_roots = [\"tests\"]\n"
    )
    result = await run_pipeline(...)
    assert result.exit_code == 1
    assert "failing tests" in result.reason
    # no builder.started

async def test_invalid_factory_toml_raises_before_nats(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.toml").write_text("[[[")
    (tmp_path / "ticket.md").write_text("# t\n")
    with pytest.raises(ContractError, match="invalid factory.toml"):
        await run_pipeline(
            ticket=tmp_path / "ticket.md",
            repo=repo,
            nats_url="nats://127.0.0.1:1",
            worktree_root=tmp_path / "wt",
            max_turns=1, timeout=5, cleanup=True,
            **_fakes(),
        )
    assert not (tmp_path / "wt").exists() or not any((tmp_path / "wt").rglob("*"))
```

TOML `command` must be a valid array of strings: write it with `json.dumps([sys.executable, str(fail)])` inside the TOML array, or use a relative `fail.py` plus `sys.executable` as two argv elements. Prefer:

```python
cmd = json.dumps([sys.executable, str(fail.name)])  # fail.py sits in repo; run cwd=worktree
(repo / "factory.toml").write_text(
    f"[gate]\ncommand = {cmd}\ngreen_exit_codes = [0]\n\n[tester]\nwrite_roots = [\"tests\"]\n"
)
```

`json.dumps` produces double-quoted strings, which TOML accepts for this array.

Add a small `test_main_maps_contract_error_to_exit_2` that monkeypatches `sys.argv` to `--ticket` + bad `--repo` and expects `SystemExit.code == 2` with `invalid factory.toml` on stderr. Because `load_contract` runs before `connect_js`, this test needs no NATS.

- [ ] **Step 2: Run the new orchestrator tests — FAIL**

- [ ] **Step 3: Implement `orchestrator/main.py`**

Order inside `run_pipeline` after `repo = Path(repo).resolve()`:

1. `contract = load_contract(repo)` — **before** `connect_js` and `create_worktree`.
2. Connect, create worktree, publish `task.created` with the three payload fields (`list(contract.command)` etc.).
3. `t_cmd += tester_cli_flags(contract)`.
4. Replace `pytest_exit(worktree) in (0, 5)` with `code, _ = run_command(worktree, contract.command)` then `is_green(code, contract.green_exit_codes)`.
5. `v_cmd = _command(verifier) + common + gate_cli_flags(contract)` (repair loop too — same flags).
6. Delete `pytest_exit`.

`main`:

```python
try:
    code = asyncio.run(_amain(args))
except ContractError as exc:
    print(exc, file=sys.stderr)
    raise SystemExit(2)
raise SystemExit(code)
```

- [ ] **Step 4: Run `tests/test_orchestrator.py tests/test_target_contract.py tests/test_gate.py tests/test_tester_guard.py -q` — PASS**

- [ ] **Step 5: Commit** (GO only)

```bash
git commit -m "Freeze the target test contract in the orchestrator."
```

---

### Task 5: Monitor shows the test command

**Files:**
- Modify: `monitor/flow.py` (`RunContext`, `build_flow` task.created branch)
- Modify: `monitor/render.py` (`_run_facts`, `flow_view`)
- Modify: `tests/test_monitor_render.py`
- Modify: `tests/test_monitor_flow.py` (`test_task_created_fills_context`)
- Modify: `tests/test_monitor_app.py` (`_flow_index` + HTML assert)

**Interfaces:**
- Consumes: `task.created` payload `testCommand`; Gate payload `testCommand` as fallback
- Produces: `RunContext.test_command: tuple[str, ...]`; Gate card fact `{"label": "Test command", "value": " ".join(...)}`

- [ ] **Step 1: Write the failing tests**

```python
# test_monitor_flow.py — extend test_task_created_fills_context payload
"testCommand": ["go", "test", "./..."]
assert flow.context.test_command == ("go", "test", "./...")

# test_monitor_render.py
def test_flow_view_gate_facts_include_test_command():
    events = [
        ev(AGENT_ORCHESTRATOR, "factory.task.created",
           {"testCommand": ["go", "test", "./..."]}),
        ev(AGENT_VERIFIER, "factory.verifier.started", {"pid": 11}),
        ev(AGENT_VERIFIER, "factory.gate.rejected",
           {"reason": "tests failed:\nE boom", "eventCount": 4, "diffChars": 99}),
    ]
    view = flow_view(build_flow(events, worktree_root=Path("/meta")))
    gate = next(c for c in view["cards"] if c["role"] == "Gate")
    facts = {item["label"]: item["value"] for item in gate["facts"]}
    assert facts["Test command"] == "go test ./..."
```

Also a fallback case: no `testCommand` on `task.created`, Gate payload has `testCommand`.

In `test_monitor_app.py` `_flow_index`, add `"testCommand": ["go", "test", "./..."]` to `task.created`. In `test_stage_card_documents_event_type_isolation_and_result` assert `"go test ./..."` in page.

- [ ] **Step 2: Run those tests — FAIL**

- [ ] **Step 3: Implement**

`RunContext.test_command: tuple[str, ...] = ()`. On `factory.task.created`, if `payload["testCommand"]` is a list, store `tuple(str(x) for x in ...)`. `_run_facts(run, *, test_command: Sequence[str] = ())`: prefer a `testCommand` list on a run event payload, else `test_command`; `add("Test command", " ".join(...))`. `flow_view` passes `context.test_command` into `_run_facts` for every card (harmless on non-Gate; Gate is the one with the fact). Existing `test_flow_view_documents_type_isolation_and_verdict_facts` stays green.

- [ ] **Step 4: Run `tests/test_monitor_flow.py tests/test_monitor_render.py tests/test_monitor_app.py -q` — PASS**

- [ ] **Step 5: Commit** (GO only)

```bash
git commit -m "Show the frozen test command on the gate card."
```

---

### Task 6: Go sample and docs

**Files:**
- Create: `examples/target-go/factory.toml`, `examples/target-go/go.mod`, `examples/target-go/add.go`
- Create: `examples/sample_ticket_go.md`
- Modify: `README.md` (101 Gate/Tester rows, isolation table, tree)
- Modify: `docs/superpowers/specs/2026-12-05-multi-agent-pipeline-design.md` Tester + Gate bullets
- Modify: `docs/superpowers/specs/2026-12-05-target-test-contract-design.md` status → lock

**Interfaces:** none. Documentary only; no Go in the factory suite.

- [ ] **Step 1: Write a tiny assertion test** in `tests/test_target_contract.py`

```python
def test_example_target_go_contract():
    contract = load_contract(Path("examples/target-go"))
    assert contract.command == ("go", "test", "./...")
    assert contract.green_exit_codes == (0,)
    assert contract.write_roots == (".",)
```

This fails until the sample exists.

- [ ] **Step 2: Run it — FAIL** (path missing)

- [ ] **Step 3: Add the sample and docs**

`examples/target-go/factory.toml` — exact spec §9.

`examples/target-go/go.mod`:

```
module example.com/add

go 1.22
```

`examples/target-go/add.go`:

```go
package add
```

`examples/sample_ticket_go.md` (German, same shape as `examples/sample_ticket.md`):

```markdown
# Ticket: Add()

Füge in `add.go` eine Funktion `Add(a, b int) int` hinzu, die zwei Zahlen addiert und das Ergebnis zurückgibt.

Schreibe einen Test, der mindestens `Add(2, 3) == 5` prüft.

Die Funktion muss Integers unterstützen. Ändere keine Dateien außerhalb dieses Zielprojekts.
```

README: Tester “Writes under `factory.toml` `write_roots` (default `tests/`)”; Gate “configured test command + Diff + `file.changed`”; isolation table Gate row the same; mention `examples/target-go` and `factory.toml`; tree entry `orchestrator/target_contract.py`. Pipeline spec Tester/Gate: point at the target-test-contract spec; “Orchestrator requires the frozen command to be non-green after Tester; default pytest greens are 0 and 5.” Feature spec header: `Status: lock`.

- [ ] **Step 4: Run `.venv/bin/python -m pytest tests/ -q` — PASS** (no `go` binary required)

- [ ] **Step 5: Commit** (GO only)

```bash
git commit -m "Document a Go target via factory.toml.

The factory suite still uses script commands; this sample is the second path."
```

---

## Self-review

1. **Spec coverage:** §3–4 Task 1; §5–6 Tester Task 2; Gate Task 3; Orchestrator/errors Task 4; §8 Monitor Task 5; §9–10 sample Task 6; §11 out of scope named and unscheduled.
2. **Steps:** tests name assertions; production steps are signatures and spec values; `run_command` / normalize algorithms are in Task 1 because tests do not uniquely determine them.
3. **Types:** `TargetContract` tuples; CLI `--test-command` / `--green-exit` / `--write-root`; payload camelCase `testCommand`, `greenExitCodes`, `testerWriteRoots` match the spec.
4. **Review Focus:** each line has a test in Tasks 1–4.
5. **Proportion:** plan argues from the spec; no Gate/Tester function bodies beyond the freeze order and flag helpers.

## Execution handoff

Do not start Tasks until the user picks an execution method and gives implementation GO. Host restart, commit, and push stay extra GOs.
