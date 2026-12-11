"""Durable JetStream worker for monitor-launched runs.

The monitor publishes ``factory.command.requested`` and no longer spawns
an orchestrator itself. This worker consumes those commands from a
durable JetStream consumer, validates them against the same allowlists
as the UI, spawns ``orchestrator.main`` as an isolated process and
updates the operational run register.

Evidence rules stay unchanged: the FACTORY stream is the only truth.
The worker writes only to the run register, the process log and NATS
(rejections). A command is acknowledged only after ``factory.task.created``
appeared, so a crash before the run started leads to redelivery. The
request ``eventId`` and an existing ``task.created`` event deduplicate
commands that were already handled.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import shlex
import signal
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from nats.js.api import AckPolicy, ConsumerConfig, DeliverPolicy

from events.schema import (
    AGENT_ORCHESTRATOR,
    STREAM_NAME,
    SUBJECTS,
    make_event,
    parse_event,
)
from orchestrator.nats_client import (
    connect_js,
    follow_task_events,
    publish_event,
    replay_all_events,
)
from orchestrator.policy import (
    allowed_repo_roots,
    bounded_int,
    is_valid_task_id,
    resolve_inside,
)
from orchestrator.run_register import read_register, register_path, update_register
from orchestrator.strategies import HINT_IDS, RESEARCH_MODES, is_valid_hint

logger = logging.getLogger("orchestrator.worker")

FACTORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DURABLE = "orchestrator-worker"
COMMAND_SUBJECT = SUBJECTS["factory.command.requested"]
TICKET_CAP = 200_000
REASON_CAP = 4_000
MAX_PARALLEL_DEFAULT = 3
TASK_CREATE_TIMEOUT_DEFAULT = 120.0
LEDGER_LIMIT = 2_000

_REVIEW_MODES = ("strict", "demo")


class CommandError(ValueError):
    """A command that must be rejected without starting a run."""


@dataclass(frozen=True)
class CommandSpec:
    event_id: str
    task_id: str
    ticket: Path
    repo: Path
    repo_name: str
    researcher: bool
    review_mode: str
    max_turns: int | None
    timeout: int | None
    repair_of: str | None
    repair_reason: str
    requested: dict[str, Any]
    strategy: str = "auto"
    research_mode: str = "auto"


def _bounded_int(raw: object, *, field: str, default: int, low: int, high: int) -> int:
    """``orchestrator.policy.bounded_int`` with the worker's error type."""
    try:
        return bounded_int(raw, field=field, default=default, low=low, high=high)
    except ValueError as exc:
        raise CommandError(str(exc)) from exc


