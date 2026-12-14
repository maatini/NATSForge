"""Strategy triage projection: flow, status, stepper, dashboard, start."""

from __future__ import annotations

import pytest

from events.schema import (
    AGENT_ORCHESTRATOR,
    AGENT_PLANNER,
    AGENT_RESEARCHER,
    SUBJECTS,
    make_event,
)
from monitor.dashboard import failure_label, task_status
from monitor.flow import build_flow
from monitor.render import flow_view, render_event
from monitor.status import summarize

TID = "task-a"


def _created(strategy_id: str | None = None, **extra: object):
    payload: dict[str, object] = {"ticketPath": "/work/t.md"}
    if strategy_id is not None:
        payload["strategyId"] = strategy_id
        payload["strategyCatalogVersion"] = 1
        payload.setdefault("strategyHint", "auto")
    payload.update(extra)
    return make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], payload)


def _event(agent: str, type_: str, payload: dict | None = None):
    return make_event(TID, agent, SUBJECTS[type_], payload or {})


def _labels(flow) -> list[str]:
    return [step["label"] for step in flow_view(flow)["stepper"]]


def _artifacts(strategy: str) -> list[dict]:
    roles = ("research", "plan") if strategy == "research-only" else ("plan", "tester", "tester-lock")
    return [{"role": role, "path": f"/work/{role}", "sha256": "a" * 64} for role in roles]


@pytest.mark.parametrize("strategy,role", [("research-only", "planner"), ("test-only", "tester")])
@pytest.mark.parametrize(
    "case,expected,tone",
    [
        ("run", "done", "ok"),
        ("legacy", "done", "ok"),
        ("no-artifacts", "failed", "fail"),
        ("partial", "failed", "fail"),
        ("crash", "failed", "fail"),
        ("error", "failed", "fail"),
        ("rejected", "failed", "fail"),
        ("cancelled", "cancelled", "fail"),
    ],
)
def test_output_evidence_in_list_and_detail(strategy, role, case, expected, tone):
    events = [_created(strategy)]
    if case not in {"legacy", "no-artifacts"}:
        events.append(_event(AGENT_ORCHESTRATOR, "factory.triage.decided",
                             {"strategyId": strategy, "outcome": "run", "reason": "selected"}))
    events.append(_event(role, "factory.agent.started", {"role": role}))
    if case != "cancelled":
        events.append(_event(role, "factory.agent.finished",
                             {"role": role, "status": "crash" if case == "crash" else "ok"}))
        payload = {"strategyId": strategy, "gate": "rejected", "review": "missing"}
        if case != "no-artifacts":
            artifacts = _artifacts(strategy)
            payload["outputArtifacts"] = artifacts[:-1] if case == "partial" else artifacts
        if case == "error":
            payload["reason"] = "test command timed out"
        if case == "rejected":
            events.append(_event(AGENT_ORCHESTRATOR, "factory.gate.rejected",
                                 {"reason": "tester did not leave failing tests"}))
        events.append(_event(AGENT_ORCHESTRATOR, "factory.task.completed", payload))
    else:
        events.append(_event(AGENT_ORCHESTRATOR, "factory.task.cancelled", {"reason": "stopped"}))
    summary = summarize(TID, events)
    view = flow_view(build_flow(events))
    assert task_status(summary) == expected
    assert summary.output_terminal is (expected == "done")
    assert summary.merge_allowed == view["outcome"]["merge_allowed"] is False
    assert summary.progress["tone"] == view["progress"]["tone"] == view["outcome"]["tone"] == tone
    assert all(step["label"] != "Apply" for step in view["stepper"])
    if case == "error":
        assert payload["reason"] in view["outcome"]["reason_detail"]


# -- RunContext / build_flow ------------------------------------------------


def test_legacy_events_project_as_implement():
    flow = build_flow([_created()])
    assert flow.context.strategy_id == "implement"
    assert flow.context.strategy_hint is None
    assert flow.context.triage_outcome is None
    assert flow.context.triage_reason_code is None
    assert flow.outcome.strategy_id is None


