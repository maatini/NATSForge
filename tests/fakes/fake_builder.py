"""LLM-free builder used by pipeline tests.

Writes add() or documentation. Tests come from the tester fake. NATS remains the
only evidence log.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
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
    parser.add_argument("--strategy", default="implement")
    parser.add_argument("--plan", required=True)
    parser.add_argument("--research", default=None)
    parser.add_argument("--repair-reason", default=None)
    parser.add_argument("--write-root", action="append", default=None)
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
                AGENT_BUILDER,
                SUBJECTS["factory.agent.started"],
                {"role": "builder", "worktree": str(worktree), "pid": os.getpid(), "repairReason": args.repair_reason or ""},
            ),
        )
        stamp = worktree / ".repaired"
        skip = os.environ.get("FAKE_BUILDER_SKIP") == "1" and not stamp.exists()
        if skip:
            stamp.write_text("skip\n")
            # A product failure (pytest exit 1), not an import/collection error.
            (worktree / "utils.py").write_text("def add(a, b):\n    return a - b  # intentionally wrong\n")
        else:
            ticket = Path(args.ticket).read_text()
            content = "def add(a, b):\n    return a + b\n"
            filename = "utils.py"
            if args.strategy == "docs" and not os.getenv("FAKE_DOCS_CODE"):
                filename, content = "README.md", "# Updated documentation\n"
                filename, *others = os.getenv("FAKE_DOCS_PATHS", filename).split()
                for name in [filename, *others]:
                    (worktree / name).parent.mkdir(exist_ok=True, parents=True)
                    (worktree / name).write_text(content)
                legacy = worktree / 'legacy.py'
                delta = os.getenv('FAKE_DOCS_DELTA')
                if delta == 'code':
                    legacy.write_text('legacy=False\n')
                elif delta == 'delete':
                    legacy.unlink()
                elif delta in ('rename','symlink'):
                    docs = worktree / 'docs'
                    docs.mkdir(exist_ok=True)
                    if delta == 'rename':
                        legacy.rename(docs / 'legacy.md')
                    else:
                        (docs / 'link.md').symlink_to('../legacy.py')
                if os.getenv("FAKE_DOCS_EXTRA"):
                    extra = worktree / "docs/extra.md"
                    extra.parent.mkdir(exist_ok=True)
                    if args.repair_reason:
                        extra.unlink(missing_ok=True)
                    else:
                        extra.write_text(content)
            await publish_event(
                js,
                make_event(
                    task_id,
                    AGENT_BUILDER,
                    SUBJECTS["factory.tool.call"],
                    {
                        "tool": "Write",
                        "summary": summarize_tool_input(
                            "Write", {"file_path": filename, "content": ticket[:40]}
                        ),
                    },
                ),
            )
            (worktree / filename).write_text(content)
            diff = git_diff(worktree, filename)
            digest = hashlib.sha256(diff.encode()).hexdigest()[:16]
            await publish_event(
                js,
                make_event(
                    task_id,
                    AGENT_BUILDER,
                    SUBJECTS["factory.file.changed"],
                    {"path": filename, "diffSize": len(diff.encode()), "diffHash": digest},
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
        print("fake builder: change written", flush=True)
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
