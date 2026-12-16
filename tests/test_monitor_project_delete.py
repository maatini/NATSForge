"""Project deletion never uses dashboard filters or basename matching."""

import re

import pytest

from events.schema import AGENT_ORCHESTRATOR, SUBJECTS, make_event
from tests.test_monitor_delete import _client, _completed_event, _exited_handle

URL = "/projects/target-a/delete"


def _add(index, key, repo, *, done=True):
    index.ingest(
        make_event(
            key,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"repo": str(repo)},
        )
    )
    if done:
        index.ingest(_completed_event(key))


def _confirmation(client):
    page = client.get(URL)
    assert page.status_code == 200, page.text
    revision = re.search('name="revision" value="([a-f0-9]+)"', page.text)
    assert revision
    return {
        "token": client.app.state.control_token,
        "confirm": "target-a",
        "revision": revision[1],
    }


def test_delete_whole_project_only(tmp_path, monkeypatch):
    client, runs, index, purged = _client(tmp_path, monkeypatch)
    handle = _exited_handle(runs, "run", tmp_path)
    repo = handle.repo
    (repo / "source.py").write_text("example")
    external = tmp_path / "outside" / repo.name
    external.mkdir(parents=True)
    (repo / "link").symlink_to(external, target_is_directory=True)
    _add(index, "run", repo)
    _add(index, "run-2", external)
    _add(index, "cli", repo)
    _exited_handle(runs, "local-only", tmp_path)
    wt = runs.worktree_root
    other = wt / "_tickets/run-2-demo.md"
    other.write_text("other")
    assert URL in client.get("/?status=failed").text
    result = client.post(URL, data=_confirmation(client), follow_redirects=False)
    assert result.status_code == 303, result.text
    assert sorted(purged) == ["cli", "local-only", "run"]
    assert not repo.exists() and external.is_dir() and other.is_file()
    assert index.known("run-2") and not index.known("cli") and not index.known("run")
    for key in ("local-only", "run"):
        assert not runs.knows(key)
        for path in (
            key,
            f"_meta/{key}",
            f"_sources/{key}",
            f"_runs/{key}.log",
            f"_runs/{key}.json",
            f"_tickets/{key}-demo.md",
        ):
            assert not (wt / path).exists()


def test_delete_empty_project_requires_token_and_exact_confirmation(
    tmp_path, monkeypatch
):
    client, runs, _, purged = _client(tmp_path, monkeypatch)
    repo = runs.factory_root / "targets/target-a"
    form = _confirmation(client)
    for key in ("token", "confirm", "revision"):
        assert client.post(URL, data={**form, key: "wrong"}).status_code in (400, 409)
        assert repo.exists() and not purged
    assert client.post(URL, data=form, follow_redirects=False).status_code == 303
    assert not repo.exists()


@pytest.mark.parametrize(
    "block",
    [
        "queued",
        "active",
        "offline",
        "journal",
        "changed",
        "symlink",
        "purge",
        "reserved",
        "conflict",
    ],
)
def test_delete_refuses_unsafe_or_changed_project(tmp_path, monkeypatch, block):
    client, runs, index, purged = _client(tmp_path, monkeypatch)
    handle = _exited_handle(runs, "settled", tmp_path)
    repo = handle.repo
    form = _confirmation(client)
    if block == "queued":
        handle.state = "queued"
    elif block == "offline":
        index.nats_ok = False
    elif block == "journal":
        (repo / ".factory-apply-staging/run").mkdir(parents=True)
    elif block == "symlink":
        repo.rename(tmp_path / "real")
        repo.symlink_to(tmp_path / "real", target_is_directory=True)
    elif block == "purge":

        async def fail(*args):
            raise TimeoutError

        monkeypatch.setattr("monitor.routes.control.purge_task", fail)
    elif block == "conflict":
        _add(index, "settled", tmp_path / "other")
    else:
        _add(
            index,
            "_meta" if block == "reserved" else "new",
            repo,
            done=block != "active",
        )
    res = client.post(URL, data=form, follow_redirects=False)
    assert res.status_code in (400, 404, 409, 503), res.text
    assert not purged and repo.exists() and handle.ticket_path.exists()
    if block == "symlink":
        assert client.get(URL).status_code == 404


def test_worker_preserves_unrelated_commands_after_deletion(tmp_path, monkeypatch):
    from orchestrator.worker import CommandLedger

    client, runs, index, _ = _client(tmp_path, monkeypatch)
    _add(index, "finished", runs.factory_root / "targets/target-a")
    ledger = CommandLedger(runs.worktree_root)
    ledger.mark("old", "started", taskId="finished")
    ledger.mark("keep", "started", taskId="other")
    assert (
        client.post(URL, data=_confirmation(client), follow_redirects=False).status_code
        == 303
    )
    ledger.mark("future", "started", taskId="next")
    restored = CommandLedger(runs.worktree_root)
    assert restored.seen("old") is None
    assert restored.seen("keep") and restored.seen("future")


def test_checkpoint_only_and_wrong_root(tmp_path, monkeypatch):
    import json

    client, runs, _, purged = _client(tmp_path, monkeypatch)
    meta = runs.worktree_root / "_meta/old"
    meta.mkdir(parents=True)
    repo = runs.factory_root / "targets/target-a"
    (meta / "state.json").write_text(
        json.dumps({"order": {"repo": str(repo)}, "stage": "done"})
    )
    form = _confirmation(client)
    outside = tmp_path / "outside"
    outside.mkdir()
    (runs.worktree_root / "_tickets").symlink_to(outside, target_is_directory=True)
    assert client.post(URL, data=form).status_code == 409
    assert repo.exists() and not purged
    (runs.worktree_root / "_tickets").unlink()
    assert client.post(URL, data=form, follow_redirects=False).status_code == 303
    assert not meta.exists() and purged == ["old"]
