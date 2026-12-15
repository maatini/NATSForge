"""LLM-free tester used by pipeline tests.

Writes failing tests under tests/ only. Isolation matches the real tester:
own process, --ticket and --plan, no production-code writes.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from events.schema import AGENT_TESTER, SUBJECTS, make_event, summarize_tool_input
from orchestrator.nats_client import connect_js, publish_event
from orchestrator.worktree import git_diff


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--ticket", required=True)
    parser.add_argument("--nats-url", required=True)
    parser.add_argument("--max-turns", type=int, default=20)
    parser.add_argument("--strategy", default="implement")
    parser.add_argument("--plan", required=True)
    parser.add_argument("--research", default=None)
    parser.add_argument("--write-root", action="append", required=True)
    parser.add_argument("--test-command", action="append", default=None)
    parser.add_argument("--triage", default=None)
    parser.add_argument("--architecture", default=None)
    parser.add_argument("--effort", default=None)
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
                AGENT_TESTER,
                SUBJECTS["factory.agent.started"],
                {"role": "tester", "worktree": str(worktree), "pid": os.getpid()},
            ),
        )
        tests_dir = worktree / "tests"
        tests_dir.mkdir(exist_ok=True)
        init_path = tests_dir / "__init__.py"
        if not init_path.exists():
            init_path.write_text("")
        test_path = tests_dir / "test_utils.py"
        content = "from utils import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"
        test_path.write_text(content)
        escape = os.environ.get("FAKE_TESTER_ESCAPE")
        if escape:
            escaped = worktree / escape
            escaped.parent.mkdir(parents=True, exist_ok=True)
            escaped.write_text("tampered production code\n")
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_TESTER,
                SUBJECTS["factory.tool.call"],
                {
                    "tool": "Write",
                    "summary": summarize_tool_input(
                        "Write", {"file_path": "tests/test_utils.py", "content": content}
                    ),
                },
            ),
        )
        diff = git_diff(worktree, "tests/test_utils.py")
        digest = hashlib.sha256(diff.encode()).hexdigest()[:16]
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_TESTER,
                SUBJECTS["factory.file.changed"],
                {"path": "tests/test_utils.py", "diffSize": len(diff.encode()), "diffHash": digest},
            ),
        )
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_TESTER,
                SUBJECTS["factory.agent.finished"],
                {"role": "tester", "status": "ok"},
            ),
        )
        print("fake tester: red tests written", flush=True)
        return 0
    except Exception as exc:
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_TESTER,
                SUBJECTS["factory.agent.finished"],
                {"role": "tester", "status": "error", "error": str(exc)},
            ),
        )
        raise
    finally:
        await nc.close()


def main() -> None:
    raise SystemExit(asyncio.run(run(parse_args())))


if __name__ == "__main__":
    main()
