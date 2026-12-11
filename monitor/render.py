"""One event, one sentence.

The renderer is a pure function so the wording is testable without a browser.
It never invents data: a missing field leaves a gap, an unknown type falls back
to the raw name. Jinja only lays the line out.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from events.schema import SUBJECTS
from monitor.flow import (
    ROLE_ORDER,
    Flow,
    StageInput,
    StageRun,
    first_line,
    format_bytes,
    format_clock,
    format_count,
    format_duration,
    format_relative,
    parse_timestamp,
    path_scope,
    shorten_path,
    shrink_in_text,
)
from monitor.status import STALE_AFTER_S
from monitor.strategies import (
    strategy_allows_apply,
    strategy_output_terminal,
    strategy_roles,
)

_ROLE_LABEL = {
    "researcher": "Researcher",
    "planner": "Planner",
    "tester": "Tester",
    "builder": "Builder",
    "verifier": "Gate",
    "gate": "Gate",
    "reviewer": "Reviewer",
    "orchestrator": "Orchestrator",
    "human": "Human",
    "triage": "Triage",
}

_TOOL_VERB = {
    "read": "Reads",
    "write": "Writes",
    "edit": "Edits",
    "notebookedit": "Edits",
    "bash": "Runs",
    "grep": "Searches",
    "glob": "Lists",
    "webfetch": "Fetches",
    "websearch": "Searches",
}


@dataclass(frozen=True)
class EventLine:
    kind: str
    text: str
    detail: str = ""
    tone: str = "muted"
    chips: tuple[str, ...] = ()


def role_label(role: str | None) -> str:
    raw = str(role or "")
    return _ROLE_LABEL.get(raw, raw.capitalize() or "Unknown")


def _role_of(event: dict[str, Any]) -> str:
    payload = event.get("payload") or {}
    role = str(payload.get("role") or event.get("agentId") or "")
    return "gate" if role == "verifier" else role


def _status_tone(status: str) -> str:
    value = str(status or "").lower()
    if value == "ok":
        return "ok"
    if value in {"timeout", "crash", "error", "failed"}:
        return "fail"
    return "muted"


def _status_text(status: str | None, exit_code: Any = None) -> str:
    value = str(status or "").lower()
    if value == "timeout":
        return "timed out"
    if value in {"crash", "error"}:
        if exit_code is not None:
            return f"crashed (exit {exit_code})"
        return "crashed"
    if value:
        return value
    return "finished"


def _split_summary(summary: str) -> tuple[str, list[str]]:
    """Split `Read path content_chars=12` into body and extra chips."""
    parts = str(summary or "").split()
    extras: list[str] = []
    while len(parts) > 1:
        key, sep, value = parts[-1].partition("=")
        if sep and key == "content_chars" and value.isdigit():
            extras.insert(0, f"content {format_count(int(value))} chars")
            parts.pop()
            continue
        break
    return " ".join(parts), extras


def _tool_text(
    tool: str,
    summary: str,
    *,
    worktree: str | None = None,
    sidecar_dir: str | None = None,
) -> tuple[str, list[str]]:
    body, extras = _split_summary(summary)
    tokens = body.split()
    if tokens and tokens[0].lower() == tool.lower():
        body = body[len(tokens[0]) :].strip()
    body = shrink_in_text(body, worktree=worktree, sidecar_dir=sidecar_dir)
    verb = _TOOL_VERB.get(tool.lower(), tool)
    return (f"{verb} {body}" if body else verb), extras


def _path(path: str | None, *, worktree: str | None, sidecar_dir: str | None) -> str:
    return shorten_path(path, worktree=worktree, sidecar_dir=sidecar_dir)


def render_event(
    event: dict[str, Any],
    *,
    worktree: str | None = None,
    sidecar_dir: str | None = None,
) -> EventLine:
    event_type = str(event.get("type") or "")
    payload = event.get("payload") or {}
    role = _role_of(event)
    label = role_label(role)

    if event_type == SUBJECTS["factory.task.created"]:
        ticket = payload.get("ticketPath")
        ticket_name = ticket.rsplit("/", 1)[-1] if ticket else None
        text = f"Task created from {ticket_name}" if ticket_name else "Task created"
        return EventLine(
            kind="task",
            text=text,
            detail=str(ticket or ""),
            tone="muted",
            chips=("ticket",) if ticket else (),
        )

    if event_type == SUBJECTS["factory.agent.started"]:
        bits = [f"{label} started"]
        pid = payload.get("pid")
        if pid is not None:
            bits.append(f"PID {pid}")
        path = payload.get("worktree")
        if path:
            bits.append(_path(str(path), worktree=worktree, sidecar_dir=sidecar_dir))
        detail = str(path) if path else ""
        return EventLine(kind="started", text=" · ".join(bits), detail=detail, tone="run")

    if event_type == SUBJECTS["factory.agent.finished"]:
        status = payload.get("status")
        text = f"{label} {_status_text(status, payload.get('exitCode'))}"
        detail = str(payload.get("output") or payload.get("error") or "")
        return EventLine(
            kind="finished",
            text=text,
            detail=detail,
            tone=_status_tone(str(status or "")),
        )

    if event_type == SUBJECTS["factory.verifier.started"]:
        bits = ["Gate started"]
        pid = payload.get("pid")
        if pid is not None:
            bits.append(f"PID {pid}")
        path = payload.get("worktree")
        if path:
            bits.append(_path(str(path), worktree=worktree, sidecar_dir=sidecar_dir))
        detail = str(path) if path else ""
        return EventLine(kind="started", text=" · ".join(bits), detail=detail, tone="run")

    if event_type == SUBJECTS["factory.tool.call"]:
        tool = str(payload.get("tool") or "unknown")
        summary = str(payload.get("summary") or "")
        text, extras = _tool_text(
            tool, summary, worktree=worktree, sidecar_dir=sidecar_dir
        )
        chips = ["call attempted"]
        if tool.lower() == "bash":
            chips.append("no result event")
        return EventLine(
            kind="tool",
            text=text,
            detail=summary,
            tone="muted",
            chips=tuple(chips + extras),
        )

    if event_type == SUBJECTS["factory.file.changed"]:
        path = payload.get("path")
        short = _path(str(path or ""), worktree=worktree, sidecar_dir=sidecar_dir)
        bits = [f"Changed {short}" if short else "Changed a file"]
        size = payload.get("diffSize")
        if isinstance(size, int):
            bits.append(f"diff {format_bytes(size)}")
        digest = payload.get("diffHash")
        if digest:
            bits.append(f"sha {str(digest)[:8]}")
        return EventLine(
            kind="file",
            text=" · ".join(bits),
            detail=str(path or ""),
            tone="muted",
            chips=("file",),
        )

    if event_type == SUBJECTS["factory.plan.published"]:
        return _artifact_line(
            "Plan",
            payload,
            worktree=worktree,
            sidecar_dir=sidecar_dir,
            kind="plan",
            chip="plan",
        )

    if event_type == SUBJECTS["factory.research.published"]:
        return _artifact_line(
            "Research",
            payload,
            worktree=worktree,
            sidecar_dir=sidecar_dir,
            kind="research",
            chip="research",
        )

    if event_type == SUBJECTS["factory.gate.passed"]:
        return _verdict_line("Gate passed", payload, tone="ok", kind="gate")

    if event_type == SUBJECTS["factory.gate.rejected"]:
        return _verdict_line("Gate rejected", payload, tone="fail", kind="gate")

    if event_type == SUBJECTS["factory.review.passed"]:
        line = _verdict_line("Review passed", payload, tone="ok", kind="review")
        return _with_review_warning(line, payload)

    if event_type == SUBJECTS["factory.review.rejected"]:
        return _verdict_line("Review rejected", payload, tone="fail", kind="review")

    if event_type == SUBJECTS["factory.triage.assessed"]:
        return _triage_assessed_line(
            payload, worktree=worktree, sidecar_dir=sidecar_dir
        )

    if event_type == SUBJECTS["factory.triage.decided"]:
        return _triage_line(payload, rejected=False)

    if event_type == SUBJECTS["factory.triage.rejected"]:
        return _triage_line(payload, rejected=True)

    if event_type == SUBJECTS["factory.repair.started"]:
        attempt = payload.get("attempt")
        reason = str(payload.get("reason") or "")
        head = f"Repair {attempt} started" if attempt is not None else "Repair started"
        text = f"{head} · {first_line(reason)}" if reason else head
        return EventLine(
            kind="repair",
            text=text,
            detail=reason,
            tone="fail",
            chips=(f"attempt {attempt}",) if attempt is not None else (),
        )

    if event_type == SUBJECTS["factory.task.completed"]:
        gate = str(payload.get("gate") or "pending")
        review = str(payload.get("review") or "missing")
        allowed = gate == "passed" and review == "passed"
        reason = str(payload.get("reason") or "")
        text = (
            f"Run finished · Merge allowed: {'YES' if allowed else 'NO'}"
            f" · gate {gate} · review {review}"
        )
        if reason:
            text = f"{text} · {first_line(reason)}"
        return EventLine(
            kind="completed",
            text=text,
            detail=reason,
            tone="ok" if allowed else "fail",
            chips=("merge allowed",) if allowed else ("merge blocked",),
        )

    if event_type == SUBJECTS["factory.output.published"]:
        kind = str(payload.get("kind") or "output")
        label = _OUTPUT_LABEL.get(kind, "Output")
        bits = [f"{label} captured"]
        chars = payload.get("chars")
        if isinstance(chars, int):
            bits.append(f"{format_count(chars)} chars")
        digest = str(payload.get("sha256") or "")
        if digest:
            bits.append(f"sha {digest[:8]}")
        if payload.get("truncated"):
            bits.append("tail kept")
        if payload.get("timedOut"):
            bits.append("timeout")
        return EventLine(
            kind="output",
            text=" · ".join(bits),
            detail=str(payload.get("path") or ""),
            tone="muted",
            chips=(kind,),
        )

    if event_type == SUBJECTS["factory.command.requested"]:
        command = str(payload.get("command") or "run.started")
        repair = command == "run.repair"
        bits = ["Repair requested via UI" if repair else "Run requested via UI"]
        repo = str(payload.get("repo") or "")
        if repo:
            bits.append(f"repo {Path(repo).name}")
        mode = str(payload.get("reviewMode") or "")
        if mode:
            bits.append(f"review {mode}")
        turns = payload.get("maxTurns")
        if isinstance(turns, int):
            bits.append(f"max {turns} turns")
        timeout = payload.get("timeout")
        if isinstance(timeout, int):
            bits.append(f"timeout {timeout}s")
        research_mode = str(payload.get("researchMode") or "")
        if research_mode:
            bits.append(f"research {research_mode}")
        if payload.get("researcher"):
            bits.append("researcher")
        repair_reason = str(payload.get("repairReason") or "")
        if repair and repair_reason:
            bits.append(first_line(repair_reason))
        return EventLine(
            kind="command",
            text=" · ".join(bits),
            detail=repair_reason if repair else "",
            tone="run",
            chips=("ui", "repair") if repair else ("ui",),
        )

    if event_type == SUBJECTS["factory.command.rejected"]:
        reason = str(payload.get("reason") or "")
        head = first_line(reason)
        text = f"Run request rejected · {head}" if head else "Run request rejected"
        return EventLine(kind="command", text=text, detail=reason, tone="fail")

    if event_type == SUBJECTS["factory.task.cancelled"]:
        reason = str(payload.get("reason") or "")
        head = first_line(reason)
        bits = ["Run cancelled"]
        source = str(payload.get("source") or "")
        if source:
            bits.append(f"by {source}")
        exit_code = payload.get("exitCode")
        if exit_code is not None:
            bits.append(f"exit {exit_code}")
        if head:
            bits.append(head)
        return EventLine(
            kind="command",
            text=" · ".join(bits),
            detail=reason,
            tone="fail",
            chips=("cancelled",),
        )

    if event_type in {
        SUBJECTS["factory.task.paused"],
        SUBJECTS["factory.task.resumed"],
    }:
        paused = event_type == SUBJECTS["factory.task.paused"]
        reason = str(payload.get("reason") or "")
        head = first_line(reason)
        word = "Run paused" if paused else "Run resumed"
        return EventLine(
            kind="command",
            text=f"{word} · {head}" if head else word,
            detail=reason,
            tone="run" if paused else "ok",
        )

    return EventLine(
        kind="unknown",
        text=event_type or "Unknown event",
        detail=str(payload),
        tone="muted",
    )


def _classification_chips(source: dict[str, Any]) -> list[str]:
    """Display chips for the classification keys a payload carries."""
    chips: list[str] = []
    for key in ("workIntent", "artifactType", "effortClass", "architectureShape"):
        value = source.get(key)
        if value is not None and str(value):
            chips.append(f"{key} {value}")
    if source.get("needsResearch") is not None:
        chips.append(
            "needs research" if source.get("needsResearch") else "no research"
        )
    return chips


def _triage_assessed_line(
    payload: dict[str, Any], *, worktree: str | None, sidecar_dir: str | None
) -> EventLine:
    bits = ["Triage assessed"]
    short = _path(str(payload.get("path") or ""), worktree=worktree, sidecar_dir=sidecar_dir)
    if short:
        bits.append(short)
    chars = payload.get("chars")
    if isinstance(chars, int):
        bits.append(f"{format_count(chars)} chars")
    digest = str(payload.get("sha256") or "")
    if digest:
        bits.append(f"sha {digest[:8]}")
    return EventLine(
        kind="triage",
        text=" · ".join(bits),
        detail=str(payload.get("path") or ""),
        tone="ok",
        chips=tuple(_classification_chips(payload)),
    )


def _triage_line(payload: dict[str, Any], *, rejected: bool) -> EventLine:
    """One sentence for a triage decision (spec §6).

    Deterministic: every present field becomes a ``key value`` bit in a
    fixed order (strategy, source, outcome, reasonCode, reason), so the
    same payload always renders the same line.
    """
    bits = ["Triage rejected" if rejected else "Triage decided"]
    strategy = str(payload.get("strategyId") or "")
    if strategy:
        bits.append(f"strategy {strategy}")
    source = str(payload.get("source") or "")
    if source:
        bits.append(f"source {source}")
    outcome = str(payload.get("outcome") or "")
    if rejected:
        outcome = outcome or "reject"
    if outcome:
        bits.append(f"outcome {outcome}")
    reason_code = str(payload.get("reasonCode") or "")
    if reason_code:
        bits.append(f"reason {reason_code}")
    reason = str(payload.get("reason") or "")
    head = first_line(reason)
    if head:
        bits.append(head)
    if rejected:
        tone = "fail"
    elif outcome == "needs_human":
        tone = "run"
    elif outcome == "reject":
        tone = "fail"
    else:
        tone = "ok"
    chips: list[str] = []
    if strategy:
        chips.append(strategy)
    if reason_code:
        chips.append(reason_code)
    classification = payload.get("classification")
    if isinstance(classification, dict):
        for key in ("effortClass", "architectureShape", "scope", "risk"):
            value = classification.get(key)
            if value is not None and str(value):
                bits.append(f"{key} {value}")
                chips.append(f"{key} {value}")
        chips.extend(_classification_chips(classification))
    elif rejected:
        for key in ("effortClass", "architectureShape"):
            value = payload.get(key)
            if value is not None and str(value):
                bits.append(f"{key} {value}")
                chips.append(f"{key} {value}")
    return EventLine(
        kind="triage",
        text=" · ".join(bits),
        detail=reason,
        tone=tone,
        chips=tuple(dict.fromkeys(chips)),
    )


def _artifact_line(
    word: str,
    payload: dict[str, Any],
    *,
    worktree: str | None,
    sidecar_dir: str | None,
    kind: str,
    chip: str,
) -> EventLine:
    path = payload.get("path")
    chars = payload.get("chars")
    bits = [f"{word} published"]
    if isinstance(chars, int):
        bits.append(f"{format_count(chars)} chars")
    short = _path(str(path or ""), worktree=worktree, sidecar_dir=sidecar_dir)
    if short:
        bits.append(short)
    return EventLine(
        kind=kind,
        text=" · ".join(bits),
        detail=str(path or ""),
        tone="ok",
        chips=(chip,),
    )


def _verdict_line(word: str, payload: dict[str, Any], *, tone: str, kind: str) -> EventLine:
    reason = str(payload.get("reason") or "")
    head = first_line(reason)
    text = f"{word} · {head}" if head else word
    chips: list[str] = []
    replayed = payload.get("eventCount")
    if isinstance(replayed, int):
        chips.append(f"read {format_count(replayed)} events")
    diff_chars = payload.get("diffChars")
    if isinstance(diff_chars, int):
        chips.append(f"diff {format_count(diff_chars)} chars")
    return EventLine(kind=kind, text=text, detail=reason, tone=tone, chips=tuple(chips))


def _with_review_warning(line: EventLine, payload: dict[str, Any]) -> EventLine:
    reason = str(payload.get("reason") or "").lower()
    if "anthropic_api_key" not in reason and "no review line" not in reason:
        return line
    return EventLine(
        kind=line.kind,
        text=line.text,
        detail=line.detail,
        tone=line.tone,
        chips=line.chips + ("pass without model review",),
    )


_OUTPUT_LABEL = {
    "tests": "Test output",
    "agent": "Agent console",
    "review": "Review transcript",
    "output": "Output",
}

_SCOPE_LABEL = {
    "worktree": "git worktree",
    "sidecar": "sidecar (inside worktree)",
    "outside": "outside worktree",
}

_INPUT_LABEL = {
    "ticket": "Ticket",
    "classification": "Classification",
    "plan": "Plan",
    "research": "Research",
    "repair": "Repair reason",
    "evidence": "Worktree evidence",
    "reason": "Reason",
}

_RUN_TONE = {
    "ok": "ok",
    "passed": "ok",
    "failed": "fail",
    "timeout": "fail",
    "rejected": "fail",
    "running": "run",
    "repair": "run",
    "needs_human": "run",
    "approved": "ok",
    "invalid": "fail",
    "cancelled": "fail",
}


def _run_tone(status: str) -> str:
    return _RUN_TONE.get(str(status or ""), "muted")


def _run_summary(run: StageRun) -> str:
    if run.role == "triage":
        return first_line(run.result) or run.status
    if run.role == "repair":
        return first_line(run.result) or "repair requested"
    if run.role == "human":
        return f"{run.status} · {first_line(run.result)}" if run.result else run.status
    bits: list[str] = []
    if run.tool_calls:
        bits.append(f"{len(run.tool_calls)} calls")
    if run.file_changes:
        count = len(run.file_changes)
        bits.append(f"{count} file" + ("" if count == 1 else "s"))
    if run.outputs:
        kind = run.outputs[-1].kind
        bits.append(f"{kind.capitalize()} published")
    if not bits:
        bits.append(first_line(run.result) or run.status)
    return " · ".join(bits)


def _tool_counts(run: StageRun) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for call in run.tool_calls:
        counts[call.tool] = counts.get(call.tool, 0) + 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [{"tool": tool, "count": count} for tool, count in ordered[:8]]


def _path_view(
    path: str | None, *, worktree: str | None, sidecar_dir: str | None
) -> dict[str, Any]:
    if not path:
        return {"path": "", "full": "", "scope": ""}
    return {
        "path": shorten_path(path, worktree=worktree, sidecar_dir=sidecar_dir),
        "full": str(path),
        "scope": _SCOPE_LABEL.get(
            path_scope(path, worktree=worktree, sidecar_dir=sidecar_dir), ""
        ),
    }


def _input_view(
    item: StageInput, *, worktree: str | None, sidecar_dir: str | None
) -> dict[str, Any]:
    view = _path_view(item.path, worktree=worktree, sidecar_dir=sidecar_dir)
    view.update(
        {
            "kind": item.kind,
            "label": _INPUT_LABEL.get(item.kind, item.kind.capitalize()),
            "chars": format_count(item.chars),
            "reason": item.reason or "",
        }
    )
    return view


def _event_type_label(event_type: str | None) -> str:
    name = str(event_type or "")
    return name[8:] if name.startswith("factory.") else name


def _line_view(event: dict[str, Any], *, worktree: str | None, sidecar_dir: str | None) -> dict[str, Any]:
    line = render_event(event, worktree=worktree, sidecar_dir=sidecar_dir)
    payload = event.get("payload") or {}
    tool_use_id = str(payload.get("toolUseId") or "")
    return {
        "time": format_clock(event.get("timestamp")),
        "text": line.text,
        "detail": line.detail,
        "tone": line.tone,
        "kind": line.kind,
        "chips": line.chips,
        "event": event,
        "event_type": _event_type_label(event.get("type")),
        "tool_use_id": tool_use_id,
    }


_ISOLATION = (
    "Sees the worktree and the event stream. Does not receive the ticket or the plan."
)


def _run_facts(run: StageRun, *, test_command: Sequence[str] = ()) -> list[dict[str, str]]:
    facts: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(label: str, value: str) -> None:
        if not value or label in seen:
            return
        seen.add(label)
        facts.append({"label": label, "value": value})

    if run.attempt > 1:
        add("Attempt", str(run.attempt))
    if run.source == "orchestrator":
        add("Source", "orchestrator event")
    if run.started_at:
        add("Started", str(run.started_at))
    if run.finished_at:
        add("Finished", str(run.finished_at))
    if run.duration_s is not None:
        add("Duration", format_duration(run.duration_s))
    command = tuple(test_command)
    for event in run.events:
        payload = event.get("payload") or {}
        if payload.get("pid") is not None:
            add("PID", str(payload["pid"]))
        if payload.get("worktree"):
            add("Worktree", str(payload["worktree"]))
        if isinstance(payload.get("eventCount"), int):
            add("Events replayed", format_count(payload["eventCount"]))
        if isinstance(payload.get("diffChars"), int):
            add("Diff size", f"{format_count(payload['diffChars'])} chars")
        raw_command = payload.get("testCommand")
        if not command and isinstance(raw_command, list):
            command = tuple(str(part) for part in raw_command)
    if command:
        add("Test command", " ".join(command))
    return facts


_FAILED_STATUSES = {"failed", "timeout", "rejected"}
_GENERIC_DETAILS = {"crash", "error", "timeout"}


def _stage_detail_lines(detail: str) -> list[str]:
    """Keep the informative lines of a stage result.

    The orchestrator republishes a bare status such as ``crash`` after the
    agent already reported the real error. Drop that duplicate when other
    lines carry the message.
    """
    lines = [line for line in detail.splitlines() if line.strip()]
    if len(lines) <= 1:
        return lines
    kept = [
        line
        for line in lines
        if line.strip().lower() not in _GENERIC_DETAILS
        and not line.strip().startswith("crash (exit ")
    ]
    return kept or lines


def _completion_detail(flow: Flow) -> str:
    """Expand the recorded completion reason with failed and skipped stages.

    The event payload carries the orchestrator's short reason. The flow knows
    which stage failed and which stages never started, so the monitor can show
    both without inventing data.
    """
    outcome = flow.outcome
    if not outcome.reason:
        if outcome.review == "needs_human":
            if outcome.human == "missing":
                return (
                    f"gate {outcome.gate} · review needs_human · "
                    "waiting for a human decision"
                )
            return (
                f"gate {outcome.gate} · review needs_human · "
                f"human {outcome.human}"
            )
        return ""

    if outcome.cancelled:
        verdict = "run cancelled"
    elif outcome.review == "needs_human" and outcome.human == "missing":
        verdict = "waiting for a human decision"
    else:
        verdict = "merge allowed" if outcome.merge_allowed else "merge blocked"
    if _output_terminal(flow):
        # An output terminal promises no merge; naming it "blocked" would
        # read as a failure even when the run succeeded.
        verdict = "output published"
    reason_lines = outcome.reason.splitlines() or [outcome.reason]
    lines = [
        f"gate {outcome.gate} · review {outcome.review} · {verdict}",
        "",
        f"Reason: {reason_lines[0]}",
    ]
    lines.extend(f"  {line}" for line in reason_lines[1:])

    numbered = [
        (number, run)
        for number, run in enumerate(flow.runs, start=1)
        if run.role != "repair"
    ]
    by_role: dict[str, list[tuple[int, StageRun]]] = {}
    for number, run in numbered:
        by_role.setdefault(run.role, []).append((number, run))
    failed: list[tuple[int, StageRun]] = []
    for runs in by_role.values():
        agents = [entry for entry in runs if entry[1].source == "agent"]
        number, run = agents[-1] if agents else runs[-1]
        # Orchestrator-published gate outcomes are reported with the skipped stages.
        if run.role == "gate" and run.source == "orchestrator":
            continue
        if run.status in _FAILED_STATUSES:
            failed.append((number, run))
    failed.sort(key=lambda entry: entry[0])

    for number, run in failed:
        duration = format_duration(run.duration_s)
        suffix = f" after {duration}" if duration else ""
        lines.extend(["", f"{role_label(run.role)} {run.status}{suffix} (stage {number})"])
        detail = run.result_detail or run.result
        lines.extend(f"  {line}" for line in _stage_detail_lines(detail))

    skipped: list[str] = []
    catalog_roles = strategy_roles(flow.context.strategy_id or "")
    # Strategy runs only name stages the strategy actually has; legacy
    # runs (and unknown ids) keep the full ROLE_ORDER scan.
    expected_roles = catalog_roles if catalog_roles is not None else ROLE_ORDER
    for role in expected_roles:
        if role in {"researcher", "triage"}:
            # Optional stages: their absence says nothing about the run.
            # The triage card appears only when the run actually triaged.
            continue
        role_runs = [run for number, run in numbered if run.role == role]
        if not role_runs:
            skipped.append(f"{role_label(role)}: not started.")
        elif role == "gate" and all(run.source == "orchestrator" for run in role_runs):
            skipped.append(
                f"Gate: no verifier process; the orchestrator published gate.{outcome.gate}."
            )
    if skipped:
        lines.append("")
        lines.extend(skipped)
    return "\n".join(lines)


_STEP_DONE = {"ok", "passed", "approved"}
_STEP_FAIL = {"failed", "timeout", "rejected", "invalid", "cancelled"}


def _output_terminal(flow: Flow) -> bool:
    """True when the run reached its strategy's output terminal.

    A completed run of an ``output``-terminal strategy without a triage
    outcome (research-only, test-only): the output is the result and no
    merge is promised.
    """
    return (
        strategy_output_terminal(flow.context.strategy_id or "")
        and flow.outcome.completed
        and not (flow.outcome.triage_outcome or flow.context.triage_outcome)
    )


def _step_state(status: str) -> tuple[str, str]:
    """(symbol, tone) for one pipeline step."""
    value = str(status or "").lower()
    if value in _STEP_DONE:
        return "✓", "ok"
    if value in _STEP_FAIL:
        return "✗", "fail"
    if value in {"running", "repair"}:
        return "▶", "run"
    if value == "needs_human":
        return "⏳", "run"
    if value == "incomplete":
        return "✗", "fail"
    return "○", "muted"


# Stepper roles derive from the strategy catalog stages.
_FULL_STEP_ROLES = (
    "triage",
    "researcher",
    "planner",
    "tester",
    "builder",
    "gate",
    "reviewer",
)


def _stepper(flow: Flow, cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fixed pipeline stepper derived from the stage cards.

    The pipeline is linear with repair loops, so a flat stepper (GitHub
    Actions / Argo style) reads truer than a DAG graph. Each step links
    to the last card of its role. When the run carries a known strategy,
    the step list follows the strategy (spec §9); legacy runs without a
    strategy field keep the researcher-only-when-present behaviour.
    """
    by_role: dict[str, dict[str, Any]] = {}
    for entry in cards:
        by_role[str(entry["role"]).lower()] = entry
    steps: list[dict[str, Any]] = []

    def add(label: str, card: dict[str, Any] | None, status: str) -> None:
        symbol, tone = _step_state(status)
        steps.append(
            {
                "label": label,
                "status": status,
                "symbol": symbol,
                "tone": tone,
                "duration": card["duration"] if card else "",
                "anchor": f"#stage-{card['number']}" if card else "",
                "attempt": card["attempt"] if card else 0,
            }
        )

    strategy_id = flow.context.strategy_id
    outcome = flow.outcome
    # A rejected run (or a planner needs_human escalation) renders one
    # Triage step instead of the stage list (spec §9).
    triage_outcome = outcome.triage_outcome or flow.context.triage_outcome
    if strategy_id == "reject" or triage_outcome == "reject":
        triage_status = "rejected"
    elif triage_outcome == "needs_human":
        triage_status = "needs_human"
    else:
        triage_status = ""
    if triage_status:
        add("Triage", by_role.get("triage"), triage_status)
        return steps

    roles = strategy_roles(strategy_id or "")
    if roles is not None and strategy_id != "implement":
        role_order = roles
        allow_apply = strategy_allows_apply(strategy_id or "")
    else:
        role_order = _FULL_STEP_ROLES
        allow_apply = True
    for role in role_order:
        card = by_role.get(role)
        if card is None and role in {"researcher", "triage"}:
            continue
        add(_ROLE_LABEL[role], card, str(card["status"]) if card else "pending")
    needs_human_step = outcome.review == "needs_human" or "human" in by_role
    if needs_human_step:
        human_status = (
            "needs_human" if outcome.human == "missing" else outcome.human
        )
        add("Human", by_role.get("human"), human_status)
    if allow_apply:
        if outcome.merge_allowed:
            apply_status = "ok"
        elif outcome.completed:
            apply_status = "rejected"
        else:
            apply_status = "pending"
        add("Apply", None, apply_status)
    return steps


