"""Deterministic triage (layer 0) and autonomous classification (layer 1)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from agents.plan_schema import strategy_line, task_class_line, validate_plan
from events.schema import SUBJECTS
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
FAKE_TRIAGE = ROOT / "tests" / "fakes" / "fake_triage.py"
SAMPLE_TICKET = ROOT / "examples" / "sample_ticket.md"

# run_pipeline (orchestrator.main) still lacks triage_agent/research_mode
# passthrough; the Pipeline class accepts both. Tests that need them use
# _run_pipeline_kwargs(), which routes via Pipeline until main lands them.
_MAIN_PASSTHROUGH = {"triage_agent", "research_mode"}


def _fakes(**overrides) -> dict:
    params = dict(
        planner=str(FAKE_PLANNER),
        tester=str(FAKE_TESTER),
        builder=str(FAKE_BUILDER),
        verifier=str(FAKE_VERIFIER),
        reviewer=str(FAKE_REVIEWER),
        researcher=None,
        triage_agent=str(FAKE_TRIAGE),
        max_repairs=2,
    )
    params.update(overrides)
    return params


async def _run(nats_url: str, tmp_path: Path, task_id: str, **kwargs):
    """Run a pipeline with fake agents, tolerating main.py lag.

    triage_agent / research_mode live only on Pipeline today (parent is
    adding them to run_pipeline); they are routed through Pipeline while
    run_pipeline would reject them as unknown kwargs.
    """
    merged = {**_fakes(), **kwargs}
    extra = {k: merged.pop(k) for k in list(merged) if k in _MAIN_PASSTHROUGH}
    merged.setdefault("cleanup", True)
    merged.setdefault("max_turns", 5)
    merged.setdefault("timeout", 30)
    merged.setdefault("worktree_root", tmp_path / "wt")
    merged.setdefault("ticket", SAMPLE_TICKET)
    merged.setdefault("repo", tmp_path / "target")
    pipeline = Pipeline(
        nats_url=nats_url,
        task_id=task_id,
        **merged,
        **extra,
    )
    return await pipeline.execute()


def _copy_target(tmp_path: Path) -> Path:
    from monitor.scaffolding import write_sample_target

    dest = write_sample_target(tmp_path / "target")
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


# -- plan schema v3: task_class / architecture echo ---------------------------


def _plan_with(task_lines: str) -> str:
    return f"""# Plan

## Task type
{task_lines}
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
    ("text", "expected_class", "expected_arch"),
    [
        (
            "task_class: existing-change\narchitecture: existing-tree\n",
            "existing-change",
            "existing-tree",
        ),
        (
            "task_class: function\narchitecture: modular-monolith\n",
            "function",
            "modular-monolith",
        ),
        (
            "Task_Class: Existing-Change\nArchitecture: Existing-Tree\n",
            "existing-change",
            "existing-tree",
        ),
    ],
)
def test_task_class_line_extraction(text: str, expected_class: str, expected_arch: str):
    line = task_class_line(_plan_with(text))
    assert line.task_class == expected_class
    assert line.architecture == expected_arch
    assert validate_plan(_plan_with(text)) == []


def test_missing_task_class_line_is_a_plan_schema_error():
    text = _plan_with("function — a single helper.\n")
    errors = validate_plan(text)
    assert "missing task_class line" in errors
    assert "missing architecture line" in errors


def test_unknown_task_class_is_a_plan_schema_error():
    text = _plan_with(
        "task_class: banana-change\narchitecture: existing-tree\n"
    )
    assert "unknown task_class: banana-change" in validate_plan(text)


def test_unknown_architecture_line_is_a_plan_schema_error():
    text = _plan_with(
        "task_class: existing-change\narchitecture: banana-shape\n"
    )
    assert "unknown architecture: banana-shape" in validate_plan(text)


def test_strategy_line_stays_extracted_for_compat():
    # strategy_line remains exported for legacy callers even though the
    # planner no longer emits a strategy line (catalog v3).
    text = _plan_with("strategy: reject reason_code: scope_too_large\n")
    line = strategy_line(text)
    assert line.strategy_id == "reject"
    assert line.reason_code == "scope_too_large"
    assert line.reason_code == "scope_too_large"


# -- pipeline integration with fakes -----------------------------------------


async def _events(nats_url: str, task_id: str) -> list[dict]:
    nc, js = await connect_js(nats_url)
    try:
        return await replay_task_events(js, task_id)
    finally:
        await nc.close()


