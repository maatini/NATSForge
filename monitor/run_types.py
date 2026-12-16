"""Run request errors and the live/registered process handle."""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from pathlib import Path


class RunRequestError(ValueError):
    """The form asked for something the UI refuses to start or control."""


@dataclass
class RunHandle:
    task_id: str
    ticket_path: Path
    ticket_name: str
    repo: Path
    log_path: Path
    started_at: float
    process: asyncio.subprocess.Process | None = None
    error: str | None = None
    extra: dict = field(default_factory=dict)
    pid: int | None = None
    # starting | running | paused | exited | cancelled | lost
    state: str = "starting"
    exit_code_value: int | None = None
    cancel_reason: str = ""
    repair_of: str | None = None
    # subprocess: this monitor spawns the run; queue: the worker does.
    launcher: str = "subprocess"
    run_title: str = ""

    def _pid_alive(self) -> bool:
        if self.pid is None or self.pid <= 0:
            return False
        if os.name != "nt":
            # A terminated child stays a zombie (and kill(pid, 0) succeeds)
            # until it is reaped. Detached runs are not our children, so
            # ECHILD simply falls through to the signal probe.
            try:
                waited, _status = os.waitpid(self.pid, os.WNOHANG)
            except ChildProcessError:
                pass
            except OSError:
                return False
            else:
                if waited == self.pid:
                    return False
        try:
            os.kill(self.pid, 0)
        except OSError:
            return False
        return True

    @property
    def active(self) -> bool:
        if self.error is not None:
            return False
        if self.state == "queued":
            return True
        if self.process is not None:
            return self.process.returncode is None
        return self.state in {"running", "paused"} and self._pid_alive()

    @property
    def paused(self) -> bool:
        return self.state == "paused"

    @property
    def exit_code(self) -> int | None:
        if self.process is not None and self.process.returncode is not None:
            return self.process.returncode
        return self.exit_code_value

    def status(self) -> str:
        if self.error:
            return f"start failed: {self.error}"
        if self.state == "cancelled":
            return "cancelled"
        if self.state == "lost":
            return "lost (process gone)"
        if self.state == "queued":
            return "queued (waiting for the worker)"
        detached = (
            self.launcher == "subprocess"
            and self.process is None
            and self.state in {"running", "paused"}
        )
        if self.state == "paused":
            return "paused (detached)" if detached else "paused"
        code = (
            self.process.returncode
            if self.process is not None
            else self.exit_code_value
        )
        if code is None:
            return "running (detached)" if detached else "running"
        return "exited 0" if code == 0 else f"exited {code}"
