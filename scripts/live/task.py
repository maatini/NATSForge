"""One disposable container, one private JetStream, one normal factory CLI run.

This image must NOT contain the quality catalog or its expected solutions.
"""

import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from orchestrator.changeset import changeset_hash, snapshot_changes, valid_path
from orchestrator.delivery import verify_artifacts
from orchestrator.models import LLM_ROLES
from orchestrator.nats_client import (
    completion_present,
    connect,
    replay_task_events,
    verify_history,
)
from orchestrator.pipeline_state import PipelineState
from orchestrator.pipeline_types import PipelinePaths
from orchestrator.run_spec import RunSpec
from orchestrator.sealing import ensure_seal_matches
from orchestrator.worktree import worktree_path

METER = "NATSFORGE_LIVE_USAGE:"
NATS = "nats://127.0.0.1:4222"
# The runner's /tmp is a 512 MiB tmpfs. The host FACTORY default is 2 GiB.
LIVE_STREAM_MAX_BYTES = 64 * 1024 * 1024


def measurements(text):
    return [
        json.loads(line[len(METER) :])
        for line in text.splitlines()
        if line.startswith(METER)
    ]


def spec_for(payload, base):
    # Only the disposable HOME uses this ignore file. Do not edit the ticket baseline.
    ignore = base / ".config/git/ignore"
    ignore.parent.mkdir(parents=True)
    ignore.write_text("__pycache__/\n*.py[cod]\n.pytest_cache/\n", encoding="utf-8")
    repo = base / "repo"
    repo.mkdir()
    for rel, body in payload["baseline"].items():
        if not valid_path(rel):
            raise ValueError("invalid baseline path")
        file = repo / rel
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(body.encode())
    ticket = base / "ticket.md"
    ticket.write_bytes(payload["ticket"].encode())
    b = payload["budget"]
    return RunSpec(
        ticket=ticket,
        repo=repo,
        task_id=payload["task_id"],
        worktree_root=base / "work",
        nats_url=NATS,
        review_mode="strict",
        research_mode="off",
        strategy="auto",
        max_turns=b["turns"],
        max_repairs=b["repairs"],
        timeout=b["timeout"],
    )


def files(root):
    result = {}
    total = 0
    if not root.is_dir() or root.is_symlink():
        raise ValueError("worktree missing")
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if path.is_symlink():
            raise ValueError("symlink in submission")
        if (
            path.is_dir()
            or rel.parts[0] == ".git"
            or {"__pycache__", ".pytest_cache"} & set(rel.parts)
        ):
            continue
        if not path.is_file() or not valid_path(rel.as_posix()):
            raise ValueError("unsupported file")
        total += path.stat().st_size
        if total > 1_000_000 or len(result) >= 100:
            raise ValueError("oversized submission")
        result[rel.as_posix()] = path.read_bytes().decode("utf-8")
    return result


async def history(task_id):
    # Only the CLI should create the stream. Missing evidence must fail replay.
    nc = await connect(NATS)
    try:
        return await replay_task_events(nc.jetstream(), task_id, include_legacy=False)
    finally:
        await nc.close()


def collect(spec, code, events, usage):
    paths = PipelinePaths.for_task(spec.worktree_root, spec.task_id)
    state = PipelineState.load(paths.state)
    tree = worktree_path(spec.worktree_root, spec.task_id)
    if (
        state.task_id != spec.task_id
        or state.order["options"] != spec.order_options()
        or not state.delivered
        or not state.completion
        or not completion_present(events, state.completion)
        or state.applied
        or state.apply_error
        or code not in (0, 1)
    ):
        raise ValueError("unbound completion")
    verify_history(events, state.evidence)
    if state.changeset_hash != changeset_hash(snapshot_changes(tree)):
        raise ValueError("candidate changed after checkpoint")
    if state.review in ("passed", "needs_human"):
        ensure_seal_matches(events, state, paths.receipt, spec.repo)
    approved = state.review == "passed" and state.gate == "passed" and code == 0
    verify_artifacts(state, paths, tree)
    if code == 0 and not (
        state.stage == "done"
        and (approved or state.strategy_id in ("test-only", "research-only"))
    ):
        raise ValueError("missing delivery")
    snapshot = files(tree)
    if state.strategy_id == "research-only":
        for path in (paths.research, paths.plan):
            if path.name in snapshot or not path.is_file() or path.is_symlink():
                raise ValueError("missing or shadowed output")
            snapshot[path.name] = path.read_text(encoding="utf-8")
    roles = []
    for event in events:
        data = event["payload"]
        if event["type"] == "factory.agent.started" and data.get("role") in LLM_ROLES:
            roles.append({key: data.get(key) for key in ("role", "model", "effort")})
    return dict(
        task_id=spec.task_id,
        classified=state.strategy_id,
        successful=code == 0,
        approved=approved,
        repairs=state.repairs,
        files=snapshot,
        usage=usage,
        roles=roles,
        gate=state.gate,
        review=state.review,
        changeset_hash=state.changeset_hash,
        completion_id=state.completion["eventId"],
    )


def execute(payload, base):
    spec = spec_for(payload, base)
    env = dict(
        os.environ,
        HOME=str(base),
        NATS_URL=NATS,
        FACTORY_STREAM_MAX_BYTES=str(LIVE_STREAM_MAX_BYTES),
        ANTHROPIC_API_KEY=payload["gateway_token"],
        ANTHROPIC_BASE_URL=payload["gateway"],
        FACTORY_LIVE_METER="1",
    )
    for role, settings in payload["roles"].items():
        env["FACTORY_MODEL_" + role.upper()] = settings["model"]
        env["FACTORY_EFFORT_" + role.upper()] = settings["effort"]
    with subprocess.Popen(
        ["nats-server", "-js", "-a", "127.0.0.1", "-sd", str(base / "stream")],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as server:
        try:
            for _ in range(100):
                if server.poll() is not None:
                    raise RuntimeError("private NATS failed")
                try:
                    with socket.create_connection(("127.0.0.1", 4222), timeout=0.1):
                        break
                except OSError:
                    time.sleep(0.05)
            else:
                raise RuntimeError("private NATS timed out")
            result = subprocess.run(
                spec.to_argv(python=sys.executable),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
            events = asyncio.run(history(spec.task_id))
            return collect(
                spec,
                result.returncode,
                events,
                measurements(result.stdout.decode(errors="replace")),
            )
        finally:
            server.terminate()


def main():
    with tempfile.TemporaryDirectory() as tmp:
        payload = json.load(sys.stdin)
        print(json.dumps(execute(payload, Path(tmp)), allow_nan=False))


if __name__ == "__main__":
    main()
