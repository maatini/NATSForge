"""build_flow groups a task's FACTORY events into readable stage runs."""

from pathlib import Path

from events.schema import (
    AGENT_BUILDER,
    AGENT_ORCHESTRATOR,
    AGENT_PLANNER,
    AGENT_RESEARCHER,
    AGENT_REVIEWER,
    AGENT_TESTER,
    AGENT_VERIFIER,
    SUBJECTS,
    make_event,
)
from monitor.flow import (
    build_flow,
    format_bytes,
    format_clock,
    format_duration,
    path_scope,
    shorten_path,
    shrink_in_text,
)
from monitor.render import flow_view

TID = "task-a"


def ev(agent, type_, payload=None, *, ts):
    return make_event(TID, agent, SUBJECTS[type_], payload or {}, timestamp=ts)


def by_role(flow, role):
    return [run for run in flow.runs if run.role == role]


def test_empty_chain_has_no_runs():
    flow = build_flow([])
    assert flow.runs == []
    assert flow.event_count == 0
    assert flow.outcome.gate == "pending"
    assert flow.outcome.review == "missing"
    assert flow.outcome.merge_allowed is False
    assert flow.outcome.completed is False


def test_task_created_fills_context():
    flow = build_flow(
        [
            ev(
                AGENT_ORCHESTRATOR,
                "factory.task.created",
                {
                    "ticketPath": "/work/tickets/t-7.md",
                    "repo": "/work/repo",
                    "worktree": "/work/.factory-worktrees/task-a",
                    "testCommand": ["go", "test", "./..."],
                },
                ts="2026-12-05T10:00:00+00:00",
            )
        ]
    )
    assert flow.context.ticket_path == "/work/tickets/t-7.md"
    assert flow.context.ticket_name == "t-7.md"
    assert flow.context.repo == "/work/repo"
    assert flow.context.worktree == "/work/.factory-worktrees/task-a"
    assert flow.context.test_command == ("go", "test", "./...")
    assert flow.created_at == "2026-12-05T10:00:00+00:00"


def test_planner_run_has_inputs_outputs_duration():
    flow = build_flow(
        [
            ev(
                AGENT_ORCHESTRATOR,
                "factory.task.created",
                {"ticketPath": "/work/t-1.md", "worktree": "/work/wt"},
                ts="2026-12-05T10:00:00+00:00",
            ),
            ev(
                AGENT_PLANNER,
                "factory.agent.started",
                {"role": "planner"},
                ts="2026-12-05T10:00:05+00:00",
            ),
            ev(
                AGENT_PLANNER,
                "factory.plan.published",
                {"path": "/work/wt/_meta/plan.md", "chars": 2100},
                ts="2026-12-05T10:00:20+00:00",
            ),
            ev(
                AGENT_PLANNER,
                "factory.agent.finished",
                {"role": "planner", "status": "ok"},
                ts="2026-12-05T10:00:25+00:00",
            ),
        ]
    )
    runs = by_role(flow, "planner")
    assert len(runs) == 1
    planner = runs[0]
    assert planner.attempt == 1
    assert planner.status == "ok"
    assert planner.duration_s == 20.0
    assert [item.kind for item in planner.inputs] == ["ticket"]
    assert planner.inputs[0].path == "/work/t-1.md"
    assert [item.kind for item in planner.outputs] == ["plan"]
    assert planner.outputs[0].path == "/work/wt/_meta/plan.md"
    assert planner.outputs[0].chars == 2100
    assert [event["type"] for event in planner.events] == [
        "factory.agent.started",
        "factory.plan.published",
        "factory.agent.finished",
    ]


def test_planner_sees_research_before_the_plan():
    flow = build_flow(
        [
            ev(AGENT_ORCHESTRATOR, "factory.task.created", {"ticketPath": "t.md"}, ts="t0"),
        ]
        + [
            ev(AGENT_RESEARCHER, "factory.agent.started", {"role": "researcher"}, ts="t1"),
            ev(
                AGENT_RESEARCHER,
                "factory.research.published",
                {"path": "_meta/research.md", "chars": 900},
                ts="t2",
            ),
            ev(AGENT_RESEARCHER, "factory.agent.finished", {"role": "researcher"}, ts="t3"),
            ev(AGENT_PLANNER, "factory.agent.started", {"role": "planner"}, ts="t4"),
            ev(AGENT_PLANNER, "factory.agent.finished", {"role": "planner"}, ts="t5"),
        ]
    )
    planner = by_role(flow, "planner")[0]
    assert [item.kind for item in planner.inputs] == ["ticket", "research"]
    assert planner.inputs[1].path == "_meta/research.md"


