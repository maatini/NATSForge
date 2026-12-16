"""Process policy for agent and test commands.

This is not an OS sandbox. Agents run on the host. Optional Docker
wrapping applies only to the frozen test command (network none, worktree
mount). Host Bash can still write outside the worktree.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import signal
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from orchestrator.models import role_provider_key_envs

Role = Literal[
    "triage",
    "planner",
    "tester",
    "builder",
    "verifier",
    "reviewer",
    "researcher",
    "testcmd",
]

LLM_ROLES: frozenset[str] = frozenset(
    {"triage", "planner", "tester", "builder", "reviewer", "researcher"}
)

_KEEP = frozenset(
    {
        "PATH",
        "HOME",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "TERM",
        "TMPDIR",
        "TEMP",
        "TMP",
        "USER",
        "LOGNAME",
        "PYTHONPATH",
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "VIRTUAL_ENV",
    }
)

# Non-secret factory configuration that child processes may need. Secrets
# and operator-only settings (notification webhooks, UI roots, host
# allowlists, repair/timeout budgets) are deliberately absent.
_FACTORY_CHILD_ENV = frozenset(
    {
        "FACTORY_ROOT",
        "FACTORY_MODELS",
        "FACTORY_MODEL",
        "FACTORY_EFFORT",
        "FACTORY_MODEL_TRIAGE",
        "FACTORY_MODEL_RESEARCHER",
        "FACTORY_MODEL_PLANNER",
        "FACTORY_MODEL_TESTER",
        "FACTORY_MODEL_BUILDER",
        "FACTORY_MODEL_REVIEWER",
        "FACTORY_EFFORT_TRIAGE",
        "FACTORY_EFFORT_RESEARCHER",
        "FACTORY_EFFORT_PLANNER",
        "FACTORY_EFFORT_TESTER",
        "FACTORY_EFFORT_BUILDER",
        "FACTORY_EFFORT_REVIEWER",
        "FACTORY_REVIEW_MODE",
        "FACTORY_LIVE_METER",
        "FACTORY_LOG_LEVEL",
        "FACTORY_MAX_TURNS",
        "FACTORY_SANDBOX",
        "FACTORY_SANDBOX_IMAGE",
    }
)

class SandboxError(RuntimeError):
    """Requested confinement cannot be applied."""


@dataclass(frozen=True)
class CommandResult:
    """Keep process execution failures distinct from the test tool's exit."""

    exit_code: int
    output: str = ""
    execution_error: str | None = None
    timed_out: bool = False

    @property
    def completed(self) -> bool:
        return self.execution_error is None and not self.timed_out and self.exit_code >= 0


# PIDs of processes started by this orchestrator. A monitor-side cancel
# sends SIGTERM to the orchestrator; the handler kills these groups first
# so no agent or test command survives as an orphan.
_active_pids: set[int] = set()


def register_process(pid: int | None) -> None:
    if pid and pid > 0:
        _active_pids.add(pid)


def unregister_process(pid: int | None) -> None:
    if pid:
        _active_pids.discard(pid)


def kill_active_processes() -> int:
    """Kill every process group this orchestrator started. Returns the count."""
    pids = list(_active_pids)
    for pid in pids:
        _kill_group(pid)
    _active_pids.clear()
    return len(pids)


def env_for_role(role: Role, base: Mapping[str, str]) -> dict[str, str]:
    """Copy a minimal environment for ``role``. Secrets stay role-scoped."""
    env: dict[str, str] = {}
    for key, value in base.items():
        if key in _KEEP or key in _FACTORY_CHILD_ENV or key.startswith("FAKE_"):
            env[key] = value
        elif key == "NATS_URL" and role not in LLM_ROLES:
            # LLM agents receive --nats-url on argv; keeping the bare URL
            # out of their shell environment removes an easy evidence path.
            env[key] = value
    if role in LLM_ROLES:
        key_envs = role_provider_key_envs(role)
        if key_envs is None:
            # Unbound roles (or a FACTORY_MODEL_<ROLE> override) keep the
            # historical global Anthropic environment.
            for key, value in base.items():
                if key.startswith("ANTHROPIC_"):
                    env[key] = value
        else:
            for key in key_envs:
                if key in base:
                    env[key] = base[key]
    for key in list(env):
        if key.startswith("AWS_") or key in {"GITHUB_TOKEN", "SSH_AUTH_SOCK"}:
            env.pop(key, None)
    if role not in LLM_ROLES:
        env.pop("ANTHROPIC_API_KEY", None)
        env.pop("ANTHROPIC_BASE_URL", None)
        for key in list(env):
            if key.endswith("_API_KEY"):
                env.pop(key, None)
    return env


