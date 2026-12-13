"""Cleanup removes only settled, old artifacts — and receipts only on request."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from orchestrator.cleanup import cleanup, find_cleanup_candidates, main


def _age(path: Path, days: float) -> None:
    old = time.time() - days * 86400
    os.utime(path, (old, old))


def _write_register(root: Path, task_id: str, state: str, repo: Path | None = None) -> Path:
    runs = root / "_runs"
    runs.mkdir(parents=True, exist_ok=True)
    path = runs / f"{task_id}.json"
    path.write_text(
        json.dumps(
            {"taskId": task_id, "state": state, "repo": str(repo) if repo else ""}
        )
    )
    return path


def _settled_task(root: Path, task_id: str = "old-task", days: float = 40) -> None:
    worktree = root / task_id
    worktree.mkdir(parents=True)
    (worktree / "file.txt").write_text("x\n")
    _write_register(root, task_id, "exited")
    (root / "_runs" / f"{task_id}.log").write_text("log\n")
    tickets = root / "_tickets"
    tickets.mkdir(parents=True, exist_ok=True)
    (tickets / f"{task_id}-ticket.md").write_text("# Ticket\n")
    meta = root / "_meta" / task_id
    meta.mkdir(parents=True)
    (meta / "receipt.json").write_text("{}\n")
    (meta / "state.json").write_text(json.dumps({"taskId": task_id, "stage": "done"}))
    for path in (worktree, root / "_runs" / f"{task_id}.json",
                 root / "_runs" / f"{task_id}.log",
                 tickets / f"{task_id}-ticket.md", meta):
        _age(path, days)


def test_dry_run_lists_but_deletes_nothing(tmp_path: Path):
    root = tmp_path / "wt"
    _settled_task(root)
    before = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    candidates = cleanup(root, older_than_days=30)
    kinds = {c.kind for c in candidates}
    assert kinds == {"worktree", "run-file", "ticket"}
    after = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    assert before == after


def test_execute_removes_settled_but_keeps_receipt_by_default(tmp_path: Path):
    root = tmp_path / "wt"
    _settled_task(root)
    candidates = cleanup(root, older_than_days=30, execute=True)
    assert candidates
    assert not (root / "old-task").exists()
    assert not (root / "_runs" / "old-task.json").exists()
    assert not (root / "_runs" / "old-task.log").exists()
    assert not (root / "_tickets" / "old-task-ticket.md").exists()
    # Receipts survive a default cleanup.
    assert (root / "_meta" / "old-task" / "receipt.json").exists()


def test_include_receipts_removes_meta(tmp_path: Path):
    root = tmp_path / "wt"
    _settled_task(root)
    cleanup(root, older_than_days=30, execute=True, include_receipts=True)
    assert not (root / "_meta" / "old-task").exists()


def test_active_task_is_never_touched(tmp_path: Path):
    root = tmp_path / "wt"
    _settled_task(root, task_id="running-task")
    _write_register(root, "running-task", "running")
    candidates = cleanup(root, older_than_days=30, execute=True)
    assert candidates == []
    assert (root / "running-task" / "file.txt").exists()
    assert (root / "_runs" / "running-task.json").exists()


def test_young_settled_task_is_kept(tmp_path: Path):
    root = tmp_path / "wt"
    _settled_task(root, days=2)
    assert find_cleanup_candidates(root, older_than_days=30) == []


def test_finished_apply_journal_is_cleaned_incomplete_is_not(tmp_path: Path):
    root = tmp_path / "wt"
    repo = tmp_path / "repo"
    staging = repo / ".factory-apply-staging" / "task-1"
    staging.mkdir(parents=True)
    (staging / "journal.json").write_text(
        json.dumps({"taskId": "task-1", "phase": "done", "entries": []})
    )
    incomplete = repo / ".factory-apply-staging" / "task-2"
    incomplete.mkdir(parents=True)
    (incomplete / "journal.json").write_text(
        json.dumps({"taskId": "task-2", "phase": "commit", "entries": []})
    )
    _settled_task(root)
    _write_register(root, "old-task", "exited", repo=repo)
    _age(staging, 40)
    _age(incomplete, 40)
    cleanup(root, older_than_days=30, execute=True)
    assert not staging.exists()
    assert incomplete.exists()


def test_cli_defaults_to_dry_run(tmp_path: Path, capsys):
    root = tmp_path / "wt"
    _settled_task(root)
    assert main(["--worktree-root", str(root), "--older-than-days", "30"]) == 0
    assert "would delete" in capsys.readouterr().out
    assert (root / "old-task").exists()
    assert main(
        ["--worktree-root", str(root), "--older-than-days", "30", "--execute"]
    ) == 0
    assert not (root / "old-task").exists()


def test_cleanup_with_registered_repo_matches_dry_run(tmp_path):
    root = tmp_path / 'wt'
    repo = tmp_path / 'repo'
    repo.mkdir()
    _settled_task(root)
    _age(_write_register(root, 'old-task', 'exited', repo), 40)
    meta = root / '_meta/old-task'
    before = {p for p in root.rglob('*') if p.is_file()}
    planned = cleanup(root, 30)
    cleanup(root, 30, execute=True)
    assert (meta / 'receipt.json').exists()
    assert (meta / 'state.json').exists()
    assert all(not c.path.exists() for c in planned)
    assert all(p.exists() or any(p == c.path or c.path in p.parents for c in planned)
               for p in before)


def test_pending_apply_keeps_worktree_until_explicit_cleanup(tmp_path):
    root = tmp_path / 'wt'
    _settled_task(root)
    meta = root / '_meta/old-task'
    (meta / 'state.json').write_text(json.dumps({
        'stage': 'done', 'review': 'needs_human', 'applied': []
    }))
    cleanup(root, 30, execute=True)
    assert (root / 'old-task/file.txt').is_file()
    assert (meta / 'receipt.json').is_file()
    cleanup(root, 30, execute=True, include_receipts=True)
    assert not (root / 'old-task').exists()
    assert not meta.exists()


def test_cleanup_cli_checkpoints_without_registers(tmp_path):
    root = tmp_path / 'wt'
    for task, state in [('bad', '{'), ('open', '{"stage":"sealed"}'), ('finished', '{"stage":"done"}')]:
        meta = root / '_meta' / task
        meta.mkdir(parents=True)
        (meta / 'state.json').write_text(state)
        (root / task).mkdir()
        _age(root / task, 40)
    assert [c.task_id for c in cleanup(root, 30)] == ['finished']
    assert cleanup(root / 'absent', 30) == []


def test_corrupt_register_or_receipt_never_proves_safe_to_discard(tmp_path):
    root = tmp_path / 'wt'
    _settled_task(root)
    (root / '_runs/old-task.json').write_text('{')
    assert cleanup(root, 30) == []
    _write_register(root, 'old-task', 'exited')
    for contents in ('{', '[]'):
        (root / '_meta/old-task/receipt.json').write_text(contents)
        assert cleanup(root, 30) == []


def test_explicit_cleanup_never_removes_active_ticket_with_shared_prefix(tmp_path):
    root = tmp_path / 'wt'
    _settled_task(root, task_id='task')
    _settled_task(root, task_id='task-2')
    _write_register(root, 'task-2', 'paused')
    cleanup(root, 30, execute=True, include_receipts=True)
    assert (root / '_tickets/task-2-ticket.md').is_file()


def test_pending_delivery_overrides_settled_register(tmp_path):
    from orchestrator.pipeline_state import PipelineState

    root = tmp_path / "wt"
    _settled_task(root)
    _write_register(root, "old-task", "exited")
    state = PipelineState(task_id="old-task", stage="done", order={"version": 1},
                          completion={"eventId": "pending"})
    state.save(root / "_meta/old-task/state.json")
    assert cleanup(root, 30, include_receipts=True) == []


def test_age_cleanup_preserves_incomplete_apply_even_with_receipts(tmp_path):
    root = tmp_path / 'wt'
    repo = tmp_path / 'repo'
    (repo / '.factory-apply-staging/old-task').mkdir(parents=True)
    _settled_task(root)
    _age(_write_register(root, 'old-task', 'exited', repo), 40)
    assert not cleanup(root, 30, execute=True, include_receipts=True)
    assert (root / 'old-task/file.txt').is_file()


def test_age_cleanup_checks_cli_order_for_unfinished_journal(tmp_path):
    from orchestrator.pipeline_state import PipelineState

    root = tmp_path / 'wt'
    repo = tmp_path / 'repo'
    (repo / '.factory-apply-staging/old-task').mkdir(parents=True)
    _settled_task(root)
    (root / '_runs/old-task.json').unlink()
    state = PipelineState(task_id='old-task', stage='done', order={'version': 1, 'repo': str(repo)},
                          delivered=True, completion={'eventId': 'confirmed'})
    state.save(root / '_meta/old-task/state.json')
    assert cleanup(root, 30, include_receipts=True) == []


def test_unreadable_registered_target_never_proves_cleanup_safe(tmp_path):
    root = tmp_path / 'wt'
    _settled_task(root)
    (root / '_runs/old-task.json').write_text('{"state":"exited","repo":[1]}')
    assert cleanup(root, 30, include_receipts=True) == []
