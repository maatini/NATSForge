"""RunSpec: the single argv builder for CLI, worker and monitor launches."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from orchestrator.run_spec import RunSpec


def _spec(**overrides) -> RunSpec:
    values = dict(ticket="ticket.md", repo="repo", task_id="task-1")
    values.update(overrides)
    return RunSpec(**values)


def test_minimal_argv_omits_unset_options():
    argv = _spec().to_argv()
    assert argv == [
        "--ticket",
        "ticket.md",
        "--repo",
        "repo",
        "--task-id",
        "task-1",
        "--worktree-root",
        argv[argv.index("--worktree-root") + 1],
        "--review-mode",
        "strict",
    ]
    for flag in ("--max-turns", "--timeout", "--strategy", "--researcher",
                 "--cleanup", "--apply", "--nats-url"):
        assert flag not in argv


def test_full_argv_with_python_prefix_and_nats_url():
    spec = _spec(
        max_turns=7,
        timeout=45,
        max_repairs=2,
        cleanup=True,
        apply=True,
        review_mode="demo",
        strategy="docs",
        repair_reason="because",
        repair_of="prev-task",
        planner="tests.fakes.planner",
    )
    argv = spec.to_argv(python="py", nats_url="nats://example:4222")
    assert argv[:3] == ["py", "-m", "orchestrator.main"]
    assert argv[argv.index("--nats-url") + 1] == "nats://example:4222"
    assert argv[argv.index("--max-turns") + 1] == "7"
    assert argv[argv.index("--timeout") + 1] == "45"
    assert argv[argv.index("--max-repairs") + 1] == "2"
    assert "--cleanup" in argv and "--apply" in argv
    assert argv[argv.index("--review-mode") + 1] == "demo"
    assert argv[argv.index("--planner") + 1] == "tests.fakes.planner"
    assert argv[argv.index("--strategy") + 1] == "docs"
    assert argv[argv.index("--repair-reason") + 1] == "because"
    assert argv[argv.index("--repair-of") + 1] == "prev-task"


def test_default_agent_modules_are_not_emitted():
    argv = _spec().to_argv()
    for flag in ("--planner", "--tester", "--builder", "--verifier",
                 "--reviewer", "--triage"):
        assert flag not in argv


@pytest.mark.parametrize(
    ("researcher_module", "research_mode", "expect_flag", "expect_mode"),
    [
        (None, None, False, None),
        (None, "auto", False, None),
        (None, "on", False, "on"),
        (None, "off", False, "off"),
        ("agents.researcher", None, True, None),
        ("agents.researcher", "on", True, "on"),
        ("agents.researcher", "auto", True, "auto"),
        ("agents.researcher", "off", False, "off"),
        ("custom.researcher", "on", True, "on"),
    ],
)
def test_researcher_flag_rules(researcher_module, research_mode, expect_flag, expect_mode):
    argv = _spec(
        researcher_module=researcher_module, research_mode=research_mode
    ).to_argv()
    assert ("--researcher" in argv) is expect_flag
    if expect_mode is None:
        assert "--research-mode" not in argv
    else:
        assert argv[argv.index("--research-mode") + 1] == expect_mode
    if researcher_module == "custom.researcher":
        assert argv[argv.index("--researcher") + 1] == "custom.researcher"


def test_researcher_property_is_the_legacy_bool_view():
    assert _spec().researcher is False
    assert _spec(researcher_module="agents.researcher").researcher is True


def test_from_kwargs_translates_legacy_pipeline_names():
    spec = RunSpec.from_kwargs(
        {
            "ticket": "t.md",
            "repo": "r",
            "researcher": "agents.researcher",
            "triage_agent": None,
        }
    )
    assert spec.researcher_module == "agents.researcher"
    assert spec.triage_agent == "agents.triage"
    with pytest.raises(TypeError, match="unknown"):
        RunSpec.from_kwargs({"ticket": "t", "repo": "r", "bogus": 1})


def test_from_namespace_maps_cli_args():
    args = SimpleNamespace(
        ticket="t.md", repo="r", task_id="t1", worktree_root="wt",
        nats_url="nats://x:4222", max_turns=3, timeout=9, max_repairs=1,
        cleanup=True, apply=False, planner="p", tester="te", builder="b",
        verifier="v", reviewer="rv", triage="tr", researcher=None,
        review_mode="demo", repair_reason=None, repair_of=None,
        strategy="refactor", research_mode="off",
    )
    spec = RunSpec.from_namespace(args)
    assert spec.triage_agent == "tr"
    assert spec.researcher_module is None
    assert spec.research_mode == "off"
    assert spec.strategy == "refactor"
    assert spec.cleanup is True
    assert spec.to_argv()[:2] == ["--ticket", "t.md"]


@pytest.mark.parametrize("mode,turns,timeout", [("auto", None, None), ("on", 32, 99), ("off", 2, 10)])
async def test_same_run_spec_through_all_launchers(tmp_path, monkeypatch, mode, turns, timeout):
    from unittest.mock import AsyncMock

    from events.schema import make_event
    from monitor.runs import RunManager
    from orchestrator.main import parse_args
    from orchestrator.pipeline import Pipeline
    from orchestrator.worker import command_argv, parse_command

    for env in ("FACTORY_MAX_TURNS", "FACTORY_TIMEOUT_SECONDS", "FACTORY_MAX_REPAIRS"):
        monkeypatch.delenv(env, raising=False)
    repo = tmp_path / "examples" / "example"
    repo.mkdir(parents=True)
    (repo / "utils.py").touch()
    root = tmp_path / "wt"
    manager = RunManager(factory_root=tmp_path, worktree_root=root, nats_url="unused")
    launch = AsyncMock()
    monkeypatch.setattr(manager, "_launch", launch)
    await manager.start(ticket="# Plan", repo="example", strategy="test-only",
                        research_mode=mode, max_turns=turns, timeout=timeout)
    handle, payload = launch.await_args.args
    event = make_event(handle.task_id, "monitor", "factory.command.requested", payload)
    worker = parse_command(event, factory_root=tmp_path, worktree_root=root)
    spec = RunSpec(ticket=handle.ticket_path, repo=repo, task_id=handle.task_id,
                   worktree_root=root, max_turns=turns, timeout=timeout,
                   strategy="test-only", research_mode=mode)
    for argv in (spec.to_argv(), command_argv(worker, worktree_root=root)[3:], handle.extra["cmd"][3:]):
        parsed = RunSpec.from_namespace(parse_args(argv))
        p = Pipeline(parsed)
        assert p.strategy_hint == spec.strategy
        assert p.research_mode == spec.research_mode
        assert (p.operator_max_turns, p.operator_timeout, p.operator_max_repairs) == (turns, timeout, None)


def test_identity_distinguishes_explicit_defaults_and_omissions(tmp_path, monkeypatch):
    from orchestrator.main import parse_args

    monkeypatch.setenv("FACTORY_MAX_TURNS", "20")
    argv = ["--ticket", str(tmp_path / "ticket")]
    for flags in ([], ["--max-turns", "20", "--strategy", "auto", "--review-mode", "strict"]):
        spec = RunSpec.from_namespace(parse_args(argv + flags))
        for field in ("max_turns", "strategy", "review_mode"):
            assert spec.supplied(field) == bool(flags)
        assert not spec.supplied("cleanup")


def test_explicit_auto_survives_argv_roundtrip():
    from orchestrator.main import parse_args

    original = RunSpec.from_namespace(parse_args([
        "--ticket", "ticket.md", "--strategy", "auto", "--research-mode", "auto",
        "--builder", "agents.builder",
    ]))
    replay = RunSpec.from_namespace(parse_args(original.to_argv()))
    assert all(replay.supplied(key) for key in ("strategy", "research_mode", "builder"))
