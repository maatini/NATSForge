"""Stage cards show the full, hashed output artifact — but only from _meta/."""

from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi.testclient import TestClient

from events.schema import (
    AGENT_ORCHESTRATOR,
    AGENT_VERIFIER,
    SUBJECTS,
    make_event,
)
from monitor.app import create_app
from monitor.files import read_task_artifact
from monitor.index import EventIndex

TASK_ID = "output-task"


def _index_with_output(root: Path, artifact: Path | None, *, text: str = "") -> EventIndex:
    worktree = root / TASK_ID
    worktree.mkdir(parents=True, exist_ok=True)
    index = EventIndex()
    index.ingest(
        make_event(
            TASK_ID,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"worktree": str(worktree)},
        )
    )
    index.ingest(
        make_event(TASK_ID, AGENT_VERIFIER, SUBJECTS["factory.verifier.started"], {})
    )
    if artifact is not None:
        index.ingest(
            make_event(
                TASK_ID,
                AGENT_VERIFIER,
                SUBJECTS["factory.output.published"],
                {
                    "role": "gate",
                    "kind": "tests",
                    "path": str(artifact),
                    "chars": len(text),
                    "sha256": hashlib.sha256(text.encode()).hexdigest(),
                    "exitCode": 1,
                },
            )
        )
    index.ingest(
        make_event(
            TASK_ID,
            AGENT_VERIFIER,
            SUBJECTS["factory.gate.rejected"],
            {"reason": "tests failed"},
        )
    )
    return index


def _artifact(root: Path, text: str) -> Path:
    path = root / "_meta" / TASK_ID / "outputs" / "gate-tests.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_stage_card_shows_full_test_output_and_hash(tmp_path: Path):
    text = "FAILED tests/test_utils.py::test_add\n" + "trace line\n" * 400
    root = tmp_path / "worktrees"
    artifact = _artifact(root, text)
    index = _index_with_output(root, artifact, text=text)
    page = TestClient(create_app(index=index, worktree_root=root)).get(
        f"/tasks/{TASK_ID}"
    ).text
    assert "Test output" in page
    assert "FAILED tests/test_utils.py::test_add" in page
    assert "trace line" in page
    assert hashlib.sha256(text.encode()).hexdigest()[:8] in page
    assert f"{len(text):,} chars" in page


def test_artifact_outside_meta_is_never_read(tmp_path: Path):
    root = tmp_path / "worktrees"
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP_SECRET_OUTPUT")
    index = _index_with_output(root, secret, text="TOP_SECRET_OUTPUT")
    page = TestClient(create_app(index=index, worktree_root=root)).get(
        f"/tasks/{TASK_ID}"
    ).text
    assert "TOP_SECRET_OUTPUT" not in page
    assert "Output file not found" in page


def test_missing_artifact_shows_a_pointer_not_an_error(tmp_path: Path):
    root = tmp_path / "worktrees"
    index = _index_with_output(root, None)
    page = TestClient(create_app(index=index, worktree_root=root)).get(
        f"/tasks/{TASK_ID}"
    ).text
    assert "Test output" not in page
    assert "tests failed" in page


def test_read_task_artifact_rejects_traversal(tmp_path: Path):
    root = tmp_path / "worktrees"
    (root / "_meta").mkdir(parents=True)
    secret = tmp_path / "secret.txt"
    secret.write_text("nope")
    assert read_task_artifact(root, str(secret)) is None
    assert read_task_artifact(root, str(root / "_meta" / ".." / ".." / "secret.txt")) is None
    assert read_task_artifact(root, None) is None
