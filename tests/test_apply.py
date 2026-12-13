"""Apply a gated worktree result back into the source repo directory."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from orchestrator.apply import (
    ApplyError,
    Receipt,
    apply_changes,
    changed_files,
    incomplete_apply_tasks,
    main,
    recover_apply,
)
from orchestrator.changeset import changeset_hash, snapshot_baseline, snapshot_changes
from orchestrator.worktree import ensure_git_repo


def _worktree_with_changes(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".gitignore").write_text("build/\n")
    (wt / "mod.txt").write_text("old\n")
    (wt / "del.txt").write_text("gone\n")
    (wt / "same.txt").write_text("same\n")
    ensure_git_repo(wt)
    baseline = snapshot_baseline(wt)

    (wt / "mod.txt").write_text("new\n")
    (wt / "del.txt").unlink()
    (wt / "same.txt").write_text("same\n")
    (wt / "new").mkdir()
    (wt / "new" / "nested.txt").write_text("nested\n")
    (wt / "build").mkdir()
    (wt / "build" / "ignored.txt").write_text("ignored\n")
    return wt, baseline


def _receipt(wt: Path, target: Path, baseline: dict[str, str], **overrides) -> Receipt:
    entries = snapshot_changes(wt)
    digest = changeset_hash(entries)
    data = dict(
        task_id="task-1",
        changeset_hash=digest,
        files=entries,
        baseline=baseline,
        gate_event_id="gate-1",
        review_event_id="review-1",
        review_verdict="passed",
        target=str(target.resolve()),
        review_changeset_hash=digest,
    )
    data.update(overrides)
    return Receipt(**data)


def test_changed_files_reports_writes_and_deletes_without_ignored(tmp_path: Path):
    wt, _baseline = _worktree_with_changes(tmp_path)
    assert set(changed_files(wt)) == {
        ("mod.txt", "write"),
        ("del.txt", "delete"),
        ("new/nested.txt", "write"),
    }


def test_changed_files_and_snapshot_changes_agree(tmp_path: Path):
    wt, _baseline = _worktree_with_changes(tmp_path)
    assert {path for path, _action in changed_files(wt)} == {
        item.path for item in snapshot_changes(wt)
    } == {"mod.txt", "del.txt", "new/nested.txt"}


def test_apply_changes_writes_copies_and_deletes(tmp_path: Path):
    wt, baseline = _worktree_with_changes(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    (target / "mod.txt").write_text("old\n")
    (target / "del.txt").write_text("gone\n")
    (target / "same.txt").write_text("same\n")

    applied = apply_changes(wt, target, _receipt(wt, target, baseline))

    assert set(applied) == {"mod.txt", "del.txt", "new/nested.txt"}
    assert (target / "mod.txt").read_text() == "new\n"
    assert not (target / "del.txt").exists()
    assert (target / "new" / "nested.txt").read_text() == "nested\n"
    assert (target / "same.txt").read_text() == "same\n"
    assert not (target / "build").exists()


def test_apply_changes_requires_existing_target(tmp_path: Path):
    wt, baseline = _worktree_with_changes(tmp_path)
    missing = tmp_path / "missing"
    with pytest.raises(ApplyError):
        apply_changes(wt, missing, _receipt(wt, missing, baseline))


def test_apply_changes_refuses_same_path(tmp_path: Path):
    wt, baseline = _worktree_with_changes(tmp_path)
    with pytest.raises(ApplyError):
        apply_changes(wt, wt, _receipt(wt, wt, baseline))


def test_apply_changes_refuses_target_inside_worktree(tmp_path: Path):
    wt, baseline = _worktree_with_changes(tmp_path)
    dest = wt / "new"
    with pytest.raises(ApplyError):
        apply_changes(wt, dest, _receipt(wt, dest, baseline))


def test_cli_without_receipt_exits_1(tmp_path: Path, capsys):
    wt, _baseline = _worktree_with_changes(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    (target / "mod.txt").write_text("old\n")

    code = main(["--worktree", str(wt), "--repo", str(target)])

    assert code == 1
    err = capsys.readouterr().err.lower()
    assert "receipt" in err
    assert (target / "mod.txt").read_text() == "old\n"


def test_cli_reports_error_for_missing_worktree(tmp_path: Path, capsys):
    target = tmp_path / "repo"
    target.mkdir()
    code = main(
        [
            "--worktree",
            str(tmp_path / "missing"),
            "--repo",
            str(target),
            "--receipt",
            str(tmp_path / "receipt.json"),
        ]
    )
    assert code == 1


def test_hash_mismatch_aborts_without_writing(tmp_path: Path):
    wt, baseline = _worktree_with_changes(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    (target / "mod.txt").write_text("old\n")
    receipt = _receipt(wt, target, baseline, changeset_hash="0" * 64)
    with pytest.raises(ApplyError, match="hash"):
        apply_changes(wt, target, receipt)
    assert (target / "mod.txt").read_text() == "old\n"


def test_target_conflict_aborts(tmp_path: Path):
    wt, baseline = _worktree_with_changes(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    (target / "mod.txt").write_text("changed in target\n")
    (target / "del.txt").write_text("gone\n")
    with pytest.raises(ApplyError, match="conflict"):
        apply_changes(wt, target, _receipt(wt, target, baseline))
    assert (target / "mod.txt").read_text() == "changed in target\n"


def test_dry_run_writes_nothing(tmp_path: Path, capsys):
    wt, baseline = _worktree_with_changes(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    (target / "mod.txt").write_text("old\n")
    (target / "del.txt").write_text("gone\n")
    applied = apply_changes(wt, target, _receipt(wt, target, baseline), dry_run=True)
    assert set(applied) == {"mod.txt", "del.txt", "new/nested.txt"}
    assert (target / "mod.txt").read_text() == "old\n"
    assert (target / "del.txt").exists()
    assert not (target / "new").exists()
    out = capsys.readouterr().out
    assert "write mod.txt" in out
    assert "delete del.txt" in out
    assert "write new/nested.txt" in out


def test_symlink_in_worktree_copied_as_symlink(tmp_path: Path):
    wt, baseline = _worktree_with_changes(tmp_path)
    os.symlink("mod.txt", wt / "rel_link")
    target = tmp_path / "target"
    target.mkdir()
    (target / "mod.txt").write_text("old\n")
    (target / "del.txt").write_text("gone\n")
    apply_changes(wt, target, _receipt(wt, target, baseline))
    dest = target / "rel_link"
    assert dest.is_symlink()
    assert os.readlink(dest) == "mod.txt"


def test_dest_symlink_escape_refused(tmp_path: Path):
    wt, baseline = _worktree_with_changes(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    (target / "mod.txt").write_text("old\n")
    (target / "del.txt").write_text("gone\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, target / "new")
    with pytest.raises(ApplyError):
        apply_changes(wt, target, _receipt(wt, target, baseline))
    assert not (outside / "nested.txt").exists()


def test_apply_rejects_files_not_matching_hash(tmp_path: Path):
    wt, baseline = _worktree_with_changes(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    (target / "mod.txt").write_text("old\n")
    entries = snapshot_changes(wt)
    receipt = _receipt(wt, target, baseline, files=entries[:1])
    with pytest.raises(ApplyError, match="files"):
        apply_changes(wt, target, receipt)
    assert (target / "mod.txt").read_text() == "old\n"


def test_apply_rejects_unsafe_task_id(tmp_path: Path):
    wt, baseline = _worktree_with_changes(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    (target / "mod.txt").write_text("old\n")
    (target / "del.txt").write_text("gone\n")
    receipt = _receipt(wt, target, baseline, task_id="../../tmp/pwn")
    with pytest.raises(ApplyError, match="taskId"):
        apply_changes(wt, target, receipt)
    assert (target / "mod.txt").read_text() == "old\n"


def test_unavailable_review_is_refused(tmp_path: Path):
    wt, baseline = _worktree_with_changes(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    (target / "mod.txt").write_text("old\n")
    receipt = _receipt(wt, target, baseline, review_verdict="unavailable")
    with pytest.raises(ApplyError, match="review"):
        apply_changes(wt, target, receipt)
    assert (target / "mod.txt").read_text() == "old\n"


@pytest.mark.parametrize("review_hash", ["", "f" * 64])
def test_apply_rejects_unbound_review_hash(tmp_path: Path, review_hash: str):
    wt, baseline = _worktree_with_changes(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    (target / "mod.txt").write_text("old\n")
    receipt = _receipt(wt, target, baseline, review_changeset_hash=review_hash)
    with pytest.raises(ApplyError, match="review changeset"):
        apply_changes(wt, target, receipt)
    assert (target / "mod.txt").read_text() == "old\n"


def test_cli_applies_with_receipt(tmp_path: Path, capsys):
    wt, baseline = _worktree_with_changes(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    (target / "mod.txt").write_text("old\n")
    (target / "del.txt").write_text("gone\n")
    receipt = _receipt(wt, target, baseline)
    receipt_path = tmp_path / "receipt.json"
    receipt_path.write_text(json.dumps(receipt.to_dict(), indent=2) + "\n")
    code = main(
        [
            "--worktree",
            str(wt),
            "--repo",
            str(target),
            "--receipt",
            str(receipt_path),
        ]
    )
    assert code == 0
    assert "applied 3 file(s)" in capsys.readouterr().out
    assert (target / "new" / "nested.txt").read_text() == "nested\n"


def test_needs_human_without_approval_is_refused(tmp_path: Path):
    wt, baseline = _worktree_with_changes(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    (target / "mod.txt").write_text("old\n")
    receipt = _receipt(wt, target, baseline, review_verdict="needs_human")
    with pytest.raises(ApplyError, match="human approval"):
        apply_changes(wt, target, receipt)
    assert (target / "mod.txt").read_text() == "old\n"


def test_needs_human_with_bound_approval_applies(tmp_path: Path):
    from orchestrator.apply import HumanApproval

    wt, baseline = _worktree_with_changes(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    (target / "mod.txt").write_text("old\n")
    (target / "del.txt").write_text("gone\n")
    receipt = _receipt(wt, target, baseline, review_verdict="needs_human")
    approval = HumanApproval(
        decision="approved",
        event_id="human-1",
        changeset_hash=receipt.changeset_hash,
        review_event_id=receipt.review_event_id,
    )
    applied = apply_changes(wt, target, receipt, human_approval=approval)
    assert "mod.txt" in applied
    assert (target / "mod.txt").read_text() == "new\n"


def test_human_rejection_and_wrong_binding_are_refused(tmp_path: Path):
    from orchestrator.apply import HumanApproval

    wt, baseline = _worktree_with_changes(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    (target / "mod.txt").write_text("old\n")
    receipt = _receipt(wt, target, baseline, review_verdict="needs_human")

    rejected = HumanApproval(
        decision="rejected",
        event_id="human-1",
        changeset_hash=receipt.changeset_hash,
        review_event_id=receipt.review_event_id,
    )
    with pytest.raises(ApplyError, match="rejected"):
        apply_changes(wt, target, receipt, human_approval=rejected)

    wrong_changeset = HumanApproval(
        decision="approved",
        event_id="human-1",
        changeset_hash="0" * 64,
        review_event_id=receipt.review_event_id,
    )
    with pytest.raises(ApplyError, match="sealed changeset"):
        apply_changes(wt, target, receipt, human_approval=wrong_changeset)

    wrong_review = HumanApproval(
        decision="approved",
        event_id="human-1",
        changeset_hash=receipt.changeset_hash,
        review_event_id="other-review",
    )
    with pytest.raises(ApplyError, match="sealed review event"):
        apply_changes(wt, target, receipt, human_approval=wrong_review)


def _tree_snapshot(target: Path) -> dict[str, str]:
    snapshot: dict[str, str] = {}
    for path in sorted(target.rglob("*")):
        if ".factory-apply-staging" in path.parts or ".git" in path.parts:
            continue
        if path.is_file() and not path.is_symlink():
            snapshot[path.relative_to(target).as_posix()] = path.read_text()
    return snapshot


def _target_with_baseline(tmp_path: Path) -> Path:
    target = tmp_path / "target"
    target.mkdir()
    (target / "mod.txt").write_text("old\n")
    (target / "del.txt").write_text("gone\n")
    (target / "same.txt").write_text("same\n")
    return target


@pytest.mark.parametrize("fail_after", range(4))
def test_apply_crash_at_any_mutation_recovers_to_original_tree(
    tmp_path: Path, monkeypatch, fail_after: int
):
    wt, baseline = _worktree_with_changes(tmp_path)
    target = _target_with_baseline(tmp_path)
    original = _tree_snapshot(target)
    calls = {"n": 0, "enabled": True}
    real_replace = os.replace

    def flaky_replace(src, dst):
        relevant = ".factory-apply-staging" in str(src) or ".factory-apply-staging" in str(dst)
        if calls["enabled"] and relevant and not str(src).endswith("journal.json.tmp"):
            if calls["n"] == fail_after:
                raise OSError("injected crash")
            calls["n"] += 1
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky_replace)
    with pytest.raises(ApplyError, match="journaled"):
        apply_changes(wt, target, _receipt(wt, target, baseline))
    calls["enabled"] = False

    # The crash left a journal, and recovery restores the exact tree.
    assert incomplete_apply_tasks(target) == ["task-1"]
    assert recover_apply(target) == ["task-1"]
    assert _tree_snapshot(target) == original
    assert not (target / "new").exists()
    # Recovery is idempotent and a clean retry then succeeds.
    assert recover_apply(target) == []
    assert incomplete_apply_tasks(target) == []
    applied = apply_changes(wt, target, _receipt(wt, target, baseline))
    assert set(applied) == {"mod.txt", "del.txt", "new/nested.txt"}
    assert (target / "mod.txt").read_text() == "new\n"
    assert not (target / "del.txt").exists()
    assert incomplete_apply_tasks(target) == []


def test_apply_success_leaves_no_staging_or_journal(tmp_path: Path):
    wt, baseline = _worktree_with_changes(tmp_path)
    target = _target_with_baseline(tmp_path)
    apply_changes(wt, target, _receipt(wt, target, baseline))
    assert incomplete_apply_tasks(target) == []
    staging = target / ".factory-apply-staging"
    assert not staging.exists() or not any(staging.rglob("journal.json"))


def test_dry_run_writes_no_journal(tmp_path: Path):
    wt, baseline = _worktree_with_changes(tmp_path)
    target = _target_with_baseline(tmp_path)
    before = _tree_snapshot(target)
    applied = apply_changes(
        wt, target, _receipt(wt, target, baseline), dry_run=True
    )
    assert len(applied) == 3
    assert _tree_snapshot(target) == before
    assert incomplete_apply_tasks(target) == []
    assert not (target / ".factory-apply-staging").exists()


def test_cli_recover_rolls_back_incomplete_apply(tmp_path: Path, monkeypatch):
    wt, baseline = _worktree_with_changes(tmp_path)
    target = _target_with_baseline(tmp_path)
    original = _tree_snapshot(target)
    real_replace = os.replace
    state = {"crashed": False}

    def flaky_replace(src, dst):
        relevant = ".factory-apply-staging" in str(src) or ".factory-apply-staging" in str(dst)
        if relevant and not str(src).endswith("journal.json.tmp") and not state["crashed"]:
            state["crashed"] = True
            raise OSError("injected crash")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky_replace)
    with pytest.raises(ApplyError):
        apply_changes(wt, target, _receipt(wt, target, baseline))
    monkeypatch.undo()

    assert main(["--recover", "task-1", "--repo", str(target)]) == 0
    assert _tree_snapshot(target) == original


@pytest.mark.parametrize('point', ['new-file', 'symlink', 'directory', 'restore', 'backup'])
def test_interruption_after_mutation_and_during_rollback(tmp_path, monkeypatch, point):
    wt, baseline = _worktree_with_changes(tmp_path)
    target = _target_with_baseline(tmp_path)
    os.symlink('mod.txt', wt / 'z-link')
    receipt = _receipt(wt, target, baseline)
    original = _tree_snapshot(target)
    real_replace = os.replace
    real_mkdir = Path.mkdir
    staging = target / '.factory-apply-staging' / receipt.task_id

    def replace(src, dst):
        real_replace(src, dst)
        if dst == {
            'backup': staging / 'backup/mod.txt',
            'new-file': target / 'new/nested.txt',
            'symlink': target / 'z-link',
            'restore': target / 'new/nested.txt',
        }.get(point):
            raise OSError('interrupted apply')

    def mkdir(path, *args, **kwargs):
        real_mkdir(path, *args, **kwargs)
        if point == 'directory' and path == target / 'new':
            raise OSError('interrupted apply')

    with monkeypatch.context() as patch:
        patch.setattr(os, 'replace', replace)
        patch.setattr(Path, 'mkdir', mkdir)
        with pytest.raises(ApplyError, match='interrupted apply'):
            apply_changes(wt, target, receipt)
    if point == 'restore':
        def stop_after_restore(src, dst):
            real_replace(src, dst)
            if dst == target / 'mod.txt':
                raise OSError('interrupted rollback')

        with monkeypatch.context() as patch:
            patch.setattr(os, 'replace', stop_after_restore)
            with pytest.raises(OSError, match='interrupted rollback'):
                recover_apply(target)
    assert recover_apply(target) == [receipt.task_id]
    assert recover_apply(target) == []
    assert _tree_snapshot(target) == original
    assert not (target / 'new').exists()
    assert not (target / 'z-link').is_symlink()


@pytest.mark.parametrize('contents', [None, '{', '{}', '[]'])
def test_recovery_keeps_backups_for_unreadable_journal(tmp_path, contents):
    staging = tmp_path / '.factory-apply-staging/task-1'
    backup = staging / 'backup/file.txt'
    backup.parent.mkdir(parents=True)
    backup.write_text('original')
    if contents is not None:
        (staging / 'journal.json').write_text(contents)
    with pytest.raises(ApplyError, match='journal'):
        recover_apply(tmp_path)
    assert backup.read_text() == 'original'
    assert incomplete_apply_tasks(tmp_path) == ['task-1']


def test_automatic_recovery_precedes_conflict_check_and_respects_dry_run(tmp_path, monkeypatch):
    wt, base = _worktree_with_changes(tmp_path)
    target = _target_with_baseline(tmp_path)
    receipt = _receipt(wt, target, base)
    real = os.replace

    def stop_after_write(src, dst):
        real(src, dst)
        if dst == target / 'mod.txt':
            raise OSError('stop')

    with monkeypatch.context() as patch:
        patch.setattr(os, 'replace', stop_after_write)
        with pytest.raises(ApplyError):
            apply_changes(wt, target, receipt)
    with pytest.raises(ApplyError):
        apply_changes(wt, target, receipt, dry_run=True)
    assert incomplete_apply_tasks(target) == [receipt.task_id]
    apply_changes(wt, target, receipt)
    assert incomplete_apply_tasks(target) == []
    assert (target / 'mod.txt').read_text() == 'new\n'


def test_recovery_preserves_edits_made_after_interruption(tmp_path, monkeypatch):
    wt, base = _worktree_with_changes(tmp_path)
    target = _target_with_baseline(tmp_path)
    receipt = _receipt(wt, target, base)
    real = os.replace

    def stop_after_write(src, dst):
        real(src, dst)
        if dst == target / 'mod.txt':
            raise OSError('stop')

    with monkeypatch.context() as patch:
        patch.setattr(os, 'replace', stop_after_write)
        with pytest.raises(ApplyError):
            apply_changes(wt, target, receipt)
    (target / 'mod.txt').write_text('operator edit')
    with pytest.raises(ApplyError, match='changed since apply'):
        recover_apply(target)
    assert (target / 'mod.txt').read_text() == 'operator edit'
    assert incomplete_apply_tasks(target) == [receipt.task_id]


@pytest.mark.parametrize('bad_entry', [None, {}, {'path': 'a', 'action': 'write', 'state': 'unknown'}])
def test_invalid_journal_entry_fails_without_discarding_staging(tmp_path, bad_entry):
    staging = tmp_path / '.factory-apply-staging/task-1'
    staging.mkdir(parents=True)
    (staging / 'journal.json').write_text(json.dumps({
        'taskId': 'task-1', 'phase': 'commit', 'entries': [bad_entry]
    }))
    assert main(['--repo', str(tmp_path), '--recover', 'task-1']) == 1
    assert staging.exists()


def test_cli_dry_run_uses_task_metadata_and_rejects_bad_receipts(tmp_path, capsys):
    from orchestrator.apply import write_receipt

    wt, base = _worktree_with_changes(tmp_path)
    target = _target_with_baseline(tmp_path)
    receipt = _receipt(wt, target, base)
    path = tmp_path / '_meta' / receipt.task_id / 'receipt.json'
    path.parent.mkdir(parents=True)
    args = ['--repo', str(target), '--task-id', receipt.task_id, '--dry-run']
    assert main(args) == 2
    args += ['--worktree', str(wt)]
    path.write_text('[]')
    assert main(args) == 1
    write_receipt(path, receipt)
    assert main(args) == 0
    assert 'dry-run 3' in capsys.readouterr().out
    (wt / 'mod.txt').write_text('post-review edit')
    assert main(args) == 1
    assert 'mutated worktree' in capsys.readouterr().err
    assert not (target / '.factory-apply-staging').exists()


@pytest.mark.parametrize('missing', ['gate_event_id', 'review_event_id', 'changeset_hash'])
def test_missing_verdict_fields_fail_before_staging(tmp_path, missing):
    wt, base = _worktree_with_changes(tmp_path)
    target = _target_with_baseline(tmp_path)
    with pytest.raises(ApplyError, match='missing'):
        apply_changes(wt, target, _receipt(wt, target, base, **{missing: ''}))
    assert not (target / '.factory-apply-staging').exists()


def test_missing_approval_id_and_directory_conflict(tmp_path):
    from orchestrator.apply import HumanApproval

    wt, base = _worktree_with_changes(tmp_path)
    target = _target_with_baseline(tmp_path)
    receipt = _receipt(wt, target, base, review_verdict='needs_human')
    approval = HumanApproval('approved', '', receipt.changeset_hash, receipt.review_event_id)
    with pytest.raises(ApplyError, match='no event id'):
        apply_changes(wt, target, receipt, human_approval=approval)
    (target / 'new/nested.txt').mkdir(parents=True)
    with pytest.raises(ApplyError, match='not a file'):
        apply_changes(wt, target, _receipt(wt, target, base))
    with pytest.raises(ApplyError, match='worktree status'):
        changed_files(tmp_path / 'absent')


@pytest.mark.parametrize('state', ['applied', 'restoring'])
def test_missing_original_never_silently_discards_journal(tmp_path, state):
    staging = tmp_path / '.factory-apply-staging/task-1'
    staging.mkdir(parents=True)
    journal = {'taskId': 'task-1', 'phase': 'commit', 'entries': [
        {'path': 'a', 'action': 'write', 'state': state, 'original': True}
    ]}
    (staging / 'journal.json').write_text(json.dumps(journal))
    assert recover_apply(tmp_path, 'other') == []
    with pytest.raises(ApplyError, match='missing'):
        recover_apply(tmp_path)
    assert incomplete_apply_tasks(tmp_path) == ['task-1']


def test_repeated_recovery_after_directory_removal(tmp_path):
    assert recover_apply(tmp_path) == []
    staging = tmp_path / '.factory-apply-staging/task-1'
    staging.mkdir(parents=True)
    journal = {'taskId': 'task-1', 'phase': 'commit', 'entries': [], 'createdDirs': ['gone']}
    (staging / 'journal.json').write_text(json.dumps(journal))
    assert recover_apply(tmp_path) == ['task-1']


def test_interrupted_apply_requires_every_target_path_and_clean_journal(tmp_path):
    from orchestrator.apply import confirmed_target

    wt, baseline = _worktree_with_changes(tmp_path)
    target = _target_with_baseline(tmp_path)
    receipt = _receipt(wt, target, baseline)
    applied = apply_changes(wt, target, receipt)
    assert confirmed_target(target, receipt) == tuple(applied)
    (target / "del.txt").write_text("recreated")
    with pytest.raises(ApplyError, match="del.txt"):
        confirmed_target(target, receipt)
    (target / ".factory-apply-staging" / receipt.task_id).mkdir(parents=True)
    with pytest.raises(ApplyError, match="unfinished apply journal"):
        confirmed_target(target, receipt)