def parse_command(
    event: dict[str, Any],
    *,
    factory_root: Path | str = FACTORY_ROOT,
    worktree_root: Path | str,
    repo_extra: str | None = None,
) -> CommandSpec:
    """Validate one ``factory.command.requested`` event.

    The worker trusts the event subject, not the JSON ``type`` alone,
    and re-applies the UI's path and limit checks. A command can only
    point at a ticket inside the ticket sidecar and at a repo from the
    configured allowlist.
    """
    if event.get("type") != COMMAND_SUBJECT:
        raise CommandError(f"unexpected subject: {event.get('type')}")
    task_id = str(event.get("taskId") or "")
    if not is_valid_task_id(task_id):
        raise CommandError("invalid task id")
    event_id = str(event.get("eventId") or "")
    if not event_id:
        raise CommandError("command has no eventId")
    payload = event.get("payload")
    if not isinstance(payload, dict):
        raise CommandError("command payload is not an object")

    raw_ticket = str(payload.get("ticketPath") or "")
    if not raw_ticket:
        raise CommandError("command has no ticketPath")
    ticket = Path(raw_ticket).expanduser()
    ticket_root = Path(worktree_root) / "_tickets"
    if not resolve_inside(ticket, ticket_root):
        raise CommandError(f"ticket is outside {ticket_root}")
    if not ticket.is_file():
        raise CommandError(f"ticket does not exist: {ticket}")
    try:
        chars = len(ticket.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise CommandError(f"ticket is not readable: {exc}") from exc
    if chars == 0:
        raise CommandError("ticket is empty")
    if chars > TICKET_CAP:
        raise CommandError(f"ticket is too large ({chars:,} chars)")

    raw_repo = str(payload.get("repo") or "")
    if not raw_repo:
        raise CommandError("command has no repo")
    repo = Path(raw_repo).expanduser()
    if not repo.is_dir():
        raise CommandError(f"repo does not exist: {repo}")
    repo = repo.resolve()
    allowed = allowed_repo_roots(Path(factory_root), repo_extra)
    if allowed and not any(repo == root or resolve_inside(repo, root) for root in allowed):
        raise CommandError(f"repo is not allowed: {repo}")
    if not allowed:
        raise CommandError("no repositories are configured for the worker")

    review = str(payload.get("reviewMode") or "strict")
    if review not in _REVIEW_MODES:
        raise CommandError("review mode must be strict or demo")
    raw_turns = payload.get("maxTurns")
    turns = (
        None
        if raw_turns is None or (isinstance(raw_turns, str) and not raw_turns.strip())
        else _bounded_int(raw_turns, field="max turns", default=20, low=1, high=200)
    )
    raw_timeout = payload.get("timeout")
    timeout = (
        None
        if raw_timeout is None or (isinstance(raw_timeout, str) and not raw_timeout.strip())
        else _bounded_int(raw_timeout, field="timeout", default=600, low=10, high=86_400)
    )
    raw_research_mode = payload.get("researchMode")
    if raw_research_mode is None or (isinstance(raw_research_mode, str) and not raw_research_mode.strip()):
        research_mode = "on" if payload.get("researcher") else "auto"
    elif raw_research_mode in RESEARCH_MODES:
        research_mode = str(raw_research_mode)
    else:
        raise CommandError(
            f"research mode must be one of {', '.join(RESEARCH_MODES)}"
        )
    repair_of = str(payload.get("repairOf") or "") or None
    if repair_of is not None and not is_valid_task_id(repair_of):
        raise CommandError("invalid repair source task id")
    repair_reason = str(payload.get("repairReason") or "").strip()
    if len(repair_reason) > REASON_CAP:
        raise CommandError(f"repair reason is too long (limit {REASON_CAP:,} chars)")
    raw_strategy = payload.get("strategy")
    if raw_strategy is None or (isinstance(raw_strategy, str) and not raw_strategy.strip()):
        strategy = "auto"
    elif is_valid_hint(raw_strategy):
        strategy = str(raw_strategy)
    else:
        raise CommandError(f"strategy must be one of {', '.join(HINT_IDS)}")

    return CommandSpec(
        event_id=event_id,
        task_id=task_id,
        ticket=ticket.resolve(),
        repo=repo,
        repo_name=str(payload.get("repoName") or repo.name),
        researcher=bool(payload.get("researcher")),
        review_mode=review,
        max_turns=turns,
        timeout=timeout,
        repair_of=repair_of,
        repair_reason=repair_reason,
        requested=payload,
        strategy=strategy,
        research_mode=research_mode,
    )


def command_argv(
    spec: CommandSpec,
    *,
    worktree_root: Path | str,
    python: str | None = None,
    main_module: str = "orchestrator.main",
    nats_url: str | None = None,
) -> list[str]:
    argv = [
        python or sys.executable,
        "-m",
        main_module,
        "--ticket",
        str(spec.ticket),
        "--repo",
        str(spec.repo),
        "--task-id",
        spec.task_id,
        "--worktree-root",
        str(worktree_root),
        "--review-mode",
        spec.review_mode,
    ]
    if spec.max_turns is not None:
        argv += ["--max-turns", str(spec.max_turns)]
    if spec.timeout is not None:
        argv += ["--timeout", str(spec.timeout)]
    if spec.research_mode != "auto":
        argv += ["--research-mode", spec.research_mode]
    if nats_url:
        argv += ["--nats-url", nats_url]
    if spec.researcher and spec.research_mode == "on":
        # Legacy bool payload (researcher=true parsed to mode "on"): keep
        # the explicit module flag for compatibility with older payloads.
        argv.append("--researcher")
    if spec.repair_reason:
        argv += ["--repair-reason", spec.repair_reason]
    if spec.repair_of:
        argv += ["--repair-of", spec.repair_of]
    if spec.strategy != "auto":
        argv += ["--strategy", spec.strategy]
    return argv


class CommandLedger:
    """Remember handled command event ids across worker restarts.

    The ledger is operational state under ``_worker/``; it is not
    evidence. It matters for commands that were rejected and therefore
    never produced a ``task.created`` event.
    """

    def __init__(self, worktree_root: Path | str) -> None:
        self.path = Path(worktree_root) / "_worker" / "commands.json"
        self._entries: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        entries = data.get("commands") if isinstance(data, dict) else None
        if isinstance(entries, dict):
            self._entries = {
                str(key): value
                for key, value in entries.items()
                if isinstance(value, dict)
            }

    def seen(self, event_id: str) -> dict[str, Any] | None:
        return self._entries.get(event_id)

    def mark(self, event_id: str, outcome: str, **extra: Any) -> None:
        self._entries[event_id] = {
            "outcome": outcome,
            "at": time.time(),
            **extra,
        }
        if len(self._entries) > LEDGER_LIMIT:
            ordered = sorted(
                self._entries.items(), key=lambda item: item[1].get("at", 0)
            )
            self._entries = dict(ordered[-LEDGER_LIMIT:])
        self._write()

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(
            json.dumps({"commands": self._entries}, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, self.path)


class Worker:
    def __init__(
        self,
        *,
        nats_url: str,
        worktree_root: Path | str,
        factory_root: Path | str = FACTORY_ROOT,
        repo_extra: str | None = None,
        durable: str = DEFAULT_DURABLE,
        max_parallel: int = MAX_PARALLEL_DEFAULT,
        task_create_timeout: float = TASK_CREATE_TIMEOUT_DEFAULT,
        python: str | None = None,
        main_module: str = "orchestrator.main",
    ) -> None:
        self.nats_url = nats_url
        self.worktree_root = Path(worktree_root).resolve()
        self.factory_root = Path(factory_root).resolve()
        self.repo_extra = repo_extra
        self.durable = durable
        self.max_parallel = max(1, int(max_parallel))
        self.task_create_timeout = task_create_timeout
        self.python = python or sys.executable
        self.main_module = main_module
        self.ledger = CommandLedger(self.worktree_root)
        self.created_tasks: set[str] = set()
        self.cancelled_tasks: set[str] = set()
        self._active: dict[str, asyncio.subprocess.Process] = {}
        self._supervisors: set[asyncio.Task] = set()
        self._stop = asyncio.Event()
        self._semaphore = asyncio.Semaphore(self.max_parallel)

    # -- lifecycle ------------------------------------------------------

    def request_stop(self) -> None:
        self._stop.set()

    def _install_signal_handlers(self) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, self.request_stop)
            except (NotImplementedError, RuntimeError):
                signal.signal(sig, lambda _signum, _frame: self.request_stop())

    async def shutdown(self) -> None:
        """Stop in-flight orchestrators and their agent/test groups."""
        processes = list(self._active.values())
        for process in processes:
            self._signal_process(process, signal.SIGTERM)
        for task in list(self._supervisors):
            task.cancel()
        await asyncio.gather(*self._supervisors, return_exceptions=True)
        for process in processes:
            if process.returncode is None:
                self._signal_process(process, signal.SIGKILL)
                try:
                    await asyncio.wait_for(process.wait(), timeout=5.0)
                except (TimeoutError, asyncio.TimeoutError):
                    pass

    @staticmethod
    def _signal_process(process: asyncio.subprocess.Process, sig: int) -> None:
        try:
            if os.name == "nt":
                process.send_signal(sig)
            else:
                os.killpg(process.pid, sig)
        except OSError:
            pass

    # -- stream ---------------------------------------------------------

    async def _subscribe(self, js):
        config = ConsumerConfig(
            durable_name=self.durable,
            filter_subject=COMMAND_SUBJECT,
            ack_policy=AckPolicy.EXPLICIT,
            deliver_policy=DeliverPolicy.ALL,
            ack_wait=3600,
        )
        return await js.pull_subscribe(
            COMMAND_SUBJECT,
            durable=self.durable,
            stream=STREAM_NAME,
            config=config,
        )

    async def _prime_from_stream(self, js) -> None:
        for event in await replay_all_events(js):
            task_id = str(event.get("taskId") or "")
            if not task_id:
                continue
            kind = event.get("type")
            if kind in (
                SUBJECTS["factory.task.created"],
                SUBJECTS["factory.triage.rejected"],
            ):
                self.created_tasks.add(task_id)
            elif kind == SUBJECTS["factory.task.cancelled"]:
                self.cancelled_tasks.add(task_id)

    async def run(self, *, once: bool = False) -> int:
        self._install_signal_handlers()
        nc, js = await connect_js(self.nats_url)
        try:
            await self._prime_from_stream(js)
            sub = await self._subscribe(js)
            logger.info(
                "worker listening on %s (durable=%s, max_parallel=%s)",
                COMMAND_SUBJECT,
                self.durable,
                self.max_parallel,
            )
            while not self._stop.is_set():
                await self._semaphore.acquire()
                if self._stop.is_set():
                    self._semaphore.release()
                    break
                try:
                    messages = await sub.fetch(1, timeout=2.0)
                except (TimeoutError, asyncio.TimeoutError):
                    self._semaphore.release()
                    if once:
                        break
                    continue
                if not messages:
                    self._semaphore.release()
                    if once:
                        break
                    continue
                message = messages[0]
                retained = False
                try:
                    retained = await self._handle(js, message)
                except Exception:  # noqa: BLE001 - one bad command must not stop the worker
                    logger.exception("command failed")
                    try:
                        await message.nak()
                    except Exception:
                        pass
                else:
                    if not retained:
                        # Rejected, deduplicated, or cancelled: handled.
                        try:
                            await message.ack()
                        except Exception:
                            logger.exception("could not acknowledge command")
                finally:
                    if not retained:
                        self._semaphore.release()
            return 0
        finally:
            await self.shutdown()
            await nc.close()

    # -- command handling -----------------------------------------------

    async def _handle(self, js, message) -> bool:
        try:
            event = parse_event(message.data)
        except (ValueError, TypeError) as exc:
            logger.warning("dropping malformed command: %s", exc)
            return False

        try:
            spec = parse_command(
                event,
                factory_root=self.factory_root,
                worktree_root=self.worktree_root,
                repo_extra=self.repo_extra,
            )
        except CommandError as exc:
            event_id = str(event.get("eventId") or "")
            if event_id:
                self.ledger.mark(event_id, "rejected", reason=str(exc)[:200])
            await self._reject(js, event, str(exc))
            logger.warning("rejected command: %s", exc)
            return False

        known = self.ledger.seen(spec.event_id)
        if known is not None:
            logger.info("command %s already handled (%s)", spec.event_id, known.get("outcome"))
            return False
        if spec.task_id in self.created_tasks:
            self.ledger.mark(spec.event_id, "duplicate", taskId=spec.task_id)
            logger.info("task %s already created; skipping duplicate command", spec.task_id)
            return False
        if spec.task_id in self.cancelled_tasks or self._register_cancelled(spec.task_id):
            self.ledger.mark(spec.event_id, "cancelled", taskId=spec.task_id)
            logger.info("task %s was cancelled before it started", spec.task_id)
            return False
        if spec.task_id in self._active:
            self.ledger.mark(spec.event_id, "duplicate", taskId=spec.task_id)
            logger.info("task %s is already running in this worker", spec.task_id)
            return False
        if self._previous_attempt_in_flight(spec):
            return False

        try:
            process = await self._spawn(spec)
        except Exception as exc:
            await self._reject(js, event, f"could not start orchestrator: {exc}")
            self.ledger.mark(spec.event_id, "spawn-failed", taskId=spec.task_id)
            logger.exception("spawn failed for task %s", spec.task_id)
            return False

        self._active[spec.task_id] = process
        update_register(
            self.worktree_root,
            spec.task_id,
            state="starting",
            pid=process.pid,
            logPath=str(self._log_path(spec.task_id)),
            ticketPath=str(spec.ticket),
            ticketName=spec.ticket.name,
            repo=str(spec.repo),
            reviewMode=spec.review_mode,
            researcher=spec.researcher,
            researchMode=spec.research_mode,
            maxTurns=spec.max_turns,
            timeout=spec.timeout,
            repairOf=spec.repair_of or "",
            launcher="queue",
        )

        if self._register_cancelled(spec.task_id):
            # The monitor may have cancelled while we were spawning.
            await self._terminate(process)
            self._active.pop(spec.task_id, None)
            self.ledger.mark(spec.event_id, "cancelled", taskId=spec.task_id)
            return False

        created = await self._wait_for_task_created(js, spec.task_id, process)
        if not created:
            code = process.returncode
            if code is None:
                code = await self._terminate(process)
            self._active.pop(spec.task_id, None)
            if self._register_cancelled(spec.task_id):
                self.ledger.mark(spec.event_id, "cancelled", taskId=spec.task_id)
                return False
            update_register(
                self.worktree_root,
                spec.task_id,
                state="exited",
                exitCode=code,
                error="orchestrator exited before factory.task.created",
            )
            self.ledger.mark(spec.event_id, "not-created", taskId=spec.task_id)
            await self._reject(
                js,
                event,
                "orchestrator exited before factory.task.created; see the run log",
                task_id=spec.task_id,
            )
            logger.error("task %s did not publish factory.task.created", spec.task_id)
            return False

        self.created_tasks.add(spec.task_id)
        update_register(self.worktree_root, spec.task_id, state="running")
        self.ledger.mark(spec.event_id, "started", taskId=spec.task_id)
        logger.info("started task %s (pid %s)", spec.task_id, process.pid)
        # Ack only now: a crash before this point redelivers the command.
        try:
            await message.ack()
        except Exception:
            logger.exception("could not acknowledge command %s", spec.event_id)
        supervisor = asyncio.create_task(self._supervise(spec, process))
        self._supervisors.add(supervisor)
        supervisor.add_done_callback(self._supervisors.discard)
        return True

    def _register_cancelled(self, task_id: str) -> bool:
        data = read_register(self.worktree_root, task_id)
        return bool(data and data.get("state") == "cancelled")

    @staticmethod
    def _pid_alive(pid: object) -> bool:
        if not isinstance(pid, int) or pid <= 0:
            return False
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True

    def _previous_attempt_in_flight(self, spec: CommandSpec) -> bool:
        """Do not spawn a second orchestrator for an unresolved task.

        A worker crash before ``task.created`` leaves the command
        unacknowledged. If the old process is still alive it owns the
        run; if it is gone, the task is marked lost instead of retrying
        into an existing worktree.
        """
        data = read_register(self.worktree_root, spec.task_id)
        if not data:
            return False
        state = str(data.get("state") or "")
        if state not in {"starting", "running", "paused"}:
            return False
        if self._pid_alive(data.get("pid")):
            self.ledger.mark(spec.event_id, "already-running", taskId=spec.task_id)
            logger.warning(
                "task %s is still running from a previous worker (pid %s)",
                spec.task_id,
                data.get("pid"),
            )
            return True
        update_register(
            self.worktree_root,
            spec.task_id,
            state="lost",
            error="worker restarted; previous process is gone",
        )
        self.ledger.mark(spec.event_id, "lost", taskId=spec.task_id)
        logger.error("task %s was left behind by a previous worker", spec.task_id)
        return True

    def _log_path(self, task_id: str) -> Path:
        return register_path(self.worktree_root, task_id).with_suffix(".log")

    async def _spawn(self, spec: CommandSpec) -> asyncio.subprocess.Process:
        argv = command_argv(
            spec,
            worktree_root=self.worktree_root,
            python=self.python,
            main_module=self.main_module,
            nats_url=self.nats_url,
        )
        env = os.environ.copy()
        env["PYTHONPATH"] = (
            str(self.factory_root) + os.pathsep + env.get("PYTHONPATH", "")
        )
        env["NATS_URL"] = self.nats_url
        env["PYTHONUNBUFFERED"] = "1"
        kwargs: dict[str, Any] = {}
        if os.name != "nt":
            kwargs["start_new_session"] = True
        log_path = self._log_path(spec.task_id)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log = log_path.open("ab")
        try:
            log.write((f"$ {shlex.join(argv)}\\n\\n").encode("utf-8"))
            log.flush()
            return await asyncio.create_subprocess_exec(
                *argv,
                cwd=str(self.factory_root),
                env=env,
                stdout=log,
                stderr=asyncio.subprocess.STDOUT,
                **kwargs,
            )
        finally:
            log.close()

    async def _wait_for_task_created(
        self,
        js,
        task_id: str,
        process: asyncio.subprocess.Process,
    ) -> bool:
        async def wait_event() -> bool:
            async for event in follow_task_events(js, task_id, include_history=True):
                if event.get("type") in (
                    SUBJECTS["factory.task.created"],
                    SUBJECTS["factory.triage.rejected"],
                ):
                    return True
                if event.get("type") == SUBJECTS["factory.task.completed"]:
                    return False
            return False

        event_task = asyncio.create_task(wait_event())
        process_task = asyncio.create_task(process.wait())
        try:
            done, _pending = await asyncio.wait(
                {event_task, process_task},
                timeout=self.task_create_timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if event_task in done:
                return event_task.result()
            # The process exited first; give the stream a short grace
            # period because task.created may have been published just
            # before the exit.
            try:
                return await asyncio.wait_for(event_task, timeout=2.0)
            except (TimeoutError, asyncio.TimeoutError):
                return False
        except (TimeoutError, asyncio.TimeoutError):
            return False
        finally:
            for task in (event_task, process_task):
                if not task.done():
                    task.cancel()

    async def _supervise(
        self, spec: CommandSpec, process: asyncio.subprocess.Process
    ) -> None:
        try:
            code = await process.wait()
        except asyncio.CancelledError:
            self._signal_process(process, signal.SIGTERM)
            raise
        finally:
            self._active.pop(spec.task_id, None)
            self._semaphore.release()
        data = read_register(self.worktree_root, spec.task_id) or {}
        state = "cancelled" if data.get("state") == "cancelled" else "exited"
        try:
            update_register(
                self.worktree_root,
                spec.task_id,
                state=state,
                pid=process.pid,
                exitCode=code,
            )
        except OSError:
            pass

    async def _terminate(
        self, process: asyncio.subprocess.Process, grace: float = 5.0
    ) -> int | None:
        """SIGTERM the process group, then SIGKILL if it does not exit."""
        if process.returncode is not None:
            return process.returncode
        self._signal_process(process, signal.SIGTERM)
        try:
            return await asyncio.wait_for(process.wait(), timeout=grace)
        except (TimeoutError, asyncio.TimeoutError):
            pass
        self._signal_process(process, signal.SIGKILL)
        try:
            return await asyncio.wait_for(process.wait(), timeout=grace)
        except (TimeoutError, asyncio.TimeoutError):
            return None

    async def _reject(
        self,
        js,
        event: dict[str, Any],
        reason: str,
        *,
        task_id: str | None = None,
    ) -> None:
        target = task_id or str(event.get("taskId") or "")
        if not is_valid_task_id(target):
            return
        payload = {
            "reason": str(reason)[:REASON_CAP],
            "command": str((event.get("payload") or {}).get("command") or "run.started"),
            "requestEventId": str(event.get("eventId") or ""),
            "source": "worker",
        }
        try:
            await publish_event(
                js,
                make_event(
                    target,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.command.rejected"],
                    payload,
                ),
            )
        except Exception:
            logger.exception("could not publish command rejection")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Consume factory.command.requested from JetStream and run the pipeline"
    )
    parser.add_argument(
        "--nats-url",
        default=os.environ.get("NATS_URL", "nats://127.0.0.1:4222"),
    )
    parser.add_argument(
        "--worktree-root",
        default=os.environ.get(
            "FACTORY_WORKTREE_ROOT", str(FACTORY_ROOT / ".factory-worktrees")
        ),
    )
    parser.add_argument(
        "--repo-extra",
        default=os.environ.get("FACTORY_UI_REPOS"),
        help="Additional allowlisted repo roots (path-separated)",
    )
    parser.add_argument("--durable", default=DEFAULT_DURABLE)
    parser.add_argument("--max-parallel", type=int, default=MAX_PARALLEL_DEFAULT)
    parser.add_argument(
        "--task-create-timeout",
        type=float,
        default=TASK_CREATE_TIMEOUT_DEFAULT,
        help="Seconds to wait for factory.task.created before rejecting",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Process commands until the queue is idle, then exit",
    )
    parser.add_argument("--log-level", default=os.environ.get("FACTORY_LOG_LEVEL", "INFO"))
    return parser.parse_args(argv)


def main() -> None:
    load_dotenv()
    args = parse_args()
    logging.basicConfig(
        level=getattr(logging, str(args.log_level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    worker = Worker(
        nats_url=args.nats_url,
        worktree_root=Path(args.worktree_root),
        repo_extra=args.repo_extra,
        durable=args.durable,
        max_parallel=args.max_parallel,
        task_create_timeout=args.task_create_timeout,
    )
    raise SystemExit(asyncio.run(worker.run(once=args.once)))


if __name__ == "__main__":
    main()
