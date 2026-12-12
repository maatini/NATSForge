"""One event, one sentence.

The renderer is a pure function so the wording is testable without a browser.
It never invents data: a missing field leaves a gap, an unknown type falls back
to the raw name. Jinja only lays the line out.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

from monitor.activity import (
    Activity,
    activity_view,
    derive_activity,
    model_label,
    triple_of,
)
from monitor.activity import split_summary as _split_summary  # noqa: F401  (re-exported helper)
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
)
from monitor.render_lines import (  # noqa: F401  (re-exported helpers)
    _OUTPUT_LABEL,
    _ROLE_LABEL,
    EventLine,
    _artifact_kind_line,
    _artifact_line,
    _classification_chips,
    _command_line,
    _lifecycle_line,
    _path,
    _role_of,
    _status_text,
    _status_tone,
    _tool_text,
    _triage_assessed_line,
    _triage_line,
    _triage_repair_line,
    _verdict_kind_line,
    _verdict_line,
    _with_review_warning,
    _work_line,
    role_label,
)
from monitor.status import STALE_AFTER_S
from monitor.strategies import (
    strategy_allows_apply,
    strategy_output_terminal,
    strategy_roles,
)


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
    for helper in (_lifecycle_line, _work_line, _artifact_kind_line,
                   _verdict_kind_line, _triage_repair_line, _command_line):
        line = helper(event_type, payload, label, worktree, sidecar_dir)
        if line is not None:
            return line























    return EventLine(
        kind="unknown",
        text=event_type or "Unknown event",
        detail=str(payload),
        tone="muted",
    )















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


def _stage_lines(
    run: StageRun, *, worktree: str | None, sidecar_dir: str | None
) -> list[dict[str, Any]]:
    """Event lines of one stage, with the stage model chip attached.

    The chip appears on the first tool/file line per distinct model —
    and again when a later line carries a different model — instead of
    repeating it on every line. The started line already carries the
    model chips from its own payload.
    """
    views = [
        _line_view(event, worktree=worktree, sidecar_dir=sidecar_dir)
        for event in run.events
    ]
    seen: set[str] = set()
    for view in views:
        if view["kind"] not in {"tool", "file"}:
            continue
        payload = view["event"].get("payload") or {}
        model = triple_of(payload)[0] or run.model
        if model and model not in seen:
            seen.add(model)
            chips = list(view["chips"])
            chips.append(f"model {model}")
            view["chips"] = tuple(chips)
    return views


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
    label = model_label(run.model, run.provider, run.effort)
    if label:
        add("Model", label)
    elif run.role == "gate":
        add("Model", "deterministic — no model")
    elif any(
        str(e.get("type") or "").endswith("agent.started") for e in run.events
    ):
        add("Model", "— (no model in event)")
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
    activity: Activity | None = None,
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
    success = settled and not flow.outcome.cancelled and (
        flow.outcome.merge_allowed or _output_terminal(flow)
    )
    percent = 100 if success else (round(100 * finished / total) if total else 0)
    if success:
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
        "activity": activity_view(activity) if not settled and not awaiting else None,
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
                "lines": _stage_lines(run, worktree=worktree, sidecar_dir=sidecar),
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
            flow,
            stepper,
            cards,
            now=effective_now,
            last_event_dt=last_event_dt,
            activity=derive_activity(
                [event for stage in flow.runs for event in stage.events],
                stage=next(
                    (stage.role for stage in reversed(flow.runs) if stage.status == "running"),
                    "queued",
                ),
                worktree=worktree,
                sidecar_dir=sidecar,
            ),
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
