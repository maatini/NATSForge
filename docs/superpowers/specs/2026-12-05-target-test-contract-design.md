# NATSForge Target Test Contract — Design Spec

> **Status:** lock (2026-12-05). Conversational design lock (approach A, sections 1–2).
> Amends `2026-12-05-multi-agent-pipeline-design.md` Tester and Gate. Implementation plan follows after this file is approved.

**Goal:** A target repo declares how the factory tests it and where the Tester may write. The factory has no language enum. Python remains the default when the declaration is absent. One Go sample proves the second path.

**Architecture:** Orchestrator loads `factory.toml` from the source `--repo` (not the worktree), freezes a `TargetContract`, and passes it as CLI flags to Tester and Gate. Gate pass stays: tests green **and** non-empty diff **and** `file.changed` coverage. Isolation is unchanged: Gate and Reviewer receive no ticket, no plan, no research.

**Tech Stack:** Python 3.11 `tomllib` (stdlib), existing pytest for the factory's own suite, argv `subprocess` (no shell).

---

## 1. Goal

A ticket run against a non-Python `--repo` can reach `Merge allowed` when that repo ships a valid `factory.toml` and the frozen test command exits green after Builder, with the same evidence rules as today.

Success for the first slice:

1. `examples/target` without `factory.toml` behaves as today (pytest via `sys.executable`, Tester writes only under `tests/`, green exits `0` and `5`).
2. A temp repo with `factory.toml` whose command is a tiny script (not Go) drives Tester-RED and Gate in the factory test suite.
3. `examples/target-go` plus `examples/sample_ticket_go.md` documents the second path. The factory pytest suite does not require a Go toolchain.

## 2. Rulings

- NATS JetStream remains the only evidence source.
- Gate and Reviewer receive no ticket, no plan path, no research path.
- The test contract is read from the **source `--repo`**, never from the worktree copy. Tester/Builder edits to `factory.toml` in the worktree do not affect this run.
- No language enum, no auto-detect from `go.mod` / `package.json` / `pytest.ini`.
- `command` is an argv list. Gate and Orchestrator run it with `subprocess` and `cwd=worktree`. No shell.
- The factory does not install toolchains. A missing binary is a non-green exit (see §7).
- Merge = print + exit 0/1; no git merge/commit/push by the factory.
- Chat German, agent files and UI strings English.
- No Host / Wave 5 / Commit / Push / Merge without GO.

## 3. Contract file

Path: `{repo}/factory.toml` (repo root of `--repo`).

When the file is **absent**, `load_contract(repo)` returns the Python default:

- `command = [sys.executable, "-m", "pytest", "-q"]`
- `green_exit_codes = (0, 5)`
- `write_roots = ("tests",)`

When the file is **present**, both sections below are required except `green_exit_codes`.

```toml
[gate]
command = ["go", "test", "./..."]
green_exit_codes = [0]

[tester]
write_roots = ["."]
```

| Field | Rule |
| --- | --- |
| `[gate].command` | Non-empty list of strings. Each string non-empty. First element is the program. |
| `[gate].green_exit_codes` | Optional. List of integers. Default `(0,)`. Empty list is invalid. |
| `[tester].write_roots` | Non-empty list of strings. Posix paths relative to the repo root. |

**write_roots normalization:** strip whitespace; strip a single trailing `/` except for `.`; reject `""`; reject absolute paths; reject any path whose parts contain `..`. `.` means the whole worktree (still bounded by the existing worktree resolver). `tests` matches `tests` and `tests/…`.

**Invalid file:** `ContractError` with an English reason (`invalid factory.toml: …`). Orchestrator calls `load_contract` **before** `create_worktree`. On `ContractError`: print the reason to stderr, exit `2`, no NATS events, no worktree.

Unknown TOML keys are ignored. Wrong types (command as string, not array) are `ContractError`.

## 4. Module and types

New file `orchestrator/target_contract.py`.

```python
@dataclass(frozen=True)
class TargetContract:
    command: tuple[str, ...]
    green_exit_codes: tuple[int, ...]
    write_roots: tuple[str, ...]

class ContractError(ValueError):
    ...

def load_contract(repo: Path) -> TargetContract: ...
def run_command(worktree: Path, command: Sequence[str]) -> tuple[int, str]: ...
def is_green(exit_code: int, green_exit_codes: Sequence[int]) -> bool: ...
def write_allowed(rel_posix: str, write_roots: Sequence[str]) -> bool: ...
```

`run_command` uses `subprocess.run(list(command), cwd=worktree, text=True, capture_output=True)`. On `FileNotFoundError` return `(127, "command not found: {command[0]}")`. Combined stdout+stderr, truncated by the Gate to the last 2000 characters as today. Orchestrator Tester-RED uses only the exit code.

`write_allowed`: if `"."` is in `write_roots`, any relative path already resolved inside the worktree is allowed. Otherwise `rel == root or rel.startswith(root + "/")`.

## 5. CLI (frozen contract)

Orchestrator always passes the frozen contract. Gate has no pytest fallback.

**Gate / fake_verifier** (repeatable flags):

- `--test-command` `action="append"`, required, one argv element per flag
- `--green-exit` `action="append"`, `type=int`; if omitted, treat as `[0]`

**Tester / fake_tester:**

- `--write-root` `action="append"`, required, one root per flag

Example:

```text
--test-command go --test-command test --test-command ./...
--green-exit 0
--write-root .
```

## 6. Pipeline changes

**Orchestrator** (`orchestrator/main.py`):

