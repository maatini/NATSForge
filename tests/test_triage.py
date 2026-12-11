"""Deterministic triage (layer 1) and planner confirmation (layer 2)."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

from agents.plan_schema import strategy_line, validate_plan
from events.schema import SUBJECTS
from orchestrator.main import run_pipeline
from orchestrator.nats_client import connect_js, replay_task_events
from orchestrator.pipeline import Pipeline
from orchestrator.target_contract import triage

ROOT = Path(__file__).resolve().parents[1]
FAKE_PLANNER = ROOT / "tests" / "fakes" / "fake_planner.py"
FAKE_TESTER = ROOT / "tests" / "fakes" / "fake_tester.py"
FAKE_BUILDER = ROOT / "tests" / "fakes" / "fake_builder.py"
FAKE_VERIFIER = ROOT / "tests" / "fakes" / "fake_verifier.py"
FAKE_REVIEWER = ROOT / "tests" / "fakes" / "fake_reviewer.py"
FAKE_RESEARCHER = ROOT / "tests" / "fakes" / "fake_researcher.py"
SAMPLE_TICKET = ROOT / "examples" / "sample_ticket.md"
SAMPLE_TARGET = ROOT / "examples" / "target"


def _fakes(**overrides) -> dict:
    params = dict(
        planner=str(FAKE_PLANNER),
        tester=str(FAKE_TESTER),
        builder=str(FAKE_BUILDER),
        verifier=str(FAKE_VERIFIER),
        reviewer=str(FAKE_REVIEWER),
        researcher=None,
        max_repairs=2,
    )
    params.update(overrides)
    return params


def _copy_target(tmp_path: Path) -> Path:
    dest = tmp_path / "target"
    shutil.copytree(
        SAMPLE_TARGET,
        dest,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    (dest / "utils.py").write_text(
        '"""Sample target module. The sample ticket asks the builder to add add(a, b)."""\n'
    )
    leftover = dest / "tests" / "test_utils.py"
    if leftover.is_file():
        leftover.unlink()
    return dest


def _factory_toml(command_toml: str) -> str:
    return f'[gate]\ncommand = {command_toml}\n\n[tester]\nwrite_roots = ["."]\n'


# -- deterministic mapping: all six rows ------------------------------------


def test_triage_missing_repo_rejects(tmp_path: Path):
    decision = triage(tmp_path / "nope")
    assert decision.outcome == "reject"
    assert decision.reason_code == "repo_missing"
    assert decision.suggested_strategy is None


def test_triage_invalid_contract_rejects(tmp_path: Path):
    (tmp_path / "factory.toml").write_text("[[[")
    decision = triage(tmp_path)
    assert decision.outcome == "reject"
    assert decision.reason_code == "invalid_contract"


def test_triage_missing_contract_on_stack_marker_rejects(tmp_path: Path):
    (tmp_path / "go.mod").write_text("module example.com/x\n")
    decision = triage(tmp_path)
    assert decision.outcome == "reject"
    assert decision.reason_code == "missing_contract"
    assert "go.mod" in decision.reason


def test_triage_missing_gate_binary_rejects(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        _factory_toml('["definitely-missing-gate-binary-xyz", "test"]')
    )
    decision = triage(tmp_path)
    assert decision.outcome == "reject"
    assert decision.reason_code == "gate_binary_missing"


def test_triage_empty_repo_needs_human(tmp_path: Path):
    decision = triage(tmp_path)
    assert decision.outcome == "needs_human"
    assert decision.reason_code == "empty_repo"
    assert decision.suggested_strategy == "implement"


def test_triage_stack_hint_needs_human(tmp_path: Path):
    (tmp_path / "README.md").write_text("demo\n")
    decision = triage(tmp_path, "# Space Invaders\nImplementierung mit Go + HTMX\n")
    assert decision.outcome == "needs_human"
    assert decision.reason_code == "stack_mismatch_hint"


def test_triage_clean_python_repo_runs_implement(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    decision = triage(tmp_path, "# Python ticket\n")
    assert decision.outcome == "run"
    assert decision.reason_code is None
    assert decision.suggested_strategy == "implement"
    assert decision.warnings == ()


def test_triage_valid_contract_runs(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        _factory_toml(f'["{sys.executable}", "-m", "pytest", "-q"]')
    )
    decision = triage(tmp_path, "# Go ticket\n")
    assert decision.outcome == "run"


# -- operator hint overrides and their limits -------------------------------


def _pipeline(
    repo: Path,
    worktree_root: Path,
    task_id: str,
    ticket: Path | None = None,
    **kwargs,
) -> Pipeline:
    return Pipeline(
        ticket=ticket or SAMPLE_TICKET,
        repo=repo,
        nats_url="nats://127.0.0.1:1",
        worktree_root=worktree_root,
        max_turns=5,
        timeout=5,
        cleanup=False,
        task_id=task_id,
        **{**_fakes(), **kwargs},
    )


def test_hint_overrides_missing_contract(tmp_path: Path):
    repo = _copy_target(tmp_path)
    (repo / "go.mod").write_text("module example.com/x\n")
    pipeline = _pipeline(repo, tmp_path / "wt", "hint-override-1", strategy="implement")
    assert pipeline.triage.outcome == "run"
    assert pipeline.strategy_id == "implement"
    assert pipeline.strategy_source == "operator"


def test_hint_does_not_override_repo_missing(tmp_path: Path):
    pipeline = _pipeline(tmp_path / "nope", tmp_path / "wt", "hint-limit-1", strategy="implement")
    assert pipeline.triage.outcome == "reject"
    assert pipeline.triage.reason_code == "repo_missing"


def test_unknown_hint_is_a_contract_error(tmp_path: Path):
    repo = _copy_target(tmp_path)
    with pytest.raises(ValueError, match="unknown strategy"):
        _pipeline(repo, tmp_path / "wt", "hint-bad-1", strategy="banana")


def test_apply_with_research_hint_is_a_usage_error(tmp_path: Path):
    repo = _copy_target(tmp_path)
    from orchestrator.target_contract import ContractError

    with pytest.raises(ContractError, match="--apply is not valid"):
        _pipeline(
            repo,
            tmp_path / "wt",
            "apply-guard-1",
            strategy="research-only",
            apply=True,
        )


# -- planner strategy line ---------------------------------------------------


def _plan_with(strategy_line_text: str) -> str:
    return f"""# Plan