def test_run_context_reads_strategy_from_task_created():
    flow = build_flow(
        [
            _created(
                "research-only",
                strategyHint="implement",
                triageOutcome="run",
                triageReasonCode=None,
            )
        ]
    )
    assert flow.context.strategy_id == "research-only"
    assert flow.context.strategy_hint == "implement"
    assert flow.context.triage_outcome == "run"


def test_reject_chain_fills_context_and_outcome():
    events = [
        _created("reject", triageOutcome="reject", triageReasonCode="missing_contract"),
        _event(
            AGENT_ORCHESTRATOR,
            "factory.triage.rejected",
            {
                "reasonCode": "missing_contract",
                "reason": "non-Python stack without factory.toml",
                "strategyId": "reject",
                "strategyCatalogVersion": 1,
            },
        ),
        _event(
            AGENT_ORCHESTRATOR,
            "factory.task.completed",
            {
                "gate": "rejected",
                "review": "missing",
                "strategyId": "reject",
                "triageOutcome": "reject",
                "reasonCode": "missing_contract",
            },
        ),
    ]
    flow = build_flow(events)
    assert flow.context.strategy_id == "reject"
    assert flow.context.triage_outcome == "reject"
    assert flow.context.triage_reason_code == "missing_contract"
    assert flow.outcome.strategy_id == "reject"
    assert flow.outcome.triage_outcome == "reject"
    assert flow.outcome.triage_reason_code == "missing_contract"
    triage_runs = [run for run in flow.runs if run.role == "triage"]
    assert len(triage_runs) == 1
    assert triage_runs[0].status == "rejected"


def test_planner_needs_human_decision_makes_triage_run():
    events = [
        _created("implement"),
        _event(AGENT_PLANNER, "factory.agent.started", {"role": "planner"}),
        _event(AGENT_PLANNER, "factory.agent.finished", {"role": "planner", "status": "ok"}),
        _event(
            AGENT_ORCHESTRATOR,
            "factory.triage.decided",
            {
                "strategyId": "implement",
                "source": "planner",
                "outcome": "needs_human",
                "reasonCode": "ambiguous_ticket",
                "reason": "planner classified the ticket as reject",
            },
        ),
    ]
    flow = build_flow(events)
    assert flow.context.triage_outcome == "needs_human"
    assert flow.context.triage_reason_code == "ambiguous_ticket"
    assert flow.outcome.triage_outcome == "needs_human"
    assert [run.role for run in flow.runs] == ["planner", "triage"]


def test_planner_run_adoption_keeps_context_without_triage_card():
    events = [
        _created("implement"),
        _event(AGENT_PLANNER, "factory.agent.started", {"role": "planner"}),
        _event(AGENT_PLANNER, "factory.agent.finished", {"role": "planner", "status": "ok"}),
        _event(
            AGENT_ORCHESTRATOR,
            "factory.triage.decided",
            {
                "strategyId": "docs",
                "source": "planner",
                "outcome": "run",
                "reasonCode": None,
                "reason": "planner adopted strategy 'docs'",
            },
        ),
    ]
    flow = build_flow(events)
    assert flow.context.strategy_id == "docs"
    assert flow.context.triage_outcome == "run"
    assert [run.role for run in flow.runs] == ["planner"]


# -- TaskSummary / summarize ------------------------------------------------


def test_summary_legacy_defaults_to_implement():
    summary = summarize(TID, [_created()])
    assert summary.strategy_id == "implement"
    assert summary.triage_outcome == ""
    assert summary.triage_reason_code == ""
    assert [role.name for role in summary.roles] == [
        "planner",
        "tester",
        "builder",
        "gate",
        "reviewer",
    ]