def test_builder_gets_plan_and_groups_work():
    flow = build_flow(
        [
            ev(AGENT_ORCHESTRATOR, "factory.task.created", {"ticketPath": "t.md"}, ts="2026-12-05T10:00:00+00:00"),
            ev(AGENT_PLANNER, "factory.agent.started", {"role": "planner"}, ts="2026-12-05T10:00:01+00:00"),
            ev(
                AGENT_PLANNER,
                "factory.plan.published",
                {"path": "_meta/plan.md", "chars": 10},
                ts="2026-12-05T10:00:02+00:00",
            ),
            ev(AGENT_PLANNER, "factory.agent.finished", {"role": "planner"}, ts="2026-12-05T10:00:03+00:00"),
            ev(AGENT_BUILDER, "factory.agent.started", {"role": "builder"}, ts="2026-12-05T10:00:10+00:00"),
            ev(
                AGENT_BUILDER,
                "factory.tool.call",
                {"tool": "Read", "summary": "Read /work/wt/app.py", "toolUseId": "u1"},
                ts="2026-12-05T10:00:11+00:00",
            ),
            ev(
                AGENT_BUILDER,
                "factory.file.changed",
                {"path": "app.py", "diffSize": 120, "diffHash": "abc"},
                ts="2026-12-05T10:00:12+00:00",
            ),
            ev(
                AGENT_BUILDER,
                "factory.agent.finished",
                {"role": "builder", "status": "ok"},
                ts="2026-12-05T10:00:40+00:00",
            ),
        ]
    )
    builder = by_role(flow, "builder")[0]
    assert [item.kind for item in builder.inputs] == ["ticket", "plan"]
    assert builder.inputs[1].path == "_meta/plan.md"
    assert [(call.tool, call.summary) for call in builder.tool_calls] == [
        ("Read", "Read /work/wt/app.py")
    ]
    assert builder.tool_calls[0].tool_use_id == "u1"
    assert [(change.path, change.diff_size) for change in builder.file_changes] == [
        ("app.py", 120)
    ]
    assert builder.duration_s == 30.0


def test_gate_run_receives_evidence_only():
    flow = build_flow(
        [
            ev(
                AGENT_ORCHESTRATOR,
                "factory.task.created",
                {"ticketPath": "t.md", "worktree": "/work/wt"},
                ts="2026-12-05T10:00:00+00:00",
            ),
            ev(AGENT_PLANNER, "factory.agent.started", {"role": "planner"}, ts="2026-12-05T10:00:01+00:00"),
            ev(
                AGENT_PLANNER,
                "factory.plan.published",
                {"path": "_meta/plan.md", "chars": 10},
                ts="2026-12-05T10:00:02+00:00",
            ),
            ev(AGENT_PLANNER, "factory.agent.finished", {"role": "planner"}, ts="2026-12-05T10:00:03+00:00"),
            ev(
                AGENT_VERIFIER,
                "factory.verifier.started",
                {"worktree": "/work/wt", "pid": 42},
                ts="2026-12-05T10:00:20+00:00",
            ),
            ev(
                AGENT_VERIFIER,
                "factory.gate.passed",
                {"reason": "pytest ok", "eventCount": 12, "diffChars": 340},
                ts="2026-12-05T10:00:31+00:00",
            ),
        ]
    )
    gate = by_role(flow, "gate")[0]
    assert gate.source == "agent"
    assert gate.status == "passed"
    assert gate.duration_s == 11.0
    assert [item.kind for item in gate.inputs] == ["evidence"]
    assert gate.inputs[0].path == "/work/wt"
    assert gate.replayed_events == 12
    assert gate.result_detail == "pytest ok"
    assert flow.outcome.gate == "passed"