async def test_research_only_ends_after_plan_with_output_artifacts(
    nats_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_TRIAGE_WORK_INTENT", "research-only")
    monkeypatch.setenv("FAKE_TRIAGE_NEEDS_RESEARCH", "1")
    monkeypatch.setenv("FAKE_TRIAGE_RESEARCH_REASON", "open question")
    result = await _run(
        nats_url,
        tmp_path,
        "triage-research-1",
        repo=repo,
        strategy="research-only",
        **_fakes(researcher=str(FAKE_RESEARCHER)),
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
    (repo / "utils.py").write_text("def add(a, b):\n    return a + b\n")
    (repo / "tests" / "test_utils.py").write_text(
        "from utils import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"
    )
    ticket = tmp_path / "docs.md"
    ticket.write_text("Update README.md only.")
    result = await _run(
        nats_url, tmp_path, "triage-docs-1", repo=repo, ticket=ticket, strategy="docs", **_fakes(verifier="agents.verifier")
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
    result = await _run(nats_url, tmp_path, "triage-reject-1", repo=repo, **_fakes())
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
    assert created["strategyCatalogVersion"] == 3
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


async def test_needs_human_triage_ends_without_an_open_decision(
    nats_url: str, tmp_path: Path
):
    repo = tmp_path / "empty-repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    ticket = tmp_path / "go-ticket.md"
    ticket.write_text("# Space Invaders\nImplementierung mit Go + HTMX\n")
    result = await _run(
        nats_url, tmp_path, "triage-human-1", ticket=ticket, repo=repo, **_fakes()
    )
    assert result.exit_code == 1
    assert result.triage_outcome == "needs_human"
    assert result.triage_reason_code == "stack_mismatch_hint"
    events = await _events(nats_url, result.task_id)
    completed = [e for e in events if e["type"] == SUBJECTS["factory.task.completed"]][-1]
    assert completed["payload"]["awaitingHuman"] is False
    assert completed["payload"].get("triageOutcome") == "needs_human"


async def test_triage_docs_intent_runs_docs_workflow(
    nats_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo = _copy_target(tmp_path)
    # Docs also needs an already-green declared command.
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "utils.py").write_text("def add(a, b):\n    return a + b\n")
    (repo / "tests" / "test_utils.py").write_text(
        "from utils import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"
    )
    monkeypatch.setenv("FAKE_TRIAGE_WORK_INTENT", "docs")
    ticket = tmp_path / "docs.md"
    ticket.write_text("Update README.md only.")
    result = await _run(
        nats_url, tmp_path, "triage-adopt-docs-1", repo=repo, ticket=ticket, **_fakes(verifier="agents.verifier")
    )
    assert result.exit_code == 0
    assert result.strategy_id == "docs"
    events = await _events(nats_url, result.task_id)
    decided = [
        e for e in events if e["type"] == SUBJECTS["factory.triage.decided"]
    ]
    assert decided
    assert decided[-1]["payload"]["source"] == "triage-agent"
    assert decided[-1]["payload"]["strategyId"] == "docs"
    classification = decided[-1]["payload"].get("classification") or {}
    assert classification.get("workIntent") == "docs"
    tester_starts = [
        e
        for e in events
        if e["type"] == SUBJECTS["factory.agent.started"]
        and e.get("payload", {}).get("role") == "tester"
    ]
    assert tester_starts == []


async def test_triage_reject_intent_escalates_to_needs_human(
    nats_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_TRIAGE_WORK_INTENT", "reject")
    monkeypatch.setenv("FAKE_TRIAGE_REASON_CODE", "scope_too_large")
    result = await _run(
        nats_url, tmp_path, "triage-planner-reject-1", repo=repo, **_fakes()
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
    assert completed["payload"]["awaitingHuman"] is False
    assert completed["payload"].get("triageOutcome") == "needs_human"
    planner_starts = [
        e
        for e in events
        if e["type"] == SUBJECTS["factory.agent.started"]
        and e.get("payload", {}).get("role") == "planner"
    ]
    assert planner_starts == []


async def test_operator_hint_wins_workflow_but_classification_persisted(
    nats_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_TRIAGE_WORK_INTENT", "docs")
    result = await _run(
        nats_url,
        tmp_path,
        "triage-hint-wins-1",
        repo=repo,
        cleanup=False,
        strategy="implement",
        **_fakes(),
    )
    assert result.exit_code == 0
    assert result.strategy_id == "implement"
    events = await _events(nats_url, result.task_id)
    decided = [
        e for e in events if e["type"] == SUBJECTS["factory.triage.decided"]
    ]
    assert decided
    assert decided[-1]["payload"]["strategyId"] == "implement"
    state_path = tmp_path / "wt" / "_meta" / "triage-hint-wins-1" / "state.json"
    persisted = json.loads(state_path.read_text(encoding="utf-8"))
    assert persisted["strategySource"] == "operator"
    assert persisted["strategyId"] == "implement"
    assert persisted["classification"]["workIntent"] == "docs"
    # The event source mirrors the resolved strategySource: the explicit
    # operator hint won the workflow, the classification is evidence.
    assert decided[-1]["payload"]["source"] == "operator"
    classification = decided[-1]["payload"].get("classification") or {}
    assert classification.get("workIntent") == "docs"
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
    result = await _run(
        nats_url,
        tmp_path,
        "triage-refactor-1",
        repo=repo,
        cleanup=False,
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
    result = await _run(
        nats_url,
        tmp_path,
        "triage-refactor-red-1",
        repo=repo,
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
        "'--plan', '--max-turns', '--strategy', '--repair-reason', '--triage', '--effort', '--architecture'):\n"
        "    p.add_argument(flag, default='x')\n"
        "p.add_argument('--research', default=None)\n"
        "p.add_argument('--write-root', action='append', default=None)\n"
        "p.add_argument('--mutable-existing', action='append', default=None)\n"
        "p.add_argument('--test-command', action='append', default=None)\n"
        "a = p.parse_args()\n"
        # Weaken the assertion but keep the suite green: only the baseline
        # lock can catch this, not the test run itself.
        "Path(a.worktree, 'tests', 'test_utils.py').write_text(\n"
        "    'def test_add():\\n    assert True\\n')\n"
        "print('weakened the suite')\n"
    )

    result = await _run(
        nats_url,
        tmp_path,
        "triage-refactor-lock-1",
        repo=repo,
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
    result = await _run(
        nats_url,
        tmp_path,
        "triage-testonly-1",
        repo=repo,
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


async def test_triage_test_only_intent_runs_test_only_workflow(
    nats_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_TRIAGE_WORK_INTENT", "test-only")
    result = await _run(
        nats_url, tmp_path, "triage-adopt-testonly-1", repo=repo, **_fakes()
    )
    assert result.exit_code == 0
    assert result.strategy_id == "test-only"
    events = await _events(nats_url, result.task_id)
    decided = [
        e for e in events if e["type"] == SUBJECTS["factory.triage.decided"]
    ]
    assert decided
    assert decided[-1]["payload"]["source"] == "triage-agent"
    assert decided[-1]["payload"]["strategyId"] == "test-only"
    builder_starts = [
        e
        for e in events
        if e["type"] == SUBJECTS["factory.agent.started"]
        and e.get("payload", {}).get("role") == "builder"
    ]
    assert builder_starts == []


async def test_triage_low_confidence_escalates_without_planner(
    nats_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_TRIAGE_CONFIDENCE", "low")
    result = await _run(
        nats_url, tmp_path, "triage-low-conf-1", repo=repo, **_fakes()
    )
    assert result.exit_code == 1
    assert result.triage_outcome == "needs_human"
    assert result.triage_reason_code == "ambiguous_ticket"
    events = await _events(nats_url, result.task_id)
    types = [e["type"] for e in events]
    assert SUBJECTS["factory.triage.decided"] in types
    assert SUBJECTS["factory.gate.passed"] not in types
    planner_starts = [
        e
        for e in events
        if e["type"] == SUBJECTS["factory.agent.started"]
        and e.get("payload", {}).get("role") == "planner"
    ]
    assert planner_starts == []
    completed = [e for e in events if e["type"] == SUBJECTS["factory.task.completed"]][-1]
    assert completed["payload"]["awaitingHuman"] is False
    assert not result.pending and "new task ID" in result.reason


async def test_invalid_triage_record_fails_closed(
    nats_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # FAKE_TRIAGE_WORK_INTENT=bogus makes the fake emit an unknown enum;
    # the pipeline must reject the run before any planner turn.
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_TRIAGE_WORK_INTENT", "bogus")
    result = await _run(
        nats_url, tmp_path, "triage-invalid-1", repo=repo, **_fakes()
    )
    assert result.exit_code == 1
    events = await _events(nats_url, result.task_id)
    types = [e["type"] for e in events]
    assert SUBJECTS["factory.plan.published"] not in types
    assert SUBJECTS["factory.gate.passed"] not in types
    planner_starts = [
        e
        for e in events
        if e["type"] == SUBJECTS["factory.agent.started"]
        and e.get("payload", {}).get("role") == "planner"
    ]
    assert planner_starts == []
    rejected = [
        e for e in events if e["type"] == SUBJECTS["factory.gate.rejected"]
    ]
    assert rejected
    assert "triage" in str(rejected[-1]["payload"].get("reason", ""))


async def test_needs_research_runs_researcher_before_plan(
    nats_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_TRIAGE_NEEDS_RESEARCH", "1")
    monkeypatch.setenv("FAKE_TRIAGE_RESEARCH_REASON", "check existing patterns")
    result = await _run(
        nats_url,
        tmp_path,
        "triage-research-auto-1",
        repo=repo,
        research_mode="auto",
        **_fakes(researcher=str(FAKE_RESEARCHER)),
    )
    assert result.exit_code == 0
    events = await _events(nats_url, result.task_id)
    types = [e["type"] for e in events]
    assert SUBJECTS["factory.research.published"] in types
    assert types.index(SUBJECTS["factory.research.published"]) < types.index(
        SUBJECTS["factory.plan.published"]
    )


async def test_research_mode_off_suppresses_optional_research(
    nats_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_TRIAGE_NEEDS_RESEARCH", "1")
    monkeypatch.setenv("FAKE_TRIAGE_RESEARCH_REASON", "check existing patterns")
    result = await _run(
        nats_url,
        tmp_path,
        "triage-research-off-1",
        repo=repo,
        research_mode="off",
        **_fakes(researcher=str(FAKE_RESEARCHER)),
    )
    assert result.exit_code == 0
    assert result.strategy_id == "implement"
    events = await _events(nats_url, result.task_id)
    types = [e["type"] for e in events]
    assert SUBJECTS["factory.research.published"] not in types
    assert SUBJECTS["factory.plan.published"] in types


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
        "'--plan', '--max-turns', '--strategy', '--triage', '--effort', '--architecture'):\n"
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
    result = await _run(
        nats_url,
        tmp_path,
        "triage-tester-guard-1",
        repo=repo,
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


async def test_tester_writing_outside_write_roots_is_rejected(
    nats_url: str, tmp_path: Path
):
    repo = _copy_target(tmp_path)
    _green_suite(repo)
    vandal = tmp_path / "outside_tester.py"
    vandal.write_text(
        "import argparse\n"
        "from pathlib import Path\n"
        "p = argparse.ArgumentParser()\n"
        "for flag in ('--task-id', '--worktree', '--ticket', '--nats-url', "
        "'--plan', '--max-turns', '--strategy', '--triage', '--effort', '--architecture'):\n"
        "    p.add_argument(flag, default='x')\n"
        "p.add_argument('--research', default=None)\n"
        "p.add_argument('--write-root', action='append', default=None)\n"
        "p.add_argument('--test-command', action='append', default=None)\n"
        "a = p.parse_args()\n"
        "wt = Path(a.worktree)\n"
        "(wt / 'tests' / 'test_new.py').write_text("
        "'def test_missing():\\n    assert False\\n')\n"
        "(wt / 'utils.py').write_text('def add(a, b):\\n    return 0\\n')\n"
        "print('wrote tests and production')\n"
    )
    result = await _run(
        nats_url,
        tmp_path,
        "triage-tester-outside-1",
        repo=repo,
        strategy="implement",
        **_fakes(tester=str(vandal)),
    )
    assert result.exit_code == 1
    assert "tester modified files outside write_roots" in result.reason
    lock = tmp_path / "wt" / "_meta" / "triage-tester-outside-1" / "tester.lock.json"
    assert not lock.exists()


def _protocol_tester_script() -> str:
    return (
        "import argparse\n"
        "from pathlib import Path\n"
        "p = argparse.ArgumentParser()\n"
        "for flag in ('--task-id', '--worktree', '--ticket', '--nats-url', "
        "'--plan', '--max-turns', '--strategy', '--triage', '--effort', '--architecture'):\n"
        "    p.add_argument(flag, default='x')\n"
        "p.add_argument('--research', default=None)\n"
        "p.add_argument('--write-root', action='append', default=None)\n"
        "p.add_argument('--mutable-existing', action='append', default=None)\n"
        "p.add_argument('--test-command', action='append', default=None)\n"
        "a = p.parse_args()\n"
        "wt = Path(a.worktree)\n"
        "(wt / 'tests' / 'test_protocol.py').write_text(\n"
        "    'from utils import add\\n\\n\\ndef test_protocol():\\n"
        "    assert add(2, 3) == 6\\n')\n"
        "print('protocol tests written')\n"
    )


async def test_tester_rewriting_mutable_existing_passes_guard(
    nats_url: str, tmp_path: Path
):
    repo = _copy_target(tmp_path)
    _green_suite(repo)
    (repo / "factory.toml").write_text(
        f'[gate]\ncommand = ["{sys.executable}", "-m", "pytest", "-q"]\n\n[tester]\n'
        'write_roots = ["tests"]\n'
        'mutable_existing = ["tests/test_utils.py"]\n'
    )
    protocol = tmp_path / "protocol_tester.py"
    script = _protocol_tester_script()
    script = script.replace(
        "print('protocol tests written')\n",
        "(wt / 'tests' / 'test_utils.py').write_text(\n"
        "    'from utils import add\\n\\n\\ndef test_add():\\n"
        "    assert add(2, 3) == 5\\n')\n"
        "print('protocol tests written')\n",
    )
    protocol.write_text(script)
    result = await _run(
        nats_url,
        tmp_path,
        "triage-mutable-1",
        repo=repo,
        cleanup=False,
        strategy="test-only",
        **_fakes(tester=str(protocol)),
    )
    assert result.exit_code == 0
    assert "tester modified existing tests" not in (result.reason or "")
    assert result.strategy_id == "test-only"
    lock = tmp_path / "wt" / "_meta" / "triage-mutable-1" / "tester.lock.json"
    assert lock.exists()
    assert "tests/test_utils.py" in json.loads(lock.read_text(encoding="utf-8"))


async def test_tester_rewriting_unlisted_existing_test_still_rejected(
    nats_url: str, tmp_path: Path
):
    repo = _copy_target(tmp_path)
    _green_suite(repo)
    (repo / "factory.toml").write_text(
        f'[gate]\ncommand = ["{sys.executable}", "-m", "pytest", "-q"]\n\n[tester]\n'
        'write_roots = ["tests"]\n'
        'mutable_existing = ["tests/test_allowed.py"]\n'
    )
    (repo / "tests" / "test_allowed.py").write_text(
        "def test_allowed():\n    assert True\n"
    )
    vandal = tmp_path / "vandal2_tester.py"
    script = _protocol_tester_script().replace(
        "print('protocol tests written')\n",
        "(wt / 'tests' / 'test_utils.py').write_text('vandalised')\n"
        "print('protocol tests written')\n",
    )
    vandal.write_text(script)
    result = await _run(
        nats_url,
        tmp_path,
        "triage-mutable-2",
        repo=repo,
        strategy="implement",
        **_fakes(tester=str(vandal)),
    )
    assert result.exit_code == 1
    assert "tester modified existing tests" in result.reason


@pytest.mark.parametrize("mode", ["on", None])
async def test_forced_research_respects_auto_triage(nats_url, tmp_path, monkeypatch, mode):
    monkeypatch.setenv("FAKE_TRIAGE_WORK_INTENT", "test-only")
    result = await _run(
        nats_url, tmp_path, "forced-research", repo=_copy_target(tmp_path),
        strategy="auto", researcher=str(FAKE_RESEARCHER), research_mode=mode, cleanup=False,
    )
    assert result.strategy_id == "test-only"
    assert result.exit_code == 0
    events = await _events(nats_url, result.task_id)
    types = [e["type"] for e in events]
    decided = types.index("factory.triage.decided")
    starts = [(i, e["payload"]["role"]) for i, e in enumerate(events)
              if e["type"] == "factory.agent.started"]
    assert [role for i, role in starts if i > decided] == ["researcher", "planner", "tester"]
    assert not any(i < decided and role != "triage" for i, role in starts)
    assert {"tester", "tester-lock"} <= {a["role"] for a in result.output_artifacts}
    state = json.loads((tmp_path / "wt" / "_meta" / result.task_id / "state.json").read_text())
    decision = events[decided]["payload"]
    assert state["strategyId"] == decision["strategyId"] == result.strategy_id
    assert state["strategySource"] == decision["source"] == result.strategy_source
    assert state["effortClass"] == decision["classification"]["effortClass"] == result.effort_class
    assert result.classification == decision["classification"]
    assert result.architecture_shape == "existing-tree"
