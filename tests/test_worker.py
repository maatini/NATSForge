"""Worker queue: command validation, dedupe ledger and durable consumption."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from events.schema import (
    AGENT_MONITOR,
    AGENT_ORCHESTRATOR,
    SUBJECTS,
    make_event,
)
from orchestrator.nats_client import (
    connect_js,
    publish_event,
    replay_task_events,
)
from orchestrator.run_register import read_register
from orchestrator.worker import (
    FACTORY_ROOT,
    CommandError,
    CommandLedger,
    Worker,
    command_argv,
    parse_command,
)


@pytest.fixture(autouse=True)
def _temp_factory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "factory"
    (root / "targets" / "target").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(sys.modules[__name__], "FACTORY_ROOT", root)
    return root


def _worktree(tmp_path: Path) -> Path:
    worktree = tmp_path / "wt"
    (worktree / "_tickets").mkdir(parents=True)
    return worktree


def _ticket(worktree: Path, name: str = "demo.md", body: str = "# Ticket\nDo it\n") -> Path:
    path = worktree / "_tickets" / name
    path.write_text(body, encoding="utf-8")
    return path


def _command_event(
    task_id: str,
    ticket: Path,
    *,
    repo: Path | None = None,
    **payload_overrides,
) -> dict:
    payload = {
        "command": "run.started",
        "repo": str(repo or FACTORY_ROOT / "targets" / "target"),
        "repoName": "target",
        "ticketPath": str(ticket),
        "researcher": True,
        "reviewMode": "demo",
        "maxTurns": 7,
        "timeout": 45,
        "requestedAt": "2026-12-09T00:00:00+00:00",
        **payload_overrides,
    }
    return make_event(task_id, AGENT_MONITOR, SUBJECTS["factory.command.requested"], payload)


def test_parse_command_accepts_ui_payload(tmp_path: Path):
    worktree = _worktree(tmp_path)
    ticket = _ticket(worktree)
    event = _command_event("task-1", ticket)
    spec = parse_command(
        event,
        factory_root=FACTORY_ROOT,
        worktree_root=worktree,
    )
    assert spec.task_id == "task-1"
    assert spec.ticket == ticket.resolve()
    assert spec.repo == (FACTORY_ROOT / "targets" / "target").resolve()
    assert spec.researcher is True
    assert spec.review_mode == "demo"
    assert spec.max_turns == 7
    assert spec.timeout == 45

    argv = command_argv(spec, worktree_root=worktree)
    assert argv[1:3] == ["-m", "orchestrator.main"]
    assert "--researcher" in argv
    assert "--review-mode" in argv and "demo" in argv
    assert "--task-id" in argv and "task-1" in argv


def test_parse_command_rejects_ticket_outside_sidecar(tmp_path: Path):
    worktree = _worktree(tmp_path)
    outside = tmp_path / "outside.md"
    outside.write_text("# Ticket\n", encoding="utf-8")
    event = _command_event("task-2", outside)
    with pytest.raises(CommandError, match="outside"):
        parse_command(event, factory_root=FACTORY_ROOT, worktree_root=worktree)


def test_parse_command_rejects_repo_outside_allowlist(tmp_path: Path):
    worktree = _worktree(tmp_path)
    ticket = _ticket(worktree)
    outside = tmp_path / "outside-repo"
    outside.mkdir()
    event = _command_event("task-3", ticket, repo=outside)
    with pytest.raises(CommandError, match="not allowed"):
        parse_command(event, factory_root=FACTORY_ROOT, worktree_root=worktree)


def test_parse_command_rejects_bad_limits_and_review_mode(tmp_path: Path):
    worktree = _worktree(tmp_path)
    ticket = _ticket(worktree)
    for override, message in (
        ({"reviewMode": "yolo"}, "review mode"),
        ({"maxTurns": 0}, "max turns"),
        ({"timeout": 1}, "timeout"),
    ):
        event = _command_event("task-4", ticket, **override)
        with pytest.raises(CommandError, match=message):
            parse_command(event, factory_root=FACTORY_ROOT, worktree_root=worktree)


def test_parse_command_requires_event_id(tmp_path: Path):
    worktree = _worktree(tmp_path)
    ticket = _ticket(worktree)
    event = _command_event("task-5", ticket)
    event["eventId"] = ""
    with pytest.raises(CommandError, match="eventId"):
        parse_command(event, factory_root=FACTORY_ROOT, worktree_root=worktree)


def test_parse_command_accepts_strategy_and_forwards_it(tmp_path: Path):
    worktree = _worktree(tmp_path)
    ticket = _ticket(worktree)
    event = _command_event("task-strategy", ticket, strategy="docs")
    spec = parse_command(
        event,
        factory_root=FACTORY_ROOT,
        worktree_root=worktree,
    )
    assert spec.strategy == "docs"

    argv = command_argv(spec, worktree_root=worktree)
    assert "--strategy" in argv
    assert argv[argv.index("--strategy") + 1] == "docs"


def test_parse_command_accepts_v2_strategies_and_forwards_them(tmp_path: Path):
    worktree = _worktree(tmp_path)
    ticket = _ticket(worktree)
    for strategy_id in ("refactor", "test-only"):
        event = _command_event(
            f"task-{strategy_id}", ticket, strategy=strategy_id
        )
        spec = parse_command(
            event, factory_root=FACTORY_ROOT, worktree_root=worktree
        )
        assert spec.strategy == strategy_id
        argv = command_argv(spec, worktree_root=worktree)
        assert argv[argv.index("--strategy") + 1] == strategy_id


def test_parse_command_rejects_unknown_strategy(tmp_path: Path):
    worktree = _worktree(tmp_path)
    ticket = _ticket(worktree)
    event = _command_event("task-strategy-bad", ticket, strategy="banana")
    with pytest.raises(CommandError, match="strategy must be one of"):
        parse_command(event, factory_root=FACTORY_ROOT, worktree_root=worktree)


def test_parse_command_defaults_strategy_to_auto(tmp_path: Path):
    worktree = _worktree(tmp_path)
    ticket = _ticket(worktree)
    event = _command_event("task-strategy-auto", ticket)
    spec = parse_command(
        event,
        factory_root=FACTORY_ROOT,
        worktree_root=worktree,
    )
    assert spec.strategy == "auto"

    argv = command_argv(spec, worktree_root=worktree)
    assert "--strategy" not in argv


def test_ledger_persists_across_instances(tmp_path: Path):
    ledger = CommandLedger(tmp_path / "wt")
    ledger.mark("evt-1", "started", taskId="t1")
    assert ledger.seen("evt-1")["outcome"] == "started"
    assert json.loads((tmp_path / "wt" / "_worker" / "commands.json").read_text())[
        "commands"
    ]["evt-1"]["taskId"] == "t1"
    again = CommandLedger(tmp_path / "wt")
    assert again.seen("evt-1")["outcome"] == "started"


def _publish_command(event: dict, nats_url: str) -> None:
    async def publish() -> None:
        nc, js = await connect_js(nats_url)
        try:
            await publish_event(js, event)
        finally:
            await nc.close()

    asyncio.run(publish())


async def _events(nats_url: str, task_id: str) -> list[dict]:
    nc, js = await connect_js(nats_url)
    try:
        return await replay_task_events(js, task_id)
    finally:
        await nc.close()


def test_worker_spawns_run_and_acks_after_task_created(nats_url: str, tmp_path: Path):
    worktree = _worktree(tmp_path)
    ticket = _ticket(worktree)
    event = _command_event("worker-ok", ticket)
    _publish_command(event, nats_url)

    worker = Worker(
        nats_url=nats_url,
        worktree_root=worktree,
        factory_root=FACTORY_ROOT,
        main_module="tests.fake_orchestrator",
        task_create_timeout=10,
    )
    asyncio.run(asyncio.wait_for(worker.run(once=True), timeout=30))

    events = asyncio.run(_events(nats_url, "worker-ok"))
    assert [item["type"] for item in events].count("factory.task.created") == 1
    assert "factory.command.rejected" not in [item["type"] for item in events]

    register = read_register(worktree, "worker-ok")
    assert register["state"] == "exited"
    assert isinstance(register["pid"], int)
    assert Path(register["logPath"]).read_text(encoding="utf-8").startswith("$ ")
    assert worker.ledger.seen(event["eventId"])["outcome"] == "started"

    # A restarted worker reuses the durable consumer and the ledger.
    again = Worker(
        nats_url=nats_url,
        worktree_root=worktree,
        factory_root=FACTORY_ROOT,
        main_module="tests.fake_orchestrator",
        task_create_timeout=10,
    )
    asyncio.run(asyncio.wait_for(again.run(once=True), timeout=30))
    events = asyncio.run(_events(nats_url, "worker-ok"))
    assert [item["type"] for item in events].count("factory.task.created") == 1
    assert again.ledger.seen(event["eventId"])["outcome"] == "started"


def test_worker_skips_command_for_existing_task(nats_url: str, tmp_path: Path):
    worktree = _worktree(tmp_path)
    ticket = _ticket(worktree)

    async def seed() -> None:
        nc, js = await connect_js(nats_url)
        try:
            await publish_event(
                js,
                make_event(
                    "worker-dup",
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.task.created"],
                    {"ticketPath": str(ticket)},
                ),
            )
        finally:
            await nc.close()

    asyncio.run(seed())
    event = _command_event("worker-dup", ticket)
    _publish_command(event, nats_url)

    worker = Worker(
        nats_url=nats_url,
        worktree_root=worktree,
        factory_root=FACTORY_ROOT,
        main_module="tests.fake_orchestrator",
        task_create_timeout=5,
    )
    asyncio.run(asyncio.wait_for(worker.run(once=True), timeout=30))

    events = asyncio.run(_events(nats_url, "worker-dup"))
    assert [item["type"] for item in events].count("factory.task.created") == 1
    assert worker.ledger.seen(event["eventId"])["outcome"] == "duplicate"
    assert read_register(worktree, "worker-dup") is None


def test_worker_seeds_created_tasks_from_triage_rejected(nats_url: str, tmp_path: Path):
    worktree = _worktree(tmp_path)
    _ticket(worktree)

    async def seed() -> None:
        nc, js = await connect_js(nats_url)
        try:
            await publish_event(
                js,
                make_event(
                    "worker-triage",
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.triage.rejected"],
                    {"reasonCode": "repo_missing"},
                ),
            )
        finally:
            await nc.close()

    asyncio.run(seed())

    worker = Worker(
        nats_url=nats_url,
        worktree_root=worktree,
        factory_root=FACTORY_ROOT,
        main_module="tests.fake_orchestrator",
        task_create_timeout=5,
    )

    async def prime() -> None:
        nc, js = await connect_js(nats_url)
        try:
            await worker._prime_from_stream(js)
        finally:
            await nc.close()

    asyncio.run(prime())
    assert "worker-triage" in worker.created_tasks


def test_wait_for_task_created_accepts_triage_rejected(nats_url: str, tmp_path: Path):
    worktree = _worktree(tmp_path)
    _ticket(worktree)

    async def seed() -> None:
        nc, js = await connect_js(nats_url)
        try:
            await publish_event(
                js,
                make_event(
                    "worker-triage-wait",
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.triage.rejected"],
                    {"reasonCode": "repo_missing"},
                ),
            )
        finally:
            await nc.close()

    asyncio.run(seed())

    worker = Worker(
        nats_url=nats_url,
        worktree_root=worktree,
        factory_root=FACTORY_ROOT,
        main_module="tests.fake_orchestrator",
        task_create_timeout=5,
    )

    class _ExitedProcess:
        returncode = 0

        async def wait(self) -> int:
            return 0

    async def wait_for_start() -> bool:
        nc, js = await connect_js(nats_url)
        try:
            return await worker._wait_for_task_created(
                js, "worker-triage-wait", _ExitedProcess()
            )
        finally:
            await nc.close()

    assert asyncio.run(wait_for_start()) is True


def test_worker_rejects_bad_command_and_acks_it(nats_url: str, tmp_path: Path):
    worktree = _worktree(tmp_path)
    ticket = _ticket(worktree)
    outside = tmp_path / "outside-repo"
    outside.mkdir()
    event = _command_event("worker-bad", ticket, repo=outside)
    _publish_command(event, nats_url)

    worker = Worker(
        nats_url=nats_url,
        worktree_root=worktree,
        factory_root=FACTORY_ROOT,
        main_module="tests.fake_orchestrator",
        task_create_timeout=5,
    )
    asyncio.run(asyncio.wait_for(worker.run(once=True), timeout=30))

    events = asyncio.run(_events(nats_url, "worker-bad"))
    rejected = [item for item in events if item["type"] == "factory.command.rejected"]
    assert len(rejected) == 1
    assert rejected[0]["payload"]["source"] == "worker"
    assert "not allowed" in rejected[0]["payload"]["reason"]
    assert worker.ledger.seen(event["eventId"])["outcome"] == "rejected"
    assert read_register(worktree, "worker-bad") is None


def _worker(tmp_path: Path) -> Worker:
    return Worker(
        nats_url="nats://example:4222",
        worktree_root=tmp_path / "wt",
        factory_root=FACTORY_ROOT,
        main_module="tests.fake_orchestrator",
    )


def test_previous_attempt_alive_is_not_spawned_again(tmp_path: Path):
    worktree = _worktree(tmp_path)
    ticket = _ticket(worktree)
    event = _command_event("worker-live", ticket)
    spec = parse_command(event, factory_root=FACTORY_ROOT, worktree_root=worktree)
    worker = _worker(tmp_path)
    from orchestrator.run_register import write_register

    write_register(
        worktree,
        {"taskId": spec.task_id, "state": "running", "pid": os.getpid()},
    )
    assert worker._previous_attempt_in_flight(spec) is True
    assert worker.ledger.seen(spec.event_id)["outcome"] == "already-running"


def test_previous_attempt_dead_is_marked_lost(tmp_path: Path):
    worktree = _worktree(tmp_path)
    ticket = _ticket(worktree)
    event = _command_event("worker-dead", ticket)
    spec = parse_command(event, factory_root=FACTORY_ROOT, worktree_root=worktree)
    worker = _worker(tmp_path)
    from orchestrator.run_register import write_register

    write_register(
        worktree,
        {"taskId": spec.task_id, "state": "running", "pid": 999_999_999},
    )
    assert worker._previous_attempt_in_flight(spec) is True
    assert read_register(worktree, spec.task_id)["state"] == "lost"
    assert "unconfirmed" in read_register(worktree, spec.task_id)["error"]
    assert worker.ledger.seen(spec.event_id)["outcome"] == "lost"


@pytest.mark.parametrize(
    "bad", ["deleted", "empty", "encoding", "payload", "repo", "task"]
)
def test_restart_does_not_launch_invalid_pending_command(tmp_path, bad):
    root = _worktree(tmp_path)
    ticket = _ticket(root)
    event = _command_event("pending", ticket)
    if bad == "deleted":
        ticket.unlink()
    elif bad == "empty":
        ticket.write_bytes(b"")
    elif bad == "encoding":
        ticket.write_bytes(b"\xff")
    elif bad == "payload":
        event["payload"] = None
    elif bad == "repo":
        event["payload"]["repo"] = ""
    else:
        event["taskId"] = "../other"
    with pytest.raises(CommandError):
        parse_command(event, factory_root=FACTORY_ROOT, worktree_root=root)