def test_gate_event_without_start_makes_orchestrator_run():
    flow = build_flow(
        [
            ev(
                AGENT_VERIFIER,
                "factory.gate.rejected",
                {"reason": "pytest failed:\nshort trace"},
                ts="2026-12-05T10:00:00+00:00",
            )
        ]
    )
    gate = by_role(flow, "gate")[0]
    assert gate.source == "orchestrator"
    assert gate.started_at is None
    assert gate.duration_s is None
    assert gate.status == "rejected"
    assert flow.outcome.gate == "rejected"


def test_repair_loop_adds_second_attempt_with_reason():
    flow = build_flow(
        [
            ev(AGENT_ORCHESTRATOR, "factory.task.created", {"ticketPath": "t.md"}, ts="2026-12-05T10:00:00+00:00"),
            ev(AGENT_PLANNER, "factory.agent.started", {"role": "planner"}, ts="2026-12-05T10:00:01+00:00"),
            ev(
                AGENT_PLANNER,
                "factory.plan.published",
                {"path": "_meta/plan.md", "chars": 10},
                ts="2026-12-05T10:00:02+00:00",
            ),
            ev(AGENT_PLANNER, "factory.agent.finished", {"role": "planner"}, ts="2026-12-05T10:00:03+00:00"),
            ev(AGENT_BUILDER, "factory.agent.started", {"role": "builder"}, ts="2026-12-05T10:00:10+00:00"),
            ev(
                AGENT_BUILDER,
                "factory.agent.finished",
                {"role": "builder", "status": "ok"},
                ts="2026-12-05T10:00:20+00:00",
            ),
            ev(AGENT_VERIFIER, "factory.verifier.started", {"worktree": "/work/wt"}, ts="2026-12-05T10:00:21+00:00"),
            ev(
                AGENT_VERIFIER,
                "factory.gate.rejected",
                {"reason": "pytest failed: 1 failed", "eventCount": 7},
                ts="2026-12-05T10:00:30+00:00",
            ),
            ev(
                AGENT_ORCHESTRATOR,
                "factory.repair.started",
                {"attempt": 1, "reason": "pytest failed: 1 failed"},
                ts="2026-12-05T10:00:31+00:00",
            ),
            ev(AGENT_BUILDER, "factory.agent.started", {"role": "builder"}, ts="2026-12-05T10:00:32+00:00"),
            ev(
                AGENT_BUILDER,
                "factory.agent.finished",
                {"role": "builder", "status": "ok"},
                ts="2026-12-05T10:01:00+00:00",
            ),
        ]
    )
    builders = by_role(flow, "builder")
    assert [run.attempt for run in builders] == [1, 2]
    assert [item.kind for item in builders[0].inputs] == ["ticket", "plan"]
    assert [item.kind for item in builders[1].inputs] == ["ticket", "plan", "repair"]
    assert builders[1].inputs[-1].reason == "pytest failed: 1 failed"
    repair = by_role(flow, "repair")[0]
    assert repair.status == "repair"
    assert repair.result_detail == "pytest failed: 1 failed"
    assert repair.duration_s == 0.0


def test_duplicate_agent_finished_stays_one_run():
    flow = build_flow(
        [
            ev(AGENT_BUILDER, "factory.agent.started", {"role": "builder"}, ts="2026-12-05T10:00:10+00:00"),
            ev(
                AGENT_BUILDER,
                "factory.agent.finished",
                {"role": "builder", "status": "ok"},
                ts="2026-12-05T10:00:20+00:00",
            ),
            ev(
                AGENT_ORCHESTRATOR,
                "factory.agent.finished",
                {"role": "builder", "status": "crash", "exitCode": 1},
                ts="2026-12-05T10:00:21+00:00",
            ),
        ]
    )
    builders = by_role(flow, "builder")
    assert len(builders) == 1
    assert builders[0].status == "ok"
    assert "crash (exit 1)" in builders[0].result_detail


