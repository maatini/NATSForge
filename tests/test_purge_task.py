"""purge_task removes one task from FACTORY without touching others."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from events.schema import (
    AGENT_ORCHESTRATOR,
    STREAM_NAME,
    SUBJECTS,
    event_json,
    make_event,
)
from orchestrator.nats_client import purge_task


class _FakeSub:
    def __init__(self, messages: list) -> None:
        self._messages = list(messages)
        self.unsubscribed = False

    async def fetch(self, batch: int, timeout: float = 0.5):
        if not self._messages:
            raise TimeoutError()
        taken = self._messages[:batch]
        self._messages = self._messages[batch:]
        return taken

    async def unsubscribe(self) -> None:
        self.unsubscribed = True


class FakeJS:
    def __init__(self, command_messages: list | None = None) -> None:
        self.purge_calls: list[tuple[str, str | None]] = []
        self.deleted: list[tuple[str, int]] = []
        self._command_messages = list(command_messages or [])
        self.sub = _FakeSub(self._command_messages)

    async def stream_info(self, name, subjects_filter):
        state = SimpleNamespace(last_seq=13, subjects={subjects_filter: len(self._command_messages)})
        return SimpleNamespace(state=state)

    async def purge_stream(self, name: str, seq=None, subject=None, keep=None) -> bool:
        self.purge_calls.append((name, subject))
        return True

    async def pull_subscribe(self, subject, stream=None, config=None):
        return self.sub

    async def delete_msg(self, stream_name: str, seq: int) -> bool:
        self.deleted.append((stream_name, seq))
        return True


def _command_msg(task_id: str, seq: int):
    event = make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.command.requested"], {})
    return SimpleNamespace(
        data=event_json(event),
        metadata=SimpleNamespace(sequence=SimpleNamespace(stream=seq)),
    )


async def test_purge_task_purges_scoped_subject():
    js = FakeJS()
    await purge_task(js, "task-keep")
    assert js.purge_calls == [(STREAM_NAME, "factory.task-keep.>")]


async def test_purge_task_deletes_matching_command_requested():
    js = FakeJS(
        [
            _command_msg("task-keep", 11),
            _command_msg("task-other", 12),
            _command_msg("task-keep", 13),
        ]
    )
    await purge_task(js, "task-keep")
    assert js.deleted == [(STREAM_NAME, 11), (STREAM_NAME, 13)]
    assert js.sub.unsubscribed is True


async def test_purge_task_rejects_invalid_task_id():
    js = FakeJS()
    with pytest.raises(ValueError, match="task id"):
        await purge_task(js, "factory.>")
    assert js.purge_calls == []
    assert js.deleted == []