def _flow_progress(
    flow: Flow,
    steps: list[dict[str, Any]],
    cards: list[dict[str, Any]],
    *,
    now: datetime | None,
    last_event_dt: datetime | None,
) -> dict[str, Any]:
    """Progress-bar derivation twin of monitor.status.progress_view.

    The Apply step is excluded so the flow bar and the header/dashboard
    bars (derived from role states) show the same numbers on one page.
    Without an injected ``now`` the last event timestamp stands in, so a
    running stage reports elapsed up to its latest event.
    """
    core = [step for step in steps if step["label"] != "Apply"]
    total = len(core)
    finished = sum(1 for step in core if step["tone"] in {"ok", "fail"})
    awaiting = flow.outcome.review == "needs_human" and flow.outcome.human == "missing"
    settled = flow.outcome.completed and not awaiting
    percent = 100 if settled else (round(100 * finished / total) if total else 0)
    if settled:
        # The bar reads 100%; the step count must not contradict it.
        finished = total
    running = next((step for step in core if step["tone"] == "run"), None)
    if flow.outcome.cancelled:
        current_label = "Cancelled"
    elif awaiting:
        current_label = "Human decision"
    elif settled:
        # Output-terminal strategies (research-only, test-only) read Done
        # (spec §6), like the status.py progress twin; a rejected triage
        # stays fail.
        if _output_terminal(flow):
            current_label = "Done"
        else:
            current_label = "Done" if flow.outcome.merge_allowed else "Finished"
    elif running is not None:
        current_label = str(running["label"])
    else:
        current_label = "Queued"
    running_card = next(
        (card for card in reversed(cards) if card["status"] == "running"), None
    )
    elapsed = str(running_card["elapsed"]) if running_card else ""
    effective_now = now or last_event_dt
    idle_s: float | None = None
    if not settled and effective_now is not None and last_event_dt is not None:
        if effective_now.tzinfo is None:
            effective_now = effective_now.replace(tzinfo=timezone.utc)
        last_dt = last_event_dt
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        delta = (effective_now - last_dt).total_seconds()
        idle_s = delta if delta >= 0 else None
    stale = bool(
        not settled
        and not awaiting
        and idle_s is not None
        and idle_s >= STALE_AFTER_S
    )
    return {
        "percent": percent,
        "finished_steps": finished,
        "total_steps": total,
        "active": not settled,
        "current_label": current_label,
        "stage": current_label.lower(),
        "tone": "ok"
        if flow.outcome.merge_allowed or _output_terminal(flow)
        else ("fail" if settled else "run"),
        "elapsed_s": None,
        "elapsed": elapsed,
        "idle_s": idle_s,
        "idle_label": format_relative(
            last_event_dt.isoformat() if last_event_dt else None, now=effective_now
        ),
        "idle_duration": format_duration(idle_s),
        "stale": stale,
        "last_event_at": last_event_dt.isoformat() if last_event_dt else "",
    }


