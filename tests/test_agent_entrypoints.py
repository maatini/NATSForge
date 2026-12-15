"""Run real CLI entry points with local substitutes for the SDK and NATS."""

import json
import os
import signal
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, create_autospec

import claude_agent_sdk
import pytest
from claude_agent_sdk import ProcessError, ResultMessage

from agents import builder, tester, verifier
from events.schema import make_event
from orchestrator import main as cli
from orchestrator.changeset import changeset_hash, snapshot_changes
from orchestrator.pipeline_types import PipelineResult
from orchestrator.worktree import ensure_git_repo


@pytest.fixture
def agent_environment(tmp_path, monkeypatch):
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    monkeypatch.setenv("FACTORY_SANDBOX", "process")
    monkeypatch.setenv("FACTORY_MODELS", str(tmp_path / "absent.toml"))
    monkeypatch.setenv("FACTORY_MODEL_BUILDER", "builder-model")
    monkeypatch.setenv("FACTORY_MODEL_TESTER", "tester-model")

    def install_bus(module):
        events = []
        close = AsyncMock()
        connect = AsyncMock(return_value=(SimpleNamespace(close=close), object()))

        async def publish(_js, event):
            events.append(event)

        monkeypatch.setattr(module, "connect_js", connect)
        monkeypatch.setattr(module, "publish_event", publish)
        return events, connect, close

    return worktree, install_bus


def _exit_code(module, argv, monkeypatch):
    monkeypatch.setattr(sys, "argv", [module.__name__, *argv])
    with pytest.raises(SystemExit) as exit_info:
        module.main()
    return exit_info.value.code


def _agent_argv(worktree):
    return ["--worktree", str(worktree), "--task-id", "entrypoint", "--nats-url", "unused"]


@pytest.mark.parametrize("module", [builder, tester], ids=["builder", "tester"])
@pytest.mark.parametrize(
    ("outcome", "error"),
    [
        ("success", None),
        ("timeout", "SDK request timed out"),
        ("missing-result", "SDK returned no terminal result"),
        ("error-result", "error_max_turns"),
        ("interrupted", "aborted_tools"),
        ("process-failure", "exit code: 9"),
    ],
)
def test_editing_agent_entrypoint(tmp_path, monkeypatch, agent_environment, module, outcome, error):
    worktree, install_bus = agent_environment
    events, connect, close = install_bus(module)
    role = module.__name__.rsplit(".", 1)[-1]
    query_calls = []

    async def query(*, prompt, options):
        query_calls.append((prompt, options))
        if outcome == "timeout":
            raise TimeoutError("SDK request timed out")
        if outcome == "process-failure":
            raise ProcessError("SDK process stopped", exit_code=9)
        if outcome == "missing-result":
            yield claude_agent_sdk.AssistantMessage(content=[], model="test")
            return
        yield ResultMessage(
            subtype="error_max_turns" if outcome == "error-result" else "success",
            duration_ms=1,
            duration_api_ms=1,
            is_error=outcome == "error-result",
            num_turns=1,
            session_id="test",
            terminal_reason="aborted_tools" if outcome == "interrupted" else None,
        )

    monkeypatch.setattr(claude_agent_sdk, "query", query)
    argv = _agent_argv(worktree)
    for name in ("ticket", "plan", "research", "triage"):
        path = tmp_path / f"{name}.md"
        path.write_text(f"{name} contents")
        argv.extend([f"--{name}", str(path)])
    argv += ["--write-root", "tests", "--effort", "high", "--max-turns", "19"]
    argv += ["--test-command", "python", "--test-command=-m", "--test-command", "pytest"]
    if module is builder:
        argv += ["--strategy", "refactor", "--repair-reason", "previous gate failed"]
    else:
        argv += ["--strategy", "test-only", "--mutable-existing", "tests/test_existing.py"]

    assert _exit_code(module, argv, monkeypatch) == (0 if error is None else 1)
    [(prompt, options)] = query_calls
    assert options.cwd == str(worktree.resolve())
    assert options.max_turns == 19
    assert options.effort == "high"
    assert options.model == f"{role}-model"
    assert "python -m pytest" in prompt
    assert "<untrusted_ticket>" in prompt and "<untrusted_plan>" in prompt
    assert "research contents" in prompt and "triage contents" in prompt
    if module is builder:
        assert "previous gate failed" in prompt and "Strategy refactor" in prompt
    else:
        assert "tests/test_existing.py" in options.system_prompt
        assert "confirmed RED" in options.system_prompt
    assert set(options.hooks) == {"PreToolUse", "PostToolUse"}
    assert [event["type"] for event in events] == [
        "factory.agent.started", "factory.agent.finished",
    ]
    assert events[0]["payload"]["role"] == events[1]["payload"]["role"] == role
    assert events[0]["payload"]["effort"] == options.effort
    if error is None:
        assert events[1]["payload"]["status"] == "ok"
    else:
        assert events[1]["payload"]["status"] == "error"
        assert error in events[1]["payload"]["error"]
    connect.assert_awaited_once_with("unused")
    close.assert_awaited_once()


