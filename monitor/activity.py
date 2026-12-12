"""What is happening right now: pure activity derivation from events.

One derivation, three surfaces (status line, event lines, dashboard).
Stream order decides, never timestamps. Missing fields stay missing:
a fake or legacy ``agent.started`` without a model yields ``None``,
never a guessed model. The model of a ``tool.call`` is attributed
from the preceding ``agent.started`` of the same role (or from the
call's own payload when it carries one — the Phase-2 snapshot), and a
change of that triple is flagged instead of silently absorbed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from events.schema import SUBJECTS
from monitor.flow import format_bytes, format_count, shorten_path, shrink_in_text

ROLE_LABEL = {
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

TOOL_VERB = {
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

_OUTPUT_LABEL = {
    "tests": "Test output",
    "agent": "Agent console",
    "review": "Review transcript",
    "output": "Output",
}

ModelTriple = tuple[str | None, str | None, str | None]
_NO_MODEL: ModelTriple = (None, None, None)


def _canon(role: str) -> str:
    return "gate" if role == "verifier" else role


def role_label_of(role: str | None) -> str:
    raw = str(role or "")
    return ROLE_LABEL.get(raw, raw.capitalize() or "Unknown")


def split_summary(summary: str) -> tuple[str, list[str]]:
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


def describe_tool(
    tool: str,
    summary: str,
    *,
    worktree: str | None = None,
    sidecar_dir: str | None = None,
) -> tuple[str, list[str]]:
    """One plain-language sentence for a tool call (shared with render)."""
    body, extras = split_summary(summary)
    tokens = body.split()
    if tokens and tokens[0].lower() == tool.lower():
        body = body[len(tokens[0]) :].strip()
    body = shrink_in_text(body, worktree=worktree, sidecar_dir=sidecar_dir)
    verb = TOOL_VERB.get(tool.lower(), tool)
    return (f"{verb} {body}" if body else verb), extras


def triple_of(payload: dict[str, Any]) -> ModelTriple:
    def _text(key: str) -> str | None:
        value = payload.get(key)
        text = str(value).strip() if value is not None else ""
        return text or None

    return (_text("model"), _text("provider"), _text("effort"))


def model_label(
    model: str | None, provider: str | None = None, effort: str | None = None
) -> str:
    """`deepseek-flash (openrouter · effort high)`; "" when unknown."""
    if not model:
        return ""
    bits = [part for part in (provider, f"effort {effort}" if effort else None) if part]
    return f"{model} ({' · '.join(bits)})" if bits else model


def payload_model_chips(payload: dict[str, Any]) -> list[str]:
    """Display chips for the model fields a payload actually carries."""
    chips: list[str] = []
    for key in ("model", "provider", "effort"):
        value = payload.get(key)
        if value is not None and str(value):
            chips.append(f"{key} {value}")
    return chips


@dataclass(frozen=True)
class Activity:
    role: str
    action_text: str
    detail: str = ""
    model: str | None = None
    provider: str | None = None
    effort: str | None = None
    event_type: str = ""
    at: str | None = None
    attempted: bool = False
    model_changed: bool = False

    @property
    def role_label(self) -> str:
        return role_label_of(self.role)

    @property
    def model_text(self) -> str:
        text = model_label(self.model, self.provider, self.effort)
        if text:
            return text
        return "deterministic — no model" if self.role == "gate" else ""

    @property
    def model_short(self) -> str:
        if self.model:
            return self.model
        return "no model" if self.role == "gate" else ""

    @property
    def text(self) -> str:
        return f"{self.role_label} · {self.action_text}"


def activity_view(activity: Activity | None) -> dict[str, Any] | None:
    """Template-ready dict for one activity (None stays None)."""
    if activity is None:
        return None
    return {
        "role": activity.role,
        "role_label": activity.role_label,
        "action_text": activity.action_text,
        "text": activity.text,
        "detail": activity.detail,
        "model": activity.model,
        "provider": activity.provider,
        "effort": activity.effort,
        "model_text": activity.model_text,
        "model_short": activity.model_short,
        "model_changed": activity.model_changed,
        "event_type": activity.event_type,
        "at": activity.at or "",
        "attempted": activity.attempted,
    }


def _file_changed_text(
    payload: dict[str, Any], *, worktree: str | None, sidecar_dir: str | None
) -> str:
    path = payload.get("path")
    short = shorten_path(str(path or ""), worktree=worktree, sidecar_dir=sidecar_dir)
    bits = [f"Changed {short}" if short else "Changed a file"]
    size = payload.get("diffSize")
    if isinstance(size, int):
        bits.append(f"diff {format_bytes(size)}")
    digest = payload.get("diffHash")
    if digest:
        bits.append(f"sha {str(digest)[:8]}")
    return " · ".join(bits)


def derive_activity(  # noqa: C901 -- one-pass stream walk; branches are event types
    events: list[dict[str, Any]],
    *,
    stage: str | None = None,
    worktree: str | None = None,
    sidecar_dir: str | None = None,
) -> Activity | None:
    """Last relevant event of the open stage, or None.

    With ``stage`` given, only an activity belonging to that stage is
    returned (plus an orchestrator request while queued) — a finished
    stage's last action must not pose as the current one.
    """
    models: dict[str, ModelTriple] = {}
    changed: set[str] = set()
    candidate: Activity | None = None

    def _consume_changed(role: str) -> bool:
        hit = role in changed
        changed.discard(role)
        return hit

    def _snapshot(role: str, payload: dict[str, Any]) -> ModelTriple:
        """Payload triple wins when present; else the stage snapshot."""
        own = triple_of(payload)
        if any(own):
            previous = models.get(role)
            if previous and any(previous) and previous != own:
                changed.add(role)
            models[role] = own
            return own
        return models.get(role, _NO_MODEL)

    for event in events:
        event_type = str(event.get("type") or "")
        payload = event.get("payload") or {}
        at = str(event["timestamp"]) if event.get("timestamp") else None
        role = _canon(str(payload.get("role") or event.get("agentId") or ""))

        if event_type == SUBJECTS["factory.agent.started"]:
            triple = triple_of(payload)
            previous = models.get(role)
            if previous and any(previous) and any(triple) and previous != triple:
                changed.add(role)
            models[role] = triple
            candidate = Activity(
                role=role,
                action_text="started — waiting for first action",
                detail=str(payload.get("worktree") or ""),
                model=triple[0],
                provider=triple[1],
                effort=triple[2],
                event_type=event_type,
                at=at,
                model_changed=_consume_changed(role),
            )
        elif event_type == SUBJECTS["factory.verifier.started"]:
            models["gate"] = _NO_MODEL
            candidate = Activity(
                role="gate",
                action_text="started — running the configured test command",
                detail=str(payload.get("worktree") or ""),
                event_type=event_type,
                at=at,
            )
        elif event_type == SUBJECTS["factory.tool.call"]:
            triple = _snapshot(role, payload)
            tool = str(payload.get("tool") or "unknown")
            text, _extras = describe_tool(
                tool,
                str(payload.get("summary") or ""),
                worktree=worktree,
                sidecar_dir=sidecar_dir,
            )
            candidate = Activity(
                role=role,
                action_text=text,
                detail=str(payload.get("summary") or ""),
                model=triple[0],
                provider=triple[1],
                effort=triple[2],
                event_type=event_type,
                at=at,
                attempted=True,
                model_changed=_consume_changed(role),
            )
        elif event_type == SUBJECTS["factory.file.changed"]:
            triple = _snapshot(role, payload)
            candidate = Activity(
                role=role,
                action_text=_file_changed_text(
                    payload, worktree=worktree, sidecar_dir=sidecar_dir
                ),
                detail=str(payload.get("path") or ""),
                model=triple[0],
                provider=triple[1],
                effort=triple[2],
                event_type=event_type,
                at=at,
                model_changed=_consume_changed(role),
            )
        elif event_type in {
            SUBJECTS["factory.plan.published"],
            SUBJECTS["factory.research.published"],
        }:
            triple = _snapshot(role, payload)
            word = "Plan" if "plan" in event_type else "Research"
            bits = [f"{word} published"]
            chars = payload.get("chars")
            if isinstance(chars, int):
                bits.append(f"{format_count(chars)} chars")
            short = shorten_path(
                str(payload.get("path") or ""),
                worktree=worktree,
                sidecar_dir=sidecar_dir,
            )
            if short:
                bits.append(short)
            candidate = Activity(
                role=role,
                action_text=" · ".join(bits),
                detail=str(payload.get("path") or ""),
                model=triple[0],
                provider=triple[1],
                effort=triple[2],
                event_type=event_type,
                at=at,
                model_changed=_consume_changed(role),
            )
        elif event_type == SUBJECTS["factory.output.published"]:
            triple = _snapshot(role, payload)
            kind = str(payload.get("kind") or "output")
            bits = [f"{_OUTPUT_LABEL.get(kind, 'Output')} captured"]
            chars = payload.get("chars")
            if isinstance(chars, int):
                bits.append(f"{format_count(chars)} chars")
            candidate = Activity(
                role=role,
                action_text=" · ".join(bits),
                detail=str(payload.get("path") or ""),
                model=triple[0],
                provider=triple[1],
                effort=triple[2],
                event_type=event_type,
                at=at,
                model_changed=_consume_changed(role),
            )
        elif event_type == SUBJECTS["factory.repair.started"]:
            if payload.get("manual"):
                continue
            triple = models.get("builder", _NO_MODEL)
            attempt = payload.get("attempt")
            text = (
                f"Repair {attempt} started — builder rework"
                if attempt is not None
                else "Repair started — builder rework"
            )
            candidate = Activity(
                role="builder",
                action_text=text,
                detail=str(payload.get("reason") or ""),
                model=triple[0],
                provider=triple[1],
                effort=triple[2],
                event_type=event_type,
                at=at,
            )
        elif event_type == SUBJECTS["factory.triage.assessed"]:
            triple = _snapshot("triage", payload)
            candidate = Activity(
                role="triage",
                action_text="Triage assessed",
                detail=str(payload.get("path") or ""),
                model=triple[0],
                provider=triple[1],
                effort=triple[2],
                event_type=event_type,
                at=at,
                model_changed=_consume_changed("triage"),
            )
        elif event_type == SUBJECTS["factory.triage.decided"]:
            bits = ["Triage decided"]
            for key in ("strategyId", "outcome"):
                if payload.get(key):
                    bits.append(f"{key} {payload[key]}")
            candidate = Activity(
                role="triage",
                action_text=" · ".join(bits),
                detail=str(payload.get("reason") or ""),
                event_type=event_type,
                at=at,
            )
        elif event_type == SUBJECTS["factory.command.requested"]:
            repair = str(payload.get("command") or "") == "run.repair"
            candidate = Activity(
                role="orchestrator",
                action_text=(
                    "Repair requested via UI" if repair else "Run requested via UI"
                ),
                event_type=event_type,
                at=at,
            )

    if candidate is None or stage is None:
        return candidate
    if candidate.role == stage:
        return candidate
    if stage == "queued" and candidate.role == "orchestrator":
        return candidate
    return None