def test_summary_research_only_roles_and_progress_done():
    events = [
        _created("research-only"),
        _event(AGENT_RESEARCHER, "factory.agent.started", {"role": "researcher"}),
        _event(AGENT_RESEARCHER, "factory.agent.finished", {"role": "researcher", "status": "ok"}),
        _event(AGENT_PLANNER, "factory.agent.started", {"role": "planner"}),
        _event(AGENT_PLANNER, "factory.agent.finished", {"role": "planner", "status": "ok"}),
        _event(
            AGENT_ORCHESTRATOR,
            "factory.task.completed",
            {"gate": "pending", "review": "missing", "strategyId": "research-only",
             "outputArtifacts": _artifacts("research-only")},
        ),
    ]
    summary = summarize(TID, events)
    assert summary.strategy_id == "research-only"
    assert [role.name for role in summary.roles] == ["triage", "researcher", "planner"]
    assert summary.completed is True
    assert summary.output_terminal is True
    progress = summary.progress
    assert progress["current_label"] == "Done"
    assert progress["tone"] == "ok"
    assert progress["percent"] == 100
    assert task_status(summary) == "done"


def test_summary_docs_drops_tester_role():
    summary = summarize(TID, [_created("docs")])
    assert summary.strategy_id == "docs"
    assert [role.name for role in summary.roles] == [
        "triage",
        "planner",
        "builder",
        "gate",
        "reviewer",
    ]


def test_summary_refactor_drops_tester_role():
    summary = summarize(TID, [_created("refactor")])
    assert summary.strategy_id == "refactor"
    assert [role.name for role in summary.roles] == [
        "triage",
        "planner",
        "builder",
        "gate",
        "reviewer",
    ]


def test_summary_test_only_ends_after_tester_and_does_not_merge():
    events = [
        _created("test-only"),
        _event(AGENT_PLANNER, "factory.agent.started", {"role": "planner"}),
        _event(AGENT_PLANNER, "factory.agent.finished", {"role": "planner", "status": "ok"}),
        _event(AGENT_ORCHESTRATOR, "factory.agent.started", {"role": "tester"}),
        _event(AGENT_ORCHESTRATOR, "factory.agent.finished", {"role": "tester", "status": "ok"}),
        _event(
            AGENT_ORCHESTRATOR,
            "factory.task.completed",
            {"gate": "pending", "review": "missing", "strategyId": "test-only",
             "outputArtifacts": _artifacts("test-only")},
        ),
    ]
    summary = summarize(TID, events)
    assert summary.strategy_id == "test-only"
    assert [role.name for role in summary.roles] == ["triage", "planner", "tester"]
    assert summary.completed is True
    assert summary.output_terminal is True
    assert summary.merge_allowed is False
    assert task_status(summary) == "done"
    progress = summary.progress
    assert progress["current_label"] == "Done"
    assert progress["tone"] == "ok"
    assert progress["percent"] == 100
    assert progress["total_steps"] == 3


def test_summary_reject_has_no_roles_and_failed_status():
    events = [
        _created("reject", triageOutcome="reject", triageReasonCode="missing_contract"),
        _event(
            AGENT_ORCHESTRATOR,
            "factory.triage.rejected",
            {
                "reasonCode": "missing_contract",
                "reason": "no factory.toml",
                "strategyId": "reject",
            },
        ),
        _event(
            AGENT_ORCHESTRATOR,
            "factory.task.completed",
            {
                "gate": "rejected",
                "review": "missing",
                "strategyId": "reject",
                "triageOutcome": "reject",
                "reasonCode": "missing_contract",
            },
        ),
    ]
    summary = summarize(TID, events)
    assert summary.strategy_id == "reject"
    assert summary.triage_outcome == "reject"
    assert summary.triage_reason_code == "missing_contract"
    assert summary.roles == ()
    assert summary.triage_rejected is True
    assert task_status(summary) == "failed"
    assert failure_label(summary) == "triage reject missing_contract"