def _kill_group(pid: int) -> None:
    if os.name == "nt":
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        return
    try:
        os.killpg(pid, signal.SIGKILL)
    except OSError:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


async def run_process(
    cmd: Sequence[str],
    timeout: int,
    env: Mapping[str, str],
    role: Role,
) -> tuple[int, str, bool]:
    """Run ``cmd`` in a new session. Timeout kills the process group."""
    filtered = env_for_role(role, env)
    kwargs: dict = {}
    if os.name != "nt":
        kwargs["start_new_session"] = True
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        env=filtered,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        **kwargs,
    )
    register_process(proc.pid)
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        text = (stdout or b"").decode("utf-8", errors="replace")
        return proc.returncode or 0, text, False
    except asyncio.TimeoutError:
        if proc.pid:
            _kill_group(proc.pid)
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except asyncio.TimeoutError:
            proc.kill()
        return 124, "timeout", True
    finally:
        unregister_process(proc.pid)


def sandbox_mode(override: str | None = None) -> str:
    mode = (override or os.environ.get("FACTORY_SANDBOX") or "process").strip().lower()
    if mode not in {"process", "docker"}:
        raise SandboxError(f"unknown FACTORY_SANDBOX={mode!r} (process|docker)")
    return mode


def run_command(
    worktree: Path,
    command: Sequence[str],
    timeout: int | None = None,
    sandbox_mode: str | None = None,
    *,
    report_file: Path | None = None,
    observer: Path | None = None,
) -> CommandResult:
    """Optionally pass a private report file as the final command argument."""
    mode = sandbox_mode if sandbox_mode is not None else (os.environ.get("FACTORY_SANDBOX") or "process")
    mode = mode.strip().lower()
    if mode == "docker":
        return _run_docker(worktree, command, timeout, report_file)
    if mode != "process":
        raise SandboxError(f"unknown FACTORY_SANDBOX={mode!r} (process|docker)")
    if report_file is not None:
        command = [*command, str(report_file.resolve())]
    if observer is not None:
        return _run_host(worktree, command, timeout, observer=observer)
    return _run_host(worktree, command, timeout)


def _run_host(worktree: Path, command: Sequence[str], timeout: int | None,
              *, observer: Path | None = None) -> CommandResult:
    env = env_for_role("testcmd", os.environ)
    if observer is not None:
        env['PYTHONPATH'] = str(Path(__file__).resolve().parents[1]) + os.pathsep + env.get('PYTHONPATH', '')
        env.update(PYTEST_PLUGINS="orchestrator._gate_observer", FACTORY_GATE_OBSERVER=str(observer))
    kwargs: dict = {
        "cwd": str(worktree),
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "env": env,
    }
    if os.name != "nt":
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(list(command), **kwargs)
    except FileNotFoundError:
        detail = f"command not found: {command[0]}"
        return CommandResult(127, execution_error=detail)
    except (OSError, ValueError) as exc:
        return CommandResult(126, execution_error=f"could not start command: {exc}")
    register_process(proc.pid)
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if proc.pid:
            _kill_group(proc.pid)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        return CommandResult(124, execution_error="timeout", timed_out=True)
    finally:
        unregister_process(proc.pid)
    code = proc.returncode
    if code is None:
        return CommandResult(1, out or "", "missing process exit status")
    if code < 0:
        return CommandResult(code, out or "", f"process terminated by signal {-code}")
    return CommandResult(code, out or "")


def _run_docker(
    worktree: Path,
    command: Sequence[str],
    timeout: int | None,
    report_file: Path | None = None,
) -> CommandResult:
    if shutil.which("docker") is None:
        raise SandboxError("FACTORY_SANDBOX=docker but docker is not on PATH")
    image = os.environ.get("FACTORY_SANDBOX_IMAGE") or "python:3.11-slim"
    worktree = Path(worktree).resolve()
    argv = list(command)
    if argv and Path(argv[0]).resolve() == Path(sys.executable).resolve():
        argv[0] = "python"
    mounts = []
    if report_file is not None:
        report = "/natsforge-report.json"
        mounts = ["-v", f"{report_file.resolve()}:{report}:rw"]
        argv.append(report)
    uid = os.getuid() if hasattr(os, "getuid") else 0
    gid = os.getgid() if hasattr(os, "getgid") else 0
    docker_cmd = [
        "docker",
        "run",
        "--rm",
        "--network=none",
        "--read-only",
        "--tmpfs",
        "/tmp",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--user",
        f"{uid}:{gid}",
        "-v",
        f"{worktree}:/work:rw",
        *mounts,
        "-w",
        "/work",
        image,
        *argv,
    ]
    return _run_host(Path("/"), docker_cmd, timeout)
