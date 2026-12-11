"""Delete a settled task: JetStream, in-memory index, and local artifacts."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from events.schema import AGENT_ORCHESTRATOR, SUBJECTS, make_event
from monitor.app import create_app
from monitor.index import EventIndex
from monitor.runs import RunHandle, RunManager, RunRequestError


def _factory(tmp_path: Path) -> Path:
    factory = tmp_path / "factory"
    (factory / "examples" / "target-a").mkdir(parents=True)
    return factory


def _manager(tmp_path: Path) -> RunManager:
    return RunManager(
        factory_root=_factory(tmp_path),
        worktree_root=tmp_path / "wt",
        nats_url="nats://example:4222",
        command_prefix=(sys.executable, "-c", "pass"),
    )


def _exited_handle(manager: RunManager, task_id: str, tmp_path: Path) -> RunHandle:
    wt = manager.worktree_root
    ticket = wt / "_tickets" / f"{task_id}-demo.md"
    ticket.parent.mkdir(parents=True, exist_ok=True)
    ticket.write_text("# Ticket\nDo it\n", encoding="utf-8")
    log_path = wt / "_runs" / f"{task_id}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text("done\n", encoding="utf-8")
    meta = wt / "_meta" / task_id
    meta.mkdir(parents=True)
    (meta / "plan.md").write_text("plan\n", encoding="utf-8")
    (wt / task_id).mkdir()
    (wt / task_id / "src.py").write_text("x = 1\n", encoding="utf-8")
    (wt / "_sources" / task_id).mkdir(parents=True)
    handle = RunHandle(
        task_id=task_id,
        ticket_path=ticket,
        ticket_name=ticket.name,
        repo=tmp_path / "factory" / "examples" / "target-a",
        log_path=log_path,
        started_at=time.time(),
        pid=2**31 - 1,
        state="exited",
        exit_code_value=1,
    )
    manager._runs[task_id] = handle
    manager.register_path(task_id).write_text(
        json.dumps({"taskId": task_id, "state": "exited"}),
        encoding="utf-8",
    )
    return handle


def test_forget_refuses_active_run(tmp_path: Path):
    manager = _manager(tmp_path)
    handle = _exited_handle(manager, "run-live", tmp_path)
    handle.state = "running"
    handle.process = SimpleNamespace(returncode=None)
    with pytest.raises(RunRequestError, match="Cancel"):
        manager.forget(handle.task_id)
    assert handle.ticket_path.is_file()
    assert manager.knows(handle.task_id)


def test_forget_refuses_queued_run(tmp_path: Path):
    manager = _manager(tmp_path)
    handle = _exited_handle(manager, "run-queued", tmp_path)
    handle.state = "queued"
    handle.pid = None
    with pytest.raises(RunRequestError, match="Cancel"):
        manager.forget(handle.task_id)
    assert manager.knows(handle.task_id)


def test_forget_removes_register_ticket_log_meta_and_worktree(tmp_path: Path):
    manager = _manager(tmp_path)
    handle = _exited_handle(manager, "run-gone", tmp_path)
    manager.forget(handle.task_id)
    wt = manager.worktree_root
    assert not manager.knows("run-gone")
    assert not manager.register_path("run-gone").exists()
    assert not handle.log_path.exists()
    assert not handle.ticket_path.exists()
    assert not (wt / "_meta" / "run-gone").exists()
    assert not (wt / "run-gone").exists()
    assert not (wt / "_sources" / "run-gone").exists()


def test_forget_without_register_is_ok(tmp_path: Path):
    manager = _manager(tmp_path)
    task_id = "cli-task"
    meta = manager.worktree_root / "_meta" / task_id
    meta.mkdir(parents=True)
    (meta / "plan.md").write_text("plan\n", encoding="utf-8")
    (manager.worktree_root / task_id).mkdir()
    manager.forget(task_id)
    assert not meta.exists()
    assert not (manager.worktree_root / task_id).exists()
    assert not manager.knows(task_id)


class _FakeNC:
    async def close(self) -> None:
        return None


def _client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    index: EventIndex | None = None,
    manager: RunManager | None = None,
) -> tuple[TestClient, RunManager, EventIndex, list[str]]:
    purged: list[str] = []

    async def fake_connect(url: str):
        return _FakeNC(), object()

    async def fake_purge(js, task_id: str) -> None:
        purged.append(task_id)

    monkeypatch.setattr("monitor.routes.control.connect_js", fake_connect)
    monkeypatch.setattr("monitor.routes.control.purge_task", fake_purge)
    manager = manager or _manager(tmp_path)
    index = index or EventIndex()
    app = create_app(index=index, runs=manager, worktree_root=manager.worktree_root)
    return TestClient(app), manager, index, purged


def _completed_event(task_id: str):
    return make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.completed"], {})


def test_delete_endpoint_requires_control_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    index = EventIndex()
    index.ingest(
        make_event("task-a", AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {})
    )
    index.ingest(_completed_event("task-a"))
    client, _manager, _index, _purged = _client(tmp_path, monkeypatch, index=index)
    response = client.post("/tasks/task-a/delete", data={"token": "nope"})
    assert response.status_code == 400
    assert "invalid control token" in response.text


def test_delete_unknown_task_is_404(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    client, _manager, _index, _purged = _client(tmp_path, monkeypatch)
    token = client.app.state.control_token
    response = client.post("/tasks/missing-id/delete", data={"token": token})
    assert response.status_code == 404


def test_delete_refuses_active_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    manager = _manager(tmp_path)
    handle = _exited_handle(manager, "run-live", tmp_path)
    handle.state = "running"
    handle.process = SimpleNamespace(returncode=None)
    index = EventIndex()
    index.ingest(
        make_event(handle.task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {})
    )
    client, manager, index, purged = _client(
        tmp_path, monkeypatch, index=index, manager=manager
    )
    token = client.app.state.control_token
    response = client.post(f"/tasks/{handle.task_id}/delete", data={"token": token})
    assert response.status_code == 400
    assert "Cancel" in response.text
    assert index.known(handle.task_id)
    assert purged == []


def test_delete_settled_task_purges_and_redirects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    manager = _manager(tmp_path)
    handle = _exited_handle(manager, "run-gone", tmp_path)
    index = EventIndex()
    index.ingest(
        make_event(handle.task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {})
    )
    index.ingest(_completed_event(handle.task_id))
    client, manager, index, purged = _client(
        tmp_path, monkeypatch, index=index, manager=manager
    )
    token = client.app.state.control_token
    response = client.post(
        f"/tasks/{handle.task_id}/delete",
        data={"token": token},
        follow_redirects=False,
    )
    assert response.status_code == 204
    assert response.headers["hx-redirect"] == "/"
    assert purged == [handle.task_id]
    assert not index.known(handle.task_id)
    assert not manager.knows(handle.task_id)
    assert not handle.ticket_path.exists()
    assert client.get(f"/tasks/{handle.task_id}").status_code == 404


def test_delete_refuses_when_nats_is_down(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    index = EventIndex()
    index.nats_ok = False
    index.ingest(
        make_event("task-a", AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {})
    )
    index.ingest(_completed_event("task-a"))
    client, _manager, index, purged = _client(tmp_path, monkeypatch, index=index)
    token = client.app.state.control_token
    response = client.post("/tasks/task-a/delete", data={"token": token})
    assert response.status_code == 503
    assert index.known("task-a")
    assert purged == []


def test_dashboard_and_task_page_show_delete_for_settled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    manager = _manager(tmp_path)
    handle = _exited_handle(manager, "run-done", tmp_path)
    index = EventIndex()
    index.ingest(
        make_event(handle.task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {})
    )
    index.ingest(_completed_event(handle.task_id))
    client, _runs, _idx, _purged = _client(
        tmp_path, monkeypatch, index=index, manager=manager
    )
    home = client.get("/").text
    assert f'hx-post="/tasks/{handle.task_id}/delete"' in home
    assert "permanently removed" in home
    page = client.get(f"/tasks/{handle.task_id}").text
    assert f'hx-post="/tasks/{handle.task_id}/delete"' in page
    assert ">Delete<" in page


def test_delete_refuses_unfinished_index_only_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    index = EventIndex()
    index.ingest(
        make_event("cli-live", AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {})
    )
    client, _runs, index, purged = _client(tmp_path, monkeypatch, index=index)
    token = client.app.state.control_token
    response = client.post("/tasks/cli-live/delete", data={"token": token})
    assert response.status_code == 400
    assert "Cancel" in response.text
    assert index.known("cli-live")
    assert purged == []
    home = client.get("/").text
    assert 'hx-post="/tasks/cli-live/delete"' not in home


def test_dashboard_hides_delete_for_active_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    manager = _manager(tmp_path)
    handle = _exited_handle(manager, "run-live", tmp_path)
    handle.state = "running"
    handle.process = SimpleNamespace(returncode=None)
    index = EventIndex()
    index.ingest(
        make_event(handle.task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {})
    )
    client, _runs, _idx, _purged = _client(
        tmp_path, monkeypatch, index=index, manager=manager
    )
    home = client.get("/").text
    assert f'hx-post="/tasks/{handle.task_id}/delete"' not in home
    page = client.get(f"/tasks/{handle.task_id}").text
    assert f'hx-post="/tasks/{handle.task_id}/delete"' not in page
