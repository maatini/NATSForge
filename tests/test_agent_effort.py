"""Exercise the actual CLI boundary without starting NATS or model sessions."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agents import builder, planner, researcher, reviewer, tester, triage
from orchestrator.models import agent_effort
from orchestrator.pipeline import Pipeline

COMMON = ["--task-id", "demo", "--worktree", ".", "--nats-url", "unused"]
OUTPUT = ["--ticket", "ticket.md", "--output", "out.md"]
PLAN = ["--ticket", "ticket.md", "--plan", "plan.md"]


@pytest.mark.parametrize("module,extra", [
    (triage, OUTPUT), (researcher, OUTPUT), (planner, OUTPUT),
    (tester, PLAN + ["--write-root", "tests"]), (builder, PLAN), (reviewer, []),
])
@pytest.mark.parametrize("effort_class,configured,expected", [
    ("lean", "low", "medium"), ("lean", "xhigh", "xhigh"),
    ("standard", "low", "low"), ("standard", None, None),
    ("thorough", None, "high"), ("thorough", "max", "max"),
])
def test_pipeline_role_effort(module, extra, effort_class, configured, expected, tmp_path, monkeypatch):
    role = module.__name__.split(".")[-1]
    path = tmp_path / "models.toml"
    monkeypatch.setenv("FACTORY_MODELS", str(path))
    monkeypatch.delenv("FACTORY_EFFORT", raising=False)
    monkeypatch.delenv(f"FACTORY_EFFORT_{role.upper()}", raising=False)
    if configured:
        path.write_text(f'[roles.{role}]\nmodel = "test"\neffort = "{configured}"\n')
    # The class is unknown until triage has returned.
    state = SimpleNamespace(effort_class="" if module is triage else effort_class)
    flags = Pipeline._effort_flag(SimpleNamespace(state=state), role)
    args = module.parse_args(COMMON + extra + flags)
    assert (args.effort or agent_effort(role)) == (configured if module is triage else expected)


@pytest.mark.asyncio
async def test_researcher_reports_actual_sdk_effort(tmp_path, monkeypatch):
    ticket = tmp_path / "ticket.md"
    ticket.write_text("test")
    args = researcher.parse_args(COMMON + [
        "--ticket", str(ticket), "--output", str(tmp_path / "out"), "--effort", "high",
    ])
    monkeypatch.setenv("FACTORY_MODELS", str(tmp_path / "missing"))
    monkeypatch.setenv("FACTORY_EFFORT_RESEARCHER", "medium")
    monkeypatch.setattr(researcher, "load_dotenv", lambda: None)
    monkeypatch.setattr(researcher, "connect_js", AsyncMock(return_value=(AsyncMock(), object())))
    publish = AsyncMock()
    query = AsyncMock()
    monkeypatch.setattr(researcher, "publish_event", publish)
    monkeypatch.setattr(researcher, "run_query_with_fallback", query)
    assert await researcher.run_researcher(args) == 0
    started = publish.await_args_list[0].args[1]
    assert started["payload"]["effort"] == query.await_args.kwargs["options"].effort == "high"


@pytest.mark.parametrize("effort,turns,expected", [("lean", 2, 20), ("thorough", 2, 40),
                                                  ("standard", 45, 45)])
async def test_research_command_uses_resolved_budget(tmp_path, monkeypatch, effort, turns, expected):
    from orchestrator import stages_plan
    from orchestrator.pipeline_types import PipelinePaths

    p = Pipeline(ticket=tmp_path / "ticket", repo=tmp_path, max_turns=turns, timeout=47)
    p.worktree = tmp_path
    p.paths = PipelinePaths.for_task(tmp_path, p.task_id)
    p._prepare_env()
    p.state.effort_class = effort
    run = AsyncMock(return_value=(0, "", False))
    monkeypatch.setattr(stages_plan, "_run_process", run)
    monkeypatch.setattr(stages_plan, "replay_task_events",
                        AsyncMock(return_value=[{"type": "factory.research.published"}]))
    assert await p._research()
    cmd, timeout, _, role = run.await_args.args
    assert role == "researcher" and timeout == 47
    assert researcher.parse_args(cmd[3:]).max_turns == expected