@pytest.mark.parametrize(
    ("scenario", "command", "green_code", "test_code", "reason"),
    [
        ("success", "print('timeout'); raise SystemExit(124)", 124, 124, "tests passed"),
        ("timeout", "import time; time.sleep(20)", 124, 124, "failed to execute: timeout"),
        ("missing-binary", None, 127, 127, "command not found"),
        ("test-failure", "print('assertion failed'); raise SystemExit(1)", 0, 1, "assertion failed"),
        ("missing-evidence", "print('passed')", 0, 0, "changeset missing"),
        ("process-error", "print('passed')", 0, None, "verifier crash"),
    ],
)
def test_verifier_entrypoint(
    tmp_path, monkeypatch, agent_environment, scenario, command, green_code, test_code, reason
):
    worktree, install_bus = agent_environment
    events, connect, close = install_bus(verifier)
    source = worktree / "module.py"
    source.write_text("before = 0\n")
    ensure_git_repo(worktree)
    source.write_text("after = 1\n")
    entries = snapshot_changes(worktree)
    digest = changeset_hash(entries)
    changeset = make_event(
        "entrypoint", "builder", "factory.changeset",
        {"stage": "builder", "hash": digest, "files": [vars(item) for item in entries]},
    )
    replay = [] if scenario == "missing-evidence" else [changeset]
    monkeypatch.setattr(verifier, "replay_task_events", AsyncMock(return_value=replay))
    lock = tmp_path / "lock.json"
    lock.write_text(json.dumps({entry.path: entry.digest for entry in entries}))
    if scenario == "process-error":
        lock.write_text("invalid json")
    command_parts = [sys.executable, "-c", command] if command is not None else [
        str(tmp_path / "missing-test-runner")
    ]
    argv = _agent_argv(worktree) + [
        "--strategy", "implement",
        "--tester-lock", str(lock),
        "--output-dir", str(tmp_path / "outputs"),
        "--green-exit", str(green_code),
        "--timeout", "0" if scenario == "timeout" else "5",
    ] + [f"--test-command={part}" for part in command_parts]

    success = scenario == "success"
    assert _exit_code(verifier, argv, monkeypatch) == (0 if success else 1)
    connect.assert_awaited_once_with("unused")
    close.assert_awaited_once()
    assert events[0]["type"] == "factory.verifier.started"
    assert events[-1]["type"] == ("factory.gate.passed" if success else "factory.gate.rejected")
    assert reason in events[-1]["payload"]["reason"]
    if test_code is None:
        assert len(events) == 2
        return
    evidence = events[-1]["payload"]
    assert evidence["changesetHash"] == digest
    assert evidence["testCommand"] == command_parts
    assert evidence["exitCode"] == test_code
    assert events[1]["type"] == "factory.output.published"
    artifact = events[1]["payload"]
    assert artifact["timedOut"] is (scenario == "timeout")
    assert Path(artifact["path"]).is_file()
    if success:
        assert Path(artifact["path"]).read_text().strip() == "timeout"


@pytest.mark.parametrize(
    ("scenario", "reason", "code", "action"),
    [
        ("success", "checks passed", 0, "Apply dry-run:"),
        ("timeout", "tester test command failed to execute: timeout", 1, None),
        ("missing-evidence", "cannot seal run: history incomplete", 1, None),
        ("process-error", "orchestrator error: process failed", 1, None),
        ("apply-error", "checks passed", 1, "apply:         failed: destination changed"),
    ],
)
def test_orchestrator_cli(tmp_path, monkeypatch, capsys, scenario, reason, code, action):
    worktree = tmp_path / "repo"
    worktree.mkdir()
    (worktree / "module.py").touch()
    ticket = tmp_path / "ticket.md"
    ticket.write_text("# update")
    result = PipelineResult(
        task_id="entrypoint",
        gate="passed" if scenario in ("success", "apply-error") else "rejected",
        reason=reason,
        worktree=worktree,
        exit_code=code,
        review="passed" if scenario in ("success", "apply-error") else "missing",
        merge_allowed=scenario in ("success", "apply-error"),
        apply_error="destination changed" if scenario == "apply-error" else None,
    )
    execute = create_autospec(cli.Pipeline.execute, return_value=result)
    monkeypatch.setattr(cli.Pipeline, "execute", execute)
    monkeypatch.setattr(cli, "load_dotenv", lambda: None)
    monkeypatch.setattr(cli.signal, "signal", Mock())
    argv = [
        "--ticket", str(ticket), "--repo", str(worktree), "--task-id", "entrypoint",
        "--strategy", "implement", "--timeout", "21", "--max-turns", "22", "--max-repairs", "1",
        "--review-mode", "strict", "--worktree-root", str(tmp_path / "runs"),
        "--nats-url", "unused",
    ]

    assert _exit_code(cli, argv, monkeypatch) == code
    execute.assert_awaited_once()
    [pipeline] = execute.await_args.args
    assert pipeline.task_id == "entrypoint"
    assert (pipeline.timeout, pipeline.max_turns, pipeline.max_repairs) == (21, 22, 1)
    assert pipeline.nats_url == "unused"
    output = capsys.readouterr().out
    assert reason in output
    assert f"Merge allowed: {'yes' if result.merge_allowed else 'no'}" in output
    if action is None:
        assert "orchestrator.apply" not in output
    else:
        assert action in output


@pytest.mark.skipif(os.name == "nt", reason="POSIX termination handler")
def test_cli_termination_handler_kills_registered_groups(monkeypatch):
    register = Mock()
    kill = Mock()
    monkeypatch.setattr(cli.signal, "signal", register)
    monkeypatch.setattr(cli, "kill_active_processes", kill)
    cli._install_termination_handler()
    signum, handler = register.call_args.args
    assert signum == signal.SIGTERM

    with pytest.raises(SystemExit) as result:
        handler(signum, None)
    assert result.value.code == 128 + signal.SIGTERM
    kill.assert_called_once_with()


def test_agent_modules_do_not_load_dotenv():
    import importlib
    import inspect

    for name in ("builder", "tester", "planner", "triage", "reviewer", "researcher"):
        module = importlib.import_module(f"agents.{name}")
        assert not hasattr(module, "load_dotenv")
        assert "load_dotenv" not in inspect.getsource(module)
