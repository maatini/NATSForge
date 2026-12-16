"""Start and control orchestrator runs from the localhost monitor UI.

The UI never edits a worktree itself. It writes the ticket to a sidecar
directory, announces the request as ``factory.command.requested`` and
spawns ``python -m orchestrator.main`` as a separate process. From then
on the FACTORY stream is the only evidence of what happened.

Stop/pause/resume act on the process group of that spawned orchestrator
and are recorded as ``factory.task.cancelled``/``paused``/``resumed``
events. The run register under ``{worktree-root}/_runs/<taskId>.json``
is an operational aid for the console, not evidence.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import signal
import sys
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from events.schema import SUBJECTS, utc_now_iso
from monitor.repositories import RepoOption, discover_repos, repo_test_hint
from monitor.run_launcher import spawn_orchestrator
from monitor.run_restore import restore_handle, state_payload
from monitor.run_types import RunHandle, RunRequestError
from monitor.scaffolding import (
    TARGET_STACKS,
    scaffold_target_repo,
    validate_repo_name,
)
from monitor.scaffolding import factory_toml_text as factory_toml_text
from monitor.titles import clean_title, suggest_title
from orchestrator.policy import bounded_int, is_valid_task_id
from orchestrator.run_register import read_register, write_register
from orchestrator.run_spec import RunSpec
from orchestrator.strategies import HINT_IDS, RESEARCH_MODES
from orchestrator.target_contract import triage
from orchestrator.worktree import remove_task_metadata, remove_worktree, worktree_path

logger = logging.getLogger(__name__)


TICKET_CAP = 200_000
LOG_TAIL_CAP = 64 * 1024
REASON_CAP = 4_000
MAX_PARALLEL_RUNS = 3
MAX_QUEUED_RUNS = 50
CONTROL_GRACE_SECONDS = 5.0
SIGKILL_GRACE_SECONDS = 5.0
REVIEW_MODES = ("strict", "demo")

_SIGSTOP = getattr(signal, "SIGSTOP", None)
_SIGCONT = getattr(signal, "SIGCONT", None)

Publisher = Callable[[str, str, dict], Awaitable[None]]


def slugify(value: str, fallback: str = "ticket") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return slug[:48] or fallback


def _bounded_int(raw: object, *, field: str, default: int, low: int, high: int) -> int:
    """``orchestrator.policy.bounded_int`` with the UI's error type."""
    try:
        return bounded_int(raw, field=field, default=default, low=low, high=high)
    except ValueError as exc:
        raise RunRequestError(f"{exc}.") from exc


def _optional_budget(
    raw: object, *, field: str, low: int, high: int
) -> int | None:
    """A budget the operator typed, or ``None`` for "auto" (unset).

    Empty input and ``None`` mean the operator left the budget to the
    pipeline defaults; anything else is validated like ``_bounded_int``
    but without its empty-to-default fallback.
    """
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    return _bounded_int(raw, field=field, default=low, low=low, high=high)


