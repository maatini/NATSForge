"""Researcher agent.

Optional web-enabled stage. Writes findings to `--output` outside the
worktree. The builder never gets WebSearch or WebFetch.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from events.schema import AGENT_RESEARCHER, SUBJECTS, make_event, summarize_tool_input
from orchestrator.nats_client import connect_js, publish_event

RESEARCHER_ALLOWED_TOOLS = ["Read", "Glob", "Grep", "WebSearch", "WebFetch"]

RESEARCHER_SYSTEM = """You are the researcher agent of a software-factory pipeline.
Look up what is needed to implement the ticket. Do not write code.
Output markdown notes the planner and builder can use.
"""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Factory researcher agent")
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--ticket", required=True)
    parser.add_argument("--nats-url", required=True)
    parser.add_argument("--max-turns", type=int, default=20)
    parser.add_argument("--output", required=True)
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
                AGENT_RESEARCHER,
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


async def run_researcher(args: argparse.Namespace) -> int:
    load_dotenv()
    worktree = Path(args.worktree).resolve()
    ticket_text = Path(args.ticket).read_text()
    output = Path(args.output)
    nc, js = await connect_js(args.nats_url)
    task_id = args.task_id
    try:
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_RESEARCHER,
                SUBJECTS["factory.agent.started"],
                {"role": "researcher", "worktree": str(worktree), "pid": os.getpid()},
            ),
        )
        from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, ResultMessage, TextBlock, query

        options = ClaudeAgentOptions(
            cwd=str(worktree),
            system_prompt=RESEARCHER_SYSTEM,
            permission_mode="acceptEdits",
            max_turns=args.max_turns,
            allowed_tools=RESEARCHER_ALLOWED_TOOLS,
            disallowed_tools=["Write", "Edit", "NotebookEdit"],
            hooks=_make_hooks(js, task_id),
            model=os.environ.get("FACTORY_MODEL") or None,
            setting_sources=[],
        )
        chunks: list[str] = []
        async for message in query(
            prompt=f"Research this ticket and write notes.\n\n{ticket_text}\n",
            options=options,
        ):
            if isinstance(message, AssistantMessage):
                for block in message.content:
                    if isinstance(block, TextBlock):
                        chunks.append(block.text)
            elif isinstance(message, ResultMessage) and message.result:
                chunks.append(str(message.result))
        text = "\n".join(part for part in chunks if part).strip() or f"# Research\n\n{ticket_text}"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text)
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_RESEARCHER,
                SUBJECTS["factory.research.published"],
                {"path": str(output), "chars": len(text)},
            ),
        )
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_RESEARCHER,
                SUBJECTS["factory.agent.finished"],
                {"role": "researcher", "status": "ok"},
            ),
        )
        return 0
    except Exception as exc:
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_RESEARCHER,
                SUBJECTS["factory.agent.finished"],
                {"role": "researcher", "status": "error", "error": str(exc)},
            ),
        )
        print(f"researcher failed: {exc}", file=sys.stderr)
        return 1
    finally:
        await nc.close()


def main() -> None:
    raise SystemExit(asyncio.run(run_researcher(parse_args())))


if __name__ == "__main__":
    main()
