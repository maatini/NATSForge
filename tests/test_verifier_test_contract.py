"""The standalone verifier must not execute compromised test files."""

import hashlib
import json
from unittest.mock import AsyncMock, Mock

import pytest

from agents import verifier
from orchestrator.sandbox import CommandResult


@pytest.mark.parametrize("bad", ["changed", "conflicting", "missing", "invalid"])
async def test_verifier_refuses_to_execute_invalid_test_contract(
    tmp_path, monkeypatch, bad
):
    test = tmp_path / "test_example.py"
    test.write_text("def test_ok(): assert True\n")
    if bad == "conflicting":
        test.write_text(
            'def test_bad():\n assert "a" in value\n assert "a" not in value\n'
        )
    lock = tmp_path / "lock.json"
    if bad != "missing":
        lock.write_text(
            json.dumps({test.name: hashlib.sha256(test.read_bytes()).hexdigest()})
        )
    if bad == "changed":
        test.write_text('raise RuntimeError("never execute")')
    if bad == "invalid":
        lock.write_text("null")
    published = []

    async def publish(js, event):
        published.append(event)

    monkeypatch.setattr(
        verifier, "connect_js", AsyncMock(return_value=(AsyncMock(), object()))
    )
    monkeypatch.setattr(verifier, "replay_task_events", AsyncMock(return_value=[]))
    monkeypatch.setattr(verifier, "publish_event", publish)
    monkeypatch.setattr(verifier, "snapshot_changes", lambda _: ())
    command = Mock(side_effect=AssertionError("must not execute invalid tests"))
    monkeypatch.setattr(verifier, "run_command", command)
    args = verifier.parse_args(
        [
            "--task-id",
            "task",
            "--worktree",
            str(tmp_path),
            "--nats-url",
            "unused",
            "--strategy",
            "implement",
            "--test-command",
            "python",
            "--tester-lock",
            str(lock),
        ]
    )
    assert await verifier.run_verifier(args) == 1
    command.assert_not_called()
    assert published[-1]["type"] == "factory.gate.rejected"
    assert not any(e["type"] == "factory.output.published" for e in published)


async def test_test_time_mutation_outranks_a_red_test_result(tmp_path, monkeypatch):
    test = tmp_path / "test_example.py"
    test.write_text("def test_ok(): assert True\n")
    lock = tmp_path / "lock.json"
    lock.write_text(
        json.dumps({test.name: hashlib.sha256(test.read_bytes()).hexdigest()})
    )
    published = []

    async def publish(js, event):
        published.append(event)

    def mutate(*args, **kwargs):
        test.write_text("# changed during test run")
        return CommandResult(1, "red")

    monkeypatch.setattr(
        verifier, "connect_js", AsyncMock(return_value=(AsyncMock(), object()))
    )
    monkeypatch.setattr(verifier, "replay_task_events", AsyncMock(return_value=[]))
    monkeypatch.setattr(verifier, "publish_event", publish)
    monkeypatch.setattr(verifier, "snapshot_changes", lambda _: ())
    monkeypatch.setattr(verifier, "ignored_paths", lambda *_: ())
    monkeypatch.setattr(verifier, "run_command", mutate)
    args = verifier.parse_args(
        [
            "--task-id",
            "task",
            "--worktree",
            str(tmp_path),
            "--nats-url",
            "unused",
            "--strategy",
            "implement",
            "--test-command",
            "python",
            "--tester-lock",
            str(lock),
        ]
    )
    assert await verifier.run_verifier(args) == 1
    assert published[-1]["payload"]["reason"].startswith("tester lock violated:")


async def test_verifier_rejects_new_conftest_before_execution(tmp_path, monkeypatch):
    root = tmp_path / "tests"
    root.mkdir()
    test = root / "test_example.py"
    test.write_text("def test_ok(): assert True\n")
    lock = tmp_path / "lock.json"
    lock.write_text(
        json.dumps(
            {"tests/test_example.py": hashlib.sha256(test.read_bytes()).hexdigest()}
        )
    )
    (root / "conftest.py").write_text('raise RuntimeError("never load")')
    published = []

    async def publish(js, event):
        published.append(event)

    monkeypatch.setattr(
        verifier, "connect_js", AsyncMock(return_value=(AsyncMock(), object()))
    )
    monkeypatch.setattr(verifier, "replay_task_events", AsyncMock(return_value=[]))
    monkeypatch.setattr(verifier, "publish_event", publish)
    monkeypatch.setattr(verifier, "snapshot_changes", lambda _: ())
    command = Mock(side_effect=AssertionError("must not execute injected conftest"))
    monkeypatch.setattr(verifier, "run_command", command)
    args = verifier.parse_args(
        [
            "--task-id",
            "task",
            "--worktree",
            str(tmp_path),
            "--nats-url",
            "unused",
            "--strategy",
            "implement",
            "--test-command",
            "python",
            "--tester-lock",
            str(lock),
            "--protected-test-root",
            "tests",
        ]
    )
    assert await verifier.run_verifier(args) == 1
    command.assert_not_called()
    assert "added protected test file" in published[-1]["payload"]["reason"]