def test_summary_needs_human_from_triage_decided():
    events = [
        _created("implement"),
        _event(
            AGENT_ORCHESTRATOR,
            "factory.triage.decided",
            {
                "strategyId": "implement",
                "source": "planner",
                "outcome": "needs_human",
                "reasonCode": "scope_too_large",
                "reason": "ticket needs decomposition",
            },
        ),
    ]
    summary = summarize(TID, events)
    assert summary.triage_outcome == "needs_human"
    assert summary.triage_reason_code == "scope_too_large"


# -- Stepper -----------------------------------------------------------------


def test_stepper_research_only_shows_researcher_planner_no_apply():
    events = [
        _created("research-only"),
        _event(AGENT_RESEARCHER, "factory.agent.started", {"role": "researcher"}),
        _event(AGENT_PLANNER, "factory.agent.started", {"role": "planner"}),
    ]
    flow = build_flow(events)
    assert _labels(flow) == ["Researcher", "Planner"]


def test_stepper_docs_drops_tester_keeps_apply():
    flow = build_flow([_created("docs")])
    labels = _labels(flow)
    assert "Tester" not in labels
    assert labels == ["Planner", "Builder", "Gate", "Reviewer", "Apply"]


def test_stepper_refactor_drops_tester_keeps_apply():
    flow = build_flow([_created("refactor")])
    labels = _labels(flow)
    assert "Tester" not in labels
    assert labels == ["Planner", "Builder", "Gate", "Reviewer", "Apply"]


def test_stepper_test_only_ends_after_tester_without_apply():
    events = [
        _created("test-only"),
        _event(AGENT_PLANNER, "factory.agent.started", {"role": "planner"}),
        _event(AGENT_PLANNER, "factory.agent.finished", {"role": "planner", "status": "ok"}),
        _event(AGENT_ORCHESTRATOR, "factory.agent.started", {"role": "tester"}),
        _event(AGENT_ORCHESTRATOR, "factory.agent.finished", {"role": "tester", "status": "ok"}),
        _event(
            AGENT_ORCHESTRATOR,
            "factory.task.completed",
            {"gate": "pending", "review": "missing", "strategyId": "test-only",
             "outputArtifacts": _artifacts("test-only")},
        ),
    ]
    view = flow_view(build_flow(events))
    assert [step["label"] for step in view["stepper"]] == ["Planner", "Tester"]
    assert view["outcome"]["merge_allowed"] is False
    assert view["outcome"]["merge_label"] == "NO"
    assert view["outcome"]["tone"] == "ok"
    assert view["progress"]["current_label"] == "Done"
    assert view["progress"]["tone"] == "ok"
    assert view["progress"]["total_steps"] == len(summarize(TID, events).roles)


def test_stepper_reject_shows_single_triage_step():
    events = [
        _created("reject", triageOutcome="reject", triageReasonCode="missing_contract"),
        _event(
            AGENT_ORCHESTRATOR,
            "factory.triage.rejected",
            {
                "reasonCode": "missing_contract",
                "reason": "no factory.toml",
                "strategyId": "reject",
            },
        ),
        _event(
            AGENT_ORCHESTRATOR,
            "factory.task.completed",
            {"gate": "rejected", "review": "missing", "strategyId": "reject"},
        ),
    ]
    flow = build_flow(events)
    steps = flow_view(flow)["stepper"]
    assert [step["label"] for step in steps] == ["Triage"]
    assert steps[0]["status"] == "rejected"
    assert steps[0]["tone"] == "fail"


def test_stepper_legacy_keeps_today_behaviour():
    flow = build_flow([_created()])
    assert _labels(flow) == ["Planner", "Tester", "Builder", "Gate", "Reviewer", "Apply"]


def test_flow_view_exposes_strategy_fields():
    flow = build_flow([_created("docs", strategyHint="docs")])
    outcome = flow_view(flow)["outcome"]
    assert outcome["strategy_id"] == "docs"
    assert outcome["strategy_hint"] == "docs"
    assert outcome["triage_outcome"] == ""
    assert outcome["triage_reason_code"] == ""


# -- Event lines --------------------------------------------------------------