1. `contract = load_contract(repo)` before `create_worktree`.
2. `factory.task.created` payload gains:
   - `testCommand`: list of strings
   - `greenExitCodes`: list of ints
   - `testerWriteRoots`: list of strings
3. Tester argv includes `--write-root` for each root.
4. Gate argv includes `--test-command` and `--green-exit`.
5. Replace `pytest_exit` with `run_command` + `is_green`. If the Tester process succeeded and the command is green → `_reject("tester did not leave failing tests")` (same message). Non-green (including pytest collection exit `2`, missing binary `127`) continues to Builder.
6. Repair loop unchanged: Builder then Gate, same frozen flags.

**Tester** (`agents/tester.py`):

- `tool_is_allowed(..., write_roots: Sequence[str])` uses `write_allowed`. Deny reason: `tester write outside write_roots denied: {rel}`.
- System prompt names the roots and still says: write failing tests only; do not implement production code.
- Existing unit tests pass `write_roots=("tests",)`.

**Gate** (`agents/verifier.py`):

- `run_pytest` is replaced by `run_command` / `is_green`.
- `decide_gate` keep signature `(tests_ok, diff, events)`. Fail reason when `not tests_ok`: `tests failed`. Pass reason: `tests passed; events cover the diff`.
- When tests are not green, published `reason` is `tests failed:\n{output}` (output last 2000 chars).
- Gate payload also includes `testCommand` (list) and `exitCode` (int).
- Docstring: deterministic tests + diff + `file.changed`. No ticket/plan/research. Does not import builder.

**Fakes:** `fake_verifier.py` runs `--test-command` with `--green-exit` (Python default flags from the orchestrator keep current pipeline tests green). `fake_tester.py` accepts `--write-root` and still writes `tests/test_utils.py` (factory suite stays Python). `FAKE_GATE=reject` unchanged.

**Reviewer, Builder, Planner, Researcher:** unchanged.

## 7. Error handling

| Case | Result |
| --- | --- |
| No `factory.toml` | Python default. |
| Invalid `factory.toml` | stderr + exit 2, no events. |
| Command missing on PATH | exit 127, not green. After Tester → Builder starts. At Gate → reject. |
| Command exit in `green_exit_codes` after Tester | reject, no Builder (`tester did not leave failing tests`). |
| Command exit not green after Tester | Builder runs. |
| Gate: not green | `factory.gate.rejected`, reason `tests failed:\n…`. |
| Gate: green + empty diff / missing `file.changed` | same rejects as today. |
| Per-stage timeout | unchanged. |

Python default keeps green exits `0` **and** `5` (pytest: all passed / no tests collected). A present `factory.toml` does **not** inherit `5` unless listed.

## 8. Events

No new subject. Closed `SUBJECTS` set unchanged.

`factory.task.created` payload fields in §6. `factory.gate.passed` / `factory.gate.rejected` gain `testCommand` and `exitCode`. Monitor Gate card facts include **Test command** (argv joined with spaces) from `task.created` (fallback: Gate payload). UI copy stays English.

## 9. Samples

`examples/target` stays without `factory.toml`.

New `examples/target-go/`:

```toml
# factory.toml
[gate]
command = ["go", "test", "./..."]
green_exit_codes = [0]

[tester]
write_roots = ["."]
```

- `go.mod`: `module example.com/add`, `go 1.22`
- `add.go`: `package add` only (no `Add` yet)
- Ticket `examples/sample_ticket_go.md` (German, same shape as `sample_ticket.md`): implement `Add(a, b int) int` in `add.go`; a test that checks `Add(2, 3) == 5`

README: Gate row and first-run notes mention `factory.toml`; link the Go sample. Pipeline spec Tester/Gate bullets point here.

## 10. Tests (factory suite)

TDD. No Go toolchain required.

- `tests/test_target_contract.py`: absent file → Python default (`-m pytest`, greens `0,5`, root `tests`); valid Go-shaped TOML; invalid TOML; command as string; empty command; `..` in write_roots; absolute write_root; `write_allowed` for `tests`, `.`, and a nested prefix; `run_command` FileNotFoundError → 127.
- `tests/test_gate.py`: `decide_gate` reasons use `tests failed` / pass text; `run_command` + `is_green` via a temp script command (exit 0 vs 1).
- `tests/test_tester_guard.py`: default roots deny `utils.py`; custom `write_roots=(".",)` allows `add_test.go`; custom `("internal",)` denies `add_test.go` at repo root.
- Orchestrator: existing fake pipeline still exit 0 against `examples/target`. A temp `--repo` with `factory.toml` whose command is `{python} fail.py` (exit 1) after fake tester does **not** take the Tester-RED reject path (command not green). A temp repo whose command is `{python} -c "raise SystemExit(0)"` **does** Tester-RED reject.
- Monitor: Gate card HTML contains the test command from `task.created`.

## 11. Out of scope

Language detection, named language adapters, toolchain install, Docker runners, shell-string commands, glob tester paths (`*_test.go`), CLI `--test-cmd` override, `{python}` placeholders, polyglot monorepos, forbidding Tester/Builder from editing worktree `factory.toml`, new NATS subjects, Host / Wave 5 / commit / push / merge.

---

## Spec self-review

- Placeholders: none.
- Consistency: freeze from source `--repo`; Gate has no pytest fallback; Python default only when the file is absent; Go sample is documentary; suite uses a script command.
- Scope: one subsystem (how the factory tests a target). Fits one implementation plan.
- Ambiguity: argv vs shell, green `5` only on default, exit 2 vs events on invalid TOML, fake_tester still writes `tests/test_utils.py` — all picked.