def flow_view(flow: Flow, *, now: datetime | None = None) -> dict[str, Any]:
    """Template-ready view of a Flow. Strings stay pre-formatted."""
    context = flow.context
    worktree = context.worktree
    sidecar = context.sidecar_dir
    total_s = flow.duration_s or 0.0
    created_dt = parse_timestamp(flow.created_at)
    last_event_dt: datetime | None = None
    for run in flow.runs:
        for event in run.events:
            stamp = parse_timestamp(event.get("timestamp"))
            if stamp is not None and (last_event_dt is None or stamp >= last_event_dt):
                last_event_dt = stamp
    effective_now = now or last_event_dt or created_dt
    cards: list[dict[str, Any]] = []
    for number, run in enumerate(flow.runs, start=1):
        dur_pct = 0.0
        off_pct = 0.0
        started_dt = parse_timestamp(run.started_at)
        elapsed = ""
        if run.status == "running" and started_dt is not None and effective_now is not None:
            start_dt = started_dt
            ref = effective_now
            if start_dt.tzinfo is None:
                start_dt = start_dt.replace(tzinfo=timezone.utc)
            if ref.tzinfo is None:
                ref = ref.replace(tzinfo=timezone.utc)
            delta = (ref - start_dt).total_seconds()
            if delta >= 0:
                elapsed = format_duration(delta)
        if total_s > 0:
            if run.duration_s:
                dur_pct = round(min(100.0, 100.0 * run.duration_s / total_s), 1)
            if started_dt is not None and created_dt is not None:
                off_pct = round(
                    max(0.0, min(100.0, 100.0 * (started_dt - created_dt).total_seconds() / total_s)),
                    1,
                )
        cards.append(
            {
                "number": number,
                "role": role_label(run.role),
                "attempt": run.attempt,
                "status": run.status,
                "tone": _run_tone(run.status),
                "duration": format_duration(run.duration_s),
                "elapsed": elapsed,
                "duration_pct": dur_pct,
                "offset_pct": off_pct,
                "started": format_clock(run.started_at),
                "finished": format_clock(run.finished_at),
                "source": run.source,
                "summary": _run_summary(run),
                "counts": _tool_counts(run),
                "lines": [
                    _line_view(event, worktree=worktree, sidecar_dir=sidecar)
                    for event in run.events
                ],
                "inputs": [
                    _input_view(item, worktree=worktree, sidecar_dir=sidecar)
                    for item in run.inputs
                ],
                "outputs": [
                    _input_view(item, worktree=worktree, sidecar_dir=sidecar)
                    for item in run.outputs
                ],
                "artifacts": [
                    {
                        **_path_view(change.path, worktree=worktree, sidecar_dir=sidecar),
                        "size": format_bytes(change.diff_size),
                        "hash": change.diff_hash or "",
                        "short_hash": (change.diff_hash or "")[:8],
                        "time": format_clock(change.timestamp),
                    }
                    for change in run.file_changes
                ],
                "output_files": [
                    {
                        "kind": out.kind,
                        "label": _OUTPUT_LABEL.get(out.kind, "Output"),
                        "path": out.path,
                        "short_path": shorten_path(
                            out.path, worktree=worktree, sidecar_dir=sidecar
                        ),
                        "chars": format_count(out.chars),
                        "short_hash": (out.sha256 or "")[:8],
                        "exit_code": out.exit_code,
                        "timed_out": out.timed_out,
                    }
                    for out in run.output_files
                ],
                "result": run.result,
                "result_detail": run.result_detail,
                "replayed": run.replayed_events,
                "event_count": len(run.events),
                "is_repair": run.role == "repair",
                "isolation": _ISOLATION if run.role in {"gate", "reviewer"} else "",
                "facts": _run_facts(run, test_command=context.test_command),
            }
        )

    if flow.outcome.cancelled:
        published = "cancelled"
    else:
        published = "completed" if flow.outcome.completed else "in progress"
    outcome = {
        "gate": flow.outcome.gate,
        "review": flow.outcome.review,
        "strategy_id": context.strategy_id or "",
        "strategy_hint": context.strategy_hint or "",
        "triage_outcome": flow.outcome.triage_outcome or context.triage_outcome or "",
        "triage_reason_code": (
            flow.outcome.triage_reason_code or context.triage_reason_code or ""
        ),
        "classification": flow.outcome.classification or context.classification or {},
        "human": flow.outcome.human,
        "human_label": {
            "missing": "pending",
            "approved": "approved",
            "rejected": "rejected",
        }.get(flow.outcome.human, flow.outcome.human),
        "reason": flow.outcome.reason,
        "reason_detail": _completion_detail(flow),
        "merge_allowed": flow.outcome.merge_allowed,
        "merge_label": "YES" if flow.outcome.merge_allowed else "NO",
        "tone": "ok"
        if flow.outcome.merge_allowed or _output_terminal(flow)
        else ("fail" if flow.outcome.completed else "run"),
        "completed": flow.outcome.completed,
        "cancelled": flow.outcome.cancelled,
        "status": published,
    }
    stepper = _stepper(flow, cards)
    return {
        "completed": flow.outcome.completed,
        "event_count": flow.event_count,
        "duration": format_duration(flow.duration_s),
        "created": format_clock(flow.created_at),
        "finished": format_clock(flow.finished_at),
        "stepper": stepper,
        "progress": _flow_progress(
            flow, stepper, cards, now=effective_now, last_event_dt=last_event_dt
        ),
        "outcome": outcome,
        "context": {
            "ticket": _path_view(context.ticket_path, worktree=worktree, sidecar_dir=sidecar),
            "ticket_name": context.ticket_name or "",
            "repo": _path_view(context.repo, worktree=worktree, sidecar_dir=sidecar),
            "worktree": _path_view(context.worktree, worktree=worktree, sidecar_dir=sidecar),
            "sidecar": _path_view(context.sidecar_dir, worktree=worktree, sidecar_dir=sidecar),
        },
        "cards": cards,
        "orphans": len(flow.orphans),
    }