def test_triage_decided_line_is_deterministic():
    line = render_event(
        _event(
            AGENT_ORCHESTRATOR,
            "factory.triage.decided",
            {
                "strategyId": "docs",
                "source": "planner",
                "outcome": "run",
                "reasonCode": None,
                "reason": "planner adopted strategy 'docs'",
            },
        )
    )
    assert line.kind == "triage"
    assert line.text == (
        "Triage decided · strategy docs · source planner · outcome run"
        " · planner adopted strategy 'docs'"
    )
    assert line.tone == "ok"
    assert line.chips == ("docs",)


def test_triage_rejected_line_names_reason_code():
    line = render_event(
        _event(
            AGENT_ORCHESTRATOR,
            "factory.triage.rejected",
            {
                "reasonCode": "missing_contract",
                "reason": "non-Python stack without factory.toml",
                "strategyId": "reject",
            },
        )
    )
    assert line.kind == "triage"
    assert line.text == (
        "Triage rejected · strategy reject · outcome reject"
        " · reason missing_contract · non-Python stack without factory.toml"
    )
    assert line.tone == "fail"
    assert line.chips == ("reject", "missing_contract")
    assert line.detail == "non-Python stack without factory.toml"


def test_triage_needs_human_line_tone_is_fail():
    line = render_event(
        _event(
            AGENT_ORCHESTRATOR,
            "factory.triage.decided",
            {
                "strategyId": "implement",
                "source": "planner",
                "outcome": "needs_human",
                "reasonCode": "ambiguous_ticket",
                "reason": "cannot classify",
            },
        )
    )
    assert line.tone == "fail"
    assert "outcome needs_human" in line.text
    assert "reason ambiguous_ticket" in line.text


def test_ambiguous_ticket_replay_shows_restart_in_list_and_detail(tmp_path):
    from fastapi.testclient import TestClient

    from monitor.app import create_app
    from monitor.index import EventIndex
    from tests.test_monitor_app import _FragmentRoots

    events = [
        _created("implement"),
        _event(AGENT_ORCHESTRATOR, "factory.triage.decided", {
            "outcome": "needs_human", "reasonCode": "ambiguous_ticket",
        }),
        _event(AGENT_ORCHESTRATOR, "factory.task.completed", {
            "gate": "rejected", "review": "missing", "awaitingHuman": True,
            "triageOutcome": "needs_human", "reasonCode": "ambiguous_ticket",
        }),
    ]
    index = EventIndex()
    for event in events:
        index.ingest(event)
    guidance = "Clarify the ticket and restart with a new task ID"
    summary = index.summary(TID)
    assert task_status(summary) == "failed"
    assert not summary.outcome.pending and not summary.awaiting_human
    view = flow_view(build_flow(events))
    assert view["stepper"][0]["tone"] == "fail"
    assert guidance in view["outcome"]["reason"]
    with TestClient(create_app(index=index, worktree_root=tmp_path)) as client:
        for path in ("/", f"/tasks/{TID}"):
            html = client.get(path).text
            assert guidance in html
            assert "Decide now" not in html and "Needs decision" not in html
            assert 'class="decision-form"' not in html
        for path, target in (("summary", "task-summary"), ("actions", "run-actions"), ("flow", "flow")):
            for _ in range(2):
                parser = _FragmentRoots()
                parser.feed(client.get(f"/tasks/{TID}/{path}").text)
                assert parser.depth == 0 and [root["id"] for root in parser.roots] == [target]


def test_stack_mismatch_guidance_names_implement_override(tmp_path):
    from fastapi.testclient import TestClient

    from monitor.app import create_app
    from monitor.index import EventIndex
    from orchestrator.outcome import triage_guidance

    guidance = triage_guidance("needs_human", "stack_mismatch_hint")
    assert "strategy implement" in guidance
    assert "factory.toml" in guidance
    events = [
        _created("implement"),
        _event(AGENT_ORCHESTRATOR, "factory.triage.decided", {
            "outcome": "needs_human", "reasonCode": "stack_mismatch_hint",
        }),
        _event(AGENT_ORCHESTRATOR, "factory.task.completed", {
            "gate": "rejected", "review": "missing", "awaitingHuman": True,
            "triageOutcome": "needs_human", "reasonCode": "stack_mismatch_hint",
        }),
    ]
    index = EventIndex()
    for event in events:
        index.ingest(event)
    with TestClient(create_app(index=index, worktree_root=tmp_path)) as client:
        html = client.get(f"/tasks/{TID}").text
        assert guidance in html
        assert "Decide now" not in html


