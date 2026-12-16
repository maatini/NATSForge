"""Orchestrator: worktree, separate processes, gate decides the exit code."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

from events.schema import SUBJECTS
from orchestrator.main import gate_approved_hash, main
from orchestrator.nats_client import connect_js, replay_task_events
from orchestrator.pipeline import Pipeline

ROOT = Path(__file__).resolve().parents[1]
FAKE_BUILDER = ROOT / "tests" / "fakes" / "fake_builder.py"
FAKE_VERIFIER = ROOT / "tests" / "fakes" / "fake_verifier.py"
FAKE_PLANNER = ROOT / "tests" / "fakes" / "fake_planner.py"
FAKE_TESTER = ROOT / "tests" / "fakes" / "fake_tester.py"
FAKE_REVIEWER = ROOT / "tests" / "fakes" / "fake_reviewer.py"
FAKE_RESEARCHER = ROOT / "tests" / "fakes" / "fake_researcher.py"
FAKE_TRIAGE = ROOT / "tests" / "fakes" / "fake_triage.py"
SAMPLE_TICKET = ROOT / "examples" / "sample_ticket.md"


def _copy_target(tmp_path: Path) -> Path:
    from monitor.scaffolding import write_sample_target

    dest = write_sample_target(tmp_path / "target")
    leftover = dest / "tests" / "test_utils.py"
    if leftover.is_file():
        leftover.unlink()
    return dest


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


async def _run(**kwargs):
    """Run via Pipeline directly (run_pipeline lacks triage_agent passthrough)."""
    merged = {**_fakes(), **kwargs}
    merged.setdefault("ticket", SAMPLE_TICKET)
    merged.setdefault("worktree_root", Path("wt"))
    merged.setdefault("max_turns", 5)
    merged.setdefault("timeout", 30)
    merged.setdefault("cleanup", True)
    extra = {k: merged.pop(k) for k in ("triage_agent", "research_mode") if k in merged}
    pipeline = Pipeline(**merged, **extra)
    return await pipeline.execute()


def test_gate_approved_hash_reads_passed_payload():
    events = [
        {"type": SUBJECTS["factory.gate.rejected"], "payload": {"changesetHash": "nope"}},
        {"type": SUBJECTS["factory.gate.passed"], "payload": {"changesetHash": "abc"}},
    ]
    assert gate_approved_hash(events) == "abc"
    assert gate_approved_hash([]) == ""
    assert gate_approved_hash([{"type": SUBJECTS["factory.gate.passed"], "payload": {}}]) == ""


async def test_pipeline_with_real_verifier_passes(nats_url: str, tmp_path: Path):
    repo = _copy_target(tmp_path)
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        **_fakes(verifier="agents.verifier"),
    )
    assert result.exit_code == 0
    assert result.gate == "passed"
    nc, js = await connect_js(nats_url)
    try:
        events = await replay_task_events(js, result.task_id)
    finally:
        await nc.close()
    passed = [event for event in events if event["type"] == SUBJECTS["factory.gate.passed"]]
    sealed = [event for event in events if event["type"] == SUBJECTS["factory.run.sealed"]]
    assert passed
    assert passed[0]["payload"].get("changesetHash")
    assert sealed
    assert sealed[0]["payload"]["changesetHash"] == passed[0]["payload"]["changesetHash"]


async def test_pipeline_passes_when_verifier_publishes_gate_passed(nats_url: str, tmp_path: Path):
    repo = _copy_target(tmp_path)
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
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
    changeset_stages = [
        event["payload"].get("stage")
        for event in events
        if event["type"] == SUBJECTS["factory.changeset"]
    ]
    assert changeset_stages == ["tester", "builder"]
    for event in events:
        if event["type"] == SUBJECTS["factory.changeset"]:
            assert event["payload"].get("hash")
            assert event["payload"].get("files")


async def test_apply_flag_copies_gated_result_into_repo(nats_url: str, tmp_path: Path):
    repo = _copy_target(tmp_path)
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        apply=True,
        **_fakes(),
    )
    assert result.exit_code == 0
    assert result.apply_error is None
    # tests/__init__.py is part of the sample target already; the tester
    # leaves it unchanged, so it is not part of the applied changeset.
    assert set(result.applied) == {"utils.py", "tests/test_utils.py"}
    assert (repo / "utils.py").read_text() == "def add(a, b):\n    return a + b\n"
    assert (repo / "tests" / "test_utils.py").is_file()
    assert (repo / "tests" / "__init__.py").read_text() == (
        "# Sample target tests. The builder adds test_utils.py.\n"
    )
    assert not (repo / ".git").exists()
    nc, js = await connect_js(nats_url)
    try:
        events = await replay_task_events(js, result.task_id)
    finally:
        await nc.close()
    sealed = [e for e in events if e["type"] == SUBJECTS["factory.run.sealed"]]
    assert len(sealed) == 1
    assert sealed[0]["payload"].get("changesetHash")
    assert sealed[0]["payload"].get("gateEventId")
    assert sealed[0]["payload"].get("reviewEventId")
    assert sealed[0]["payload"].get("reviewVerdict") == "passed"
    assert sealed[0]["payload"]["reviewChangesetHash"] == sealed[0]["payload"]["changesetHash"]


async def test_apply_flag_skips_rejected_run(nats_url: str, tmp_path: Path, monkeypatch):
    monkeypatch.setenv("FAKE_GATE", "reject")
    repo = _copy_target(tmp_path)
    before = (repo / "utils.py").read_text()
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        apply=True,
        **_fakes(),
    )
    assert result.exit_code == 1
    assert result.applied == ()
    assert (repo / "utils.py").read_text() == before


async def test_plan_sidecar_not_in_worktree(nats_url: str, tmp_path: Path):
    repo = _copy_target(tmp_path)
    wt_root = tmp_path / "wt"
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=wt_root,
        cleanup=False,
        **_fakes(),
    )
    assert result.exit_code == 0
    plan = wt_root / "_meta" / result.task_id / "plan.md"
    assert plan.is_file()
    assert not (result.worktree / "plan.md").exists()
    lock_path = wt_root / "_meta" / result.task_id / "tester.lock.json"
    assert lock_path.is_file()
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    assert any(path.startswith("tests/") for path in lock)
    baseline_path = wt_root / "_meta" / result.task_id / "baseline.json"
    assert baseline_path.is_file()


async def test_pipeline_rejects_when_verifier_rejects(nats_url: str, tmp_path: Path, monkeypatch):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_GATE", "reject")
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        **_fakes(),
    )
    assert result.exit_code == 1
    assert result.gate == "rejected"


async def test_pipeline_strict_unavailable_is_exit_1(
    nats_url: str, tmp_path: Path, monkeypatch
):
    monkeypatch.setenv("FAKE_REVIEW", "unavailable")
    repo = _copy_target(tmp_path)
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        **_fakes(),
    )
    assert result.exit_code == 1
    assert result.gate == "passed"
    assert result.review == "unavailable"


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
        "p.add_argument('--write-root', action='append', default=None)\n"
        "p.add_argument('--triage', default=None)\n"
        "p.add_argument('--effort', default=None)\n"
        "p.add_argument('--architecture', default=None)\n"
        "p.add_argument('--strategy', default='implement')\n"
        "p.parse_args()\n"
        "time.sleep(60)\n"
    )
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        timeout=1,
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


async def test_builder_crash_does_not_pass_even_if_tests_green(nats_url: str, tmp_path: Path):
    repo = _copy_target(tmp_path)
    crash = tmp_path / "crash_builder.py"
    crash.write_text(
        "import argparse, sys\n"
        "from pathlib import Path\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('--task-id', required=True)\n"
        "p.add_argument('--worktree', required=True)\n"
        "p.add_argument('--ticket', required=True)\n"
        "p.add_argument('--nats-url', required=True)\n"
        "p.add_argument('--max-turns', type=int, default=20)\n"
        "p.add_argument('--plan', required=True)\n"
        "p.add_argument('--research', default=None)\n"
        "p.add_argument('--repair-reason', default=None)\n"
        "p.add_argument('--write-root', action='append', default=None)\n"
        "args = p.parse_args()\n"
        "Path(args.worktree, 'utils.py').write_text('def add(a, b):\\n    return a + b\\n')\n"
        "sys.exit(1)\n"
    )
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        **_fakes(builder=str(crash), max_repairs=0),
    )
    assert result.exit_code == 1
    assert result.gate == "rejected"
    assert "builder" in result.reason.lower()


async def _events(nats_url: str, task_id: str) -> list[dict]:
    nc, js = await connect_js(nats_url)
    try:
        return await replay_task_events(js, task_id)
    finally:
        await nc.close()


async def test_repair_reruns_builder_then_passes(nats_url: str, tmp_path: Path, monkeypatch):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_BUILDER_SKIP", "1")
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        **_fakes(),
    )
    assert result.exit_code == 0
    assert result.repairs == 1
    assert "resolved after repair" in result.handoff
    assert "failed tests" in result.handoff
    events = await _events(nats_url, result.task_id)
    types = [e["type"] for e in events]
    assert types.count(SUBJECTS["factory.repair.started"]) == 1


async def test_repair_does_not_reinvoke_tester(nats_url: str, tmp_path: Path, monkeypatch):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_BUILDER_SKIP", "1")
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        **_fakes(),
    )
    events = await _events(nats_url, result.task_id)
    tester_starts = [
        e
        for e in events
        if e["type"] == SUBJECTS["factory.agent.started"] and e.get("payload", {}).get("role") == "tester"
    ]
    assert len(tester_starts) == 1


async def test_reviewer_needs_human_seals_without_applying(
    nats_url: str, tmp_path: Path, monkeypatch
):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_REVIEW", "needs_human")
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        cleanup=False,
        apply=True,
        **_fakes(),
    )
    assert result.exit_code == 1
    assert result.review == "needs_human"
    assert result.applied == ()
    events = await _events(nats_url, result.task_id)
    types = [e["type"] for e in events]
    assert SUBJECTS["factory.review.needs_human"] in types
    sealed = [e for e in events if e["type"] == SUBJECTS["factory.run.sealed"]]
    assert len(sealed) == 1
    assert sealed[0]["payload"]["reviewVerdict"] == "needs_human"
    assert sealed[0]["payload"]["awaitingHuman"] is True
    review_event = next(
        e for e in events if e["type"] == SUBJECTS["factory.review.needs_human"]
    )
    assert sealed[0]["payload"]["reviewChangesetHash"] == review_event["payload"]["changesetHash"]
    receipt = json.loads(
        (tmp_path / "wt" / "_meta" / result.task_id / "receipt.json").read_text()
    )
    assert receipt["reviewVerdict"] == "needs_human"
    assert receipt["reviewEventId"] == review_event["eventId"]
    assert receipt["reviewChangesetHash"] == review_event["payload"]["changesetHash"]
    assert receipt["reviewChangesetHash"] == receipt["changesetHash"]
    # The sealed change is waiting for a human, not copied into the repo.
    assert "def add(a, b):" not in (repo / "utils.py").read_text()


async def test_reviewer_reject_skips_repair(nats_url: str, tmp_path: Path, monkeypatch):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_REVIEW", "reject")
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        **_fakes(),
    )
    assert result.exit_code == 1
    events = await _events(nats_url, result.task_id)
    types = [e["type"] for e in events]
    assert SUBJECTS["factory.repair.started"] not in types
    assert SUBJECTS["factory.review.rejected"] in types


async def test_researcher_publishes_before_plan(
    nats_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_TRIAGE_NEEDS_RESEARCH", "1")
    monkeypatch.setenv("FAKE_TRIAGE_RESEARCH_REASON", "check patterns")
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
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
        "p.add_argument('--triage', default=None)\n"
        "p.add_argument('--effort', default=None)\n"
        "p.parse_args()\n"
        "sys.exit(1)\n"
    )
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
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


async def test_thin_plan_skips_tester(nats_url: str, tmp_path: Path):
    repo = _copy_target(tmp_path)
    thin = tmp_path / "thin_planner.py"
    thin.write_text(
        "import argparse, asyncio, os, sys\n"
        "from pathlib import Path\n"
        "ROOT = Path(r'''" + str(ROOT) + "''')\n"
        "sys.path.insert(0, str(ROOT))\n"
        "from events.schema import AGENT_PLANNER, SUBJECTS, make_event, plan_publication\n"
        "from orchestrator.nats_client import connect_js, publish_event\n"
        "\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('--task-id', required=True)\n"
        "p.add_argument('--worktree', required=True)\n"
        "p.add_argument('--ticket', required=True)\n"
        "p.add_argument('--nats-url', required=True)\n"
        "p.add_argument('--max-turns', type=int, default=20)\n"
        "p.add_argument('--output', required=True)\n"
        "p.add_argument('--research', default=None)\n"
        "p.add_argument('--triage', default=None)\n"
        "p.add_argument('--effort', default=None)\n"
        "p.add_argument('--planner-retries', type=int, default=1)\n"
        "args = p.parse_args()\n"
        "\n"
        "async def go():\n"
        "    nc, js = await connect_js(args.nats_url)\n"
        "    try:\n"
        "        await publish_event(js, make_event(args.task_id, AGENT_PLANNER, SUBJECTS['factory.agent.started'], {'role': 'planner', 'pid': os.getpid()}))\n"
        "        path = Path(args.output)\n"
        "        path.parent.mkdir(parents=True, exist_ok=True)\n"
        "        path.write_text('# Plan\\n\\nImplement the ticket.\\n')\n"
        "        await publish_event(js, make_event(args.task_id, AGENT_PLANNER, SUBJECTS['factory.plan.published'], plan_publication(str(path), path.read_text())))\n"
        "        await publish_event(js, make_event(args.task_id, AGENT_PLANNER, SUBJECTS['factory.agent.finished'], {'role': 'planner', 'status': 'ok'}))\n"
        "        return 0\n"
        "    finally:\n"
        "        await nc.close()\n"
        "\n"
        "raise SystemExit(asyncio.run(go()))\n"
    )
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        **_fakes(planner=str(thin)),
    )
    assert result.exit_code == 1
    events = await _events(nats_url, result.task_id)
    tester_starts = [
        e
        for e in events
        if e["type"] == SUBJECTS["factory.agent.started"] and e.get("payload", {}).get("role") == "tester"
    ]
    assert tester_starts == []
    rejected = [e for e in events if e["type"] == SUBJECTS["factory.gate.rejected"]]
    assert rejected
    assert "invalid plan schema" in (rejected[-1].get("payload") or {}).get("reason", "")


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
        "p.add_argument('--test-command', action='append', default=None)\n"
        "p.add_argument('--strategy', default='implement')\n"
        "p.add_argument('--triage', default=None)\n"
        "p.add_argument('--effort', default=None)\n"
        "p.add_argument('--architecture', default=None)\n"
        "args = p.parse_args()\n"
        "\n"
        "async def go():\n"
        "    nc, js = await connect_js(args.nats_url)\n"
        "    wt = Path(args.worktree)\n"
        "    tests = wt / 'tests'\n"
        "    tests.mkdir(exist_ok=True)\n"
        "    (tests / 'test_ok.py').write_text('def test_ok():\\n    assert True\\n')\n"
        "    await publish_event(js, make_event(args.task_id, AGENT_TESTER, SUBJECTS['factory.agent.started'], {'role': 'tester'}))\n"
        "    await publish_event(js, make_event(args.task_id, AGENT_TESTER, SUBJECTS['factory.agent.finished'], {'role': 'tester', 'status': 'ok'}))\n"
        "    await nc.close()\n"
        "asyncio.run(go())\n"
    )
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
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
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        **_fakes(),
    )
    events = await _events(nats_url, result.task_id)
    created = next(e for e in events if e["type"] == SUBJECTS["factory.task.created"])
    payload = created["payload"]
    assert payload["testCommand"][1:] == ["-m", "pytest", "-q"]
    assert payload["greenExitCodes"] == [0]
    assert payload["testerRedExitCodes"] == [0, 5]
    assert payload["testerWriteRoots"] == ["tests"]


async def test_custom_command_exit_1_does_not_red_reject(nats_url: str, tmp_path: Path):
    repo = _copy_target(tmp_path)
    (repo / "fail.py").write_text("import sys; raise SystemExit(1)\n")
    command = json.dumps([sys.executable, "fail.py"])
    (repo / "factory.toml").write_text(
        f"[gate]\ncommand = {command}\ngreen_exit_codes = [0]\n\n"
        '[tester]\nwrite_roots = ["tests"]\n'
    )
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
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
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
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


async def test_invalid_factory_toml_is_triage_reject_with_evidence(tmp_path: Path, nats_url: str):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.toml").write_text("[[[")
    (tmp_path / "ticket.md").write_text("# t\n")
    result = await _run(
        ticket=tmp_path / "ticket.md",
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        max_turns=1,
        timeout=5,
        **_fakes(),
    )
    assert result.exit_code == 1
    assert result.strategy_id == "reject"
    assert result.triage_outcome == "reject"
    assert result.triage_reason_code == "invalid_contract"
    assert "invalid factory.toml" in result.reason
    events = await _events(nats_url, result.task_id)
    types = [event["type"] for event in events]
    assert types == [
        SUBJECTS["factory.task.created"],
        SUBJECTS["factory.triage.rejected"],
        SUBJECTS["factory.task.completed"],
    ]


def test_main_maps_contract_error_to_exit_2(tmp_path: Path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.toml").write_text("[[[")
    ticket = tmp_path / "ticket.md"
    ticket.write_text("# t\n")
    monkeypatch.setattr(
        sys,
        "argv",
        ["orchestrator", "--ticket", str(ticket), "--repo", str(repo), "--apply"],
    )
    with pytest.raises(SystemExit) as excinfo:
        main()
    assert excinfo.value.code == 2
    assert "--apply" in capsys.readouterr().err


async def test_pipeline_publishes_hashed_output_artifacts(nats_url: str, tmp_path: Path):
    repo = _copy_target(tmp_path)
    worktree_root = tmp_path / "wt"
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=worktree_root,
        cleanup=False,
        task_id="ui-task-1",
        **_fakes(),
    )
    assert result.task_id == "ui-task-1"
    assert result.exit_code == 0
    nc, js = await connect_js(nats_url)
    try:
        events = await replay_task_events(js, result.task_id)
    finally:
        await nc.close()
    outputs = [e for e in events if e["type"] == SUBJECTS["factory.output.published"]]
    roles = {e["payload"]["role"] for e in outputs}
    assert {"planner", "tester", "builder", "gate", "reviewer"} <= roles

    outputs_dir = (worktree_root / "_meta" / result.task_id / "outputs").resolve()
    for event in outputs:
        payload = event["payload"]
        path = Path(payload["path"]).resolve()
        assert path.is_file()
        assert path.parent == outputs_dir
        data = path.read_bytes()
        assert hashlib.sha256(data).hexdigest() == payload["sha256"]
        assert payload["truncated"] is False
        assert payload["chars"] >= len(data.decode("utf-8", errors="replace"))

    gate = [e for e in outputs if e["payload"]["role"] == "gate"][0]
    assert gate["payload"]["kind"] == "tests"
    assert gate["payload"]["chars"] > 0
    assert gate["payload"]["exitCode"] is not None


def test_parse_args_defaults_to_targets_target():
    from orchestrator.main import parse_args

    args = parse_args(["--ticket", "t.md"])
    assert Path(args.repo) == ROOT / "targets" / "target"


def test_main_exits_when_repo_missing(tmp_path: Path, monkeypatch, capsys):
    from orchestrator.main import main

    missing = tmp_path / "missing"
    monkeypatch.setattr(
        sys,
        "argv",
        ["orchestrator.main", "--ticket", str(SAMPLE_TICKET), "--repo", str(missing)],
    )
    monkeypatch.setattr("orchestrator.main._install_termination_handler", lambda: None)
    with pytest.raises(SystemExit) as result:
        main()
    assert result.value.code == 2
    error = capsys.readouterr().err
    assert f"repository does not exist: {missing}." in error
    assert "New project" in error
    assert "mise run seed" in error
    assert not missing.exists()


def test_parse_args_reads_manual_repair_flags():
    from orchestrator.main import parse_args

    args = parse_args(["--ticket", "t.md", "--repair-reason", "why", "--repair-of", "abc"])
    assert args.repair_reason == "why"
    assert args.repair_of == "abc"
    defaults = parse_args(["--ticket", "t.md"])
    assert defaults.repair_reason is None
    assert defaults.repair_of is None


async def test_manual_repair_seeds_builder_and_records_reason(nats_url: str, tmp_path: Path):
    repo = _copy_target(tmp_path)
    reason = "gate rejected: add() is missing"
    result = await _run(
        repo=repo,
        nats_url=nats_url,
        worktree_root=tmp_path / "wt",
        repair_reason=reason,
        repair_of="source-task",
        **_fakes(),
    )
    assert result.exit_code == 0
    assert result.repairs == 0
    events = await _events(nats_url, result.task_id)
    types = [event["type"] for event in events]
    assert types.count(SUBJECTS["factory.repair.started"]) == 1

    created = next(event for event in events if event["type"] == SUBJECTS["factory.task.created"])
    assert created["payload"]["repairOf"] == "source-task"
    repair = next(
        event for event in events if event["type"] == SUBJECTS["factory.repair.started"]
    )
    assert repair["payload"]["manual"] is True
    assert repair["payload"]["reason"] == reason
    assert repair["payload"]["repairOf"] == "source-task"

    repair_index = types.index(SUBJECTS["factory.repair.started"])
    builder_started = next(
        event
        for event in events
        if event["type"] == SUBJECTS["factory.agent.started"]
        and (event.get("payload") or {}).get("role") == "builder"
    )
    builder_index = next(
        index
        for index, event in enumerate(events)
        if event["type"] == SUBJECTS["factory.agent.started"]
        and (event.get("payload") or {}).get("role") == "builder"
    )
    assert repair_index < builder_index
    # The manual reason must actually reach the builder argv, not just the log.
    assert builder_started["payload"]["repairReason"] == reason


def test_readme_fake_run(nats_url, tmp_path, monkeypatch, capsys):
    """The documented demo must select all the offline agents explicitly."""
    import shlex

    from orchestrator.main import parse_args

    readme = (ROOT / 'README.md').read_text(encoding='utf-8')
    example = readme.split('### 3. Testlauf ohne KI', 1)[1].split('```bash', 1)[1].split('```')[0]
    command = shlex.split(example.replace('\\\n', ' '))
    assert command[:3] == ['python', '-m', 'orchestrator.main']
    args = parse_args(command[3:])
    for role in ('triage', 'planner', 'tester', 'builder', 'verifier', 'reviewer'):
        assert getattr(args, role) == f'tests/fakes/fake_{role}.py'
    assert args.repo == 'targets/target' and args.ticket == 'examples/sample_ticket.md'
    command[command.index('--repo') + 1] = str(_copy_target(tmp_path))
    command.extend(['--worktree-root', str(tmp_path / 'wt'), '--nats-url', nats_url])
    monkeypatch.setattr(sys, 'argv', command[2:])
    monkeypatch.setattr('orchestrator.main._install_termination_handler', lambda: None)
    with pytest.raises(SystemExit) as result:
        main()
    assert result.value.code == 0
    assert 'Merge allowed: yes' in capsys.readouterr().out


@pytest.mark.parametrize("strategy,roles", [
    ("research-only", ("research", "plan")), ("test-only", ("tester", "tester-lock")),
])
def test_output_cli_requires_deliverables_and_never_advertises_apply(tmp_path, capsys, strategy, roles):
    from orchestrator.main import _print_result

    p = Pipeline(repo=_copy_target(tmp_path), ticket=SAMPLE_TICKET, strategy=strategy)
    p.state.strategy_id = strategy
    p.state.stage = "done"
    p.state.output_artifacts = tuple(
        {"role": role, "path": role, "sha256": "a" * 64} for role in roles
    )
    result = p._result()
    _print_result(result, p.repo)
    output = capsys.readouterr().out
    assert result.exit_code == 0
    assert "Merge allowed: no" in output and "orchestrator.apply" not in output
    p.state.output_artifacts = p.state.output_artifacts[:1]
    result = p._result()
    assert result.exit_code == 1
    assert "artifact" in result.reason
