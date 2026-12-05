"""Orchestrator: worktree, separate processes, gate decides the exit code."""

from __future__ import annotations

import shutil
from pathlib import Path

from events.schema import SUBJECTS
from orchestrator.main import run_pipeline
from orchestrator.nats_client import connect_js, replay_task_events


ROOT = Path(__file__).resolve().parents[1]
FAKE_BUILDER = ROOT / "tests" / "fakes" / "fake_builder.py"
FAKE_VERIFIER = ROOT / "tests" / "fakes" / "fake_verifier.py"
SAMPLE_TICKET = ROOT / "examples" / "sample_ticket.md"
SAMPLE_TARGET = ROOT / "examples" / "target"


def _copy_target(tmp_path: Path) -> Path:
    dest = tmp_path / "target"
    shutil.copytree(SAMPLE_TARGET, dest)
    return dest


async def test_pipeline_passes_when_verifier_publishes_gate_passed(nats_url: str, tmp_path: Path):
    repo = _copy_target(tmp_path)
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        builder=str(FAKE_BUILDER),
        verifier=str(FAKE_VERIFIER),
    )
    assert result.exit_code == 0
    assert result.gate == "passed"
    nc, js = await connect_js(nats_url)
    try:
        events = await replay_task_events(js, result.task_id)
    finally:
        await nc.close()
    types = [e["type"] for e in events]
    assert SUBJECTS["factory.task.created"] in types
    assert SUBJECTS["factory.agent.started"] in types
    assert SUBJECTS["factory.tool.call"] in types
    assert SUBJECTS["factory.file.changed"] in types
    assert SUBJECTS["factory.verifier.started"] in types
    assert SUBJECTS["factory.gate.passed"] in types
    assert SUBJECTS["factory.task.completed"] in types
    assert types[-1] == SUBJECTS["factory.task.completed"]


async def test_pipeline_rejects_when_verifier_rejects(nats_url: str, tmp_path: Path, monkeypatch):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_GATE", "reject")
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        builder=str(FAKE_BUILDER),
        verifier=str(FAKE_VERIFIER),
    )
    assert result.exit_code == 1
    assert result.gate == "rejected"


async def test_pipeline_times_out_builder_and_rejects(nats_url: str, tmp_path: Path):
    repo = _copy_target(tmp_path)
    hang = tmp_path / "hang.py"
    hang.write_text(
        "import time, argparse\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('--task-id', required=True)\n"
        "p.add_argument('--worktree', required=True)\n"
        "p.add_argument('--ticket', required=True)\n"
        "p.add_argument('--nats-url', required=True)\n"
        "p.add_argument('--max-turns', type=int, default=20)\n"
        "p.parse_args()\n"
        "time.sleep(60)\n"
    )
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=1,
        cleanup=True,
        builder=str(hang),
        verifier=str(FAKE_VERIFIER),
    )
    assert result.exit_code != 0
    assert result.gate == "rejected"
    nc, js = await connect_js(nats_url)
    try:
        events = await replay_task_events(js, result.task_id)
    finally:
        await nc.close()
    types = [e["type"] for e in events]
    assert SUBJECTS["factory.agent.finished"] in types
    assert SUBJECTS["factory.task.completed"] in types