# -- dashboard ----------------------------------------------------------------


def test_dashboard_failure_label_names_triage_reason():
    summary = summarize(
        TID,
        [
            _created("reject", triageOutcome="reject", triageReasonCode="repo_missing"),
            _event(
                AGENT_ORCHESTRATOR,
                "factory.task.completed",
                {"gate": "rejected", "review": "missing"},
            ),
        ],
    )
    assert task_status(summary) == "failed"
    assert failure_label(summary) == "triage reject repo_missing"


# -- runs.start strategy parameter --------------------------------------------


async def test_start_rejects_unknown_strategy(tmp_path):
    from monitor.runs import RunManager, RunRequestError

    factory = tmp_path / "factory"
    (factory / "targets" / "target-a").mkdir(parents=True)
    manager = RunManager(
        factory_root=factory,
        worktree_root=tmp_path / "wt",
        nats_url="nats://example:4222",
        command_prefix=("python", "-c", "pass"),
    )

    async def publish(task_id, subject, payload):  # pragma: no cover - never reached
        raise AssertionError("must not publish")

    manager.publisher = publish
    with pytest.raises(RunRequestError, match="Strategy must be"):
        await manager.start(ticket="# T\n", repo="target-a", strategy="yolo")


async def test_start_writes_strategy_into_request_and_cmd(tmp_path):
    import sys

    from monitor.runs import RunManager

    factory = tmp_path / "factory"
    (factory / "targets" / "target-a").mkdir(parents=True)
    manager = RunManager(
        factory_root=factory,
        worktree_root=tmp_path / "wt",
        nats_url="nats://example:4222",
        command_prefix=(sys.executable, "-c", "import sys; print(sys.argv[1:])"),
    )
    events: list = []

    async def publish(task_id, subject, payload):
        events.append((task_id, subject, payload))

    manager.publisher = publish
    handle = await manager.start(
        ticket="# T\n", repo="target-a", strategy="research-only", researcher=True
    )
    await handle.process.wait()
    payload = events[0][2]
    assert payload["strategy"] == "research-only"
    assert handle.extra["strategy"] == "research-only"
    cmd = handle.extra["cmd"]
    assert cmd[cmd.index("--strategy") + 1] == "research-only"
    assert "--strategy research-only" in manager.tail(handle.task_id)


async def test_start_auto_keeps_strategy_visible_without_cli_flag(tmp_path):
    import sys

    from monitor.runs import RunManager

    factory = tmp_path / "factory"
    (factory / "targets" / "target-a").mkdir(parents=True)
    manager = RunManager(
        factory_root=factory,
        worktree_root=tmp_path / "wt",
        nats_url="nats://example:4222",
        command_prefix=(sys.executable, "-c", "pass"),
    )
    events: list = []

    async def publish(task_id, subject, payload):
        events.append((task_id, subject, payload))

    manager.publisher = publish
    handle = await manager.start(ticket="# T\n", repo="target-a")
    await handle.process.wait()
    assert events[0][2]["strategy"] == "auto"
    assert "--strategy" not in handle.extra["cmd"]


async def test_queue_start_forwards_strategy_without_cli_flag(tmp_path):
    from monitor.runs import RunManager

    factory = tmp_path / "factory"
    (factory / "targets" / "target-a").mkdir(parents=True)
    manager = RunManager(
        factory_root=factory,
        worktree_root=tmp_path / "wt",
        nats_url="nats://example:4222",
        launcher="queue",
    )
    events: list = []

    async def publish(task_id, subject, payload):
        events.append((task_id, subject, payload))

    manager.publisher = publish
    handle = await manager.start(ticket="# T\n", repo="target-a", strategy="docs")
    assert handle.state == "queued"
    assert events[0][2]["strategy"] == "docs"
    assert "--strategy" not in handle.extra["cmd"]


