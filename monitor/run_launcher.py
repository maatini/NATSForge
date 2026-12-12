"""Start a local orchestrator subprocess; queue mode never calls this."""

from __future__ import annotations

import asyncio
import os
import shlex
from pathlib import Path

from monitor.run_types import RunHandle


async def spawn_orchestrator(
    handle: RunHandle,
    factory_root: Path,
    nats_url: str,
) -> asyncio.subprocess.Process:
    cmd = handle.extra["cmd"]
    pf_warnings = handle.extra["preflightWarnings"]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(factory_root) + os.pathsep + env.get("PYTHONPATH", "")
    env["NATS_URL"] = nats_url
    env["PYTHONUNBUFFERED"] = "1"

    kwargs: dict = {}
    if os.name != "nt":
        kwargs["start_new_session"] = True
    log = handle.log_path.open("ab")
    try:
        log.write((f"$ {shlex.join(cmd)}\n\n").encode("utf-8"))
        if handle.extra["repoCreated"]:
            log.write(
                (
                    f"created target repo: examples/{handle.repo.name}"
                    f" (stack: {handle.extra['repoStack'] or 'existing'})\n\n"
                ).encode("utf-8")
            )
        for warning in pf_warnings:
            log.write(f"preflight warning: {warning}\n".encode("utf-8"))
        if pf_warnings:
            log.write(b"\n")
        log.flush()
        return await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(factory_root),
            env=env,
            stdout=log,
            stderr=asyncio.subprocess.STDOUT,
            **kwargs,
        )
    finally:
        log.close()