class RunManager:
    """Spawn, observe, and control orchestrator processes for the local UI."""

    def __init__(
        self,
        *,
        factory_root: Path,
        worktree_root: Path,
        nats_url: str,
        repo_extra: str | None = None,
        max_parallel: int = MAX_PARALLEL_RUNS,
        command_prefix: Sequence[str] | None = None,
        launcher: str = "subprocess",
    ) -> None:
        self.factory_root = Path(factory_root).resolve()
        self.worktree_root = Path(worktree_root).resolve()
        self.nats_url = nats_url
        self.repo_extra = repo_extra
        self.max_parallel = max(1, int(max_parallel))
        self.command_prefix = tuple(
            command_prefix or (sys.executable, "-m", "orchestrator.main")
        )
        if launcher not in {"subprocess", "queue"}:
            raise ValueError("launcher must be 'subprocess' or 'queue'")
        self.launcher = launcher
        self.publisher: Publisher | None = None
        self._runs: dict[str, RunHandle] = {}
        self._watchers: set[asyncio.Task] = set()
        self.restore()

    # -- registry -------------------------------------------------------

    def register_path(self, task_id: str) -> Path:
        return self.worktree_root / "_runs" / f"{task_id}.json"

    def restore(self) -> list[str]:
        """Load run registers left behind by an earlier UI process."""
        runs_dir = self.worktree_root / "_runs"
        if not runs_dir.is_dir():
            return []
        restored: list[str] = []
        for path in sorted(runs_dir.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            task_id = str(data.get("taskId") or "")
            if not is_valid_task_id(task_id) or task_id in self._runs:
                continue
            handle = restore_handle(task_id, data)
            if handle.state in {"running", "paused"} and not handle._pid_alive():
                handle.state = "lost"
                self._write_state(handle)
            self._runs[task_id] = handle
            restored.append(task_id)
        return restored

    def _write_state(self, handle: RunHandle) -> None:
        """Best effort: the register is operational state, not evidence."""
        try:
            write_register(self.worktree_root, state_payload(handle))
        except OSError:
            pass

    def _record(
        self,
        handle: RunHandle,
        state: str,
        *,
        exit_code: int | None = None,
        cancel_reason: str | None = None,
    ) -> None:
        handle.state = state
        if exit_code is not None:
            handle.exit_code_value = exit_code
        if cancel_reason is not None:
            handle.cancel_reason = cancel_reason
        self._write_state(handle)

    def repos(self) -> list[RepoOption]:
        return discover_repos(self.factory_root, self.repo_extra)

    def _refresh_from_register(self, handle: RunHandle) -> None:
        """Pick up state the worker wrote for a queued run."""
        if handle.launcher != "queue":
            return
        data = read_register(self.worktree_root, handle.task_id)
        if not data:
            return
        state = str(data.get("state") or handle.state)
        if state and state != handle.state:
            handle.state = state
        pid = data.get("pid")
        if isinstance(pid, int) and pid > 0:
            handle.pid = pid
        code = data.get("exitCode")
        if isinstance(code, int):
            handle.exit_code_value = code
        log_path = data.get("logPath")
        if log_path:
            handle.log_path = Path(str(log_path))
        reason = data.get("cancelReason")
        if reason is not None:
            handle.cancel_reason = str(reason)

    def get(self, task_id: str) -> RunHandle | None:
        handle = self._runs.get(task_id)
        if handle is not None:
            self._refresh_from_register(handle)
        if (
            handle is not None
            and handle.process is None
            and handle.state in {"running", "paused"}
            and not handle._pid_alive()
        ):
            # A detached run (restored after a UI restart) outlived the
            # handle: record that the monitor can no longer see it.
            self._record(handle, "lost")
        return handle

    def display_title(self, task_id: str) -> str:
        """Local metadata only; listing titles must not refresh process state."""
        handle = self._runs.get(task_id)
        return handle.run_title if handle else ""

    def registered_ids(self) -> set[str]:
        return set(self._runs)

    def discard_handle(self, task_id: str) -> None:
        self._runs.pop(task_id, None)

    def knows(self, task_id: str) -> bool:
        return task_id in self._runs

    def active_count(self) -> int:
        return sum(1 for handle in self._runs.values() if handle.active)

    def queued_count(self) -> int:
        return sum(1 for handle in self._runs.values() if handle.state == "queued")

    def tail(self, task_id: str, cap: int = LOG_TAIL_CAP) -> str:
        handle = self._runs.get(task_id)
        if handle is None:
            return ""
        try:
            data = handle.log_path.read_bytes()
        except OSError:
            return ""
        if len(data) > cap:
            data = b"...\n" + data[-cap:]
        return data.decode("utf-8", errors="replace")

    def _find_repo(self, value: str) -> RepoOption:
        options = self.repos()
        if not options:
            raise RunRequestError("No repository is configured for the UI.")
        if not value:
            raise RunRequestError("Choose a repository.")
        for option in options:
            if option.name == value:
                return option
        raise RunRequestError(f"Repository not allowed: {value}")

    def create_project(
        self, name: str, stack: str = "python", *, environment: str = "none"
    ) -> RepoOption:
        """Create a fresh ``targets/<name>`` target with the stack scaffold.

        New project is deliberately separate from New run: an existing
        folder is refused (never silently extended), so every run picks
        a project that already exists. The scaffold is additive for
        callers of ``scaffold_target_repo``; the UI's New project path
        requires a new directory.
        """
        validated = validate_repo_name(name)
        chosen = str(stack or "python").strip()
        if chosen not in TARGET_STACKS:
            raise RunRequestError(
                "Stack must be one of " + ", ".join(TARGET_STACKS) + "."
            )
        target = self.factory_root / "targets" / validated
        if target.exists():
            raise RunRequestError(
                f"Project {validated} already exists. "
                "Choose another name or use New run."
            )
        path = scaffold_target_repo(
            self.factory_root, validated, chosen, environment=environment
        )
        return RepoOption(validated, path, repo_test_hint(path))

    # -- control --------------------------------------------------------

    def _require(self, task_id: str) -> RunHandle:
        handle = self._runs.get(task_id)
        if handle is None:
            raise RunRequestError("The monitor does not know this run.")
        return handle

    def _signal_group(self, handle: RunHandle, sig: int) -> bool:
        pid = handle.pid
        if pid is None and handle.process is not None:
            pid = handle.process.pid
        if pid is None or pid <= 0:
            return False
        try:
            if os.name == "nt":
                os.kill(pid, sig)
            else:
                # Only ever signal a group we created as its leader
                # (start_new_session=True when spawning). A restored or
                # forged register, or a reused pid, must not redirect
                # SIGTERM/SIGKILL at an unrelated process group.
                if os.getpgid(pid) != pid:
                    return False
                os.killpg(pid, sig)
            return True
        except OSError:
            return False

    async def _wait_exit(self, handle: RunHandle, timeout: float) -> int | None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            if handle.process is not None:
                if handle.process.returncode is not None:
                    return handle.process.returncode
            elif not handle._pid_alive():
                return handle.exit_code_value
            remaining = deadline - loop.time()
            if remaining <= 0:
                return None
            await asyncio.sleep(min(0.05, remaining))

    async def _publish_control(
        self, handle: RunHandle, subject: str, payload: dict
    ) -> str:
        if self.publisher is None:
            return ""
        body = {
            "command": subject.rsplit(".", 1)[-1],
            "source": "monitor",
            "pid": handle.pid,
            "requestedAt": utc_now_iso(),
            **payload,
        }
        try:
            await self.publisher(handle.task_id, subject, body)
        except Exception as exc:  # the process action already happened
            logger.warning("could not publish %s: %s", subject, exc)
            return str(exc)
        return ""

    async def pause(self, task_id: str, reason: str = "") -> RunHandle:
        handle = self._require(task_id)
        self._refresh_from_register(handle)
        if _SIGSTOP is None:
            raise RunRequestError("Pause is not supported on this platform.")
        if handle.state == "queued":
            raise RunRequestError("The run is still queued; wait until the worker picks it up.")
        if not handle.active:
            raise RunRequestError("The run is not active.")
        if handle.paused:
            raise RunRequestError("The run is already paused.")
        if not self._signal_group(handle, _SIGSTOP):
            raise RunRequestError("Could not signal the run process.")
        self._record(handle, "paused")
        await self._publish_control(
            handle,
            SUBJECTS["factory.task.paused"],
            {"reason": str(reason or "").strip()[:REASON_CAP]},
        )
        return handle

    async def resume(self, task_id: str, reason: str = "") -> RunHandle:
        handle = self._require(task_id)
        self._refresh_from_register(handle)
        if _SIGCONT is None:
            raise RunRequestError("Resume is not supported on this platform.")
        if handle.state == "queued":
            raise RunRequestError("The run is still queued; wait until the worker picks it up.")
        if not handle.paused:
            raise RunRequestError("The run is not paused.")
        if not self._signal_group(handle, _SIGCONT):
            raise RunRequestError("Could not signal the run process.")
        self._record(handle, "running")
        await self._publish_control(
            handle,
            SUBJECTS["factory.task.resumed"],
            {"reason": str(reason or "").strip()[:REASON_CAP]},
        )
        return handle

    async def cancel(self, task_id: str, reason: str = "") -> RunHandle:
        handle = self._require(task_id)
        self._refresh_from_register(handle)
        if not handle.active:
            raise RunRequestError("The run has already finished.")
        text = str(reason or "").strip()
        if len(text) > REASON_CAP:
            raise RunRequestError(f"The reason is too long (limit {REASON_CAP:,} chars).")
        text = text or "cancelled from the monitor"
        previous = handle.state
        if handle.state == "queued" and handle.pid is None:
            # The worker has not started a process yet. The register
            # write happens before the event, so the worker can skip it.
            self._record(handle, "cancelled", cancel_reason=text)
            await self._publish_control(
                handle,
                SUBJECTS["factory.task.cancelled"],
                {"reason": text, "previousState": previous, "exitCode": None},
            )
            return handle
        if handle.paused and _SIGCONT is not None:
            self._signal_group(handle, _SIGCONT)
            handle.state = "running"
        if not self._signal_group(handle, signal.SIGTERM):
            handle.state = previous
            raise RunRequestError("Could not signal the run process.")
        code = await self._wait_exit(handle, CONTROL_GRACE_SECONDS)
        if code is None:
            self._signal_group(handle, signal.SIGKILL)
            code = await self._wait_exit(handle, SIGKILL_GRACE_SECONDS)
        if code is None and handle.active:
            self._record(handle, previous)
            raise RunRequestError("The process did not stop after SIGKILL.")
        self._refresh_from_register(handle)
        self._record(handle, "cancelled", exit_code=code, cancel_reason=text)
        await self._publish_control(
            handle,
            SUBJECTS["factory.task.cancelled"],
            {
                "reason": text,
                "previousState": previous,
                "exitCode": code,
            },
        )
        return handle

    async def repair(self, task_id: str, reason: str = "") -> RunHandle:
        """Start a fresh run for the same ticket, seeded with a repair reason."""
        handle = self._require(task_id)
        if handle.active:
            raise RunRequestError("Stop the run before starting a repair.")
        try:
            ticket = handle.ticket_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise RunRequestError(
                f"The original ticket is no longer readable: {exc}"
            ) from exc
        text = str(reason or "").strip()
        if len(text) > REASON_CAP:
            raise RunRequestError(f"The reason is too long (limit {REASON_CAP:,} chars).")
        return await self.start(
            ticket=ticket,
            ticket_name=handle.ticket_name.removeprefix(f"{task_id}-"),
            run_title=handle.run_title,
            repo=handle.repo.name,
            researcher=bool(handle.extra.get("researcher")),
            review_mode=str(handle.extra.get("reviewMode") or "strict"),
            strategy=str(handle.extra.get("strategy") or "auto"),
            research_mode=str(handle.extra.get("researchMode") or "auto"),
            max_turns=handle.extra.get("maxTurns"),
            timeout=handle.extra.get("timeout"),
            repair_reason=text or f"manual repair of {task_id}",
            repair_of=task_id,
        )

    def forget(self, task_id: str) -> None:
        """Remove local run artifacts. Refuses while the process is still live."""
        if not is_valid_task_id(task_id):
            raise RunRequestError("The task id is not valid.")
        handle = self.get(task_id)
        if handle is not None and handle.active:
            raise RunRequestError("Cancel the run before deleting it.")
        repo = handle.repo if handle is not None else self.worktree_root
        worktree = worktree_path(self.worktree_root, task_id)
        try:
            remove_worktree(repo, worktree, task_id)
            remove_task_metadata(self.worktree_root, task_id)
        except OSError:
            pass
        if worktree.exists():
            shutil.rmtree(worktree, ignore_errors=True)
        for path in (
            self.register_path(task_id),
            self.worktree_root / "_runs" / f"{task_id}.log",
        ):
            try:
                path.unlink()
            except OSError:
                pass
        tickets = self.worktree_root / "_tickets"
        if tickets.is_dir():
            for path in tickets.glob(f"{task_id}-*.md"):
                try:
                    path.unlink()
                except OSError:
                    pass
        if handle is not None:
            log_path = handle.log_path
            if log_path.is_file():
                try:
                    log_path.unlink()
                except OSError:
                    pass
            ticket_path = handle.ticket_path
            if ticket_path.is_file() and ticket_path.name.startswith(f"{task_id}-"):
                try:
                    ticket_path.unlink()
                except OSError:
                    pass
        self.discard_handle(task_id)

    # -- start ----------------------------------------------------------

    def _check_capacity(self) -> None:
        if self.launcher == "queue":
            # The worker caps concurrent execution; the UI only caps the
            # number of pending commands so a stray click loop cannot
            # grow the queue without bound.
            if self.queued_count() >= MAX_QUEUED_RUNS:
                raise RunRequestError(
                    f"Already {self.queued_count()} runs queued; wait for the worker."
                )
        elif self.active_count() >= self.max_parallel:
            raise RunRequestError(
                f"Already {self.active_count()} runs active; wait for one to finish."
            )

    async def start(
        self,
        *,
        ticket: str,
        ticket_name: str = "",
        run_title: str = "",
        repo: str = "",
        researcher: bool = False,
        review_mode: str = "strict",
        strategy: str = "auto",
        research_mode: str = "auto",
        max_turns: object = None,
        timeout: object = None,
        repair_reason: str = "",
        repair_of: str | None = None,
    ) -> RunHandle:
        text = str(ticket or "")
        if not text.strip():
            raise RunRequestError("Paste the ticket markdown first.")
        if len(text) > TICKET_CAP:
            raise RunRequestError(
                f"The ticket is too large ({len(text):,} chars, limit {TICKET_CAP:,})."
            )
        target = self._find_repo(str(repo or ""))
        decision = triage(target.path, text)
        if decision.outcome == "reject":
            raise RunRequestError("Preflight failed: " + decision.reason)
        pf_warnings = decision.warnings
        review = str(review_mode or "strict")
        if review not in REVIEW_MODES:
            raise RunRequestError("Review mode must be strict or demo.")
        # UI validation only; the worker validates again in parse_command.
        strategy_hint = str(strategy or "auto")
        if strategy_hint not in HINT_IDS:
            raise RunRequestError(
                "Strategy must be one of " + ", ".join(HINT_IDS) + "."
            )
        research = str(research_mode or "auto")
        if research not in RESEARCH_MODES:
            raise RunRequestError(
                "Research mode must be one of " + ", ".join(RESEARCH_MODES) + "."
            )
        # Empty budgets mean "auto": the flags stay out of the argv and
        # the pipeline falls back to its own defaults (20 turns / 600 s).
        turns = _optional_budget(max_turns, field="Max turns", low=1, high=200)
        seconds = _optional_budget(timeout, field="Timeout", low=10, high=86_400)
        seed_reason = str(repair_reason or "").strip()
        if len(seed_reason) > REASON_CAP:
            raise RunRequestError(f"The repair reason is too long (limit {REASON_CAP:,} chars).")
        if repair_of is not None and not is_valid_task_id(repair_of):
            raise RunRequestError("Invalid repair source task id.")
        self._check_capacity()

        task_id = str(uuid.uuid4())
        slug = slugify(Path(str(ticket_name or "")).stem)
        ticket_dir = self.worktree_root / "_tickets"
        log_dir = self.worktree_root / "_runs"
        try:
            ticket_dir.mkdir(parents=True, exist_ok=True)
            log_dir.mkdir(parents=True, exist_ok=True)
            ticket_path = ticket_dir / f"{task_id}-{slug}.md"
            ticket_path.write_text(text, encoding="utf-8")
        except OSError as exc:
            raise RunRequestError(f"Could not store the ticket: {exc}") from exc
        log_path = log_dir / f"{task_id}.log"

        # One argv builder for every launcher (orchestrator.run_spec).
        # In queue mode the same spec is forwarded inside the command
        # payload below; ``cmd`` is then only the recorded preview.
        spec = RunSpec(
            ticket=ticket_path,
            repo=target.path,
            task_id=task_id,
            worktree_root=self.worktree_root,
            nats_url=self.nats_url,
            max_turns=turns,
            timeout=seconds,
            researcher_module=(
                "agents.researcher" if researcher else None
            ),
            review_mode=review,
            repair_reason=seed_reason or None,
            repair_of=repair_of,
            strategy=strategy_hint,
            research_mode=research,
        )
        preview_spec = spec
        if self.launcher == "queue":
            # The worker forwards strategy/research from the payload;
            # the recorded preview argv stays flag-free for them.
            preview_spec = replace(spec, strategy="auto", research_mode=None)
        cmd = [*self.command_prefix, *preview_spec.to_argv()]

        requested: dict[str, Any] = {
            "command": "run.repair" if repair_of else "run.started",
            "repo": str(target.path),
            "repoName": target.name,
            "ticketPath": str(ticket_path),
            "ticketChars": len(text),
            "researcher": bool(researcher),
            "researchMode": research,
            "reviewMode": review,
            # Always written so the evidence shows the hint even for auto;
            # the worker defaults a missing field to auto as well.
            "strategy": strategy_hint,
            "requestedAt": utc_now_iso(),
        }
        if turns is not None:
            requested["maxTurns"] = turns
        if seconds is not None:
            requested["timeout"] = seconds
        if repair_of:
            requested["repairOf"] = str(repair_of)
            requested["repairReason"] = seed_reason
        if pf_warnings:
            requested["preflightWarnings"] = list(pf_warnings)

        handle = RunHandle(
            task_id=task_id,
            ticket_path=ticket_path,
            ticket_name=ticket_path.name,
            run_title=clean_title(run_title) or suggest_title(text),
            repo=target.path,
            log_path=log_path,
            started_at=time.time(),
            extra={
                "cmd": cmd,
                "reviewMode": review,
                "strategy": strategy_hint,
                "researchMode": research,
                "researcher": bool(researcher),
                "maxTurns": turns,
                "timeout": seconds,
                "preflightWarnings": list(pf_warnings),
            },
            repair_of=str(repair_of) if repair_of else None,
            launcher=self.launcher,
            state="queued" if self.launcher == "queue" else "starting",
        )

        return await self._launch(handle, requested)

    async def _launch(self, handle: RunHandle, requested: dict[str, Any]) -> RunHandle:
        task_id = handle.task_id
        if self.launcher == "queue":
            # Queue mode: the worker owns the process. The register is
            # written before the command so the worker can always merge
            # its pid/state into an existing entry.
            self._runs[task_id] = handle
            self._write_state(handle)
            try:
                if self.publisher is None:
                    raise RuntimeError("no event publisher is configured")
                await self.publisher(
                    task_id, SUBJECTS["factory.command.requested"], requested
                )
            except Exception as exc:
                self._record(handle, "lost", cancel_reason=f"publish failed: {exc}")
                try:
                    if self.publisher is not None:
                        await self.publisher(
                            task_id,
                            SUBJECTS["factory.command.rejected"],
                            {"reason": str(exc), **requested},
                        )
                except Exception:
                    pass
                raise RunRequestError(
                    f"Could not publish the request: {exc}"
                ) from exc
            return handle

        try:
            if self.publisher is None:
                raise RuntimeError("no event publisher is configured")
            await self.publisher(task_id, SUBJECTS["factory.command.requested"], requested)
        except Exception as exc:
            raise RunRequestError(f"Could not publish the request: {exc}") from exc

        try:
            handle.process = await spawn_orchestrator(handle, self.factory_root, self.nats_url)
        except Exception as exc:
            handle.error = str(exc)
            handle.state = "lost"
            try:
                await self.publisher(
                    task_id,
                    SUBJECTS["factory.command.rejected"],
                    {"reason": str(exc), **requested},
                )
            except Exception:
                pass
            raise RunRequestError(f"Could not start the orchestrator: {exc}") from exc
        handle.pid = handle.process.pid
        handle.state = "running"
        self._runs[task_id] = handle
        self._write_state(handle)
        self._watch(handle)
        return handle

    def _watch(self, handle: RunHandle) -> None:
        async def watch() -> None:
            process = handle.process
            if process is None:
                return
            try:
                code = await process.wait()
            except Exception:
                return
            if handle.state != "cancelled":
                self._record(handle, "exited", exit_code=code)

        task = asyncio.create_task(watch())
        self._watchers.add(task)
        task.add_done_callback(self._watchers.discard)