# -- Catalog v3: classification projection -------------------------------------


ASSESED = {
    "workIntent": "implement",
    "artifactType": "existing-change",
    "scope": "small",
    "risk": "low",
    "confidence": "high",
    "effortClass": "S",
    "needsResearch": False,
    "architectureShape": "existing-tree",
    "architectureLayout": "existing-tree",
    "architectureOrganization": "none",
    "path": "/work/_meta/triage.json",
    "sha256": "a" * 64,
    "chars": 321,
}


def test_assessed_event_attaches_classification_and_triage_card():
    flow = build_flow(
        [
            _created("implement"),
            _event("triage", "factory.agent.started", {"role": "triage", "pid": 7}),
            _event("triage", "factory.triage.assessed", dict(ASSESED)),
            _event("triage", "factory.agent.finished", {"role": "triage", "status": "ok"}),
        ]
    )
    assert flow.context.classification is not None
    assert flow.context.classification["workIntent"] == "implement"
    assert flow.context.classification["effortClass"] == "S"
    assert flow.context.classification["needsResearch"] is False
    assert flow.outcome.classification == flow.context.classification
    triage_runs = [run for run in flow.runs if run.role == "triage"]
    assert len(triage_runs) == 1
    assert triage_runs[0].status == "ok"
    assert len(triage_runs[0].outputs) == 1
    assert triage_runs[0].outputs[0].kind == "classification"


def test_assessed_without_started_opens_triage_card():
    flow = build_flow(
        [
            _created("implement"),
            _event("triage", "factory.triage.assessed", dict(ASSESED)),
        ]
    )
    assert flow.context.classification is not None
    triage_runs = [run for run in flow.runs if run.role == "triage"]
    assert len(triage_runs) == 1
    assert "Triage" in _labels(flow)


def test_decided_classification_lands_on_context_and_outcome():
    classification = {
        "workIntent": "implement",
        "scope": "medium",
        "risk": "medium",
        "confidence": "high",
        "effortClass": "M",
        "needsResearch": True,
        "architectureShape": "new-module",
    }
    flow = build_flow(
        [
            _created("implement"),
            _event(
                AGENT_ORCHESTRATOR,
                "factory.triage.decided",
                {
                    "strategyId": "implement",
                    "outcome": "run",
                    "classification": classification,
                },
            ),
            _event(
                AGENT_ORCHESTRATOR,
                "factory.task.completed",
                {"gate": "passed", "review": "passed", "classification": classification},
            ),
        ]
    )
    assert flow.context.classification == classification
    assert flow.outcome.classification == classification
    view = flow_view(flow)
    assert view["outcome"]["classification"] == classification


def test_assessed_line_shows_classification_chips():
    line = render_event(_event("triage", "factory.triage.assessed", dict(ASSESED)))
    assert line.kind == "triage"
    assert line.text.startswith("Triage assessed")
    assert "workIntent implement" in line.chips
    assert "effortClass S" in line.chips
    assert "architectureShape existing-tree" in line.chips
    assert "no research" in line.chips


def test_decided_line_appends_classification_chips():
    line = render_event(
        _event(
            AGENT_ORCHESTRATOR,
            "factory.triage.decided",
            {
                "strategyId": "implement",
                "outcome": "run",
                "classification": {
                    "effortClass": "M",
                    "architectureShape": "new-module",
                    "scope": "medium",
                    "risk": "medium",
                    "needsResearch": True,
                },
            },
        )
    )
    assert line.chips.count("effortClass M") == 1
    assert "architectureShape new-module" in line.chips
    assert "scope medium" in line.chips
    assert "needs research" in line.chips
    assert "effortClass M" in line.text
