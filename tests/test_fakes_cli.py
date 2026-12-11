"""Fake agents publish the same evidence events as the real roles."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from agents.plan_schema import validate_plan
from events.schema import SUBJECTS
from orchestrator.nats_client import connect_js, replay_task_events

ROOT = Path(__file__).resolve().parents[1]


def _load_fake(name: str):
    path = ROOT / "tests" / "fakes" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


async def test_fake_planner_writes_sidecar_and_publishes(nats_url: str, tmp_path: Path):
    ticket = tmp_path / "ticket.md"
    ticket.write_text("# Ticket: add()\n\nImplement add.\n")
    output = tmp_path / "plan.md"
    worktree = tmp_path / "wt"
    worktree.mkdir()
    fake_planner = _load_fake("fake_planner")
    args = fake_planner.parse_args(
        [
            "--task-id",
            "task-plan",
            "--worktree",
            str(worktree),
            "--ticket",
            str(ticket),
            "--nats-url",
            nats_url,
            "--output",
            str(output),
        ]
    )
    code = await fake_planner.run(args)
    assert code == 0
    assert output.exists()
    plan_text = output.read_text()
    assert "add()" in plan_text
    assert validate_plan(plan_text) == []
    nc, js = await connect_js(nats_url)
    try:
        events = await replay_task_events(js, "task-plan")
    finally:
        await nc.close()
    types = [e["type"] for e in events]
    assert SUBJECTS["factory.agent.started"] in types
    assert SUBJECTS["factory.plan.published"] in types
    assert SUBJECTS["factory.agent.finished"] in types
