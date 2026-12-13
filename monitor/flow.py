"""Derived run history from a task's FACTORY events.

The flow is a *reading* of the event chain, not a second evidence store.
It groups the flat event list into stage runs (planner, tester, builder,
gate, reviewer, repair) so the monitor can show what each stage received,
what it did, and why it ended the way it did.

Rules:

* Stream order decides, never the timestamp. Timestamps only label.
* A stage opens on `agent.started` (gate on `verifier.started`) and closes
  on `agent.finished`, `gate.*`, or `review.*`.
* `agent.finished` may be published twice (agent + orchestrator fallback).
  The second one is attached as a note, not as a second stage.
* The reviewer publishes no `agent.finished`; its review event closes it.
* Missing fields stay missing. Nothing is inferred.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from monitor.projection import role_of as _role_of  # noqa: F401 (compatibility)

if TYPE_CHECKING:
    from monitor.status import TaskSummary

ROLE_ORDER = ("triage", "researcher", "planner", "tester", "builder", "gate", "reviewer")


@dataclass(frozen=True)
class StageInput:
    """One input the stage was given. `reason` is text, not a path."""

    kind: str
    path: str | None = None
    chars: int | None = None
    reason: str | None = None
    event_index: int | None = None


@dataclass(frozen=True)
class ToolCall:
    timestamp: str | None
    tool: str
    summary: str
    tool_use_id: str | None
    event_index: int


@dataclass(frozen=True)
class OutputFile:
    """A hashed full-text artifact published by a stage."""

    role: str
    kind: str
    path: str
    chars: int | None
    sha256: str | None
    exit_code: int | None = None
    timed_out: bool = False
    event_index: int | None = None


@dataclass(frozen=True)
class FileChange:
    timestamp: str | None
    path: str
    diff_size: int | None
    diff_hash: str | None
    event_index: int


@dataclass
class StageRun:
    role: str
    attempt: int
    source: str = "agent"  # agent | orchestrator
    status: str = "running"
    started_at: str | None = None
    finished_at: str | None = None
    duration_s: float | None = None
    inputs: list[StageInput] = field(default_factory=list)
    outputs: list[StageInput] = field(default_factory=list)
    tool_calls: list[ToolCall] = field(default_factory=list)
    file_changes: list[FileChange] = field(default_factory=list)
    output_files: list[OutputFile] = field(default_factory=list)
    result: str = ""
    result_detail: str = ""
    replayed_events: int | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    # Model triple from this run's agent.started payload (None = the
    # event carried none: fake agent, gate, or a synthetic run).
    model: str | None = None
    provider: str | None = None
    effort: str | None = None


@dataclass(frozen=True)
class RunContext:
    ticket_path: str | None = None
    ticket_name: str | None = None
    repo: str | None = None
    worktree: str | None = None
    sidecar_dir: str | None = None
    test_command: tuple[str, ...] = ()
    # Strategy triage (spec §6/§9): legacy events without strategyId
    # project as "implement"; the triage fields stay None until a
    # task.created/triage.* event names them.
    strategy_id: str | None = "implement"
    strategy_hint: str | None = None
    triage_outcome: str | None = None
    triage_reason_code: str | None = None
    # Catalog-v3 classification summary (triage agent): a flat dict of the
    # scalar classification keys, read defensively from the event payloads.
    # None until a triage.assessed/decided/completed event carries one.
    classification: dict[str, Any] | None = None


@dataclass(frozen=True)
class Outcome:
    gate: str = "pending"
    review: str = "missing"
    reason: str = ""
    merge_allowed: bool = False
    completed: bool = False
    cancelled: bool = False
    human: str = "missing"
    # Strategy triage projection (spec §6): mirrored from the terminal
    # event so the flow view needs no second pass over the event chain.
    strategy_id: str | None = None
    triage_outcome: str | None = None
    triage_reason_code: str | None = None
    # Same classification summary as RunContext, mirrored from the terminal
    # event when it carries one.
    classification: dict[str, Any] | None = None


@dataclass
class Flow:
    context: RunContext
    runs: list[StageRun]
    outcome: Outcome
    summary: TaskSummary
    orphans: list[dict[str, Any]] = field(default_factory=list)
    event_count: int = 0
    created_at: str | None = None
    finished_at: str | None = None
    duration_s: float | None = None


def parse_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return ""
    if seconds < 1:
        return f"{seconds:.1f}s"
    total = int(round(seconds))
    if total < 60:
        return f"{total}s"
    minutes, rest = divmod(total, 60)
    if minutes < 60:
        return f"{minutes}m {rest}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m"


def format_clock(value: str | None) -> str:
    parsed = parse_timestamp(value)
    if parsed is None:
        return ""
    try:
        local = parsed.astimezone()
    except (OverflowError, OSError, ValueError):
        return ""
    return local.strftime("%H:%M:%S")


def format_bytes(size: int | None) -> str:
    if size is None:
        return ""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def format_count(size: int | None) -> str:
    if size is None:
        return ""
    return f"{int(size):,}"


def format_relative(value: str | None, *, now: datetime | None = None) -> str:
    """Short age label ("just now", "3m ago"); "" when unknowable."""
    parsed = parse_timestamp(value)
    if parsed is None:
        return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    current = now or datetime.now(timezone.utc)
    seconds = (current - parsed).total_seconds()
    if seconds < 0:
        return "just now"
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)}m ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h ago"
    return f"{int(seconds // 86400)}d ago"


def first_line(value: str | None) -> str:
    if not value:
        return ""
    for line in str(value).splitlines():
        if line.strip():
            return line.strip()
    return ""


def path_scope(path: str | None, *, worktree: str | None, sidecar_dir: str | None) -> str:
    """Return worktree | sidecar | outside for a path, best effort."""
    if not path:
        return ""
    if not Path(path).is_absolute():
        # A relative path carries no usable scope; do not resolve it against
        # the monitor's own cwd.
        return ""
    try:
        resolved = Path(path).resolve()
    except OSError:
        return ""
    # The sidecar dir lives inside the worktree, so it has to win.
    for name, root in (("sidecar", sidecar_dir), ("worktree", worktree)):
        if not root:
            continue
        try:
            resolved.relative_to(Path(root).resolve())
            return name
        except (OSError, ValueError):
            continue
    return "outside"


def shorten_path(
    path: str | None,
    *,
    worktree: str | None = None,
    sidecar_dir: str | None = None,
    max_len: int = 54,
) -> str:
    if not path:
        return ""
    if not Path(path).is_absolute():
        return path
    try:
        resolved = Path(path).resolve()
    except OSError:
        return str(path)
    label = str(path)
    # The sidecar dir lives inside the worktree, so it has to win.
    for name, root in (("sidecar", sidecar_dir), ("worktree", worktree)):
        if not root:
            continue
        try:
            rel = resolved.relative_to(Path(root).resolve())
        except (OSError, ValueError):
            continue
        if rel == Path("."):
            # The path *is* the root: a relative label would read "…/.".
            label = Path(resolved).name
            break
        prefix = "…/" if name == "worktree" else "_meta/…/"
        label = prefix + rel.as_posix()
        break
    else:
        parts = resolved.parts
        if len(parts) > 3:
            label = "…/" + "/".join(parts[-3:])
        else:
            label = str(resolved)
    if len(label) > max_len:
        keep = max(8, max_len - 12)
        label = label[:keep] + "…" + label[-(max_len - keep - 1) :]
    return label


def shrink_in_text(value: str, *, worktree: str | None, sidecar_dir: str | None) -> str:
    """Replace known absolute roots inside a free-text summary."""
    text = value
    # Longest root first so the sidecar path does not turn into "…/_meta/…".
    for root, replacement in ((sidecar_dir, "_meta/…"), (worktree, "…")):
        if not root:
            continue
        text = text.replace(str(root), replacement)
    return text


def _duration(started: str | None, finished: str | None) -> float | None:
    start = parse_timestamp(started)
    end = parse_timestamp(finished)
    if start is None or end is None:
        return None
    delta = (end - start).total_seconds()
    return delta if delta >= 0 else None


def _finish_status(payload: dict[str, Any]) -> str:
    status = str(payload.get("status") or "").lower()
    if status == "ok":
        return "ok"
    if status == "timeout":
        return "timeout"
    if status in {"crash", "error"}:
        return "failed"
    return "failed" if status else "ok"


def _finish_result(payload: dict[str, Any]) -> str:
    status = str(payload.get("status") or "").lower()
    exit_code = payload.get("exitCode")
    if status == "timeout":
        return "timeout"
    if status in {"crash", "error"}:
        return f"crash (exit {exit_code})" if exit_code is not None else "crash"
    if status:
        return status
    return "finished"


def build_flow(
    events: list[dict[str, Any]], *, worktree_root: Path | None = None,
    summary: TaskSummary | None = None,
) -> Flow:
    # Complex aggregation lives in monitor.flow_build (plan Phase 3C).
    from monitor.flow_build import _FlowBuilder

    return _FlowBuilder(worktree_root).build(events, summary)
