"""render_event turns one FACTORY event into one readable sentence."""

from pathlib import Path

from events.schema import (
    AGENT_BUILDER,
    AGENT_ORCHESTRATOR,
    AGENT_PLANNER,
    AGENT_REVIEWER,
    AGENT_TESTER,
    AGENT_VERIFIER,
    SUBJECTS,
    make_event,
)
from monitor.flow import build_flow
from monitor.render import flow_view, render_event, role_label

TID = "task-a"
WORKTREE = "/work/.factory-worktrees/task-a"
SIDECAR = WORKTREE + "/_meta/task-a"


def ev(agent, type_, payload=None):
    return make_event(TID, agent, SUBJECTS[type_], payload or {})


def test_task_created_names_the_ticket():
    line = render_event(
        make_event(
            TID,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"ticketPath": "/work/tickets/slugify.md", "repo": "/work/repo"},
        )
    )
    assert line.kind == "task"
    assert line.text == "Task created from slugify.md"
    assert line.detail == "/work/tickets/slugify.md"
    assert line.chips == ("ticket",)


def test_task_created_without_ticket_stays_neutral():
    line = render_event(make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    assert line.text == "Task created"
    assert line.detail == ""
    assert line.chips == ()


def test_agent_started_shows_role_pid_and_worktree():
    line = render_event(
        ev(AGENT_BUILDER, "factory.agent.started", {"role": "builder", "pid": 2799, "worktree": WORKTREE}),
        worktree=WORKTREE,
    )
    assert line.kind == "started"
    assert line.text == "Builder started · PID 2799 · task-a"
    assert line.detail == WORKTREE
    assert line.tone == "run"


def test_verifier_started_reads_as_gate():
    line = render_event(ev(AGENT_VERIFIER, "factory.verifier.started", {"pid": 9, "worktree": WORKTREE}))
    assert line.text.startswith("Gate started")
    assert "PID 9" in line.text


def test_agent_finished_status_and_tone():
    ok = render_event(ev(AGENT_BUILDER, "factory.agent.finished", {"role": "builder", "status": "ok"}))
    assert ok.text == "Builder ok"
    assert ok.tone == "ok"

    timeout = render_event(
        ev(AGENT_BUILDER, "factory.agent.finished", {"role": "builder", "status": "timeout"})
    )
    assert timeout.text == "Builder timed out"
    assert timeout.tone == "fail"

    crash = render_event(
        ev(
            AGENT_BUILDER,
            "factory.agent.finished",
            {"role": "builder", "status": "crash", "exitCode": 3, "error": "boom"},
        )
    )
    assert crash.text == "Builder crashed (exit 3)"
    assert crash.detail == "boom"
    assert crash.tone == "fail"

    bare = render_event(ev(AGENT_BUILDER, "factory.agent.finished", {"role": "builder"}))
    assert bare.text == "Builder finished"
    assert bare.tone == "muted"


def test_tool_call_sentences():
    cases = [
        ("Read", "Read /work/app.py", "Reads /work/app.py"),
        ("Edit", "Edit app.py", "Edits app.py"),
        ("Write", "Write app.py", "Writes app.py"),
        ("Bash", "Bash pytest -q", "Runs pytest -q"),
        ("Grep", "Grep app.py pattern", "Searches app.py pattern"),
        ("Glob", "Glob **/*.py", "Lists **/*.py"),
        ("Frobnicate", "Frobnicate x", "Frobnicate x"),
    ]
    for tool, summary, expected in cases:
        line = render_event(ev(AGENT_BUILDER, "factory.tool.call", {"tool": tool, "summary": summary}))
        assert line.text == expected, tool


def test_tool_call_is_marked_as_attempt_and_bash_as_resultless():
    read = render_event(
        ev(AGENT_BUILDER, "factory.tool.call", {"tool": "Read", "summary": "Read app.py"})
    )
    assert read.kind == "tool"
    assert read.chips == ("call attempted",)
    assert read.detail == "Read app.py"

    bash = render_event(
        ev(AGENT_BUILDER, "factory.tool.call", {"tool": "Bash", "summary": "Bash pytest -q"})
    )
    assert bash.chips == ("call attempted", "no result event")


def test_tool_call_content_chars_becomes_a_chip():
    line = render_event(
        ev(
            AGENT_BUILDER,
            "factory.tool.call",
            {"tool": "Write", "summary": "Write app.py content_chars=1842"},
        )
    )
    assert line.text == "Writes app.py"
    assert line.chips == ("call attempted", "content 1,842 chars")


def test_tool_call_without_fields_stays_readable():
    line = render_event(ev(AGENT_BUILDER, "factory.tool.call", {}))
    assert line.text == "unknown"
    assert line.chips == ("call attempted",)


def test_file_changed_shows_diff_bytes_and_short_hash():
    line = render_event(
        ev(
            AGENT_BUILDER,
            "factory.file.changed",
            {"path": "src/app.py", "diffSize": 412, "diffHash": "9f2c1a44deadbeef"},
        )
    )
    assert line.kind == "file"
    assert line.text == "Changed src/app.py · diff 412 B · sha 9f2c1a44"
    assert line.detail == "src/app.py"


def test_plan_and_research_published():
    plan = render_event(
        ev(AGENT_BUILDER, "factory.plan.published", {"path": SIDECAR + "/plan.md", "chars": 1842}),
        worktree=WORKTREE,
        sidecar_dir=SIDECAR,
    )
    assert plan.text == "Plan published · 1,842 chars · _meta/…/plan.md"
    assert plan.tone == "ok"
    assert plan.detail == SIDECAR + "/plan.md"

    research = render_event(
        ev(AGENT_BUILDER, "factory.research.published", {"path": SIDECAR + "/research.md", "chars": 900}),
        worktree=WORKTREE,
        sidecar_dir=SIDECAR,
    )
    assert research.text == "Research published · 900 chars · _meta/…/research.md"


def test_plan_without_path_stays_short():
    line = render_event(ev(AGENT_BUILDER, "factory.plan.published", {"chars": 10}))
    assert line.text == "Plan published · 10 chars"
    assert line.detail == ""


def test_gate_rejected_keeps_the_full_reason():
    reason = "pytest failed:\n1 failed, 3 passed\nE  assert slugify('A B') == 'a-b'"
    line = render_event(ev(AGENT_VERIFIER, "factory.gate.rejected", {"reason": reason, "eventCount": 87}))
    assert line.kind == "gate"
    assert line.text == "Gate rejected · pytest failed:"
    assert line.detail == reason
    assert line.tone == "fail"
    assert line.chips == ("read 87 events",)


def test_gate_passed_with_reason_and_chips():
    line = render_event(
        ev(
            AGENT_VERIFIER,
            "factory.gate.passed",
            {"reason": "pytest passed", "eventCount": 42, "diffChars": 1200},
        )
    )
    assert line.text == "Gate passed · pytest passed"
    assert line.tone == "ok"
    assert line.chips == ("read 42 events", "diff 1,200 chars")


def test_review_fallback_is_flagged():
    key = render_event(
        make_event(
            TID,
            AGENT_REVIEWER,
            SUBJECTS["factory.review.passed"],
            {"reason": "no ANTHROPIC_API_KEY"},
        )
    )
    assert key.text == "Review passed · no ANTHROPIC_API_KEY"
    assert "pass without model review" in key.chips

    line = render_event(
        make_event(TID, AGENT_REVIEWER, SUBJECTS["factory.review.passed"], {"reason": "no REVIEW line"})
    )
    assert "pass without model review" in line.chips

    normal = render_event(
        make_event(TID, AGENT_REVIEWER, SUBJECTS["factory.review.passed"], {"reason": "looks good"})
    )
    assert normal.chips == ()
    assert normal.tone == "ok"

    rejected = render_event(
        make_event(TID, AGENT_REVIEWER, SUBJECTS["factory.review.rejected"], {"reason": "unsafe"})
    )
    assert rejected.text == "Review rejected · unsafe"
    assert rejected.tone == "fail"


def test_repair_started_shows_attempt_and_reason():
    line = render_event(
        ev(
            AGENT_ORCHESTRATOR,
            "factory.repair.started",
            {"attempt": 2, "reason": "pytest failed:\n2 failed"},
        )
    )
    assert line.kind == "repair"
    assert line.text == "Repair 2 started · pytest failed:"
    assert line.detail == "pytest failed:\n2 failed"
    assert line.chips == ("attempt 2",)
    assert line.tone == "fail"


def test_task_completed_reports_recorded_verdicts_without_inferring_clearance():
    blocked = render_event(
        ev(
            AGENT_ORCHESTRATOR,
            "factory.task.completed",
            {"gate": "rejected", "review": "missing", "reason": "gate rejected"},
        )
    )
    assert blocked.text == (
        "Run finished · gate rejected · review missing · gate rejected"
    )
    assert blocked.tone == "muted"
    assert not blocked.chips

    allowed = render_event(
        ev(
            AGENT_ORCHESTRATOR,
            "factory.task.completed",
            {"gate": "passed", "review": "passed"},
        )
    )
    assert allowed.text == "Run finished · gate passed · review passed"
    assert allowed.tone == "muted"
    assert not allowed.chips


def test_unknown_type_and_missing_payload():
    unknown = render_event({"type": "factory.mystery", "payload": {}})
    assert unknown.kind == "unknown"
    assert unknown.text == "factory.mystery"
    assert unknown.tone == "muted"

    no_payload = render_event({"type": SUBJECTS["factory.agent.started"]})
    assert no_payload.text == "Unknown started"
    assert no_payload.detail == ""


def test_renderer_passes_markup_through_for_the_template_to_escape():
    line = render_event(
        ev(AGENT_VERIFIER, "factory.gate.rejected", {"reason": "<script>alert(1)</script>"})
    )
    assert "<script>" in line.text
    assert "<script>" in line.detail


def test_role_label():
    assert role_label("verifier") == "Gate"
    assert role_label("gate") == "Gate"
    assert role_label("builder") == "Builder"
    assert role_label("reviewer") == "Reviewer"
    assert role_label("") == "Unknown"


def test_tool_summary_paths_are_shortened():
    line = render_event(
        ev(AGENT_BUILDER, "factory.tool.call", {"tool": "Read", "summary": "Read /work/wt/src/app.py"}),
        worktree="/work/wt",
    )
    assert line.text == "Reads …/src/app.py"
    assert line.detail == "Read /work/wt/src/app.py"


def test_flow_view_documents_type_isolation_and_verdict_facts():
    events = [
        ev(AGENT_BUILDER, "factory.agent.started", {"role": "builder", "pid": 9, "worktree": "/w"}),
        ev(
            AGENT_BUILDER,
            "factory.tool.call",
            {"tool": "Read", "summary": "Read /w/app.py", "toolUseId": "call_1"},
        ),
        ev(AGENT_VERIFIER, "factory.verifier.started", {"worktree": "/w", "pid": 11}),
        ev(
            AGENT_VERIFIER,
            "factory.gate.rejected",
            {"reason": "pytest failed:\nE boom", "eventCount": 4, "diffChars": 99},
        ),
    ]
    view = flow_view(build_flow(events, worktree_root=Path("/meta")))
    builder, gate = view["cards"]
    tool = builder["lines"][1]
    assert tool["event_type"] == "tool.call"
    assert tool["detail"] == "Read /w/app.py"
    assert tool["tool_use_id"] == "call_1"
    assert "ticket" in gate["isolation"].lower()
    assert "plan" in gate["isolation"].lower()
    facts = {item["label"]: item["value"] for item in gate["facts"]}
    assert facts["PID"] == "11"
    assert facts["Events replayed"] == "4"
    assert facts["Diff size"] == "99 chars"


def test_flow_view_completion_reason_expands_failed_and_skipped_stages():
    events = [
        ev(
            AGENT_ORCHESTRATOR,
            "factory.task.created",
            {"ticketPath": "/work/t.md", "worktree": "/work/wt"},
        ),
        ev(AGENT_PLANNER, "factory.agent.started", {"role": "planner"}),
        ev(AGENT_PLANNER, "factory.agent.finished", {"role": "planner", "status": "ok"}),
        ev(AGENT_TESTER, "factory.agent.started", {"role": "tester"}),
        ev(
            AGENT_TESTER,
            "factory.agent.finished",
            {
                "role": "tester",
                "status": "error",
                "error": (
                    "Claude Code returned an error result: "
                    "Reached maximum number of turns (20) (exit code: 1)"
                ),
            },
        ),
        ev(
            AGENT_ORCHESTRATOR,
            "factory.agent.finished",
            {"role": "tester", "status": "crash", "output": "tester exit 1"},
        ),
        ev(AGENT_ORCHESTRATOR, "factory.gate.rejected", {"reason": "tester exit 1"}),
        ev(
            AGENT_ORCHESTRATOR,
            "factory.task.completed",
            {"gate": "rejected", "review": "missing", "reason": "tester exit 1"},
        ),
    ]
    detail = flow_view(build_flow(events))["outcome"]["reason_detail"]
    assert detail.startswith("gate rejected · review missing · merge blocked")
    assert "Reason: tester exit 1" in detail
    assert "Tester failed" in detail
    assert "Reached maximum number of turns (20)" in detail
    assert "  crash" not in detail
    assert "Builder: not started." in detail
    assert "Gate: no verifier process; the orchestrator published gate.rejected." in detail
    assert "Reviewer: not started." in detail


def test_flow_view_completion_reason_names_orchestrator_only_failure():
    events = [
        ev(
            AGENT_ORCHESTRATOR,
            "factory.agent.finished",
            {"role": "planner", "status": "crash", "output": "planner exit 1"},
        ),
        ev(AGENT_ORCHESTRATOR, "factory.gate.rejected", {"reason": "planner exit 1"}),
        ev(
            AGENT_ORCHESTRATOR,
            "factory.task.completed",
            {"gate": "rejected", "review": "missing", "reason": "planner exit 1"},
        ),
    ]
    detail = flow_view(build_flow(events))["outcome"]["reason_detail"]
    assert "Planner failed (stage 1)" in detail
    assert "planner exit 1" in detail
    assert "Tester: not started." in detail
    assert "Gate: no verifier process; the orchestrator published gate.rejected." in detail
    assert "Reviewer: not started." in detail


def test_flow_view_completion_reason_names_verifier_reject_and_skips_reviewer():
    events = [
        ev(AGENT_VERIFIER, "factory.verifier.started", {"pid": 11}),
        ev(
            AGENT_VERIFIER,
            "factory.gate.rejected",
            {"reason": "pytest failed:\nE boom", "eventCount": 4},
        ),
        ev(
            AGENT_ORCHESTRATOR,
            "factory.task.completed",
            {"gate": "rejected", "review": "missing", "reason": "pytest failed:"},
        ),
    ]
    detail = flow_view(build_flow(events))["outcome"]["reason_detail"]
    assert "Gate rejected" in detail
    assert "E boom" in detail
    assert "Reviewer: not started." in detail


def test_flow_view_completion_detail_is_empty_without_reason():
    view = flow_view(build_flow([ev(AGENT_ORCHESTRATOR, "factory.task.completed", {})]))
    assert view["outcome"]["reason"] == ""
    assert view["outcome"]["reason_detail"] == ""


def test_flow_view_gate_facts_include_test_command():
    events = [
        ev(
            AGENT_ORCHESTRATOR,
            "factory.task.created",
            {"testCommand": ["go", "test", "./..."]},
        ),
        ev(AGENT_VERIFIER, "factory.verifier.started", {"pid": 11}),
        ev(
            AGENT_VERIFIER,
            "factory.gate.rejected",
            {"reason": "tests failed:\nE boom", "eventCount": 4, "diffChars": 99},
        ),
    ]
    view = flow_view(build_flow(events, worktree_root=Path("/meta")))
    gate = next(c for c in view["cards"] if c["role"] == "Gate")
    facts = {item["label"]: item["value"] for item in gate["facts"]}
    assert facts["Test command"] == "go test ./..."


def test_flow_view_gate_falls_back_to_payload_test_command():
    events = [
        ev(AGENT_ORCHESTRATOR, "factory.task.created", {}),
        ev(AGENT_VERIFIER, "factory.verifier.started", {"pid": 11}),
        ev(
            AGENT_VERIFIER,
            "factory.gate.passed",
            {"reason": "tests passed", "testCommand": ["go", "test", "./..."], "exitCode": 0},
        ),
    ]
    view = flow_view(build_flow(events, worktree_root=Path("/meta")))
    gate = next(c for c in view["cards"] if c["role"] == "Gate")
    facts = {item["label"]: item["value"] for item in gate["facts"]}
    assert facts["Test command"] == "go test ./..."


def test_output_event_renders_chars_and_hash():
    line = render_event(
        ev(
            AGENT_VERIFIER,
            "factory.output.published",
            {
                "role": "gate",
                "kind": "tests",
                "path": "/work/wt/_meta/task-a/outputs/gate-tests.log",
                "chars": 1234,
                "sha256": "abcdef1234567890",
            },
        )
    )
    assert line.kind == "output"
    assert line.text == "Test output captured · 1,234 chars · sha abcdef12"
    assert line.chips == ("tests",)


def test_command_requested_renders_ui_run():
    line = render_event(
        ev(
            AGENT_ORCHESTRATOR,
            "factory.command.requested",
            {
                "repo": "/work/examples/target",
                "reviewMode": "strict",
                "maxTurns": 20,
                "timeout": 600,
                "researcher": True,
            },
        )
    )
    assert line.kind == "command"
    assert line.text == (
        "Run requested via UI · repo target · review strict · max 20 turns"
        " · timeout 600s · researcher"
    )
    assert line.chips == ("ui",)
    assert line.tone == "run"


def test_command_rejected_renders_reason():
    line = render_event(
        ev(
            AGENT_ORCHESTRATOR,
            "factory.command.rejected",
            {"reason": "repo not allowed"},
        )
    )
    assert line.kind == "command"
    assert line.text == "Run request rejected · repo not allowed"
    assert line.tone == "fail"


def test_command_requested_renders_repair():
    line = render_event(
        ev(
            AGENT_ORCHESTRATOR,
            "factory.command.requested",
            {
                "command": "run.repair",
                "repo": "/work/examples/target",
                "reviewMode": "strict",
                "repairOf": "task-b",
                "repairReason": "gate rejected: missing add()",
            },
        )
    )
    assert line.kind == "command"
    assert line.text == (
        "Repair requested via UI · repo target · review strict"
        " · gate rejected: missing add()"
    )
    assert line.detail == "gate rejected: missing add()"
    assert line.chips == ("ui", "repair")


def test_task_cancelled_renders_source_and_reason():
    line = render_event(
        ev(
            "monitor",
            "factory.task.cancelled",
            {"reason": "cancelled from the monitor", "source": "monitor", "exitCode": 143},
        )
    )
    assert line.kind == "command"
    assert line.text == (
        "Run cancelled · by monitor · exit 143 · cancelled from the monitor"
    )
    assert line.tone == "fail"
    assert line.chips == ("cancelled",)


def test_task_paused_and_resumed_render():
    paused = render_event(ev("monitor", "factory.task.paused", {"reason": "hold"}))
    assert paused.text == "Run paused · hold"
    assert paused.tone == "run"
    resumed = render_event(ev("monitor", "factory.task.resumed", {}))
    assert resumed.text == "Run resumed"
    assert resumed.tone == "ok"
