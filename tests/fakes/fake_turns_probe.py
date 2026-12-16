"""LLM-free probe agent used by the max-turns wiring test.

Records the ``--max-turns`` value the pipeline passes for its role into
``$FAKE_TURNS_OUT`` (merging with prior records) and speaks just enough
of the event protocol for the pipeline to continue. The role and the
stage payloads come from ``--probe-role``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from events.schema import SUBJECTS, make_event, plan_publication
from orchestrator.nats_client import connect_js, publish_event

PLAN_TEXT = (
    "# Plan\n\n## Task type\ntask_class: existing-change\narchitecture: existing-tree\nprobe\n\n"
    "## Architecture\nprobe\n\n## Layers\nprobe\n\n"
    "## Simplicity\nprobe\n\n## Steps\nprobe\n"
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--nats-url", required=True)
    parser.add_argument("--max-turns", type=int, default=-1)
    parser.add_argument("--ticket")
    parser.add_argument("--plan")
    parser.add_argument("--research")
    parser.add_argument("--output")
    parser.add_argument("--output-dir")
    parser.add_argument("--strategy", default="implement")
    parser.add_argument("--write-root", action="append", default=[])
    parser.add_argument("--mutable-existing", action="append", default=[])
    parser.add_argument("--test-command", action="append", default=[])
    parser.add_argument("--repair-reason", default=None)
    parser.add_argument("--triage", default=None)
    parser.add_argument("--acceptance")
    parser.add_argument("--architecture", default=None)
    parser.add_argument("--effort", default=None)
    parser.add_argument("--has-write-roots", action="store_true")
    parser.add_argument("--triage-retries", type=int, default=1)
    parser.add_argument("--planner-retries", type=int, default=1)
    parser.add_argument("--probe-role", required=True)
    return parser.parse_args(argv)


def _record(role: str, max_turns: int) -> None:
    out = os.environ.get("FAKE_TURNS_OUT")
    if not out:
        return
    path = Path(out)
    seen: dict[str, int] = {}
    if path.exists():
        try:
            seen = json.loads(path.read_text())
        except (OSError, ValueError):
            seen = {}
    seen[role] = max_turns
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(seen))


async def run(args: argparse.Namespace) -> int:
    role = args.probe_role
    _record(role, args.max_turns)
    nc, js = await connect_js(args.nats_url)
    task_id = args.task_id
    worktree = Path(args.worktree)
    try:
        await publish_event(
            js,
            make_event(
                task_id,
                role,
                SUBJECTS["factory.agent.started"],
                {"role": role, "worktree": str(worktree), "pid": os.getpid()},
            ),
        )
        if role == "researcher":
            out_path = Path(args.output)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            text = "# Research\n\nprobe notes\n"
            out_path.write_text(text)
            await publish_event(
                js,
                make_event(
                    task_id,
                    role,
                    SUBJECTS["factory.research.published"],
                    {"path": str(out_path), "chars": len(text)},
                ),
            )
        elif role == "planner":
            out_path = Path(args.output)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(PLAN_TEXT.encode())
            await publish_event(
                js,
                make_event(
                    task_id,
                    role,
                    SUBJECTS["factory.plan.published"],
                    plan_publication(str(out_path), PLAN_TEXT),
                ),
            )
        elif role == "tester":
            tests_dir = worktree / "tests"
            tests_dir.mkdir(exist_ok=True)
            (tests_dir / "__init__.py").touch()
            (tests_dir / "test_utils.py").write_text(
                "from utils import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"
            )
        elif role == "builder":
            (worktree / "utils.py").write_text("def add(a, b):\n    return a + b\n")
        elif role == "triage":
            out_path = Path(args.output)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            record = {
                "workIntent": "implement",
                "artifactType": "existing-change",
                "scope": "medium",
                "risk": "low",
                "confidence": "high",
                "needsResearch": False,
                "researchReason": "",
                "rationale": "probe",
                "reasonCode": None,
                "architecture": {
                    "shape": "existing-tree",
                    "layout": "existing-tree",
                    "organization": "none",
                    "alternatives": [],
                    "rationale": "probe",
                },
            }
            out_path.write_text(json.dumps(record))
            await publish_event(
                js,
                make_event(
                    task_id,
                    role,
                    SUBJECTS["factory.triage.assessed"],
                    {"path": str(out_path), "chars": len(out_path.read_text())},
                ),
            )
        elif role == "reviewer":
            out_dir = Path(args.output_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "review.json").write_text(
                '{"verdict": "passed", "reason": "probe", "changesetHash": ""}'
            )
        await publish_event(
            js,
            make_event(
                task_id,
                role,
                SUBJECTS["factory.agent.finished"],
                {"role": role, "status": "ok"},
            ),
        )
        return 0
    finally:
        await nc.close()


def main() -> None:
    raise SystemExit(asyncio.run(run(parse_args())))


if __name__ == "__main__":
    main()
