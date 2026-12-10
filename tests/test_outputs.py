"""Full stage output is a hashed sidecar artifact, never a silent truncation."""

from __future__ import annotations

import hashlib
from pathlib import Path

from orchestrator.outputs import MAX_OUTPUT_BYTES, write_output


def test_write_output_returns_path_and_full_hash(tmp_path: Path):
    text = "line one\nline two\n"
    info = write_output(tmp_path / "outputs", "gate", "tests", text)
    path = Path(info["path"])
    assert path.parent == tmp_path / "outputs"
    assert path.name.startswith("gate-tests-")
    assert path.read_text() == text
    assert info["chars"] == len(text)
    assert info["bytes"] == len(text.encode())
    assert info["sha256"] == hashlib.sha256(text.encode()).hexdigest()
    assert info["truncated"] is False
    assert info["capturedChars"] == len(text)


def test_write_output_names_are_unique(tmp_path: Path):
    first = write_output(tmp_path, "builder", "agent", "same")
    second = write_output(tmp_path, "builder", "agent", "same")
    assert first["path"] != second["path"]
    assert Path(first["path"]).is_file()
    assert Path(second["path"]).is_file()


def test_oversized_output_keeps_the_tail_and_says_so(tmp_path: Path):
    head = "OLD-" + "a" * (MAX_OUTPUT_BYTES + 100)
    tail = "FAILED test_utils.py::test_add\n"
    info = write_output(tmp_path, "gate", "tests", head + tail)
    body = Path(info["path"]).read_text()
    assert info["truncated"] is True
    assert tail in body
    assert "output truncated" in body
    assert info["sha256"] == hashlib.sha256((head + tail).encode()).hexdigest()
    assert info["capturedChars"] < info["chars"]


def test_role_and_kind_are_sanitized(tmp_path: Path):
    info = write_output(tmp_path, "../Gate Agent", "test/output", "x")
    name = Path(info["path"]).name
    assert ".." not in name
    assert name.startswith("gate-agent-test-output-")
    assert Path(info["path"]).parent == tmp_path