def test_second_start_closes_previous_attempt_as_incomplete():
    flow = build_flow(
        [
            ev(AGENT_PLANNER, "factory.agent.started", {"role": "planner"}, ts="2026-12-05T10:00:00+00:00"),
            ev(AGENT_PLANNER, "factory.agent.started", {"role": "planner"}, ts="2026-12-05T10:00:30+00:00"),
        ]
    )
    planners = by_role(flow, "planner")
    assert [run.attempt for run in planners] == [1, 2]
    assert planners[0].status == "incomplete"
    assert planners[1].status == "running"


def test_reviewer_closes_on_review_event():
    flow = build_flow(
        [
            ev(AGENT_ORCHESTRATOR, "factory.task.created", {"ticketPath": "t.md"}, ts="2026-12-05T10:00:00+00:00"),
            ev(
                AGENT_REVIEWER,
                "factory.agent.started",
                {"role": "reviewer"},
                ts="2026-12-05T10:05:00+00:00",
            ),
            ev(
                AGENT_REVIEWER,
                "factory.review.passed",
                {"reason": "looks good", "eventCount": 30, "diffChars": 500},
                ts="2026-12-05T10:05:20+00:00",
            ),
            ev(
                AGENT_ORCHESTRATOR,
                "factory.task.completed",
                {"gate": "passed", "review": "passed", "reason": "ok"},
                ts="2026-12-05T10:05:21+00:00",
            ),
        ]
    )
    reviewer = by_role(flow, "reviewer")[0]
    assert reviewer.status == "passed"
    assert reviewer.duration_s == 20.0
    assert reviewer.replayed_events == 30
    assert flow.outcome.review == "passed"
    assert flow.outcome.merge_allowed is False  # no gate event or seal in this legacy history
    assert flow.outcome.completed is True
    assert flow.finished_at == "2026-12-05T10:05:21+00:00"
    assert flow.duration_s == 321.0


def test_verifier_started_without_role_is_a_gate_run():
    flow = build_flow(
        [
            ev(
                AGENT_VERIFIER,
                "factory.verifier.started",
                {"worktree": "/work/wt", "pid": 9},
                ts="2026-12-05T10:00:00+00:00",
            )
        ]
    )
    roles = [run.role for run in flow.runs]
    assert roles == ["gate"]
    assert flow.context.worktree == "/work/wt"
    assert flow.runs[0].status == "running"


def test_task_completed_closes_open_runs():
    flow = build_flow(
        [
            ev(AGENT_TESTER, "factory.agent.started", {"role": "tester"}, ts="2026-12-05T10:00:00+00:00"),
            ev(
                AGENT_ORCHESTRATOR,
                "factory.task.completed",
                {"gate": "rejected", "review": "missing", "reason": "timeout"},
                ts="2026-12-05T10:00:09+00:00",
            ),
        ]
    )
    tester = by_role(flow, "tester")[0]
    assert tester.status == "incomplete"
    assert tester.duration_s == 9.0
    assert flow.outcome.reason == "timeout"
    assert flow.outcome.merge_allowed is False


def test_tool_call_without_open_run_is_an_orphan():
    flow = build_flow(
        [ev(AGENT_BUILDER, "factory.tool.call", {"tool": "Read", "summary": "x"}, ts="t")]
    )
    assert flow.runs == []
    assert [event["type"] for event in flow.orphans] == ["factory.tool.call"]


def test_path_scope_and_shorten_path(tmp_path: Path):
    worktree = str(tmp_path / "wt")
    sidecar = str(tmp_path / "wt" / "_meta" / TID)
    inside = str(tmp_path / "wt" / "app" / "main.py")
    meta = str(tmp_path / "wt" / "_meta" / TID / "plan.md")
    outside = str(tmp_path / "elsewhere" / "a" / "b" / "c.txt")

    assert path_scope(inside, worktree=worktree, sidecar_dir=sidecar) == "worktree"
    assert path_scope(meta, worktree=worktree, sidecar_dir=sidecar) == "sidecar"
    assert path_scope(outside, worktree=worktree, sidecar_dir=sidecar) == "outside"

    assert shorten_path(inside, worktree=worktree, sidecar_dir=sidecar) == "…/app/main.py"
    assert shorten_path(meta, worktree=worktree, sidecar_dir=sidecar) == "_meta/…/plan.md"
    assert shorten_path(outside, worktree=worktree, sidecar_dir=sidecar) == "…/a/b/c.txt"
    assert shorten_path(None, worktree=worktree) == ""


