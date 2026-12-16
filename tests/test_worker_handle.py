"""Worker._handle decision paths with faked spawn/supervise (no NATS).

Integration tests (test_worker.py, live NATS) cover the real spawn;
here the branching logic — dedupe, cancellation, previous-attempt
recovery, not-created — is pinned fast.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest

import orchestrator.worker as worker_mod
from events.schema import SUBJECTS, event_json, make_event
from orchestrator.run_register import read_register, update_register
from orchestrator.worker import Worker

FACTORY_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _temp_factory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "factory"
    (root / "targets" / "target").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(sys.modules[__name__], "FACTORY_ROOT", root)
    return root


class FakeMessage:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.acked = 0
        self.naked = 0

    async def ack(self) -> None:
        self.acked += 1

    async def nak(self) -> None:
        self.naked += 1


class FakeProcess:
    def __init__(self, pid: int = 4242, returncode: int | None = None) -> None:
        self.pid = pid
        self.returncode = returncode

    async def wait(self) -> int:
        self.returncode = 0
        return 0


class FakeNC:
    closed = False

    async def close(self) -> None:
        self.closed = True


def _worker(tmp_path: Path) -> Worker:
    return Worker(
        nats_url="nats://fake",
        worktree_root=tmp_path / "wt",
        factory_root=FACTORY_ROOT,
    )


def _message(tmp_path: Path, task_id: str = "task-1", **payload_overrides) -> FakeMessage:
    root = tmp_path / "wt"
    tickets = root / "_tickets"
    tickets.mkdir(parents=True, exist_ok=True)
    ticket = tickets / "ticket.md"
    ticket.write_text("# Ticket\n")
    payload = {
        "repo": str(FACTORY_ROOT / "targets" / "target"),
        "repoName": "target",
        "ticketPath": str(ticket),
        "reviewMode": "strict",
        "strategy": "auto",
    }
    payload.update(payload_overrides)
    event = make_event(task_id, "monitor", SUBJECTS["factory.command.requested"], payload)
    return FakeMessage(event_json(event))


def _record_publishes(monkeypatch) -> list[dict]:
    published: list[dict] = []

    async def fake_publish(js, event):
        published.append(event)

    monkeypatch.setattr(worker_mod, "publish_event", fake_publish)
    return published


async def test_handle_malformed_message_is_dropped(tmp_path):
    worker = _worker(tmp_path)
    assert await worker._handle(object(), FakeMessage(b"not json")) is False


async def test_handle_rejected_command_marks_ledger_and_publishes(tmp_path, monkeypatch):
    published = _record_publishes(monkeypatch)
    worker = _worker(tmp_path)
    message = _message(tmp_path, ticketPath=str(tmp_path / "outside.md"))
    assert await worker._handle(object(), message) is False
    assert published[-1]["type"] == "factory.command.rejected"
    assert "outside" in published[-1]["payload"]["reason"]


async def test_handle_ledger_duplicate_skips_spawn(tmp_path, monkeypatch):
    worker = _worker(tmp_path)
    message = _message(tmp_path)
    event_id = _event_id_of(message)
    worker.ledger.mark(event_id, "started", taskId="task-1")

    async def fail_spawn(spec):
        raise AssertionError("must not spawn")

    worker._spawn = fail_spawn  # type: ignore[method-assign]
    assert await worker._handle(object(), message) is False


def _event_id_of(message: FakeMessage) -> str:
    import json

    return str(json.loads(message.data)["eventId"])


async def test_handle_created_and_cancelled_and_active_skip(tmp_path, monkeypatch):
    _record_publishes(monkeypatch)
    worker = _worker(tmp_path)

    worker.created_tasks.add("task-1")
    assert await worker._handle(object(), _message(tmp_path)) is False

    worker = _worker(tmp_path)
    worker.cancelled_tasks.add("task-1")
    assert await worker._handle(object(), _message(tmp_path)) is False

    worker = _worker(tmp_path)
    worker._active["task-1"] = FakeProcess()  # type: ignore[assignment]
    assert await worker._handle(object(), _message(tmp_path)) is False


async def test_previous_attempt_alive_or_lost(tmp_path):
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        worker = _worker(tmp_path)
        update_register(worker.worktree_root, "task-1", state="running", pid=proc.pid)
        spec = worker_mod.parse_command(
            _event_dict(tmp_path), factory_root=FACTORY_ROOT,
            worktree_root=worker.worktree_root,
        )
        assert worker._previous_attempt_in_flight(spec) is True
        assert worker.ledger.seen(spec.event_id)["outcome"] == "already-running"

        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        update_register(worker.worktree_root, "task-1", state="starting", pid=dead.pid)
        assert worker._previous_attempt_in_flight(spec) is True
        assert read_register(worker.worktree_root, "task-1")["state"] == "lost"
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def _event_dict(tmp_path: Path) -> dict:
    import json

    message = _message(tmp_path)
    return json.loads(message.data)


async def test_handle_spawn_failure_rejects(tmp_path, monkeypatch):
    published = _record_publishes(monkeypatch)
    worker = _worker(tmp_path)

    async def fail_spawn(spec):
        raise RuntimeError("boom")

    worker._spawn = fail_spawn  # type: ignore[method-assign]
    message = _message(tmp_path)
    assert await worker._handle(object(), message) is False
    assert worker.ledger.seen(_event_id_of(message))["outcome"] == "spawn-failed"
    assert published[-1]["type"] == "factory.command.rejected"


async def test_handle_not_created_marks_exited_and_rejects(tmp_path, monkeypatch):
    published = _record_publishes(monkeypatch)
    worker = _worker(tmp_path)
    process = FakeProcess(returncode=3)

    async def fake_spawn(spec):
        return process

    async def fake_wait(js, task_id, proc):
        return False

    worker._spawn = fake_spawn  # type: ignore[method-assign]
    worker._wait_for_task_created = fake_wait  # type: ignore[method-assign]
    message = _message(tmp_path)
    assert await worker._handle(object(), message) is False
    assert worker.ledger.seen(_event_id_of(message))["outcome"] == "not-created"
    register = read_register(worker.worktree_root, "task-1")
    assert register["state"] == "exited"
    assert register["exitCode"] == 3
    assert published[-1]["type"] == "factory.command.rejected"


async def test_handle_success_acks_and_supervises(tmp_path, monkeypatch):
    _record_publishes(monkeypatch)
    worker = _worker(tmp_path)
    process = FakeProcess()

    async def fake_spawn(spec):
        return process

    async def fake_wait(js, task_id, proc):
        return True

    worker._spawn = fake_spawn  # type: ignore[method-assign]
    worker._wait_for_task_created = fake_wait  # type: ignore[method-assign]
    message = _message(tmp_path)
    assert await worker._handle(object(), message) is True
    assert message.acked == 1
    assert worker.ledger.seen(_event_id_of(message))["outcome"] == "started"
    assert "task-1" in worker.created_tasks
    for task in list(worker._supervisors):
        await asyncio.gather(task, return_exceptions=True)


def test_pid_alive_variants():
    assert Worker._pid_alive(os.getpid()) is True
    assert Worker._pid_alive("nope") is False  # type: ignore[arg-type]
    assert Worker._pid_alive(0) is False
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    assert Worker._pid_alive(proc.pid) is False


async def test_prime_from_stream_collects_created_and_cancelled(tmp_path, monkeypatch):
    worker = _worker(tmp_path)
    events = [
        make_event("t1", "orchestrator", SUBJECTS["factory.task.created"], {}),
        make_event("t2", "orchestrator", SUBJECTS["factory.triage.rejected"], {}),
        make_event("t3", "monitor", SUBJECTS["factory.task.cancelled"], {}),
        make_event("t4", "orchestrator", "factory.agent.started", {}),
    ]

    async def fake_replay(js):
        yield 1, None
        for seq, row in enumerate(events, 2):
            yield seq, row

    monkeypatch.setattr(worker_mod, "snapshot_rows", fake_replay)
    await worker._prime_from_stream(object())
    assert worker.created_tasks == {"t1", "t2"}
    assert worker.cancelled_tasks == {"t3"}


async def test_run_once_with_empty_fetch_returns_zero(tmp_path, monkeypatch):
    worker = _worker(tmp_path)

    class FakeSub:
        async def fetch(self, batch, timeout=None):
            raise TimeoutError("idle")

    class FakeJS:
        async def pull_subscribe(self, subject, **kwargs):
            return FakeSub()

    async def fake_connect(url):
        return FakeNC(), FakeJS()

    async def fake_replay(js):
        yield 1, None

    monkeypatch.setattr(worker_mod, "connect_js", fake_connect)
    monkeypatch.setattr(worker_mod, "snapshot_rows", fake_replay)
    assert await worker.run(once=True) == 0


async def test_reject_with_invalid_task_id_is_noop(tmp_path, monkeypatch):
    published = _record_publishes(monkeypatch)
    worker = _worker(tmp_path)
    await worker._reject(object(), {"taskId": "bad id!", "payload": {}}, "x")
    assert published == []


async def test_worker_restart_redelivery_never_duplicates_live_process(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    message = _message(tmp_path)
    first = _worker(tmp_path)
    update_register(first.worktree_root, 'task-1', state='running', pid=os.getpid())
    for _ in range(2):
        worker = _worker(tmp_path)
        spawn = AsyncMock()
        monkeypatch.setattr(worker, '_spawn', spawn)
        assert not await worker._handle(object(), message)
        spawn.assert_not_awaited()
        assert worker.ledger.seen(_event_id_of(message))['outcome'] == 'already-running'


async def test_worker_acknowledges_duplicate_and_requeues_failed_command(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    worker = _worker(tmp_path)
    nc = FakeNC()
    js = AsyncMock()
    duplicate, failed = _message(tmp_path), _message(tmp_path)
    js.pull_subscribe.return_value.fetch.side_effect = [[duplicate], [failed], []]
    monkeypatch.setattr(worker_mod, 'connect_js', AsyncMock(return_value=(nc, js)))
    monkeypatch.setattr(worker, '_prime_from_stream', AsyncMock())
    monkeypatch.setattr(worker, '_install_signal_handlers', lambda: None)
    monkeypatch.setattr(worker, '_handle', AsyncMock(side_effect=[False, RuntimeError('busy')]))
    assert await worker.run(once=True) == 0
    assert (duplicate.acked, duplicate.naked) == (1, 0)
    assert (failed.acked, failed.naked) == (0, 1)
    assert nc.closed


async def test_worker_launch_and_creation_evidence(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    worker = _worker(tmp_path)
    spec = worker_mod.parse_command(_event_dict(tmp_path), factory_root=FACTORY_ROOT,
                                    worktree_root=worker.worktree_root)
    spawn = AsyncMock(return_value=FakeProcess())
    monkeypatch.setattr(asyncio, 'create_subprocess_exec', spawn)
    process = await worker._spawn(spec)
    assert '--ticket' in spawn.await_args.args
    assert spawn.await_args.kwargs['env']['NATS_URL'] == 'nats://fake'
    assert spawn.await_args.kwargs['stdout'].closed
    for kind, expected in [('task.created', True), ('triage.rejected', True), ('task.completed', False)]:
        async def follow(js, task_id, include_history, event_type=kind):
            assert include_history and task_id == spec.task_id
            yield {'type': 'factory.' + event_type}
        monkeypatch.setattr(worker_mod, 'follow_task_events', follow)
        assert await worker._wait_for_task_created(object(), spec.task_id, process) is expected
    assert await worker._terminate(process) == 0


async def test_worker_shutdown_reaps_process_and_cancels_supervisor(tmp_path, monkeypatch):
    import signal
    from unittest.mock import Mock

    worker = _worker(tmp_path)
    process = FakeProcess()
    worker._active['task-1'] = process
    supervisor = asyncio.create_task(asyncio.sleep(60))
    worker._supervisors.add(supervisor)
    send = Mock()
    monkeypatch.setattr(worker, '_signal_process', send)
    monkeypatch.setattr(signal, 'SIGKILL', 9, raising=False)
    worker.request_stop()
    await worker.shutdown()
    assert supervisor.cancelled()
    assert process.returncode == 0
    assert [call.args[1] for call in send.call_args_list] == [signal.SIGTERM, signal.SIGKILL]


async def test_failed_ack_then_restart_uses_persistent_ledger(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    worker = _worker(tmp_path)
    message = _message(tmp_path)
    message.ack = AsyncMock(side_effect=ConnectionError("lost ack"))
    spawn = AsyncMock(return_value=FakeProcess())
    monkeypatch.setattr(Worker, "_spawn", spawn)
    monkeypatch.setattr(worker, "_wait_for_task_created", AsyncMock(return_value=True))
    assert await worker._handle(None, message)
    await asyncio.gather(*worker._supervisors)
    assert read_register(worker.worktree_root, "task-1")["state"] == "exited"
    assert not await _worker(tmp_path)._handle(None, message)
    spawn.assert_awaited_once()


async def test_timeout_before_creation_terminates_process_and_rejects_once(
    tmp_path, monkeypatch
):
    from unittest.mock import AsyncMock, Mock

    worker = _worker(tmp_path)
    process = FakeProcess()
    process.wait = AsyncMock(side_effect=[TimeoutError(), -9])
    monkeypatch.setattr(worker, "_spawn", AsyncMock(return_value=process))
    signals = Mock()
    monkeypatch.setattr(worker, "_signal_process", signals)
    monkeypatch.setattr(worker, "_wait_for_task_created", AsyncMock(return_value=False))
    published = _record_publishes(monkeypatch)
    message = _message(tmp_path)
    assert not await worker._handle(None, message)
    assert [c.args[1] for c in signals.call_args_list] == [
        worker_mod.signal.SIGTERM,
        worker_mod.signal.SIGKILL,
    ]
    assert read_register(worker.worktree_root, "task-1")["exitCode"] == -9
    assert not worker._active
    assert not await _worker(tmp_path)._handle(None, message)
    assert len(published) == 1


async def test_worker_stopping_while_process_is_waiting(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    worker = _worker(tmp_path)
    spec = SimpleNamespace(task_id="job")
    proc = SimpleNamespace(pid=99, returncode=None, wait=asyncio.Event().wait)
    worker._active["job"] = proc
    await worker._semaphore.acquire()
    signals = Mock()
    monkeypatch.setattr(worker, "_signal_process", signals)
    task = asyncio.create_task(worker._supervise(spec, proc))
    worker._supervisors.add(task)
    await asyncio.sleep(0)
    worker.request_stop()

    async def finished():
        proc.returncode = -9
        return -9

    proc.wait = finished
    await worker.shutdown()
    assert task.cancelled() and not worker._active and not worker._semaphore.locked()
    assert signals.call_args.args[1] == worker_mod.signal.SIGKILL


async def test_creation_grace_after_exit_and_missing_confirmation(
    tmp_path, monkeypatch
):
    worker = _worker(tmp_path)

    async def replay(*args, **kwargs):
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        yield {"type": "factory.task.completed"}

    monkeypatch.setattr(worker_mod, "follow_task_events", replay)
    assert not await worker._wait_for_task_created(None, "job", FakeProcess())

    async def timeout(task, timeout):
        raise TimeoutError

    monkeypatch.setattr(worker_mod.asyncio, "wait_for", timeout)
    assert not await worker._wait_for_task_created(None, "job", FakeProcess())


async def test_cancellation_during_spawn_does_not_restart(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock, Mock

    worker = _worker(tmp_path)
    message = _message(tmp_path)
    spawn = AsyncMock(return_value=FakeProcess())
    monkeypatch.setattr(Worker, "_spawn", spawn)
    monkeypatch.setattr(worker, "_register_cancelled", Mock(side_effect=[False, False, True]))
    signals = Mock()
    monkeypatch.setattr(worker, "_signal_process", signals)
    assert not await worker._handle(None, message)
    assert not worker._active
    signals.assert_called_once()
    assert not await _worker(tmp_path)._handle(None, message)
    spawn.assert_awaited_once()
