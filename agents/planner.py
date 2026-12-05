"""Planner agent.

Reads the ticket (and optional research sidecar) and writes a plan to
`--output` outside the worktree. It does not write production code.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from events.schema import AGENT_PLANNER, SUBJECTS, make_event, summarize_tool_input
from orchestrator.nats_client import connect_js, publish_event

PLANNER_ALLOWED_TOOLS = ["Read", "Glob", "Grep"]

PLANNER_SYSTEM = """You are the planner agent of a software-factory pipeline.
Read the repository if needed, then write a short implementation plan.
Do not write or edit code. Do not commit. Output only the plan in markdown.
"""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Factory planner agent")
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--ticket", required=True)
    parser.add_argument("--nats-url", required=True)
    parser.add_argument("--max-turns", type=int, default=20)
    parser.add_argument("--output", required=True)
    parser.add_argument("--research", default=None)
    return parser.parse_args(argv)


def _make_hooks(js, task_id: str):
    from claude_agent_sdk import HookMatcher

    async def on_pre_tool(input_data, tool_use_id, context):
        tool_name = input_data.get("tool_name", "unknown")
        tool_input = input_data.get("tool_input") or {}
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_PLANNER,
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


def _collect_text(chunks: list[str]) -> str:
    return "\n".join(part for part in chunks if part).strip()


async def run_planner(args: argparse.Namespace) -> int:
    load_dotenv()
    worktree = Path(args.worktree).resolve()
    ticket_text = Path(args.ticket).read_text()
    research_text = Path(args.research).read_text() if args.research else ""
    output = Path(args.output)
    nc, js = await connect_js(args.nats_url)
    task_id = args.task_id
    try:
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_PLANNER,
                SUBJECTS["factory.agent.started"],
                {"role": "planner", "worktree": str(worktree), "pid": os.getpid()},
            ),
        )
        from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, ResultMessage, TextBlock, query

        prompt = f"Ticket:\n{ticket_text}\n"
        if research_text:
            prompt += f"\nResearch notes:\n{research_text}\n"
        prompt += "\nWrite the implementation plan."
        options = ClaudeAgentOptions(
            cwd=str(worktree),
            system_prompt=PLANNER_SYSTEM,
            permission_mode="acceptEdits",
            max_turns=args.max_turns,
            allowed_tools=PLANNER_ALLOWED_TOOLS,
            disallowed_tools=["Write", "Edit", "NotebookEdit", "WebSearch", "WebFetch", "Bash"],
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
        text = _collect_text(chunks) or f"# Plan\n\n{ticket_text}"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text)
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_PLANNER,
                SUBJECTS["factory.plan.published"],
                {"path": str(output), "chars": len(text)},
            ),
        )
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_PLANNER,
                SUBJECTS["factory.agent.finished"],
                {"role": "planner", "status": "ok"},
            ),
        )
        return 0
    except Exception as exc:
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_PLANNER,
                SUBJECTS["factory.agent.finished"],
                {"role": "planner", "status": "error", "error": str(exc)},
            ),
        )
        print(f"planner failed: {exc}", file=sys.stderr)
        return 1
    finally:
        await nc.close()


def main() -> None:
    raise SystemExit(asyncio.run(run_planner(parse_args())))


if __name__ == "__main__":
    main()