def test_shorten_path_keeps_both_ends_for_long_labels(tmp_path: Path):
    deep = tmp_path / "wt" / ("d" * 30) / ("e" * 30) / "target.py"
    label = shorten_path(str(deep), worktree=str(tmp_path / "wt"))
    assert label.startswith("…/")
    assert label.endswith("target.py")
    assert len(label) <= 54
    assert label.count("…") == 2


def test_shrink_in_text_replaces_absolute_roots():
    text = shrink_in_text(
        "Read /work/wt/app.py and _meta/plan.md from /work/wt/_meta/t",
        worktree="/work/wt",
        sidecar_dir="/work/wt/_meta/t",
    )
    assert text == "Read …/app.py and _meta/plan.md from _meta/…"


def test_format_helpers():
    assert format_duration(None) == ""
    assert format_duration(0.5) == "0.5s"
    assert format_duration(42) == "42s"
    assert format_duration(65) == "1m 5s"
    assert format_duration(3900) == "1h 5m"
    assert format_bytes(None) == ""
    assert format_bytes(512) == "512 B"
    assert format_bytes(2048) == "2.0 KB"
    assert format_bytes(3 * 1024 * 1024) == "3.0 MB"
    assert format_clock(None) == ""
    assert format_clock("not-a-date") == ""
    assert len(format_clock("2026-12-05T10:00:00+00:00")) == 8


def test_output_artifact_attaches_to_the_open_stage(tmp_path: Path):
    outputs = tmp_path / "_meta" / "task-a" / "outputs"
    outputs.mkdir(parents=True)
    artifact = outputs / "gate-tests.log"
    artifact.write_text("FAILED test_utils.py::test_add\n")
    flow = build_flow(
        [
            ev(
                AGENT_ORCHESTRATOR,
                "factory.task.created",
                {"worktree": str(tmp_path)},
                ts="2026-12-05T10:00:00+00:00",
            ),
            ev(AGENT_VERIFIER, "factory.verifier.started", {}, ts="2026-12-05T10:00:01+00:00"),
            ev(
                AGENT_VERIFIER,
                "factory.output.published",
                {
                    "role": "gate",
                    "kind": "tests",
                    "path": str(artifact),
                    "chars": 30,
                    "sha256": "abcdef1234567890",
                    "exitCode": 1,
                },
                ts="2026-12-05T10:00:02+00:00",
            ),
            ev(
                AGENT_VERIFIER,
                "factory.gate.rejected",
                {"reason": "tests failed"},
                ts="2026-12-05T10:00:03+00:00",
            ),
        ]
    )
    gate = by_role(flow, "gate")[0]
    assert [item.kind for item in gate.output_files] == ["tests"]
    assert gate.output_files[0].path == str(artifact)
    assert gate.output_files[0].sha256 == "abcdef1234567890"
    assert gate.output_files[0].exit_code == 1


def test_cancelled_event_closes_outcome_and_open_stages():
    flow = build_flow(
        [
            ev(
                AGENT_ORCHESTRATOR,
                "factory.task.created",
                {"ticketPath": "/work/t.md", "repo": "/work/repo"},
                ts="2026-01-01T10:00:00+00:00",
            ),
            ev(
                AGENT_PLANNER,
                "factory.agent.started",
                {"role": "planner"},
                ts="2026-01-01T10:00:01+00:00",
            ),
            ev(
                "monitor",
                "factory.task.cancelled",
                {"reason": "cancelled from the monitor", "source": "monitor"},
                ts="2026-01-01T10:00:05+00:00",
            ),
        ]
    )
    assert flow.outcome.cancelled is True
    assert flow.outcome.completed is True
    assert flow.outcome.reason == "cancelled from the monitor"
    assert flow.outcome.merge_allowed is False
    assert [run.status for run in flow.runs] == ["cancelled"]
    view = flow_view(flow)
    assert view["outcome"]["status"] == "cancelled"
    assert view["outcome"]["completed"] is True
    assert "run cancelled" in view["outcome"]["reason_detail"]
