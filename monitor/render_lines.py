"""Single-event line builders (extracted from monitor.render, Phase 3C).

Each helper returns an EventLine for the event types it owns or
None; render_event tries them in order.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from events.schema import SUBJECTS
from monitor.flow import (
    first_line,
    format_bytes,
    format_count,
    shorten_path,
    shrink_in_text,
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




def _lifecycle_line(event_type, payload, label, worktree, sidecar_dir):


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


    return None



def _work_line(event_type, payload, label, worktree, sidecar_dir):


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


    return None



def _artifact_kind_line(event_type, payload, label, worktree, sidecar_dir):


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


    return None



def _verdict_kind_line(event_type, payload, label, worktree, sidecar_dir):


    if event_type == SUBJECTS["factory.gate.passed"]:
        return _verdict_line("Gate passed", payload, tone="ok", kind="gate")


    if event_type == SUBJECTS["factory.gate.rejected"]:
        return _verdict_line("Gate rejected", payload, tone="fail", kind="gate")


    if event_type == SUBJECTS["factory.review.passed"]:
        line = _verdict_line("Review passed", payload, tone="ok", kind="review")
        return _with_review_warning(line, payload)


    if event_type == SUBJECTS["factory.review.rejected"]:
        return _verdict_line("Review rejected", payload, tone="fail", kind="review")


    return None



def _triage_repair_line(event_type, payload, label, worktree, sidecar_dir):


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


    return None



def _command_line(event_type, payload, label, worktree, sidecar_dir):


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


    return None