## Task type
{strategy_line_text}
function — a single helper.

## Architecture
existing tree.

## Layers
not layered.

## Simplicity
No extras.

## Steps
1. Do it.
"""


@pytest.mark.parametrize(
    ("text", "expected_id", "expected_code"),
    [
        ("strategy: implement\n", "implement", None),
        ("strategy: docs\n", "docs", None),
        ("strategy: research-only\n", "research-only", None),
        ("strategy: reject reason_code: scope_too_large\n", "reject", "scope_too_large"),
        ("Strategy: Implement\n", "implement", None),
    ],
)
def test_strategy_line_extraction(text: str, expected_id: str, expected_code):
    line = strategy_line(_plan_with(text))
    assert line.strategy_id == expected_id
    assert line.reason_code == expected_code


def test_missing_strategy_line_is_a_plan_schema_error():
    text = _plan_with("function — a single helper.\n")
    assert "missing strategy line" in validate_plan(text)


def test_unknown_strategy_line_is_a_plan_schema_error():
    text = _plan_with("strategy: banana\nfunction — a single helper.\n")
    assert "unknown strategy: banana" in validate_plan(text)


def test_unknown_reason_code_is_dropped_not_fatal():
    text = _plan_with("strategy: reject reason_code: banana\nfunction — x.\n")
    line = strategy_line(text)
    assert line.strategy_id == "reject"
    assert line.reason_code is None
    assert validate_plan(text) == []


# -- pipeline integration with fakes -----------------------------------------


async def _events(nats_url: str, task_id: str) -> list[dict]:
    nc, js = await connect_js(nats_url)
    try:
        return await replay_task_events(js, task_id)
    finally:
        await nc.close()


async def test_research_only_ends_after_plan_with_output_artifacts(
    nats_url: str, tmp_path: Path
):
    repo = _copy_target(tmp_path)
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        task_id="triage-research-1",
        strategy="research-only",
        researcher=str(FAKE_RESEARCHER),
        **{
            k: v
            for k, v in _fakes().items()
            if k not in ("researcher",)
        },
    )
    assert result.exit_code == 0
    assert result.strategy_id == "research-only"
    assert result.triage_outcome == ""
    events = await _events(nats_url, result.task_id)
    types = [e["type"] for e in events]
    assert SUBJECTS["factory.research.published"] in types
    assert SUBJECTS["factory.plan.published"] in types
    assert SUBJECTS["factory.gate.passed"] not in types
    assert SUBJECTS["factory.gate.rejected"] not in types
    assert SUBJECTS["factory.run.sealed"] not in types
    completed = [e for e in events if e["type"] == SUBJECTS["factory.task.completed"]][-1]
    artifacts = completed["payload"].get("outputArtifacts") or []
    roles = {item.get("role") for item in artifacts}
    assert "research" in roles or "plan" in roles
    assert all(item.get("sha256") for item in artifacts)


async def test_docs_skips_tester_and_gate_without_lock(
    nats_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo = _copy_target(tmp_path)
    # Docs runs the declared command as a plain green check: the repo
    # already carries a passing test, so the gate can go green without
    # a tester stage (and without a tester lock).
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_utils.py").write_text(
        "from utils import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"
    )
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        task_id="triage-docs-1",
        strategy="docs",
        **_fakes(),
    )
    assert result.exit_code == 0
    assert result.strategy_id == "docs"
    assert result.gate == "passed"
    events = await _events(nats_url, result.task_id)
    types = [e["type"] for e in events]
    assert SUBJECTS["factory.gate.passed"] in types
    tester_starts = [
        e
        for e in events
        if e["type"] == SUBJECTS["factory.agent.started"]
        and e.get("payload", {}).get("role") == "tester"
    ]
    assert tester_starts == []
    lock = tmp_path / "wt" / "_meta" / "triage-docs-1" / "tester.lock.json"
    assert not lock.exists() or lock.read_text() == ""


async def test_deterministic_reject_publishes_three_event_chain(
    nats_url: str, tmp_path: Path
):
    repo = _copy_target(tmp_path)
    (repo / "go.mod").write_text("module example.com/x\n")
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        task_id="triage-reject-1",
        **_fakes(),
    )
    assert result.exit_code == 1
    assert result.strategy_id == "reject"
    assert result.triage_reason_code == "missing_contract"
    events = await _events(nats_url, result.task_id)
    types = [e["type"] for e in events]
    assert types == [
        SUBJECTS["factory.task.created"],
        SUBJECTS["factory.triage.rejected"],
        SUBJECTS["factory.task.completed"],
    ]
    created = events[0]["payload"]
    assert created["strategyId"] == "reject"
    assert created["strategyCatalogVersion"] == 2
    assert created["strategyHint"] == "auto"
    assert created["triageOutcome"] == "reject"
    assert created["triageReasonCode"] == "missing_contract"
    rejected = events[1]["payload"]
    assert rejected["reasonCode"] == "missing_contract"
    assert rejected["strategyId"] == "reject"
    completed = events[2]["payload"]
    assert completed["triageOutcome"] == "reject"
    assert completed["reasonCode"] == "missing_contract"
    # Zero agent turns.
    assert SUBJECTS["factory.agent.started"] not in types


async def test_needs_human_triage_surfaces_awaiting_human(
    nats_url: str, tmp_path: Path
):
    repo = tmp_path / "empty-repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    ticket = tmp_path / "go-ticket.md"
    ticket.write_text("# Space Invaders\nImplementierung mit Go + HTMX\n")
    result = await run_pipeline(
        ticket=ticket,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        task_id="triage-human-1",
        **_fakes(),
    )
    assert result.exit_code == 1
    assert result.triage_outcome == "needs_human"
    assert result.triage_reason_code == "stack_mismatch_hint"
    events = await _events(nats_url, result.task_id)
    completed = [e for e in events if e["type"] == SUBJECTS["factory.task.completed"]][-1]
    assert completed["payload"].get("awaitingHuman") is True
    assert completed["payload"].get("triageOutcome") == "needs_human"


async def test_planner_adopts_docs_over_implement_default(
    nats_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo = _copy_target(tmp_path)
    # Adopted docs also needs an already-green declared command.
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_utils.py").write_text(
        "from utils import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"
    )
    monkeypatch.setenv("FAKE_PLAN_STRATEGY", "docs")
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        task_id="triage-adopt-docs-1",
        **_fakes(),
    )
    assert result.exit_code == 0
    assert result.strategy_id == "docs"
    events = await _events(nats_url, result.task_id)
    decided = [
        e for e in events if e["type"] == SUBJECTS["factory.triage.decided"]
    ]
    assert decided
    assert decided[-1]["payload"]["source"] == "planner"
    assert decided[-1]["payload"]["strategyId"] == "docs"
    tester_starts = [
        e
        for e in events
        if e["type"] == SUBJECTS["factory.agent.started"]
        and e.get("payload", {}).get("role") == "tester"
    ]
    assert tester_starts == []


async def test_planner_reject_escalates_to_needs_human(
    nats_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_PLAN_STRATEGY", "reject")
    monkeypatch.setenv("FAKE_PLAN_REASON_CODE", "scope_too_large")
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        task_id="triage-planner-reject-1",
        **_fakes(),
    )
    assert result.exit_code == 1
    assert result.triage_outcome == "needs_human"
    assert result.triage_reason_code == "scope_too_large"
    events = await _events(nats_url, result.task_id)
    types = [e["type"] for e in events]
    assert SUBJECTS["factory.triage.decided"] in types
    assert SUBJECTS["factory.gate.passed"] not in types
    decided = [e for e in events if e["type"] == SUBJECTS["factory.triage.decided"]][-1]
    assert decided["payload"]["outcome"] == "needs_human"
    assert decided["payload"]["reasonCode"] == "scope_too_large"
    completed = [e for e in events if e["type"] == SUBJECTS["factory.task.completed"]][-1]
    assert completed["payload"].get("awaitingHuman") is True
    assert completed["payload"].get("triageOutcome") == "needs_human"


async def test_operator_hint_wins_over_planner(
    nats_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_PLAN_STRATEGY", "docs")
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        task_id="triage-hint-wins-1",
        strategy="implement",
        **_fakes(),
    )
    assert result.exit_code == 0
    assert result.strategy_id == "implement"
    events = await _events(nats_url, result.task_id)
    types = [e["type"] for e in events]
    assert SUBJECTS["factory.triage.decided"] not in types
    tester_starts = [
        e
        for e in events
        if e["type"] == SUBJECTS["factory.agent.started"]
        and e.get("payload", {}).get("role") == "tester"
    ]
    assert tester_starts


def _green_suite(repo: Path) -> None:
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_utils.py").write_text(
        "from utils import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"
    )
    (repo / "utils.py").write_text(
        '"""Sample target module."""\n\n\n'
        "def add(a, b):\n    return a + b\n"
    )


async def test_refactor_runs_baseline_then_gate_with_lock(
    nats_url: str, tmp_path: Path
):
    repo = _copy_target(tmp_path)
    _green_suite(repo)
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=False,
        task_id="triage-refactor-1",
        strategy="refactor",
        **_fakes(),
    )
    assert result.exit_code == 0
    assert result.strategy_id == "refactor"
    assert result.gate == "passed"
    events = await _events(nats_url, result.task_id)
    types = [e["type"] for e in events]
    assert SUBJECTS["factory.gate.passed"] in types
    assert SUBJECTS["factory.run.sealed"] in types
    tester_starts = [
        e
        for e in events
        if e["type"] == SUBJECTS["factory.agent.started"]
        and e.get("payload", {}).get("role") == "tester"
    ]
    assert tester_starts == []
    lock = tmp_path / "wt" / "_meta" / "triage-refactor-1" / "baseline.lock.json"
    assert lock.is_file()
    state = tmp_path / "wt" / "_meta" / "triage-refactor-1" / "state.json"
    assert '"baselineExitCode": 0' in state.read_text()


async def test_refactor_red_baseline_rejects_before_builder(
    nats_url: str, tmp_path: Path
):
    repo = _copy_target(tmp_path)
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_utils.py").write_text(
        "from utils import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"
    )
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        task_id="triage-refactor-red-1",
        strategy="refactor",
        **_fakes(),
    )
    assert result.exit_code == 1
    assert "baseline suite is not green" in result.reason
    events = await _events(nats_url, result.task_id)
    builder_starts = [
        e
        for e in events
        if e["type"] == SUBJECTS["factory.agent.started"]
        and e.get("payload", {}).get("role") == "builder"
    ]
    assert builder_starts == []


async def test_refactor_builder_touching_tests_trips_baseline_lock(
    nats_url: str, tmp_path: Path
):
    repo = _copy_target(tmp_path)
    _green_suite(repo)
    breaker = tmp_path / "breaking_builder.py"
    breaker.write_text(
        "import argparse\n"
        "from pathlib import Path\n"
        "p = argparse.ArgumentParser()\n"
        "for flag in ('--task-id', '--worktree', '--ticket', '--nats-url', "
        "'--plan', '--max-turns', '--strategy', '--repair-reason'):\n"
        "    p.add_argument(flag, default='x')\n"
        "p.add_argument('--research', default=None)\n"
        "p.add_argument('--write-root', action='append', default=None)\n"
        "p.add_argument('--test-command', action='append', default=None)\n"
        "a = p.parse_args()\n"
        # Weaken the assertion but keep the suite green: only the baseline
        # lock can catch this, not the test run itself.
        "Path(a.worktree, 'tests', 'test_utils.py').write_text(\n"
        "    'def test_add():\\n    assert True\\n')\n"
        "print('weakened the suite')\n"
    )

    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        task_id="triage-refactor-lock-1",
        strategy="refactor",
        **_fakes(builder=str(breaker)),
    )
    assert result.exit_code == 1
    events = await _events(nats_url, result.task_id)
    rejected = [
        e for e in events if e["type"] == SUBJECTS["factory.gate.rejected"]
    ]
    assert rejected
    assert any(
        "tester lock violated" in str(e["payload"].get("reason", ""))
        for e in rejected
    ), rejected[-1]["payload"]


async def test_test_only_ends_after_tester_with_output(nats_url: str, tmp_path: Path):
    repo = _copy_target(tmp_path)
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        task_id="triage-testonly-1",
        strategy="test-only",
        **_fakes(),
    )
    assert result.exit_code == 0
    assert result.strategy_id == "test-only"
    events = await _events(nats_url, result.task_id)
    types = [e["type"] for e in events]
    assert SUBJECTS["factory.gate.passed"] not in types
    assert SUBJECTS["factory.gate.rejected"] not in types
    assert SUBJECTS["factory.run.sealed"] not in types
    builder_starts = [
        e
        for e in events
        if e["type"] == SUBJECTS["factory.agent.started"]
        and e.get("payload", {}).get("role") == "builder"
    ]
    assert builder_starts == []
    completed = [e for e in events if e["type"] == SUBJECTS["factory.task.completed"]][-1]
    artifacts = completed["payload"].get("outputArtifacts") or []
    roles = {item.get("role") for item in artifacts}
    assert "tester" in roles
    assert "plan" in roles
    assert all(item.get("sha256") for item in artifacts)


def test_apply_with_test_only_hint_is_a_usage_error(tmp_path: Path):
    repo = _copy_target(tmp_path)
    from orchestrator.target_contract import ContractError

    with pytest.raises(ContractError, match="--apply is not valid"):
        _pipeline(
            repo,
            tmp_path / "wt",
            "apply-guard-testonly-1",
            strategy="test-only",
            apply=True,
        )


async def test_planner_adopts_test_only_over_default(
    nats_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_PLAN_STRATEGY", "test-only")
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        task_id="triage-adopt-testonly-1",
        **_fakes(),
    )
    assert result.exit_code == 0
    assert result.strategy_id == "test-only"
    events = await _events(nats_url, result.task_id)
    decided = [
        e for e in events if e["type"] == SUBJECTS["factory.triage.decided"]
    ]
    assert decided
    assert decided[-1]["payload"]["source"] == "planner"
    assert decided[-1]["payload"]["strategyId"] == "test-only"


async def test_tester_rewriting_existing_tests_is_rejected(
    nats_url: str, tmp_path: Path
):
    repo = _copy_target(tmp_path)
    _green_suite(repo)
    vandal = tmp_path / "vandal_tester.py"
    vandal.write_text(
        "import argparse\n"
        "from pathlib import Path\n"
        "p = argparse.ArgumentParser()\n"
        "for flag in ('--task-id', '--worktree', '--ticket', '--nats-url', "
        "'--plan', '--max-turns', '--strategy'):\n"
        "    p.add_argument(flag, default='x')\n"
        "p.add_argument('--research', default=None)\n"
        "p.add_argument('--write-root', action='append', default=None)\n"
        "p.add_argument('--test-command', action='append', default=None)\n"
        "a = p.parse_args()\n"
        "Path(a.worktree, 'tests', 'test_utils.py').write_text('vandalised')\n"
        "Path(a.worktree, 'tests', 'test_new.py').write_text("
        "'def test_missing():\\n    assert False\\n')\n"
        "print('wrote tests')\n"
    )
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        task_id="triage-tester-guard-1",
        strategy="implement",
        **_fakes(tester=str(vandal)),
    )
    assert result.exit_code == 1
    assert "tester modified existing tests" in result.reason
    lock = tmp_path / "wt" / "_meta" / "triage-tester-guard-1" / "tester.lock.json"
    events = await _events(nats_url, result.task_id)
    builder_starts = [
        e
        for e in events
        if e["type"] == SUBJECTS["factory.agent.started"]
        and e.get("payload", {}).get("role") == "builder"
    ]
    assert builder_starts == []
    assert not lock.exists()
