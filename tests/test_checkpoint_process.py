"""Terminate a real CLI child at durable boundaries, then start a fresh process."""

import asyncio
import os
import signal
import subprocess
import sys
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from events.schema import STREAM_NAME, make_event
from monitor.app import create_app
from monitor.index import EventIndex
from monitor.runs import RunManager
from orchestrator.nats_client import connect_js
from orchestrator.pipeline import PipelinePaths, PipelineState
from orchestrator.run_spec import RunSpec
from orchestrator.worker import command_argv, parse_command
from tests.test_triage import (
    FAKE_RESEARCHER,
    SAMPLE_TICKET,
    _copy_target,
    _events,
    _fakes,
)

# The child kills itself only after the operation under test has returned.
# All hooks live outside the factory. Resume uses the unmodified CLI.
CRASH = """
import os, signal, sys
from orchestrator import main, stages_review
from orchestrator.pipeline import Pipeline
point = sys.argv.pop(1)
def stop():
    os.kill(os.getpid(), signal.SIGKILL)
advance = Pipeline._advance
def checkpoint(p, stage):
    advance(p, stage)
    if stage == point:
        stop()
Pipeline._advance = checkpoint
publish = stages_review.publish_event
async def lost_ack(js, event):
    await publish(js, event)
    if event['type'] == 'factory.task.completed' and point == 'server':
        stop()
stages_review.publish_event = lost_ack
complete = Pipeline._publish_completed
async def confirmed(p):
    await complete(p)
    if point == 'confirmed':
        stop()
Pipeline._publish_completed = confirmed
apply = stages_review.apply_changes
def copied(*args):
    if os.environ.get("TEST_CONFLICT"):
        (args[1] / "utils.py").write_text("operator edit")
    paths = apply(*args)
    if point == 'copied':
        stop()
    return paths
stages_review.apply_changes = copied
main.main()
"""


def _argv(tmp_path, repo, root, launcher, strategy, nats_url):
    if launcher == "cli":
        spec = RunSpec(ticket=SAMPLE_TICKET, repo=repo, task_id="interrupted",
                       worktree_root=root, max_turns=80, strategy=strategy)
        return spec.task_id, spec.to_argv()
    manager = RunManager(factory_root=tmp_path, worktree_root=root, nats_url=nats_url)
    manager._launch = AsyncMock(side_effect=lambda handle, payload: handle)
    app = create_app(index=EventIndex(), runs=manager, worktree_root=root)
    with TestClient(app) as client:
        response = client.post("/tasks", data={
            "token": app.state.command_token, "ticket": SAMPLE_TICKET.read_text(),
            "name": "order.md", "repo": "target", "strategy": strategy,
            "max_turns": "80", "review_mode": "strict",
        }, follow_redirects=False)
        assert response.status_code == 303, response.text
    handle, payload = manager._launch.await_args.args
    if launcher == "monitor":
        return handle.task_id, handle.extra["cmd"][3:]
    event = make_event(handle.task_id, "monitor", "factory.command.requested", payload)
    worker = parse_command(event, factory_root=tmp_path, worktree_root=root)
    return handle.task_id, command_argv(worker, worktree_root=root)[3:]


@pytest.mark.skipif(os.name == "nt", reason="SIGKILL")
@pytest.mark.parametrize("point,launcher,case", [
    ("triage", "worker", "output"), ("research", "monitor", "output"),
    ("plan", "cli", "output"), ("test", "cli", "merge"),
    ("review", "worker", "merge"), ("sealed", "monitor", "merge"),
    ("done", "cli", "output"), ("server", "worker", "output"),
    ("confirmed", "monitor", "output"), ("server", "cli", "rejection"),
    ("done", "cli", "preflight"), ("server", "cli", "ambiguous"),
    ("copied", "cli", "apply"), ("server", "cli", "apply"),
    ("server", "cli", "conflict"), ("confirmed", "cli", "pending"),
    ("confirmed", "cli", "apply-cleanup"),
])
async def test_killed_child_resumes_once(nats_url, tmp_path, point, launcher, case):
    root = tmp_path / "wt"
    examples = tmp_path / "examples"
    examples.mkdir()
    repo = _copy_target(examples)
    strategy = "research-only" if case == "output" else "implement"
    task, argv = _argv(tmp_path, repo, root, launcher, strategy, nats_url)
    env = dict(os.environ, NATS_URL=nats_url)
    if case == "ambiguous":
        env["FAKE_TRIAGE_CONFIDENCE"] = "low"
    if case == "preflight":
        (repo / "factory.toml").write_text("[[[")
    if case == "rejection":
        env["FAKE_REVIEW"] = "reject"
    if case == "conflict":
        env["TEST_CONFLICT"] = "1"
    if case == "pending":
        env["FAKE_REVIEW"] = "needs_human"
    if point == "confirmed" or case == "conflict":
        argv.append("--cleanup")
    if case in ("apply", "conflict", "apply-cleanup"):
        argv.append("--apply")
    # Only the test harness selects the agent modules. Queue payloads never do.
    for role, module in _fakes(researcher=FAKE_RESEARCHER).items():
        if role != "max_repairs":
            argv.extend(["--" + role.replace("_agent", ""), str(module)])
    nc, js = await connect_js(nats_url)
    try:
        cfg = (await js.stream_info(STREAM_NAME)).config
        await js.update_stream(config=cfg.evolve(duplicate_window=0.1))
    finally:
        await nc.close()
    crashed = subprocess.run([sys.executable, "-c", CRASH, point, *argv],
                             env=env, capture_output=True, timeout=60)
    assert crashed.returncode == -signal.SIGKILL, (crashed.stdout, crashed.stderr)
    paths = PipelinePaths.for_task(root, task)
    old = PipelineState.load(paths.state)
    before = await _events(nats_url, task)
    if point in ("done", "server", "confirmed"):
        assert old.completion and old.delivered == (point == "confirmed")
    await asyncio.sleep(0.15)
    result = subprocess.run([sys.executable, "-m", "orchestrator.main", *argv],
                            env=env, capture_output=True, timeout=60)
    failed = case in ("pending", "ambiguous", "preflight", "rejection", "conflict")
    assert result.returncode == int(failed), (result.stdout, result.stderr)
    if case == "apply-cleanup":
        assert "utils.py" in old.applied and "def add(" in (repo / "utils.py").read_text()
        assert not paths.sidecar.exists() and not (root / task).exists()
        assert await _events(nats_url, task) == before
        return
    if case == "pending":
        assert paths.receipt.is_file() and (root / task).is_dir()
        assert b"cleanup deferred" in result.stdout
    state = PipelineState.load(paths.state)
    assert state.stage == "done" and state.delivered
    assert state.roles["builder"]["turns"] == 80
    if case == "apply":
        assert "utils.py" in state.applied
    if case == "conflict":
        assert not state.applied and "utils.py" in state.apply_error
        assert state.completion["payload"]["applyError"] == state.apply_error
        assert (repo / "utils.py").read_text() == "operator edit"
    after = await _events(nats_url, task)
    assert [row for row in after if row["type"] == "factory.task.completed"] == [
        old.completion or state.completion
    ]
    if old.completion:
        assert after == (before + [old.completion] if point == "done" else before)
    index = EventIndex()
    for event in after:
        index.ingest(event)
    summary = index.summary(task)
    assert summary.completed and summary.outcome.success == (not failed)
    assert summary.merge_allowed == (case in ("merge", "apply", "conflict"))
