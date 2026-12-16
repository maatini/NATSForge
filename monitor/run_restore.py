"""Convert operational registers to and from monitor handles."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from monitor.run_types import RunHandle
from monitor.titles import clean_title
from orchestrator.strategies import RESEARCH_MODES


def restore_handle(task_id: str, data: dict[str, Any]) -> RunHandle:
    state = str(data.get("state") or "lost")
    try:
        started_at = float(data.get("startedAt") or 0.0)
    except (TypeError, ValueError):
        started_at = 0.0
    pid = data.get("pid")
    exit_code = data.get("exitCode")
    ticket_path = Path(str(data.get("ticketPath") or ""))
    return RunHandle(
        task_id=task_id,
        ticket_path=ticket_path,
        run_title=clean_title(data.get("runTitle")),
        ticket_name=str(data.get("ticketName") or ticket_path.name),
        repo=Path(str(data.get("repo") or "")),
        log_path=Path(str(data.get("logPath") or "")),
        started_at=started_at,
        pid=pid if isinstance(pid, int) else None,
        state=state,
        exit_code_value=exit_code if isinstance(exit_code, int) else None,
        cancel_reason=str(data.get("cancelReason") or ""),
        repair_of=str(data.get("repairOf") or "") or None,
        launcher=str(data.get("launcher") or "subprocess"),
        extra={
            "reviewMode": str(data.get("reviewMode") or "strict"),
            "strategy": str(data.get("strategy") or "auto"),
            "researchMode": str(data.get("researchMode") or "auto")
            if str(data.get("researchMode") or "auto") in RESEARCH_MODES
            else "auto",
            "researcher": bool(data.get("researcher")),
            "maxTurns": data.get("maxTurns")
            if isinstance(data.get("maxTurns"), int)
            else None,
            "timeout": data.get("timeout")
            if isinstance(data.get("timeout"), int)
            else None,
            "preflightWarnings": data.get("preflightWarnings") or [],
            "restored": True,
        },
    )


def state_payload(handle: RunHandle) -> dict:
    return {
        "taskId": handle.task_id,
        "state": handle.state,
        "pid": handle.pid,
        "ticketPath": str(handle.ticket_path),
        "ticketName": handle.ticket_name,
        "runTitle": handle.run_title,
        "repo": str(handle.repo),
        "logPath": str(handle.log_path),
        "startedAt": handle.started_at,
        "updatedAt": time.time(),
        "exitCode": handle.exit_code,
        "cancelReason": handle.cancel_reason,
        "repairOf": handle.repair_of,
        "reviewMode": handle.extra.get("reviewMode"),
        "strategy": handle.extra.get("strategy") or "auto",
        "researchMode": handle.extra.get("researchMode") or "auto",
        "researcher": bool(handle.extra.get("researcher")),
        "maxTurns": handle.extra.get("maxTurns"),
        "timeout": handle.extra.get("timeout"),
        "preflightWarnings": handle.extra.get("preflightWarnings") or [],
        "launcher": handle.launcher,
    }
