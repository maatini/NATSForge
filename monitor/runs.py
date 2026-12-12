"""Start and control orchestrator runs from the localhost monitor UI.

The UI never edits a worktree itself. It writes the ticket to a sidecar
directory, announces the request as ``factory.command.requested`` and
spawns ``python -m orchestrator.main`` as a separate process. From then
on the FACTORY stream is the only evidence of what happened.

Stop/pause/resume act on the process group of that spawned orchestrator
and are recorded as ``factory.task.cancelled``/``paused``/``resumed``
events. The run register under ``{worktree-root}/_runs/<taskId>.json``
is an operational aid for the console, not evidence.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shlex
import shutil
import signal
import sys
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from events.schema import SUBJECTS, utc_now_iso
from orchestrator.policy import allowed_repo_roots, bounded_int, is_valid_task_id
from orchestrator.run_register import read_register, write_register
from orchestrator.run_spec import RunSpec
from orchestrator.strategies import HINT_IDS, RESEARCH_MODES
from orchestrator.target_contract import preflight
from orchestrator.worktree import remove_worktree, worktree_path

logger = logging.getLogger(__name__)


TICKET_CAP = 200_000
LOG_TAIL_CAP = 64 * 1024
REASON_CAP = 4_000
MAX_PARALLEL_RUNS = 3
MAX_QUEUED_RUNS = 50
CONTROL_GRACE_SECONDS = 5.0
SIGKILL_GRACE_SECONDS = 5.0
REVIEW_MODES = ("strict", "demo")

_SIGSTOP = getattr(signal, "SIGSTOP", None)
_SIGCONT = getattr(signal, "SIGCONT", None)

Publisher = Callable[[str, str, dict], Awaitable[None]]


class RunRequestError(ValueError):
    """The form asked for something the UI refuses to start or control."""


@dataclass(frozen=True)
class RepoOption:
    name: str
    path: Path
    test_hint: str = ""


def repo_test_hint(path: Path) -> str:
    """Best-effort test command guess from marker files (display only)."""
    try:
        if (path / "go.mod").is_file():
            return "go test ./..."
        if (path / "pom.xml").is_file() or (path / "build.gradle").is_file() or (
            path / "build.gradle.kts"
        ).is_file():
            return "./mvnw test or mvn test"
        if (path / "package.json").is_file():
            return "npm test"
        if (path / "pyproject.toml").is_file() or (path / "pytest.ini").is_file():
            return "pytest"
        if (path / "Cargo.toml").is_file():
            return "cargo test"
    except OSError:
        return ""
    return ""


@dataclass
class RunHandle:
    task_id: str
    ticket_path: Path
    ticket_name: str
    repo: Path
    log_path: Path
    started_at: float
    process: asyncio.subprocess.Process | None = None
    error: str | None = None
    extra: dict = field(default_factory=dict)
    pid: int | None = None
    # starting | running | paused | exited | cancelled | lost
    state: str = "starting"
    exit_code_value: int | None = None
    cancel_reason: str = ""
    repair_of: str | None = None
    # subprocess: this monitor spawns the run; queue: the worker does.
    launcher: str = "subprocess"

    def _pid_alive(self) -> bool:
        if self.pid is None or self.pid <= 0:
            return False
        if os.name != "nt":
            # A terminated child stays a zombie (and kill(pid, 0) succeeds)
            # until it is reaped. Detached runs are not our children, so
            # ECHILD simply falls through to the signal probe.
            try:
                waited, _status = os.waitpid(self.pid, os.WNOHANG)
            except ChildProcessError:
                pass
            except OSError:
                return False
            else:
                if waited == self.pid:
                    return False
        try:
            os.kill(self.pid, 0)
        except OSError:
            return False
        return True

    @property
    def active(self) -> bool:
        if self.error is not None:
            return False
        if self.state == "queued":
            return True
        if self.process is not None:
            return self.process.returncode is None
        return self.state in {"running", "paused"} and self._pid_alive()

    @property
    def paused(self) -> bool:
        return self.state == "paused"

    @property
    def exit_code(self) -> int | None:
        if self.process is not None and self.process.returncode is not None:
            return self.process.returncode
        return self.exit_code_value

    def status(self) -> str:
        if self.error:
            return f"start failed: {self.error}"
        if self.state == "cancelled":
            return "cancelled"
        if self.state == "lost":
            return "lost (process gone)"
        if self.state == "queued":
            return "queued (waiting for the worker)"
        detached = (
            self.launcher == "subprocess"
            and self.process is None
            and self.state in {"running", "paused"}
        )
        if self.state == "paused":
            return "paused (detached)" if detached else "paused"
        code = (
            self.process.returncode
            if self.process is not None
            else self.exit_code_value
        )
        if code is None:
            return "running (detached)" if detached else "running"
        return "exited 0" if code == 0 else f"exited {code}"


def slugify(value: str, fallback: str = "ticket") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return slug[:48] or fallback


_REPO_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")

PYTEST_INI_TEXT = "[pytest]\npythonpath = .\ntestpaths = tests\n"
GITIGNORE_TEXT = "__pycache__/\n*.py[cod]\n.pytest_cache/\n.venv/\n"

# Stacks a "Create new target" scaffold can lay down. The stack is
# detected from the ticket text (see detect_target_stack); Python is the
# fallback so a ticket naming no stack keeps today's behaviour.
TARGET_STACKS = ("python", "go", "java", "node", "rust")

_STACK_PATTERNS: dict[str, re.Pattern[str]] = {
    "go": re.compile(
        r"\bgolang\b|\bgo\.mod\b|\bgo\s+test\b|(?<![A-Za-z0-9_])Go(?![A-Za-z0-9_])"
    ),
    "java": re.compile(
        r"\bjava\b|\bmaven\b|\bgradle\b|\bspring\s+boot\b|\bpom\.xml\b|junit",
        re.IGNORECASE,
    ),
    "node": re.compile(
        r"\bnode\.?js\b|\bnpm\b|\btypescript\b|\bpackage\.json\b", re.IGNORECASE
    ),
    "rust": re.compile(r"\brand\b|\bcargo\b|\bCargo\.toml\b", re.IGNORECASE),
    "python": re.compile(
        r"\bpython\b|\bpytest\b|\bfastapi\b|__main__\.py|\bpyproject\.toml\b"
        r"|\brequirements\.txt\b",
        re.IGNORECASE,
    ),
}
# Strong file-name signals outrank prose mentions: a ticket naming
# pom.xml means Java even when the prose also says "Go" elsewhere.
_STACK_FILE_SIGNALS: tuple[tuple[str, str], ...] = (
    ("go.mod", "go"),
    ("pom.xml", "java"),
    ("build.gradle", "java"),
    ("build.gradle.kts", "java"),
    ("package.json", "node"),
    ("Cargo.toml", "rust"),
    ("pyproject.toml", "python"),
    ("requirements.txt", "python"),
    ("pytest.ini", "python"),
)
# Marker file present in an existing folder -> the stack that folder
# already declares. None means the folder declares no stack yet.
_MARKER_STACKS: tuple[tuple[str, str], ...] = (
    ("go.mod", "go"),
    ("pom.xml", "java"),
    ("build.gradle", "java"),
    ("build.gradle.kts", "java"),
    ("package.json", "node"),
    ("Cargo.toml", "rust"),
    ("pyproject.toml", "python"),
    ("pytest.ini", "python"),
)


def detect_target_stack(ticket_text: str) -> str:
    """Stack a new target should declare, named by the ticket text.

    Deterministic regex scan, first strong file-name signal wins, then
    prose mentions in go/java/node/rust/python order; no signal falls
    back to ``python`` (the factory default). This steers only
    *scaffolded* targets — for existing repos the ``factory.toml``
    contract, not the ticket, stays authoritative.
    """
    text = str(ticket_text or "")
    lowered = text.lower()
    for marker, stack in _STACK_FILE_SIGNALS:
        if marker.lower() in lowered:
            return stack
    for stack in ("go", "java", "node", "rust", "python"):
        if _STACK_PATTERNS[stack].search(text):
            return stack
    return "python"


def _existing_marker_stack(target: Path) -> str | None:
    for marker, stack in _MARKER_STACKS:
        if (target / marker).is_file():
            return stack
    return None


def factory_toml_text(stack: str, name: str = "") -> str:
    """Explicit gate/tester contract for a scaffolded target.

    Mirrors the semantics ``load_contract`` would otherwise derive:
    Python keeps green ``0`` plus tester-red ``0``/``5`` (the pytest
    default); every other stack gates on its native test command with
    green ``0`` only. ``name`` is currently informational only.
    """
    if stack not in TARGET_STACKS:
        raise RunRequestError(f"Unknown target stack: {stack}.")
    # The deterministic gate rejects ignored worktree files fail-closed.
    # Stacks whose test command writes a gitignored build directory must
    # therefore allow exactly that directory, or the gate would reject
    # its own build byproducts ("ignored file in changeset: target/").
    ignored_allow = ""
    if stack == "python":
        command = 'command = ["python3", "-m", "pytest", "-q"]'
        reds = "tester_red_exit_codes = [0, 5]\n"
        roots = 'write_roots = ["tests"]'
    elif stack == "go":
        command = 'command = ["go", "test", "./..."]'
        reds = ""
        roots = 'write_roots = ["."]'
    elif stack == "java":
        command = 'command = ["mvn", "test"]'
        reds = ""
        roots = 'write_roots = ["src/test"]'
        ignored_allow = 'ignored_allow = ["target/"]\n'
    elif stack == "node":
        command = 'command = ["npm", "test"]'
        reds = ""
        roots = 'write_roots = ["tests"]'
        ignored_allow = 'ignored_allow = ["node_modules/", "dist/"]\n'
    else:  # rust
        command = 'command = ["cargo", "test"]'
        reds = ""
        roots = 'write_roots = ["tests"]'
        ignored_allow = 'ignored_allow = ["target/"]\n'
    return (
        "# Written by \"Create new target\" in the monitor; edit freely.\n"
        f"# Stack: {stack}\n"
        "[gate]\n"
        f"{command}\n"
        "green_exit_codes = [0]\n"
        f"{ignored_allow}"
        "\n"
        "[tester]\n"
        f"{roots}\n"
        f"{reds}"
    )


def _scaffold_files(stack: str, name: str) -> list[tuple[str, str]]:
    """(relative path, text) the scaffold adds when the file is missing."""
    files: list[tuple[str, str]] = [("factory.toml", factory_toml_text(stack, name))]
    if stack == "python":
        files += [
            ("pytest.ini", PYTEST_INI_TEXT),
            (".gitignore", GITIGNORE_TEXT),
            ("tests/__init__.py", ""),
        ]
    elif stack == "go":
        files += [
            ("go.mod", f"module {name}\n\ngo 1.22\n"),
            (".gitignore", ".DS_Store\n*.test\n"),
        ]
    elif stack == "java":
        files += [
            (
                "pom.xml",
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                "<project><modelVersion>4.0.0</modelVersion>"
                f"<groupId>factory</groupId><artifactId>{name}</artifactId>"
                "<version>0.1.0</version>"
                "<properties><maven.compiler.release>17</maven.compiler.release>"
                "<project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>"
                "</properties></project>\n",
            ),
            (".gitignore", "target/\n.classpath\n.project\n.settings/\n"),
            ("src/test/.gitkeep", ""),
        ]
    elif stack == "node":
        files += [
            (
                "package.json",
                "{\n"
                f'  "name": "{name}",\n'
                '  "private": true,\n'
                '  "version": "0.1.0",\n'
                '  "scripts": { "test": "node --test tests/" }\n'
                "}\n",
            ),
            (".gitignore", "node_modules/\ndist/\n.DS_Store\n"),
            ("tests/.gitkeep", ""),
        ]
    else:  # rust
        files += [
            (
                "Cargo.toml",
                "[package]\n"
                f'name = "{name}"\n'
                'version = "0.1.0"\n'
                'edition = "2021"\n',
            ),
            (".gitignore", "/target\nCargo.lock\n"),
            ("tests/.gitkeep", ""),
        ]
    return files


def validate_repo_name(value: str) -> str:
    """One directory segment under ``examples/``; nothing path-shaped.

    Rejects path separators, ``..``, hidden names, and empty input so the
    scaffold can never escape the examples root.
    """
    name = str(value or "").strip()
    if not name or name in {".", ".."} or "/" in name or "\\" in name:
        raise RunRequestError(
            "New target name must be a single folder name, e.g. target-pomodoro."
        )
    if name.startswith("."):
        raise RunRequestError("New target name must not start with a dot.")
    if not _REPO_NAME_RE.fullmatch(name) or len(name) > 64:
        raise RunRequestError(
            "New target name may use only lowercase letters, digits, '-' "
            "and '_', and must start with a letter or digit (max 64 chars)."
        )
    return name


def scaffold_target_repo(
    factory_root: Path, name: str, stack: str = "python"
) -> Path:
    """Create ``examples/<name>`` as a complete target project.

    Writes the stack scaffold (``factory.toml`` gate/tester contract,
    the stack's marker file, ``.gitignore``, test-folder skeleton).
    Idempotent and additive: an existing directory keeps its files;
    only missing scaffold files are written and existing content is
    never overwritten. When the folder already declares a different
    stack via a marker file and has no ``factory.toml`` yet, the call
    refuses instead of silently contracting the wrong stack.
    """
    validated = validate_repo_name(name)
    if stack not in TARGET_STACKS:
        raise RunRequestError(f"Unknown target stack: {stack}.")
    examples_dir = Path(factory_root).resolve() / "examples"
    target = examples_dir / validated
    try:
        resolved = target.resolve()
        resolved.relative_to(examples_dir.resolve())
    except (OSError, ValueError) as exc:
        raise RunRequestError(
            "New target name must stay inside the examples folder."
        ) from exc
    if target.exists() and not target.is_dir():
        raise RunRequestError(f"Cannot create target {validated}: path is a file.")
    if target.is_dir() and not (target / "factory.toml").exists():
        declared = _existing_marker_stack(target)
        if declared is not None and declared != stack:
            raise RunRequestError(
                f"Target {validated} already declares a {declared} stack "
                f"(marker file present) but the ticket names {stack}; "
                "write a factory.toml for the declared stack or pick "
                "another target name."
            )
    for rel, text in _scaffold_files(stack, validated):
        path = target / rel
        if path.exists():
            continue
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        except OSError as exc:
            raise RunRequestError(
                f"Could not create target {validated}: {exc}"
            ) from exc
    return target


def discover_repos(factory_root: Path, extra: str | None = None) -> list[RepoOption]:
    """Repos the UI may start. Only directories under known roots qualify."""
    candidates = allowed_repo_roots(Path(factory_root), extra)
    options: list[RepoOption] = []
    seen: set[str] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if not resolved.is_dir() or resolved.name in seen:
            continue
        seen.add(resolved.name)
        options.append(RepoOption(resolved.name, resolved, repo_test_hint(resolved)))
    return options


def _bounded_int(raw: object, *, field: str, default: int, low: int, high: int) -> int:
    """``orchestrator.policy.bounded_int`` with the UI's error type."""
    try:
        return bounded_int(raw, field=field, default=default, low=low, high=high)
    except ValueError as exc:
        raise RunRequestError(f"{exc}.") from exc


def _optional_budget(
    raw: object, *, field: str, low: int, high: int
) -> int | None:
    """A budget the operator typed, or ``None`` for "auto" (unset).

    Empty input and ``None`` mean the operator left the budget to the
    pipeline defaults; anything else is validated like ``_bounded_int``
    but without its empty-to-default fallback.
    """
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    return _bounded_int(raw, field=field, default=low, low=low, high=high)


class RunManager:
    """Spawn, observe, and control orchestrator processes for the local UI."""

    def __init__(
        self,
        *,
        factory_root: Path,
        worktree_root: Path,
        nats_url: str,
        repo_extra: str | None = None,
        max_parallel: int = MAX_PARALLEL_RUNS,
        command_prefix: Sequence[str] | None = None,
        launcher: str = "subprocess",
    ) -> None:
        self.factory_root = Path(factory_root).resolve()
        self.worktree_root = Path(worktree_root).resolve()
        self.nats_url = nats_url
        self.repo_extra = repo_extra
        self.max_parallel = max(1, int(max_parallel))
        self.command_prefix = tuple(
            command_prefix or (sys.executable, "-m", "orchestrator.main")
        )
        if launcher not in {"subprocess", "queue"}:
            raise ValueError("launcher must be 'subprocess' or 'queue'")
        self.launcher = launcher
        self.publisher: Publisher | None = None
        self._runs: dict[str, RunHandle] = {}
        self._watchers: set[asyncio.Task] = set()
        self.restore()

    # -- registry -------------------------------------------------------

    def register_path(self, task_id: str) -> Path:
        return self.worktree_root / "_runs" / f"{task_id}.json"

    def restore(self) -> list[str]:
        """Load run registers left behind by an earlier UI process."""
        runs_dir = self.worktree_root / "_runs"
        if not runs_dir.is_dir():
            return []
        restored: list[str] = []
        for path in sorted(runs_dir.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            task_id = str(data.get("taskId") or "")
            if not is_valid_task_id(task_id) or task_id in self._runs:
                continue
            state = str(data.get("state") or "lost")
            try:
                started_at = float(data.get("startedAt") or 0.0)
            except (TypeError, ValueError):
                started_at = 0.0
            pid = data.get("pid")
            exit_code = data.get("exitCode")
            ticket_path = Path(str(data.get("ticketPath") or ""))
            handle = RunHandle(
                task_id=task_id,
                ticket_path=ticket_path,
                ticket_name=str(data.get("ticketName") or ticket_path.name),
                repo=Path(str(data.get("repo") or "")),
                log_path=Path(str(data.get("logPath") or "")),
                started_at=started_at,
                pid=pid if isinstance(pid, int) else None,
                state=state,
                exit_code_value=exit_code if isinstance(exit_code, int) else None,
                cancel_reason=str(data.get("cancelReason") or ""),
                repair_of=str(data.get("repairOf") or "") or None,
                launcher=str(data.get("launcher") or "subprocess"),
                extra={
                    "reviewMode": str(data.get("reviewMode") or "strict"),
                    "strategy": str(data.get("strategy") or "auto"),
                    "researchMode": str(data.get("researchMode") or "auto")
                    if str(data.get("researchMode") or "auto") in RESEARCH_MODES
                    else "auto",
                    "researcher": bool(data.get("researcher")),
                    "maxTurns": data.get("maxTurns") if isinstance(data.get("maxTurns"), int) else None,
                    "timeout": data.get("timeout") if isinstance(data.get("timeout"), int) else None,
                    "preflightWarnings": data.get("preflightWarnings") or [],
                    "restored": True,
                },
            )
            if state in {"running", "paused"} and not handle._pid_alive():
                handle.state = "lost"
                self._write_state(handle)
            self._runs[task_id] = handle
            restored.append(task_id)
        return restored

    def _state_payload(self, handle: RunHandle) -> dict:
        return {
            "taskId": handle.task_id,
            "state": handle.state,
            "pid": handle.pid,
            "ticketPath": str(handle.ticket_path),
            "ticketName": handle.ticket_name,
            "repo": str(handle.repo),
            "logPath": str(handle.log_path),
            "startedAt": handle.started_at,
            "updatedAt": time.time(),
            "exitCode": handle.exit_code,
            "cancelReason": handle.cancel_reason,
            "repairOf": handle.repair_of,
            "reviewMode": handle.extra.get("reviewMode"),
            "strategy": handle.extra.get("strategy") or "auto",
            "researchMode": handle.extra.get("researchMode") or "auto",
            "researcher": bool(handle.extra.get("researcher")),
            "maxTurns": handle.extra.get("maxTurns"),
            "timeout": handle.extra.get("timeout"),
            "preflightWarnings": handle.extra.get("preflightWarnings") or [],
            "launcher": handle.launcher,
        }

    def _write_state(self, handle: RunHandle) -> None:
        """Best effort: the register is operational state, not evidence."""
        try:
            write_register(self.worktree_root, self._state_payload(handle))
        except OSError:
            pass

    def _record(
        self,
        handle: RunHandle,
        state: str,
        *,
        exit_code: int | None = None,
        cancel_reason: str | None = None,
    ) -> None:
        handle.state = state
        if exit_code is not None:
            handle.exit_code_value = exit_code
        if cancel_reason is not None:
            handle.cancel_reason = cancel_reason
        self._write_state(handle)

    def repos(self) -> list[RepoOption]:
        return discover_repos(self.factory_root, self.repo_extra)

    def _refresh_from_register(self, handle: RunHandle) -> None:
        """Pick up state the worker wrote for a queued run."""
        if handle.launcher != "queue":
            return
        data = read_register(self.worktree_root, handle.task_id)
        if not data:
            return
        state = str(data.get("state") or handle.state)
        if state and state != handle.state:
            handle.state = state
        pid = data.get("pid")
        if isinstance(pid, int) and pid > 0:
            handle.pid = pid
        code = data.get("exitCode")
        if isinstance(code, int):
            handle.exit_code_value = code
        log_path = data.get("logPath")
        if log_path:
            handle.log_path = Path(str(log_path))
        reason = data.get("cancelReason")
        if reason is not None:
            handle.cancel_reason = str(reason)

    def get(self, task_id: str) -> RunHandle | None:
        handle = self._runs.get(task_id)
        if handle is not None:
            self._refresh_from_register(handle)
        if (
            handle is not None
            and handle.process is None
            and handle.state in {"running", "paused"}
            and not handle._pid_alive()
        ):
            # A detached run (restored after a UI restart) outlived the
            # handle: record that the monitor can no longer see it.
            self._record(handle, "lost")
        return handle

    def knows(self, task_id: str) -> bool:
        return task_id in self._runs

    def active_count(self) -> int:
        return sum(1 for handle in self._runs.values() if handle.active)

    def queued_count(self) -> int:
        return sum(1 for handle in self._runs.values() if handle.state == "queued")

    def tail(self, task_id: str, cap: int = LOG_TAIL_CAP) -> str:
        handle = self._runs.get(task_id)
        if handle is None:
            return ""
        try:
            data = handle.log_path.read_bytes()
        except OSError:
            return ""
        if len(data) > cap:
            data = b"...\n" + data[-cap:]
        return data.decode("utf-8", errors="replace")

    def _find_repo(self, value: str) -> RepoOption:
        options = self.repos()
        if not options:
            raise RunRequestError("No repository is configured for the UI.")
        if not value:
            raise RunRequestError("Choose a repository.")
        for option in options:
            if option.name == value:
                return option
        raise RunRequestError(f"Repository not allowed: {value}")

    def _find_or_create_repo(
        self, repo: str, *, create: bool, new_name: str, ticket_text: str = ""
    ) -> tuple[RepoOption, bool, str]:
        """Resolve the run target, scaffolding ``examples/<new_name>`` on request.

        Returns ``(option, created, stack)``. Creating is a request for a
        fresh directory under ``examples/``; an existing directory under
        that name is completed with any missing scaffold files
        (idempotent), never overwritten. The stack comes from
        ``detect_target_stack(ticket_text)`` and is empty when an
        existing repo was picked instead.
        """
        if create:
            name = validate_repo_name(new_name)
            stack = detect_target_stack(ticket_text)
            created = not (self.factory_root / "examples" / name).is_dir()
            path = scaffold_target_repo(self.factory_root, name, stack)
            return RepoOption(name, path, repo_test_hint(path)), created, stack
        return self._find_repo(str(repo or "")), False, ""

    # -- control --------------------------------------------------------

    def _require(self, task_id: str) -> RunHandle:
        handle = self._runs.get(task_id)
        if handle is None:
            raise RunRequestError("The monitor does not know this run.")
        return handle

    def _signal_group(self, handle: RunHandle, sig: int) -> bool:
        pid = handle.pid
        if pid is None and handle.process is not None:
            pid = handle.process.pid
        if pid is None or pid <= 0:
            return False
        try:
            if os.name == "nt":
                os.kill(pid, sig)
            else:
                # Only ever signal a group we created as its leader
                # (start_new_session=True when spawning). A restored or
                # forged register, or a reused pid, must not redirect
                # SIGTERM/SIGKILL at an unrelated process group.
                if os.getpgid(pid) != pid:
                    return False
                os.killpg(pid, sig)
            return True
        except OSError:
            return False

    async def _wait_exit(self, handle: RunHandle, timeout: float) -> int | None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            if handle.process is not None:
                if handle.process.returncode is not None:
                    return handle.process.returncode
            elif not handle._pid_alive():
                return handle.exit_code_value
            remaining = deadline - loop.time()
            if remaining <= 0:
                return None
            await asyncio.sleep(min(0.05, remaining))

    async def _publish_control(
        self, handle: RunHandle, subject: str, payload: dict
    ) -> str:
        if self.publisher is None:
            return ""
        body = {
            "command": subject.rsplit(".", 1)[-1],
            "source": "monitor",
            "pid": handle.pid,
            "requestedAt": utc_now_iso(),
            **payload,
        }
        try:
            await self.publisher(handle.task_id, subject, body)
        except Exception as exc:  # the process action already happened
            logger.warning("could not publish %s: %s", subject, exc)
            return str(exc)
        return ""

    async def pause(self, task_id: str, reason: str = "") -> RunHandle:
        handle = self._require(task_id)
        self._refresh_from_register(handle)
        if _SIGSTOP is None:
            raise RunRequestError("Pause is not supported on this platform.")
        if handle.state == "queued":
            raise RunRequestError("The run is still queued; wait until the worker picks it up.")
        if not handle.active:
            raise RunRequestError("The run is not active.")
        if handle.paused:
            raise RunRequestError("The run is already paused.")
        if not self._signal_group(handle, _SIGSTOP):
            raise RunRequestError("Could not signal the run process.")
        self._record(handle, "paused")
        await self._publish_control(
            handle,
            SUBJECTS["factory.task.paused"],
            {"reason": str(reason or "").strip()[:REASON_CAP]},
        )
        return handle

    async def resume(self, task_id: str, reason: str = "") -> RunHandle:
        handle = self._require(task_id)
        self._refresh_from_register(handle)
        if _SIGCONT is None:
            raise RunRequestError("Resume is not supported on this platform.")
        if handle.state == "queued":
            raise RunRequestError("The run is still queued; wait until the worker picks it up.")
        if not handle.paused:
            raise RunRequestError("The run is not paused.")
        if not self._signal_group(handle, _SIGCONT):
            raise RunRequestError("Could not signal the run process.")
        self._record(handle, "running")
        await self._publish_control(
            handle,
            SUBJECTS["factory.task.resumed"],
            {"reason": str(reason or "").strip()[:REASON_CAP]},
        )
        return handle

    async def cancel(self, task_id: str, reason: str = "") -> RunHandle:
        handle = self._require(task_id)
        self._refresh_from_register(handle)
        if not handle.active:
            raise RunRequestError("The run has already finished.")
        text = str(reason or "").strip()
        if len(text) > REASON_CAP:
            raise RunRequestError(f"The reason is too long (limit {REASON_CAP:,} chars).")
        text = text or "cancelled from the monitor"
        previous = handle.state
        if handle.state == "queued" and handle.pid is None:
            # The worker has not started a process yet. The register
            # write happens before the event, so the worker can skip it.
            self._record(handle, "cancelled", cancel_reason=text)
            await self._publish_control(
                handle,
                SUBJECTS["factory.task.cancelled"],
                {"reason": text, "previousState": previous, "exitCode": None},
            )
            return handle
        if handle.paused and _SIGCONT is not None:
            self._signal_group(handle, _SIGCONT)
            handle.state = "running"
        if not self._signal_group(handle, signal.SIGTERM):
            handle.state = previous
            raise RunRequestError("Could not signal the run process.")
        code = await self._wait_exit(handle, CONTROL_GRACE_SECONDS)
        if code is None:
            self._signal_group(handle, signal.SIGKILL)
            code = await self._wait_exit(handle, SIGKILL_GRACE_SECONDS)
        if code is None and handle.active:
            self._record(handle, previous)
            raise RunRequestError("The process did not stop after SIGKILL.")
        self._refresh_from_register(handle)
        self._record(handle, "cancelled", exit_code=code, cancel_reason=text)
        await self._publish_control(
            handle,
            SUBJECTS["factory.task.cancelled"],
            {
                "reason": text,
                "previousState": previous,
                "exitCode": code,
            },
        )
        return handle

    async def repair(self, task_id: str, reason: str = "") -> RunHandle:
        """Start a fresh run for the same ticket, seeded with a repair reason."""
        handle = self._require(task_id)
        if handle.active:
            raise RunRequestError("Stop the run before starting a repair.")
        try:
            ticket = handle.ticket_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise RunRequestError(
                f"The original ticket is no longer readable: {exc}"
            ) from exc
        text = str(reason or "").strip()
        if len(text) > REASON_CAP:
            raise RunRequestError(f"The reason is too long (limit {REASON_CAP:,} chars).")
        return await self.start(
            ticket=ticket,
            ticket_name=handle.ticket_name,
            repo=handle.repo.name,
            researcher=bool(handle.extra.get("researcher")),
            review_mode=str(handle.extra.get("reviewMode") or "strict"),
            strategy=str(handle.extra.get("strategy") or "auto"),
            research_mode=str(handle.extra.get("researchMode") or "auto"),
            max_turns=handle.extra.get("maxTurns"),
            timeout=handle.extra.get("timeout"),
            repair_reason=text or f"manual repair of {task_id}",
            repair_of=task_id,
        )

    def forget(self, task_id: str) -> None:
        """Remove local run artifacts. Refuses while the process is still live."""
        if not is_valid_task_id(task_id):
            raise RunRequestError("The task id is not valid.")
        handle = self.get(task_id)
        if handle is not None and handle.active:
            raise RunRequestError("Cancel the run before deleting it.")
        repo = handle.repo if handle is not None else self.worktree_root
        worktree = worktree_path(self.worktree_root, task_id)
        try:
            remove_worktree(repo, worktree, task_id)
        except OSError:
            pass
        if worktree.exists():
            shutil.rmtree(worktree, ignore_errors=True)
        for path in (
            self.register_path(task_id),
            self.worktree_root / "_runs" / f"{task_id}.log",
        ):
            try:
                path.unlink()
            except OSError:
                pass
        tickets = self.worktree_root / "_tickets"
        if tickets.is_dir():
            for path in tickets.glob(f"{task_id}-*.md"):
                try:
                    path.unlink()
                except OSError:
                    pass
        if handle is not None:
            log_path = handle.log_path
            if log_path.is_file():
                try:
                    log_path.unlink()
                except OSError:
                    pass
            ticket_path = handle.ticket_path
            if ticket_path.is_file() and ticket_path.name.startswith(f"{task_id}-"):
                try:
                    ticket_path.unlink()
                except OSError:
                    pass
        self._runs.pop(task_id, None)

    # -- start ----------------------------------------------------------

    async def start(  # noqa: C901 -- baseline; shrinks with RunSpec (plan Phase 2)
        self,
        *,
        ticket: str,
        ticket_name: str = "",
        repo: str = "",
        researcher: bool = False,
        review_mode: str = "strict",
        strategy: str = "auto",
        research_mode: str = "auto",
        max_turns: object = None,
        timeout: object = None,
        repair_reason: str = "",
        repair_of: str | None = None,
        create_repo: bool = False,
        new_repo_name: str = "",
    ) -> RunHandle:
        text = str(ticket or "")
        if not text.strip():
            raise RunRequestError("Paste the ticket markdown first.")
        if len(text) > TICKET_CAP:
            raise RunRequestError(
                f"The ticket is too large ({len(text):,} chars, limit {TICKET_CAP:,})."
            )
        target, repo_created, repo_stack = self._find_or_create_repo(
            str(repo or ""),
            create=bool(create_repo),
            new_name=str(new_repo_name or ""),
            ticket_text=text,
        )
        pf_errors, pf_warnings = preflight(target.path, text)
        if pf_errors:
            raise RunRequestError("Preflight failed: " + "; ".join(pf_errors))
        review = str(review_mode or "strict")
        if review not in REVIEW_MODES:
            raise RunRequestError("Review mode must be strict or demo.")
        # UI validation only; the worker validates again in parse_command.
        strategy_hint = str(strategy or "auto")
        if strategy_hint not in HINT_IDS:
            raise RunRequestError(
                "Strategy must be one of " + ", ".join(HINT_IDS) + "."
            )
        research = str(research_mode or "auto")
        if research not in RESEARCH_MODES:
            raise RunRequestError(
                "Research mode must be one of " + ", ".join(RESEARCH_MODES) + "."
            )
        # Empty budgets mean "auto": the flags stay out of the argv and
        # the pipeline falls back to its own defaults (20 turns / 600 s).
        turns = _optional_budget(max_turns, field="Max turns", low=1, high=200)
        seconds = _optional_budget(timeout, field="Timeout", low=10, high=86_400)
        seed_reason = str(repair_reason or "").strip()
        if len(seed_reason) > REASON_CAP:
            raise RunRequestError(f"The repair reason is too long (limit {REASON_CAP:,} chars).")
        if repair_of is not None and not is_valid_task_id(repair_of):
            raise RunRequestError("Invalid repair source task id.")
        if self.launcher == "queue":
            # The worker caps concurrent execution; the UI only caps the
            # number of pending commands so a stray click loop cannot
            # grow the queue without bound.
            if self.queued_count() >= MAX_QUEUED_RUNS:
                raise RunRequestError(
                    f"Already {self.queued_count()} runs queued; wait for the worker."
                )
        elif self.active_count() >= self.max_parallel:
            raise RunRequestError(
                f"Already {self.active_count()} runs active; wait for one to finish."
            )

        task_id = str(uuid.uuid4())
        slug = slugify(Path(str(ticket_name or "")).stem)
        ticket_dir = self.worktree_root / "_tickets"
        log_dir = self.worktree_root / "_runs"
        try:
            ticket_dir.mkdir(parents=True, exist_ok=True)
            log_dir.mkdir(parents=True, exist_ok=True)
            ticket_path = ticket_dir / f"{task_id}-{slug}.md"
            ticket_path.write_text(text, encoding="utf-8")
        except OSError as exc:
            raise RunRequestError(f"Could not store the ticket: {exc}") from exc
        log_path = log_dir / f"{task_id}.log"

        # One argv builder for every launcher (orchestrator.run_spec).
        # In queue mode the same spec is forwarded inside the command
        # payload below; ``cmd`` is then only the recorded preview.
        spec = RunSpec(
            ticket=ticket_path,
            repo=target.path,
            task_id=task_id,
            worktree_root=self.worktree_root,
            nats_url=self.nats_url,
            max_turns=turns,
            timeout=seconds,
            researcher_module=(
                "agents.researcher" if researcher else None
            ),
            review_mode=review,
            repair_reason=seed_reason or None,
            repair_of=repair_of,
            strategy=strategy_hint,
            research_mode=research,
        )
        preview_spec = spec
        if self.launcher == "queue":
            # The worker forwards strategy/research from the payload;
            # the recorded preview argv stays flag-free for them.
            preview_spec = replace(spec, strategy="auto", research_mode=None)
        cmd = [*self.command_prefix, *preview_spec.to_argv()]

        requested: dict[str, Any] = {
            "command": "run.repair" if repair_of else "run.started",
            "repo": str(target.path),
            "repoName": target.name,
            "ticketPath": str(ticket_path),
            "ticketChars": len(text),
            "researcher": bool(researcher),
            "researchMode": research,
            "reviewMode": review,
            # Always written so the evidence shows the hint even for auto;
            # the worker defaults a missing field to auto as well.
            "strategy": strategy_hint,
            "requestedAt": utc_now_iso(),
        }
        if turns is not None:
            requested["maxTurns"] = turns
        if seconds is not None:
            requested["timeout"] = seconds
        if repair_of:
            requested["repairOf"] = str(repair_of)
            requested["repairReason"] = seed_reason
        if repo_created:
            requested["repoCreated"] = True
        if repo_stack:
            requested["repoStack"] = repo_stack
        if pf_warnings:
            requested["preflightWarnings"] = list(pf_warnings)

        handle = RunHandle(
            task_id=task_id,
            ticket_path=ticket_path,
            ticket_name=ticket_path.name,
            repo=target.path,
            log_path=log_path,
            started_at=time.time(),
            extra={
                "cmd": cmd,
                "reviewMode": review,
                "strategy": strategy_hint,
                "researchMode": research,
                "researcher": bool(researcher),
                "maxTurns": turns,
                "timeout": seconds,
                "repoCreated": bool(repo_created),
                "repoStack": repo_stack,
                "preflightWarnings": list(pf_warnings),
            },
            repair_of=str(repair_of) if repair_of else None,
            launcher=self.launcher,
            state="queued" if self.launcher == "queue" else "starting",
        )

        if self.launcher == "queue":
            # Queue mode: the worker owns the process. The register is
            # written before the command so the worker can always merge
            # its pid/state into an existing entry.
            self._runs[task_id] = handle
            self._write_state(handle)
            try:
                if self.publisher is None:
                    raise RuntimeError("no event publisher is configured")
                await self.publisher(
                    task_id, SUBJECTS["factory.command.requested"], requested
                )
            except Exception as exc:
                self._record(handle, "lost", cancel_reason=f"publish failed: {exc}")
                try:
                    if self.publisher is not None:
                        await self.publisher(
                            task_id,
                            SUBJECTS["factory.command.rejected"],
                            {"reason": str(exc), **requested},
                        )
                except Exception:
                    pass
                raise RunRequestError(
                    f"Could not publish the request: {exc}"
                ) from exc
            return handle

        try:
            if self.publisher is None:
                raise RuntimeError("no event publisher is configured")
            await self.publisher(task_id, SUBJECTS["factory.command.requested"], requested)
        except Exception as exc:
            raise RunRequestError(f"Could not publish the request: {exc}") from exc

        env = os.environ.copy()
        env["PYTHONPATH"] = (
            str(self.factory_root) + os.pathsep + env.get("PYTHONPATH", "")
        )
        env["NATS_URL"] = self.nats_url
        env["PYTHONUNBUFFERED"] = "1"

        kwargs: dict = {}
        if os.name != "nt":
            kwargs["start_new_session"] = True
        log = log_path.open("ab")
        try:
            log.write((f"$ {shlex.join(cmd)}\n\n").encode("utf-8"))
            if repo_created:
                log.write(
                    (
                        f"created target repo: examples/{target.name}"
                        f" (stack: {repo_stack or 'existing'})\n\n"
                    ).encode("utf-8")
                )
            for warning in pf_warnings:
                log.write(f"preflight warning: {warning}\n".encode("utf-8"))
            if pf_warnings:
                log.write(b"\n")
            log.flush()
            handle.process = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=str(self.factory_root),
                env=env,
                stdout=log,
                stderr=asyncio.subprocess.STDOUT,
                **kwargs,
            )
        except Exception as exc:
            handle.error = str(exc)
            handle.state = "lost"
            try:
                await self.publisher(
                    task_id,
                    SUBJECTS["factory.command.rejected"],
                    {"reason": str(exc), **requested},
                )
            except Exception:
                pass
            raise RunRequestError(f"Could not start the orchestrator: {exc}") from exc
        finally:
            log.close()
        handle.pid = handle.process.pid
        handle.state = "running"
        self._runs[task_id] = handle
        self._write_state(handle)
        self._watch(handle)
        return handle

    def _watch(self, handle: RunHandle) -> None:
        async def watch() -> None:
            process = handle.process
            if process is None:
                return
            try:
                code = await process.wait()
            except Exception:
                return
            if handle.state != "cancelled":
                self._record(handle, "exited", exit_code=code)

        task = asyncio.create_task(watch())
        self._watchers.add(task)
        task.add_done_callback(self._watchers.discard)
