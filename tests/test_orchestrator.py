"""Orchestrator: worktree, separate processes, gate decides the exit code."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from events.schema import SUBJECTS
from orchestrator.main import main, run_pipeline
from orchestrator.nats_client import connect_js, replay_task_events
from orchestrator.target_contract import ContractError


ROOT = Path(__file__).resolve().parents[1]
FAKE_BUILDER = ROOT / "tests" / "fakes" / "fake_builder.py"
FAKE_VERIFIER = ROOT / "tests" / "fakes" / "fake_verifier.py"
FAKE_PLANNER = ROOT / "tests" / "fakes" / "fake_planner.py"
FAKE_TESTER = ROOT / "tests" / "fakes" / "fake_tester.py"
FAKE_REVIEWER = ROOT / "tests" / "fakes" / "fake_reviewer.py"
FAKE_RESEARCHER = ROOT / "tests" / "fakes" / "fake_researcher.py"
SAMPLE_TICKET = ROOT / "examples" / "sample_ticket.md"
SAMPLE_TARGET = ROOT / "examples" / "target"


def _copy_target(tmp_path: Path) -> Path:
    dest = tmp_path / "target"
    shutil.copytree(SAMPLE_TARGET, dest)
    return dest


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
        **_fakes(),
    )
    assert result.exit_code == 0
    assert result.gate == "passed"
    assert result.review == "passed"
    assert result.repairs == 0
    nc, js = await connect_js(nats_url)
    try:
        events = await replay_task_events(js, result.task_id)
    finally:
        await nc.close()
    types = [e["type"] for e in events]
    assert SUBJECTS["factory.task.created"] in types
    assert SUBJECTS["factory.research.published"] not in types
    assert types[-1] == SUBJECTS["factory.task.completed"]
    plan_i = types.index(SUBJECTS["factory.plan.published"])
    tester_i = next(
        i
        for i, event in enumerate(events)
        if event["type"] == SUBJECTS["factory.file.changed"] and event["agentId"] == "tester"
    )
    builder_i = next(
        i
        for i, event in enumerate(events)
        if event["type"] == SUBJECTS["factory.file.changed"] and event["agentId"] == "builder"
    )
    gate_i = types.index(SUBJECTS["factory.gate.passed"])
    review_i = types.index(SUBJECTS["factory.review.passed"])
    assert plan_i < tester_i < builder_i < gate_i < review_i


async def test_apply_flag_copies_gated_result_into_repo(nats_url: str, tmp_path: Path):
    repo = _copy_target(tmp_path)
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        apply=True,
        **_fakes(),
    )
    assert result.exit_code == 0
    assert result.apply_error is None
    assert set(result.applied) == {"utils.py", "tests/test_utils.py", "tests/__init__.py"}
    assert (repo / "utils.py").read_text() == "def add(a, b):\n    return a + b\n"
    assert (repo / "tests" / "test_utils.py").is_file()
    assert (repo / "tests" / "__init__.py").read_text() == ""
    assert not (repo / ".git").exists()


async def test_apply_flag_skips_rejected_run(nats_url: str, tmp_path: Path, monkeypatch):
    monkeypatch.setenv("FAKE_GATE", "reject")
    repo = _copy_target(tmp_path)
    before = (repo / "utils.py").read_text()
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        apply=True,
        **_fakes(),
    )
    assert result.exit_code == 1
    assert result.applied == ()
    assert (repo / "utils.py").read_text() == before


async def test_plan_sidecar_not_in_worktree(nats_url: str, tmp_path: Path):
    repo = _copy_target(tmp_path)
    wt_root = tmp_path / "wt"
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=wt_root,
        max_turns=5,
        timeout=30,
        cleanup=False,
        **_fakes(),
    )
    assert result.exit_code == 0
    plan = wt_root / "_meta" / result.task_id / "plan.md"
    assert plan.is_file()
    assert not (result.worktree / "plan.md").exists()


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
        **_fakes(),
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
        "p.add_argument('--plan', required=True)\n"
        "p.add_argument('--research', default=None)\n"
        "p.add_argument('--repair-reason', default=None)\n"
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
        **_fakes(builder=str(hang), max_repairs=0),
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


async def _events(nats_url: str, task_id: str) -> list[dict]:
    nc, js = await connect_js(nats_url)
    try:
        return await replay_task_events(js, task_id)
    finally:
        await nc.close()


async def test_repair_reruns_builder_then_passes(nats_url: str, tmp_path: Path, monkeypatch):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_BUILDER_SKIP", "1")
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        **_fakes(),
    )
    assert result.exit_code == 0
    assert result.repairs == 1
    events = await _events(nats_url, result.task_id)
    types = [e["type"] for e in events]
    assert types.count(SUBJECTS["factory.repair.started"]) == 1


async def test_repair_does_not_reinvoke_tester(nats_url: str, tmp_path: Path, monkeypatch):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_BUILDER_SKIP", "1")
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        **_fakes(),
    )
    events = await _events(nats_url, result.task_id)
    tester_starts = [
        e
        for e in events
        if e["type"] == SUBJECTS["factory.agent.started"] and e.get("payload", {}).get("role") == "tester"
    ]
    assert len(tester_starts) == 1


async def test_reviewer_reject_skips_repair(nats_url: str, tmp_path: Path, monkeypatch):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_REVIEW", "reject")
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        **_fakes(),
    )
    assert result.exit_code == 1
    events = await _events(nats_url, result.task_id)
    types = [e["type"] for e in events]
    assert SUBJECTS["factory.repair.started"] not in types
    assert SUBJECTS["factory.review.rejected"] in types


async def test_researcher_publishes_before_plan(nats_url: str, tmp_path: Path):
    repo = _copy_target(tmp_path)
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        **_fakes(researcher=str(FAKE_RESEARCHER)),
    )
    assert result.exit_code == 0
    events = await _events(nats_url, result.task_id)
    types = [e["type"] for e in events]
    assert types.index(SUBJECTS["factory.research.published"]) < types.index(
        SUBJECTS["factory.plan.published"]
    )


async def test_planner_crash_skips_tester(nats_url: str, tmp_path: Path):
    repo = _copy_target(tmp_path)
    crash = tmp_path / "crash_planner.py"
    crash.write_text(
        "import argparse, sys\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('--task-id', required=True)\n"
        "p.add_argument('--worktree', required=True)\n"
        "p.add_argument('--ticket', required=True)\n"
        "p.add_argument('--nats-url', required=True)\n"
        "p.add_argument('--max-turns', type=int, default=20)\n"
        "p.add_argument('--output', required=True)\n"
        "p.add_argument('--research', default=None)\n"
        "p.parse_args()\n"
        "sys.exit(1)\n"
    )
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        **_fakes(planner=str(crash)),
    )
    assert result.exit_code == 1
    events = await _events(nats_url, result.task_id)
    tester_starts = [
        e
        for e in events
        if e["type"] == SUBJECTS["factory.agent.started"] and e.get("payload", {}).get("role") == "tester"
    ]
    assert tester_starts == []


async def test_green_tester_skips_builder(nats_url: str, tmp_path: Path):
    repo = _copy_target(tmp_path)
    green = tmp_path / "green_tester.py"
    green.write_text(
        "import argparse, asyncio, os, sys\n"
        "from pathlib import Path\n"
        "ROOT = Path(r'''" + str(ROOT) + "''')\n"
        "sys.path.insert(0, str(ROOT))\n"
        "from events.schema import AGENT_TESTER, SUBJECTS, make_event\n"
        "from orchestrator.nats_client import connect_js, publish_event\n"
        "\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('--task-id', required=True)\n"
        "p.add_argument('--worktree', required=True)\n"
        "p.add_argument('--ticket', required=True)\n"
        "p.add_argument('--nats-url', required=True)\n"
        "p.add_argument('--max-turns', type=int, default=20)\n"
        "p.add_argument('--plan', required=True)\n"
        "p.add_argument('--research', default=None)\n"
        "p.add_argument('--write-root', action='append')\n"
        "args = p.parse_args()\n"
        "\n"
        "async def go():\n"
        "    nc, js = await connect_js(args.nats_url)\n"
        "    wt = Path(args.worktree)\n"
        "    tests = wt / 'tests'\n"
        "    tests.mkdir(exist_ok=True)\n"
        "    (tests / '__init__.py').write_text('')\n"
        "    (tests / 'test_ok.py').write_text('def test_ok():\\n    assert True\\n')\n"
        "    await publish_event(js, make_event(args.task_id, AGENT_TESTER, SUBJECTS['factory.agent.started'], {'role': 'tester'}))\n"
        "    await publish_event(js, make_event(args.task_id, AGENT_TESTER, SUBJECTS['factory.agent.finished'], {'role': 'tester', 'status': 'ok'}))\n"
        "    await nc.close()\n"
        "asyncio.run(go())\n"
    )
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        **_fakes(tester=str(green)),
    )
    assert result.exit_code == 1
    assert "failing tests" in result.reason
    events = await _events(nats_url, result.task_id)
    builder_starts = [
        e
        for e in events
        if e["type"] == SUBJECTS["factory.agent.started"] and e.get("payload", {}).get("role") == "builder"
    ]
    assert builder_starts == []


async def test_task_created_payload_includes_contract(nats_url: str, tmp_path: Path):
    repo = _copy_target(tmp_path)
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        **_fakes(),
    )
    events = await _events(nats_url, result.task_id)
    created = next(e for e in events if e["type"] == SUBJECTS["factory.task.created"])
    payload = created["payload"]
    assert payload["testCommand"][1:] == ["-m", "pytest", "-q"]
    assert payload["greenExitCodes"] == [0, 5]
    assert payload["testerWriteRoots"] == ["tests"]


async def test_custom_command_exit_1_does_not_red_reject(nats_url: str, tmp_path: Path):
    repo = _copy_target(tmp_path)
    (repo / "fail.py").write_text("import sys; raise SystemExit(1)\n")
    command = json.dumps([sys.executable, "fail.py"])
    (repo / "factory.toml").write_text(
        f"[gate]\ncommand = {command}\ngreen_exit_codes = [0]\n\n"
        '[tester]\nwrite_roots = ["tests"]\n'
    )
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        **_fakes(),
    )
    assert result.exit_code == 1
    assert "failing tests" not in result.reason


async def test_custom_command_exit_0_is_tester_red(nats_url: str, tmp_path: Path):
    repo = _copy_target(tmp_path)
    command = json.dumps([sys.executable, "-c", "raise SystemExit(0)"])
    (repo / "factory.toml").write_text(
        f"[gate]\ncommand = {command}\ngreen_exit_codes = [0]\n\n"
        '[tester]\nwrite_roots = ["tests"]\n'
    )
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=30,
        cleanup=True,
        **_fakes(),
    )
    assert result.exit_code == 1
    assert "failing tests" in result.reason
    events = await _events(nats_url, result.task_id)
    builder_starts = [
        e
        for e in events
        if e["type"] == SUBJECTS["factory.agent.started"] and e.get("payload", {}).get("role") == "builder"
    ]
    assert builder_starts == []


async def test_invalid_factory_toml_raises_before_nats(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.toml").write_text("[[[")
    (tmp_path / "ticket.md").write_text("# t\n")
    with pytest.raises(ContractError, match="invalid factory.toml"):
        await run_pipeline(
            ticket=tmp_path / "ticket.md",
            repo=repo,
            nats_url="nats://127.0.0.1:1",
            worktree_root=tmp_path / "wt",
            max_turns=1,
            timeout=5,
            cleanup=True,
            **_fakes(),
        )
    assert not (tmp_path / "wt").exists() or not any((tmp_path / "wt").rglob("*"))


def test_main_maps_contract_error_to_exit_2(tmp_path: Path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.toml").write_text("[[[")
    ticket = tmp_path / "ticket.md"
    ticket.write_text("# t\n")
    monkeypatch.setattr(
        sys,
        "argv",
        ["orchestrator", "--ticket", str(ticket), "--repo", str(repo)],
    )
    with pytest.raises(SystemExit) as excinfo:
        main()
    assert excinfo.value.code == 2
    assert "invalid factory.toml" in capsys.readouterr().err
