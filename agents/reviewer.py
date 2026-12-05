"""Independent reviewer agent.

Isolation: own process, no --ticket, no --plan, no --research.
May only reject. A missing REVIEW line is a pass.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from events.schema import AGENT_REVIEWER, SUBJECTS, make_event, summarize_tool_input
from orchestrator.nats_client import connect_js, publish_event, replay_task_events
from orchestrator.worktree import git_diff

REVIEWER_ALLOWED_TOOLS = ["Read", "Glob", "Grep", "Bash"]

REVIEWER_SYSTEM = """You are an independent reviewer.
You do not have the ticket, the plan, or the builder's conversation.
You receive a git diff and the NATS event chain.
Print exactly one final line:
REVIEW: PASSED <short reason>
or
REVIEW: REJECTED <short reason>
Reject only for quality, safety, or scope problems in the diff.
"""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Factory reviewer agent (fresh context)")
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--nats-url", required=True)
    parser.add_argument("--max-turns", type=int, default=20)
    return parser.parse_args(argv)


def parse_review_line(text: str) -> tuple[str, str] | None:
    for line in reversed(text.splitlines()):
        stripped = line.strip()
        if stripped.startswith("REVIEW: PASSED"):
            return "passed", stripped[len("REVIEW: PASSED") :].strip()
        if stripped.startswith("REVIEW: REJECTED"):
            return "rejected", stripped[len("REVIEW: REJECTED") :].strip()
    return None


def _make_hooks(js, task_id: str):
    from claude_agent_sdk import HookMatcher

    async def on_pre_tool(input_data, tool_use_id, context):
        tool_name = input_data.get("tool_name", "unknown")
        tool_input = input_data.get("tool_input") or {}
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_REVIEWER,
                SUBJECTS["factory.tool.call"],
                {
                    "tool": tool_name,
                    "toolUseId": tool_use_id,
                    "summary": summarize_tool_input(tool_name, tool_input),
                },
            ),
        )
        return {}

    return {"PreToolUse": [HookMatcher(hooks=[on_pre_tool])]}


async def _ask_review(js, task_id: str, worktree: Path, diff: str, events: list, max_turns: int) -> tuple[str, str] | None:
    from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, ResultMessage, TextBlock, query

    event_lines = "\n".join(
        f"- {e.get('timestamp')} {e.get('type')} {e.get('agentId')} {e.get('payload')}"
        for e in events
    )
    prompt = (
        "Here is the worktree git diff:\n\n"
        f"```diff\n{diff or '(empty)'}\n```\n\n"
        "Here is the NATS event chain for this task:\n"
        f"{event_lines}\n\n"
        "Print the REVIEW line."
    )
    options = ClaudeAgentOptions(
        cwd=str(worktree),
        system_prompt=REVIEWER_SYSTEM,
        permission_mode="acceptEdits",
        max_turns=max_turns,
        allowed_tools=REVIEWER_ALLOWED_TOOLS,
        disallowed_tools=["Write", "Edit", "NotebookEdit", "WebSearch", "WebFetch"],
        hooks=_make_hooks(js, task_id),
        model=os.environ.get("FACTORY_MODEL") or None,
        setting_sources=[],
    )
    chunks: list[str] = []
    async for message in query(prompt=prompt, options=options):
        if isinstance(message, AssistantMessage):
            for block in message.content:
                if isinstance(block, TextBlock):
                    chunks.append(block.text)
        elif isinstance(message, ResultMessage) and message.result:
            chunks.append(str(message.result))
    return parse_review_line("\n".join(chunks))


async def run_reviewer(args: argparse.Namespace) -> int:
    load_dotenv()
    worktree = Path(args.worktree).resolve()
    nc, js = await connect_js(args.nats_url)
    task_id = args.task_id
    try:
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_REVIEWER,
                SUBJECTS["factory.agent.started"],
                {"role": "reviewer", "worktree": str(worktree), "pid": os.getpid()},
            ),
        )
        events = await replay_task_events(js, task_id)
        diff = git_diff(worktree)
        if not os.environ.get("ANTHROPIC_API_KEY"):
            review, reason = "passed", "no ANTHROPIC_API_KEY"
        else:
            parsed = await _ask_review(js, task_id, worktree, diff, events, args.max_turns)
            if parsed is None:
                review, reason = "passed", "no REVIEW line"
            else:
                review, reason = parsed
        subject = (
            SUBJECTS["factory.review.passed"] if review == "passed" else SUBJECTS["factory.review.rejected"]
        )
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_REVIEWER,
                subject,
                {"reason": reason, "eventCount": len(events), "diffChars": len(diff)},
            ),
        )
        return 0 if review == "passed" else 1
    except Exception as exc:
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_REVIEWER,
                SUBJECTS["factory.review.rejected"],
                {"reason": f"reviewer crash: {exc}"},
            ),
        )
        print(f"reviewer failed: {exc}", file=sys.stderr)
        return 1
    finally:
        await nc.close()


def main() -> None:
    raise SystemExit(asyncio.run(run_reviewer(parse_args())))


if __name__ == "__main__":
    main()
