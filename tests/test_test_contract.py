"""Detect inconsistent test assertions without importing or executing a target."""

import hashlib
import json

import pytest

from orchestrator.test_contract import (
    contradictions,
    failure_key,
    load_test_lock,
    protected_test_rejection,
)
from orchestrator.test_contract import (
    test_contract_rejection as contract_rejection,
)


@pytest.mark.parametrize(
    "body",
    [
        'assert "Sitzung" not in parsed.text\nassert "Noch keine abgeschlossenen Sitzungen" in parsed.text',
        'assert "abc" in text\nassert "b" not in text',
        'assert "b" not in text\nassert "abc" in text',
    ],
)
def test_contradictory_containment_is_rejected(body):
    source = "def test_history():\n" + "\n".join(
        "    " + line for line in body.splitlines()
    )
    findings = contradictions(source)
    assert len(findings) == 1
    assert "lines 2 and 3" in findings[0]


@pytest.mark.parametrize(
    "source",
    [
        'def test_ok():\n assert "a" in text\n assert "z" not in text',
        'def test_ok():\n assert "a" in before\n assert "a" not in after',
        'def test_ok():\n assert "a" in text\n text = ""\n assert "a" not in text',
        'def test_ok():\n assert "a" in obj.text\n obj.refresh()\n assert "a" not in obj.text',
        'def test_ok():\n assert "a" in obj.text\n assert refresh()\n assert "a" not in obj.text',
        'def test_ok():\n if flag:\n  assert "a" in text\n else:\n  assert "a" not in text',
        'def test_ok():\n with pytest.raises(AssertionError):\n  assert "a" in text\n  assert "a" not in text',
        'def test_ok():\n try:\n  assert "a" in text\n  assert "a" not in text\n except AssertionError:\n  pass',
        'def test_ok():\n assert "a" in fetch()\n assert "a" not in fetch()',
        'def helper():\n assert "a" in text\n assert "a" not in text',
    ],
)
def test_branch_changes_side_effects_and_intentional_failures_are_not_conflicts(source):
    assert contradictions(source) == []


def test_nested_test_blocks_are_checked_without_running_any_code():
    source = """raise RuntimeError("never execute")
class TestHistory:
    def test_empty(self):
        if ready:
            assert "Sitzung" not in parsed.text
            assert "Noch keine abgeschlossenen Sitzungen" in parsed.text
"""
    assert len(contradictions(source)) == 1


def test_file_scope_and_diagnostics(tmp_path):
    test = tmp_path / "tests/test_history.py"
    test.parent.mkdir()
    test.write_text(
        'def test_history():\n assert "a" in text\n assert "a" not in text\n'
    )
    reason = contract_rejection(tmp_path, ["tests/test_history.py"])
    assert "test contract conflict" in reason and "tests/test_history.py" in reason
    assert "lines 2 and 3" in reason
    assert contract_rejection(tmp_path, ["test_other.go"]) is None
    assert "unavailable" in contract_rejection(tmp_path, ["missing.py"])
    assert "unavailable" in contract_rejection(tmp_path, ["../outside.py"])


def test_lock_changes_are_rejected_before_tests(tmp_path):
    test = tmp_path / "test_file.py"
    test.write_text("def test_valid(): assert True\n")
    lock = {test.name: hashlib.sha256(test.read_bytes()).hexdigest()}
    assert protected_test_rejection(tmp_path, lock) is None
    test.write_text('raise RuntimeError("must not execute")\n')
    assert protected_test_rejection(tmp_path, lock).startswith("tester lock violated:")


@pytest.mark.parametrize(
    "raw",
    [
        "null",
        "[]",
        '{"../escape": "abc"}',
        '{"test.py": 7}',
        '{"test.py":"a","test.py":"b"}',
        "{",
    ],
)
def test_invalid_lock_is_never_silently_disabled(tmp_path, raw):
    path = tmp_path / "lock.json"
    path.write_text(raw)
    with pytest.raises(ValueError):
        load_test_lock(path)


def test_missing_lock_fails_closed(tmp_path):
    with pytest.raises(ValueError):
        load_test_lock(tmp_path / "missing")
    path = tmp_path / "lock.json"
    path.write_text(json.dumps({"test.py": "a" * 64}))
    assert load_test_lock(path) == {"test.py": "a" * 64}


def test_no_progress_ignores_only_volatile_pytest_duration():
    assert failure_key("same", "tests failed: 2 failed in 0.41s") == failure_key(
        "same", "tests failed: 2 failed in 0.72s"
    )
    assert failure_key("different", "tests failed") != failure_key(
        "same", "tests failed"
    )
    assert failure_key("same", "assert 1 == 2") != failure_key("same", "assert 1 == 3")


def test_nested_helper_is_not_a_collected_test():
    assert (
        contradictions("""def test_outer():
    def test_inner():
        assert "a" in value
        assert "a" not in value
    with pytest.raises(AssertionError):
        test_inner()
""")
        == []
    )


def test_inspection_is_bounded_and_does_not_follow_symlinks(tmp_path):
    from orchestrator.test_contract import MAX_SOURCE_BYTES

    outside = tmp_path / "outside.py"
    outside.write_text('raise RuntimeError("never import")')
    root = tmp_path / "repo"
    root.mkdir()
    (root / "test_link.py").symlink_to(outside)
    assert "redirected test path" in contract_rejection(root, ["test_link.py"])
    (root / "test_large.py").write_bytes(b"#" * (MAX_SOURCE_BYTES + 1))
    assert "inspection limit" in contract_rejection(root, ["test_large.py"])
    (root / "test_syntax.py").write_text("def broken syntax")
    assert contract_rejection(root, ["test_syntax.py"]) is None  # RED handles syntax


def test_lock_hash_binding_and_symlink_are_checked(tmp_path):
    path = tmp_path / "lock.json"
    path.write_text("{}")
    with pytest.raises(ValueError, match="checkpoint"):
        load_test_lock(path, "0" * 64)
    link = tmp_path / "redirected.json"
    link.symlink_to(path)
    with pytest.raises(ValueError, match="redirected"):
        load_test_lock(link)


def test_protected_roots_reject_additions_but_allow_ephemeral_caches(tmp_path):
    root = tmp_path / "tests"
    root.mkdir()
    test = root / "test_ok.py"
    test.write_text("def test_ok(): assert True\n")
    lock = {"tests/test_ok.py": hashlib.sha256(test.read_bytes()).hexdigest()}
    cache = root / "__pycache__"
    cache.mkdir()
    (cache / "test_ok.pyc").write_bytes(b"cache")
    assert protected_test_rejection(tmp_path, lock, ("tests",)) is None
    (root / "conftest.py").write_text("# collection hook")
    assert "added protected test file" in protected_test_rejection(
        tmp_path, lock, ("tests",)
    )
    # Broad write_roots='.' must not freeze ordinary new production files.
    assert protected_test_rejection(tmp_path, lock, (".",)) is None
    assert "invalid" in protected_test_rejection(tmp_path, lock, ("../outside",))
