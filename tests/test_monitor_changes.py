"""Diff viewer and receipt-bound apply actions in the monitor UI."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from events.schema import (
    AGENT_ORCHESTRATOR,
    AGENT_REVIEWER,
    AGENT_VERIFIER,
    SUBJECTS,
    make_event,
)
from monitor.app import create_app
from monitor.files import changed_file_views, task_worktree
from monitor.index import EventIndex
from orchestrator.apply import Receipt
from orchestrator.changeset import changeset_hash, snapshot_baseline, snapshot_changes
from orchestrator.worktree import ensure_git_repo
from tests.monitor_events import seal_events

TASK_ID = "task-1"


def _sealed_task(tmp_path: Path) -> tuple[Path, Path, Path, EventIndex]:
    root = tmp_path / "worktrees"
    root.mkdir()
    worktree = root / TASK_ID
    worktree.mkdir()
    (worktree / "keep.txt").write_text("old\n")
    (worktree / "gone.txt").write_text("gone\n")
    ensure_git_repo(worktree)
    baseline = snapshot_baseline(worktree)

    (worktree / "keep.txt").write_text("new\n")
    (worktree / "gone.txt").unlink()
    (worktree / "added.txt").write_text("added content\n")

    target = tmp_path / "target"
    target.mkdir()
    (target / "keep.txt").write_text("old\n")
    (target / "gone.txt").write_text("gone\n")

    entries = snapshot_changes(worktree)
    receipt = Receipt(
        task_id=TASK_ID,
        changeset_hash=changeset_hash(entries),
        files=entries,
        baseline=baseline,
        gate_event_id="gate-1",
        review_event_id="review-1",
        review_verdict="passed",
        target=str(target.resolve()),
        review_changeset_hash=changeset_hash(entries),
    )
    receipt_file = root / "_meta" / TASK_ID / "receipt.json"
    receipt_file.parent.mkdir(parents=True)
    receipt_file.write_text(json.dumps(receipt.to_dict(), indent=2) + "\n")

    index = EventIndex()
    events = [
        make_event(
            TASK_ID,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"worktree": str(worktree), "repo": str(target)},
        ),
        make_event(
            TASK_ID,
            AGENT_VERIFIER,
            SUBJECTS["factory.gate.passed"],
            {"reason": "tests passed"}, event_id=receipt.gate_event_id,
        ),
        make_event(
            TASK_ID,
            AGENT_REVIEWER,
            SUBJECTS["factory.review.passed"],
            {"reason": "ok"}, event_id=receipt.review_event_id,
        ),
        make_event(
            TASK_ID,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.completed"],
            {"gate": "passed", "review": "passed"},
        ),
    ]
    for event in seal_events(events, receipt.changeset_hash):
        index.ingest(event)
    return root, target, worktree, index


def test_task_worktree_must_be_inside_configured_root(tmp_path: Path):
    root = tmp_path / "worktrees"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    events = [
        make_event(
            "t",
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"worktree": str(outside)},
        )
    ]
    assert task_worktree(root, events) is None


def test_changed_file_views_reads_worktree_delta(tmp_path: Path):
    _root, _target, worktree, _index = _sealed_task(tmp_path)
    by_path = {item["path"]: item for item in changed_file_views(worktree)}
    assert set(by_path) == {"added.txt", "gone.txt", "keep.txt"}
    assert "added content" in by_path["added.txt"]["diff"]
    assert by_path["gone.txt"]["action"] == "delete"
    assert by_path["keep.txt"]["action"] == "write"


def test_changes_partial_lists_diff_and_apply_buttons(tmp_path: Path):
    root, _target, _worktree, index = _sealed_task(tmp_path)
    client = TestClient(create_app(index=index, worktree_root=root))
    response = client.get(f"/tasks/{TASK_ID}/changes")
    assert response.status_code == 200
    assert "added.txt" in response.text
    assert "Dry run" in response.text
    assert "Apply" in response.text
    assert "Apply unavailable" not in response.text


def test_apply_requires_token(tmp_path: Path):
    root, _target, _worktree, index = _sealed_task(tmp_path)
    client = TestClient(create_app(index=index, worktree_root=root))
    response = client.post(f"/tasks/{TASK_ID}/apply/dry-run", data={})
    assert response.status_code == 400
    assert "token" in response.text.lower()


def test_dry_run_writes_nothing(tmp_path: Path):
    root, target, _worktree, index = _sealed_task(tmp_path)
    client = TestClient(create_app(index=index, worktree_root=root))
    token = client.app.state.apply_token
    response = client.post(f"/tasks/{TASK_ID}/apply/dry-run", data={"token": token})
    assert response.status_code == 200
    assert "Dry run ok" in response.text
    assert (target / "keep.txt").read_text() == "old\n"
    assert (target / "gone.txt").exists()
    assert not (target / "added.txt").exists()


def test_apply_copies_sealed_changes(tmp_path: Path):
    root, target, _worktree, index = _sealed_task(tmp_path)
    client = TestClient(create_app(index=index, worktree_root=root))
    token = client.app.state.apply_token
    response = client.post(f"/tasks/{TASK_ID}/apply", data={"token": token})
    assert response.status_code == 200
    assert "Applied 3 files" in response.text
    assert (target / "keep.txt").read_text() == "new\n"
    assert not (target / "gone.txt").exists()
    assert (target / "added.txt").read_text() == "added content\n"


def test_workspace_diff_navigation_and_seal_binding(tmp_path):
    root, _, worktree, index = _sealed_task(tmp_path)
    client = TestClient(create_app(index=index, worktree_root=root))
    initial = client.get(f'/tasks/{TASK_ID}/changes').text
    assert 'data-file-search' in initial and 'data-diff-mode' in initial
    assert 'data-old="1"' in initial and 'data-new="1"' in initial
    assert 'data-action="added"' in initial and 'data-action="modified"' in initial
    (worktree / 'keep.txt').write_text('after review\n')
    changed = client.get(f'/tasks/{TASK_ID}/changes').text
    assert 'Worktree differs from the sealed changeset' in changed
    assert 'hx-post=' not in changed


def test_changes_calls_out_incomplete_journal_without_recovering(tmp_path):
    root, target, _, index = _sealed_task(tmp_path)
    incomplete = target / '.factory-apply-staging' / TASK_ID
    incomplete.mkdir(parents=True)
    client = TestClient(create_app(index=index, worktree_root=root))
    html = client.get(f'/tasks/{TASK_ID}/changes').text
    assert 'Recovery required' in html and 'hx-post=' not in html
    assert incomplete.exists()


def test_diff_numbers_track_hunks_and_header_like_content():
    from monitor.files import diff_line_views

    rows, added, deleted = diff_line_views('@@ -2,2 +4,2 @@\n---foo\n+++bar\n ctx\n@@ -12,0 +9 @@\n+more')
    assert (added, deleted) == (2, 1)
    assert [(row['old'], row['new']) for row in rows] == [
        ('', ''), ('2', ''), ('', '4'), ('3', '5'), ('', ''), ('', '9')]
