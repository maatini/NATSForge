"""LLM-free builder used by pipeline tests.

Publishes the same evidence events a real builder would, then writes
add() + a test into the worktree. NATS remains the only evidence log.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import sys
from pathlib import Path

# Project root on sys.path when launched as a script.
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from events.schema import AGENT_BUILDER, SUBJECTS, make_event, summarize_tool_input
from orchestrator.nats_client import connect_js, publish_event
from orchestrator.worktree import git_diff


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--ticket", required=True)
    parser.add_argument("--nats-url", required=True)
    parser.add_argument("--max-turns", type=int, default=20)
    return parser.parse_args(argv)


async def run(args: argparse.Namespace) -> int:
    nc, js = await connect_js(args.nats_url)
    task_id = args.task_id
    worktree = Path(args.worktree)
    try:
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_BUILDER,
                SUBJECTS["factory.agent.started"],
                {"role": "builder", "worktree": str(worktree), "pid": __import__("os").getpid()},
            ),
        )
        ticket = Path(args.ticket).read_text()
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_BUILDER,
                SUBJECTS["factory.tool.call"],
                {
                    "tool": "Write",
                    "summary": summarize_tool_input("Write", {"file_path": "utils.py", "content": ticket[:40]}),
                },
            ),
        )
        utils = worktree / "utils.py"
        utils.write_text("def add(a, b):\n    return a + b\n")
        tests_dir = worktree / "tests"
        tests_dir.mkdir(exist_ok=True)
        (tests_dir / "__init__.py").write_text("")
        (tests_dir / "test_utils.py").write_text(
            "from utils import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"
        )
        diff = git_diff(worktree, "utils.py")
        digest = hashlib.sha256(diff.encode()).hexdigest()[:16]
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_BUILDER,
                SUBJECTS["factory.file.changed"],
                {"path": "utils.py", "diffSize": len(diff.encode()), "diffHash": digest},
            ),
        )
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_BUILDER,
                SUBJECTS["factory.agent.finished"],
                {"role": "builder", "status": "ok"},
            ),
        )
        return 0
    except Exception as exc:
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_BUILDER,
                SUBJECTS["factory.agent.finished"],
                {"role": "builder", "status": "error", "error": str(exc)},
            ),
        )
        raise
    finally:
        await nc.close()


def main() -> None:
    raise SystemExit(asyncio.run(run(parse_args())))


if __name__ == "__main__":
    main()
