"""Deterministic gate: test command + hashed changeset coverage."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from agents.verifier import decide_gate
from events.schema import AGENT_BUILDER, SUBJECTS, make_event
from orchestrator.changeset import FileEntry, changeset_hash
from orchestrator.target_contract import gate_is_green, run_command


def _entry(path: str, digest: str = "aaa", action: str = "write") -> FileEntry:
    return FileEntry(path=path, digest=digest, action=action)


def _changeset_event(*entries: FileEntry, stage: str = "builder"):
    files = list(entries)
    digest = changeset_hash(files)
    payload = {
        "stage": stage,
        "files": [{"path": e.path, "digest": e.digest, "action": e.action} for e in files],
        "hash": digest,
    }
    return files, digest, make_event("t", AGENT_BUILDER, SUBJECTS["factory.changeset"], payload)


def test_decide_gate_rejects_empty_changeset():
    gate, reason = decide_gate(True, (), "", [], None)
    assert gate == "rejected"
    assert "empty" in reason.lower() or "diff" in reason.lower()


def test_decide_gate_rejects_when_tests_fail():
    entries, digest, event = _changeset_event(_entry("utils.py"))
    gate, reason = decide_gate(False, entries, digest, [event], None)
    assert gate == "rejected"
    assert reason == "tests failed"


def test_missing_changeset_rejected():
    entries = (_entry("utils.py"),)
    gate, reason = decide_gate(True, entries, changeset_hash(entries), [], None)
    assert gate == "rejected"
    assert "changeset" in reason.lower()


def test_stale_changeset_hash_rejected():
    entries, digest, event = _changeset_event(_entry("utils.py", "aaa"))
    live = (_entry("utils.py", "bbb"),)
    gate, reason = decide_gate(True, live, changeset_hash(live), [event], None)
    assert gate == "rejected"
    assert "stale" in reason.lower() or "hash" in reason.lower()


def test_mutated_file_after_changeset_rejected():
    logged = (_entry("utils.py", "aaa"),)
    _, digest, event = _changeset_event(*logged)
    live = (_entry("utils.py", "mutated"),)
    gate, reason = decide_gate(True, live, digest, [event], None)
    assert gate == "rejected"


def test_suffix_match_does_not_cover_myutils():
    logged = (_entry("utils.py", "aaa"),)
    _, digest, event = _changeset_event(*logged)
    live = (_entry("myutils.py", "aaa"),)
    gate, reason = decide_gate(True, live, changeset_hash(live), [event], None)
    assert gate == "rejected"


def test_bash_created_file_is_in_snapshot_and_passes_when_hashed():
    entries, digest, event = _changeset_event(
        _entry("utils.py", "aaa"),
        _entry("created_by_bash.txt", "bbb"),
    )
    gate, reason = decide_gate(True, entries, digest, [event], None)
    assert gate == "passed"
    assert "tests passed" in reason.lower()


def test_tester_lock_violation_rejected():
    entries, digest, event = _changeset_event(
        _entry("utils.py", "aaa"),
        _entry("tests/test_utils.py", "weakened"),
    )
    gate, reason = decide_gate(
        True, entries, digest, [event], {"tests/test_utils.py": "old"}
    )
    assert gate == "rejected"
    assert "lock" in reason.lower() or "tests/test_utils.py" in reason


def test_tester_lock_allows_unchanged_files_absent_from_changeset():
    entries, digest, event = _changeset_event(_entry("utils.py", "aaa"))
    gate, reason = decide_gate(
        True, entries, digest, [event], {"tests/test_utils.py": "old"}
    )
    assert gate == "passed"


def test_decide_gate_passes_when_tests_changeset_and_lock_match(tmp_path: Path):
    test_file = tmp_path / "tests"
    test_file.mkdir()
    (test_file / "test_utils.py").write_text("assert True\n")
    from orchestrator.changeset import freeze_paths
    from orchestrator.worktree import ensure_git_repo

    ensure_git_repo(tmp_path)
    lock = freeze_paths(tmp_path, ("tests",))
    entries, digest, event = _changeset_event(
        _entry("utils.py", "aaa"),
        _entry("tests/test_utils.py", lock["tests/test_utils.py"]),
    )
    gate, reason = decide_gate(True, entries, digest, [event], lock)
    assert gate == "passed"


def test_gate_rejects_pytest_exit_5(tmp_path: Path):
    from orchestrator.worktree import ensure_git_repo

    ensure_git_repo(tmp_path)
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "__init__.py").write_text("")
    command = [sys.executable, "-m", "pytest", "-q"]
    result = run_command(tmp_path, command)
    assert result.exit_code == 5
    green = gate_is_green(command, result, (0, 5))
    assert not green
    gate, reason = decide_gate(green, (), "", [], None)
    assert gate == "rejected"
    assert reason == "tests failed"


def test_builder_cannot_weaken_locked_tests(tmp_path: Path):
    from orchestrator.changeset import freeze_paths, lock_intact
    from orchestrator.worktree import ensure_git_repo

    ensure_git_repo(tmp_path)
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    target = tests_dir / "test_utils.py"
    target.write_text("assert True\n")
    lock = freeze_paths(tmp_path, ("tests",))
    target.write_text("assert True  # weakened\n")
    assert lock_intact(tmp_path, lock) == "tests/test_utils.py"


async def test_run_verifier_rejects_mutation_during_tests(nats_url: str, tmp_path: Path):
    from agents.verifier import parse_args, run_verifier
    from events.schema import AGENT_BUILDER, SUBJECTS, make_event
    from orchestrator.changeset import changeset_hash, snapshot_changes
    from orchestrator.nats_client import connect_js, publish_event, replay_task_events
    from orchestrator.worktree import ensure_git_repo

    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / "utils.py").write_text("old\n")
    tests_dir = wt / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_ok.py").write_text(
        "from pathlib import Path\n"
        "def test_ok():\n"
        "    Path('utils.py').write_text('mutated\\n')\n"
        "    assert True\n"
    )
    ensure_git_repo(wt)
    (wt / "utils.py").write_text("new\n")
    entries = snapshot_changes(wt)
    digest = changeset_hash(entries)
    nc, js = await connect_js(nats_url)
    task_id = "mutate-during-tests"
    try:
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_BUILDER,
                SUBJECTS["factory.changeset"],
                {
                    "stage": "builder",
                    "hash": digest,
                    "files": [
                        {"path": item.path, "digest": item.digest, "action": item.action}
                        for item in entries
                    ],
                },
            ),
        )
    finally:
        await nc.close()

    args = parse_args(
        [
            "--strategy", "implement",
            "--task-id",
            task_id,
            "--worktree",
            str(wt),
            "--nats-url",
            nats_url,
            "--test-command",
            sys.executable,
            "--test-command=-m",
            "--test-command",
            "pytest",
            "--test-command=-q",
        ]
    )
    code = await run_verifier(args)
    assert code == 1
    nc, js = await connect_js(nats_url)
    try:
        events = await replay_task_events(js, task_id)
    finally:
        await nc.close()
    types = [event["type"] for event in events]
    assert SUBJECTS["factory.gate.rejected"] in types
    assert SUBJECTS["factory.gate.passed"] not in types


async def test_run_verifier_rejects_hidden_lock_violation(nats_url: str, tmp_path: Path):
    import subprocess

    from agents.verifier import parse_args, run_verifier
    from events.schema import AGENT_BUILDER, SUBJECTS, make_event
    from orchestrator.changeset import changeset_hash, freeze_paths, snapshot_changes
    from orchestrator.nats_client import connect_js, publish_event, replay_task_events
    from orchestrator.worktree import ensure_git_repo

    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".gitignore").write_text("__pycache__/\n*.py[cod]\n.pytest_cache/\n")
    (wt / "utils.py").write_text("def add(a, b):\n    return a + b\n")
    tests_dir = wt / "tests"
    tests_dir.mkdir()
    locked = tests_dir / "test_utils.py"
    locked.write_text("def test_add():\n    from utils import add\n    assert add(2, 3) == 5\n")
    ensure_git_repo(wt)
    lock = freeze_paths(wt, ("tests",))
    lock_path = tmp_path / "tester.lock.json"
    lock_path.write_text(json.dumps(lock), encoding="utf-8")
    (wt / "utils.py").write_text("def add(a, b):\n    return a + b\n")
    subprocess.run(
        ["git", "update-index", "--assume-unchanged", "tests/test_utils.py"],
        cwd=wt,
        check=True,
        capture_output=True,
    )
    locked.write_text("def test_add():\n    assert True\n")
    (wt / "utils.py").write_text("def add(a, b):\n    return a + b\n# builder\n")
    entries = snapshot_changes(wt)
    digest = changeset_hash(entries)
    nc, js = await connect_js(nats_url)
    task_id = "hidden-lock"
    try:
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_BUILDER,
                SUBJECTS["factory.changeset"],
                {
                    "stage": "builder",
                    "hash": digest,
                    "files": [
                        {"path": item.path, "digest": item.digest, "action": item.action}
                        for item in entries
                    ],
                },
            ),
        )
    finally:
        await nc.close()

    code = await run_verifier(
        parse_args(
            [
                "--strategy", "implement",
                "--task-id",
                task_id,
                "--worktree",
                str(wt),
                "--nats-url",
                nats_url,
                "--tester-lock",
                str(lock_path),
                "--test-command",
                sys.executable,
                "--test-command=-m",
                "--test-command",
                "pytest",
                "--test-command=-q",
            ]
        )
    )
    assert code == 1
    nc, js = await connect_js(nats_url)
    try:
        events = await replay_task_events(js, task_id)
    finally:
        await nc.close()
    rejected = [event for event in events if event["type"] == SUBJECTS["factory.gate.rejected"]]
    assert rejected
    assert "lock" in rejected[0]["payload"]["reason"].lower()


def test_ignored_file_rejects_otherwise_valid_gate():
    entries, digest, event = _changeset_event(_entry("utils.py", "aaa"))
    gate, reason = decide_gate(True, entries, digest, [event], None, ("evil.so",))
    assert gate == "rejected"
    assert reason == "ignored file in changeset: evil.so"


def test_no_ignored_paths_keep_gate_passing():
    entries, digest, event = _changeset_event(_entry("utils.py", "aaa"))
    gate, reason = decide_gate(True, entries, digest, [event], None, ())
    assert gate == "passed"
    assert "tests passed" in reason.lower()


def test_ignored_reason_lists_at_most_three_paths():
    entries, digest, event = _changeset_event(_entry("utils.py", "aaa"))
    gate, reason = decide_gate(
        True, entries, digest, [event], None, ("a.so", "b.so", "c.so", "d.so")
    )
    assert gate == "rejected"
    assert reason.startswith("ignored file in changeset: a.so, b.so, c.so")
    assert "d.so" not in reason
    assert "…" in reason


def test_docs_scope_checks_all_entries_including_deletions():
    from orchestrator.changeset import documentation_scope

    def verdict(scope, *files):
        entries, digest, event = _changeset_event(*files)
        return decide_gate(True, entries, digest, [event], None, strategy="docs", docs_scope=scope)[0]

    readme = _entry("README.md")
    extra = _entry("docs/extra.md")
    for scope in ("", None, "utils.py"):
        assert verdict(scope, readme) == "rejected"
    general = documentation_scope("Update the documentation")
    for invalid in (_entry("utils.py"), _entry("docs/tool.py"), _entry("utils.py", action="delete"),
                    _entry("docs/link.md", action="symlink"), _entry("docs/../other.md")):
        assert verdict(general, readme, invalid) == "rejected"
    assert verdict(general, readme, extra) == "passed"
    for ticket in ("Ausschließlich die README ändern.", "Update `README.md` only."):
        scope = documentation_scope(ticket)
        assert verdict(scope, readme) == "passed"
        assert verdict(scope, readme, extra) == "rejected"
    assert documentation_scope("Update docs/extra.md")["required_changes"] == ["docs/extra.md"]
    assert documentation_scope("Only change files in the release folder") is None
    assert general["allowed_directories"] == ["docs"]


def test_path_contract_matrix():
    from orchestrator.changeset import documentation_scope

    directory = (
        "Überarbeite die Markdown-Dateien in docs/ und lasse den Rest unverändert."
    )
    link = "Ergänze in README.md einen Link auf docs/setup.md."
    both = "Ändere docs/a.md und docs/b.md."
    for ticket, paths, expected in (
        (directory, ["README.md"], "rejected"),
        (directory, ["docs/setup.md", "docs/guide.md"], "passed"),
        (link, ["README.md"], "passed"),
        (link, ["README.md", "docs/setup.md"], "rejected"),
        (both, ["docs/a.md"], "rejected"),
        (both, ["docs/a.md", "docs/b.md"], "passed"),
    ):
        entries, digest, event = _changeset_event(*map(_entry, paths))
        assert (
            decide_gate(
                True,
                entries,
                digest,
                [event],
                None,
                strategy="docs",
                docs_scope=documentation_scope(ticket),
            )[0]
            == expected
        ), ticket
