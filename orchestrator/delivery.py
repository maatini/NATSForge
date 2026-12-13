"""Local output checks. Historical monitor projections never read these files."""

import hashlib
import json
from pathlib import Path
from typing import Any

from orchestrator.changeset import FileEntry, canonical_rel, lock_intact
from orchestrator.checkpoint import read_artifact, text_bytes
from orchestrator.pipeline_state import PipelineState, StateError
from orchestrator.pipeline_types import PipelinePaths


def _text(role: str, path: Path) -> dict[str, Any]:
    raw = text_bytes(path)
    return {"role": role, "path": str(path), "sha256": hashlib.sha256(raw).hexdigest(),
            "chars": len(raw.decode("utf-8"))}


def collect_artifacts(
    paths: PipelinePaths, worktree: Path, strategy: str, entries: tuple[FileEntry, ...]
) -> tuple[dict[str, Any], ...]:
    artifacts = [
        _text(role, path) for role, path in (
            ("triage", paths.triage), ("architecture", paths.architecture),
            ("research", paths.research), ("plan", paths.plan),
        ) if path.exists()
    ]
    if strategy == "test-only":
        lock_artifact = _text("tester-lock", paths.lock)
        lock = json.loads(paths.lock.read_text(encoding="utf-8"))
        if not isinstance(lock, dict) or not entries:
            raise StateError("tester.lock.json has no verifiable test delivery")
        for entry in entries:
            rel = canonical_rel(worktree, entry.path)
            digest = hashlib.sha256(read_artifact(worktree / rel)).hexdigest()
            if entry.action != "write" or lock.get(rel) != entry.digest or entry.digest != digest:
                raise StateError(f"tester lock mismatch: {rel}")
            artifacts.append({"role": "tester", "path": rel, "sha256": digest,
                              "chars": 0, "action": entry.action})
        broken = lock_intact(worktree, lock)
        if broken:
            raise StateError(f"tester lock mismatch: {broken}")
        artifacts.append(lock_artifact)
    return tuple(artifacts)


def verify_artifacts(state: PipelineState, paths: PipelinePaths, worktree: Path) -> None:
    if state.strategy_id not in ("research-only", "test-only"):
        return
    if not state.output_artifacts:
        if state.stage == "done" and not state.reason:
            raise StateError("missing output artifacts")
        return
    tests = tuple(
        FileEntry(item["path"], item["sha256"], item["action"])
        for item in state.output_artifacts if item["role"] == "tester"
    )
    actual = collect_artifacts(paths, worktree, state.strategy_id, tests)
    if actual != state.output_artifacts:
        changed = [a["path"] for a in state.output_artifacts if a not in actual]
        raise StateError(f"output artifacts changed: {', '.join(changed)}")
