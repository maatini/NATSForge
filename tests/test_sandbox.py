"""Process policy: env allowlists, process-group timeouts, docker fail-closed."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

from orchestrator.sandbox import (
    SandboxError,
    env_for_role,
    run_command,
    run_process,
)


def test_env_for_role_strips_api_key_for_verifier_and_testcmd():
    base = {
        "PATH": "/bin",
        "HOME": "/tmp",
        "ANTHROPIC_API_KEY": "secret",
        "AWS_SECRET_ACCESS_KEY": "aws",
        "GITHUB_TOKEN": "gh",
        "NATS_URL": "nats://127.0.0.1:4222",
        "PYTHONPATH": "/factory",
    }
    for role in ("verifier", "testcmd"):
        env = env_for_role(role, base)
        assert "ANTHROPIC_API_KEY" not in env
        assert "AWS_SECRET_ACCESS_KEY" not in env
        assert "GITHUB_TOKEN" not in env
        assert env["NATS_URL"] == "nats://127.0.0.1:4222"
        assert env["PATH"] == "/bin"


def test_env_for_role_keeps_api_key_for_builder():
    base = {
        "PATH": "/bin",
        "HOME": "/tmp",
        "ANTHROPIC_API_KEY": "secret",
        "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
        "FACTORY_MODEL": "deepseek-flash",
        "NATS_URL": "nats://127.0.0.1:4222",
    }
    env = env_for_role("builder", base)
    assert env["ANTHROPIC_API_KEY"] == "secret"
    assert env["FACTORY_MODEL"] == "deepseek-flash"
    assert env["ANTHROPIC_BASE_URL"].startswith("https://")


def test_env_for_role_keeps_models_config_pointer_for_llm_roles_only():
    base = {
        "PATH": "/bin",
        "FACTORY_MODELS": "models.toml",
        "FACTORY_MODEL": "deepseek-flash",
        "OPENROUTER_API_KEY": "sk-or-secret",
        "DEEPSEEK_API_KEY": "sk-ds-secret",
        "ANTHROPIC_API_KEY": "secret",
    }
    for role in ("builder", "planner", "tester", "reviewer", "researcher"):
        env = env_for_role(role, base)
        assert env["FACTORY_MODELS"] == "models.toml", role
        # Provider keys from models.toml must reach the agent process so
        # it can inject the right one into its SDK subprocess.
        assert env["OPENROUTER_API_KEY"] == "sk-or-secret", role
        assert env["DEEPSEEK_API_KEY"] == "sk-ds-secret", role
    for role in ("verifier", "testcmd"):
        env = env_for_role(role, base)
        # The config pointer is factory config, but provider keys are
        # secrets: they must never reach the gate or the test command.
        assert env["FACTORY_MODELS"] == "models.toml", role
        assert "OPENROUTER_API_KEY" not in env, role
        assert "DEEPSEEK_API_KEY" not in env, role


async def test_run_process_timeout_kills_child_process_group(tmp_path: Path):
    script = tmp_path / "hang.py"
    script.write_text(
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        f"open({str(tmp_path / 'child.pid')!r}, 'w').write(str(child.pid))\n"
        "time.sleep(120)\n"
    )
    env = env_for_role("builder", os.environ)
    code, _out, timed_out = await run_process(
        [sys.executable, str(script)], timeout=1, env=env, role="builder"
    )
    assert timed_out is True
    assert code == 124
    pid_file = tmp_path / "child.pid"
    # The child may have been killed before writing the pid; if it wrote,
    # the grandchild must not still be running.
    if pid_file.exists():
        pid = int(pid_file.read_text())

        def _still_running(pid: int) -> bool:
            # A zombie still answers os.kill(pid, 0) (e.g. in a container
            # whose init does not reap) but is not running any more.
            proc_stat = Path(f"/proc/{pid}/stat")
            if proc_stat.is_file():
                try:
                    state = proc_stat.read_text().rsplit(") ", 1)[1].split()[0]
                except (OSError, IndexError):
                    return False
                return state != "Z"
            try:
                os.kill(pid, 0)
            except OSError:
                return False
            return True

        deadline = time.time() + 2
        while time.time() < deadline and _still_running(pid):
            time.sleep(0.05)
        assert _still_running(pid) is False


def test_run_command_timeout(tmp_path: Path):
    script = tmp_path / "sleep.py"
    script.write_text("import time; time.sleep(30)\n")
    result = run_command(
        tmp_path,
        [sys.executable, str(script)],
        timeout=1,
        sandbox_mode="process",
    )
    assert result.exit_code == 124
    assert result.execution_error == "timeout"
    assert result.timed_out


def test_docker_mode_without_docker_raises(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("FACTORY_SANDBOX", "docker")
    monkeypatch.setattr("orchestrator.sandbox.shutil.which", lambda _name: None)
    with pytest.raises(SandboxError):
        run_command(tmp_path, [sys.executable, "-c", "print(1)"], timeout=5, sandbox_mode="docker")


def test_docker_pytest_uses_private_report_and_rejects_stale_data(tmp_path, monkeypatch):
    from orchestrator import sandbox
    from orchestrator.target_contract import load_contract, run_tester_command

    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_fail.py").write_text("def test_wrong(): assert False\n")
    original_host = sandbox._run_host
    monkeypatch.setattr(sandbox.shutil, "which", lambda _: "docker")
    monkeypatch.setenv("FACTORY_SANDBOX_IMAGE", "local-pytest")
    reports = []

    def docker_run(cwd, command, timeout):
        assert cwd == Path("/")
        assert "--network=none" in command and "--read-only" in command
        assert f"{tmp_path.resolve()}:/work:rw" in command
        argv = command[command.index("local-pytest") + 1:]
        assert argv[0] == "python"
        suffix = f":{argv[-1]}:rw"
        report = Path(next(arg.removesuffix(suffix) for arg in command if arg.endswith(suffix)))
        assert report.is_file() and not report.is_relative_to(tmp_path)
        assert not report.read_bytes()
        if reports:
            # Replay a previous invocation into the fresh mount.
            report.write_bytes(reports[0])
            return sandbox.CommandResult(1)
        result = original_host(tmp_path, [sys.executable, *argv[1:-1], str(report)], timeout)
        reports.append(report.read_bytes())
        return result

    monkeypatch.setattr(sandbox, "_run_host", docker_run)
    contract = load_contract(tmp_path)
    new = {"tests/test_fail.py"}
    first = run_tester_command(tmp_path, contract, sandbox_mode="docker")
    assert contract.confirms_red(first, new), first.output
    second = run_tester_command(tmp_path, contract, sandbox_mode="docker")
    assert not contract.confirms_red(second, new)
