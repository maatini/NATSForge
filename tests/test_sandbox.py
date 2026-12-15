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

MODELS_TOML = """
[providers.openrouter]
base_url = "https://openrouter.ai/api"
api_key_env = "OPENROUTER_API_KEY"

[providers.deepseek]
base_url = "https://api.deepseek.com/anthropic"
api_key_env = "DEEPSEEK_API_KEY"

[roles.builder]
provider = "openrouter"
model = "primary-model"
fallback_provider = "deepseek"
fallback_model = "fallback-model"

[roles.reviewer]
provider = "deepseek"
model = "review-model"
"""


def _model_env(monkeypatch, tmp_path, present: bool = True) -> None:
    path = tmp_path / ("models.toml" if present else "absent.toml")
    if present:
        path.write_text(MODELS_TOML, encoding="utf-8")
    monkeypatch.setenv("FACTORY_MODELS", str(path))
    for role in ("TRIAGE", "RESEARCHER", "PLANNER", "TESTER", "BUILDER", "REVIEWER"):
        monkeypatch.delenv(f"FACTORY_MODEL_{role}", raising=False)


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


def test_env_for_role_unbound_builder_keeps_global_anthropic_env_only(
    monkeypatch, tmp_path
):
    _model_env(monkeypatch, tmp_path, present=False)
    base = {
        "PATH": "/bin",
        "HOME": "/tmp",
        "ANTHROPIC_API_KEY": "secret",
        "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
        "STRIPE_API_KEY": "unrelated",
        "FACTORY_MODEL": "deepseek-flash",
        "FACTORY_NOTIFY_WEBHOOK": "https://hooks.example/secret",
        "NATS_URL": "nats://127.0.0.1:4222",
    }
    env = env_for_role("builder", base)
    assert env["ANTHROPIC_API_KEY"] == "secret"
    assert env["ANTHROPIC_BASE_URL"].startswith("https://")
    assert env["FACTORY_MODEL"] == "deepseek-flash"
    assert "STRIPE_API_KEY" not in env
    assert "NATS_URL" not in env
    assert "FACTORY_NOTIFY_WEBHOOK" not in env


def test_env_for_role_passes_only_bound_provider_keys(monkeypatch, tmp_path):
    _model_env(monkeypatch, tmp_path)
    base = {
        "PATH": "/bin",
        "HOME": "/tmp",
        "ANTHROPIC_API_KEY": "global-secret",
        "ANTHROPIC_BASE_URL": "https://api.anthropic.com",
        "OPENROUTER_API_KEY": "sk-or-secret",
        "DEEPSEEK_API_KEY": "sk-ds-secret",
        "STRIPE_API_KEY": "unrelated",
        "FACTORY_MODELS": str(tmp_path / "models.toml"),
        "FACTORY_MODEL": "deepseek-flash",
        "FACTORY_NOTIFY_WEBHOOK": "https://hooks.example/secret",
        "NATS_URL": "nats://127.0.0.1:4222",
    }
    builder = env_for_role("builder", base)
    assert builder["OPENROUTER_API_KEY"] == "sk-or-secret"
    assert builder["DEEPSEEK_API_KEY"] == "sk-ds-secret"
    assert "ANTHROPIC_API_KEY" not in builder
    assert "ANTHROPIC_BASE_URL" not in builder
    assert "STRIPE_API_KEY" not in builder
    assert "FACTORY_MODELS" in builder
    assert "FACTORY_NOTIFY_WEBHOOK" not in builder
    assert "NATS_URL" not in builder
    reviewer = env_for_role("reviewer", base)
    assert reviewer["DEEPSEEK_API_KEY"] == "sk-ds-secret"
    assert "OPENROUTER_API_KEY" not in reviewer
    assert "ANTHROPIC_API_KEY" not in reviewer
    # A role without a binding keeps the global Anthropic environment.
    planner = env_for_role("planner", base)
    assert planner["ANTHROPIC_API_KEY"] == "global-secret"
    assert "OPENROUTER_API_KEY" not in planner
    assert "DEEPSEEK_API_KEY" not in planner
    for role in ("verifier", "testcmd"):
        env = env_for_role(role, base)
        assert env["FACTORY_MODELS"].endswith("models.toml")
        assert "OPENROUTER_API_KEY" not in env
        assert "DEEPSEEK_API_KEY" not in env
        assert "STRIPE_API_KEY" not in env


def test_env_for_role_role_override_uses_global_anthropic_env(
    monkeypatch, tmp_path
):
    _model_env(monkeypatch, tmp_path)
    monkeypatch.setenv("FACTORY_MODEL_BUILDER", "override-model")
    base = {
        "PATH": "/bin",
        "ANTHROPIC_API_KEY": "global-secret",
        "ANTHROPIC_BASE_URL": "https://api.anthropic.com",
        "OPENROUTER_API_KEY": "sk-or-secret",
        "DEEPSEEK_API_KEY": "sk-ds-secret",
    }
    env = env_for_role("builder", base)
    assert env["ANTHROPIC_API_KEY"] == "global-secret"
    assert "OPENROUTER_API_KEY" not in env
    assert "DEEPSEEK_API_KEY" not in env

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
