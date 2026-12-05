"""Builder agent.

Runs as its own process in the git worktree. Every tool call and file
change is published to NATS immediately. The builder's in-process
conversation is NOT evidence — the verifier never sees it.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
import re
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from events.schema import AGENT_BUILDER, SUBJECTS, make_event, summarize_tool_input
from orchestrator.nats_client import connect_js, publish_event
from orchestrator.worktree import git_diff, resolve_inside_worktree

WRITE_TOOLS = {"Write", "Edit", "NotebookEdit"}
BUILDER_ALLOWED_TOOLS = ["Read", "Glob", "Grep", "Write", "Edit", "Bash"]
_GIT_DENIED = re.compile(r"\bgit\s+(commit|push|merge)\b", re.IGNORECASE)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Factory builder agent")
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--ticket", required=True)
    parser.add_argument("--nats-url", required=True)
    parser.add_argument("--max-turns", type=int, default=20)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--research", default=None)
    parser.add_argument("--repair-reason", default=None)
    return parser.parse_args(argv)


def tool_is_allowed(
    worktree: Path, tool_name: str, tool_input: dict[str, Any] | None
) -> tuple[bool, str]:
    """Return (allowed, reason). Writes and Bash must stay inside the worktree."""
    data = tool_input or {}
    if tool_name == "Bash":
        return _bash_is_allowed(worktree, data)
    if tool_name not in WRITE_TOOLS:
        return True, ""
    path = data.get("file_path") or data.get("path") or data.get("notebook_path")
    if not path:
        return True, ""
    try:
        resolve_inside_worktree(worktree, str(path))
        return True, ""
    except ValueError:
        return False, f"write outside worktree denied: {path}"


def _bash_is_allowed(worktree: Path, data: dict[str, Any]) -> tuple[bool, str]:
    for key in ("cwd", "working_directory"):
        cwd = data.get(key)
        if not cwd:
            continue
        try:
            resolve_inside_worktree(worktree, str(cwd))
        except ValueError:
            return False, f"bash cwd outside worktree denied: {cwd}"
    command = str(data.get("command") or "")
    match = _GIT_DENIED.search(command)
    if match:
        return False, f"git {match.group(1).lower()} denied"
    return True, ""


def _file_change_payload(worktree: Path, rel_or_abs: str) -> dict[str, Any]:
    path = Path(rel_or_abs)
    rel = path.name
    try:
        rel = str(Path(rel_or_abs).resolve().relative_to(worktree.resolve()))
    except ValueError:
        rel = str(rel_or_abs)
    diff = git_diff(worktree, rel)
    encoded = diff.encode()
    return {
        "path": rel,
        "diffSize": len(encoded),
        "diffHash": hashlib.sha256(encoded).hexdigest()[:16],
    }


def _make_hooks(js, task_id: str, worktree: Path):
    from claude_agent_sdk import HookMatcher

    async def on_pre_tool(input_data, tool_use_id, context):
        tool_name = input_data.get("tool_name", "unknown")
        tool_input = input_data.get("tool_input") or {}
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_BUILDER,
                SUBJECTS["factory.tool.call"],
                {
                    "tool": tool_name,
                    "toolUseId": tool_use_id,
                    "summary": summarize_tool_input(tool_name, tool_input),
                },
            ),
        )
        allowed, reason = tool_is_allowed(worktree, tool_name, tool_input)
        if not allowed:
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }
        return {}

    async def on_post_tool(input_data, tool_use_id, context):
        tool_name = input_data.get("tool_name", "")
        tool_input = input_data.get("tool_input") or {}
        if tool_name not in WRITE_TOOLS:
            return {}
        path = tool_input.get("file_path") or tool_input.get("path") or tool_input.get("notebook_path")
        if not path:
            return {}
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_BUILDER,
                SUBJECTS["factory.file.changed"],
                _file_change_payload(worktree, str(path)),
            ),
        )
        return {}

    return {
        "PreToolUse": [HookMatcher(hooks=[on_pre_tool])],
        "PostToolUse": [HookMatcher(hooks=[on_post_tool])],
    }


def _make_guard(worktree: Path):
    from claude_agent_sdk.types import PermissionResultAllow, PermissionResultDeny

    async def can_use_tool(tool_name: str, input_data: dict, context):
        allowed, reason = tool_is_allowed(worktree, tool_name, input_data)
        if not allowed:
            return PermissionResultDeny(message=reason, interrupt=False)
        return PermissionResultAllow(updated_input=input_data)

    return can_use_tool


BUILDER_SYSTEM = """You are the builder agent of a software-factory pipeline.
Work only inside the current working directory (a git worktree).
Implement the ticket using the plan. Do not weaken or delete the existing tests.
Do not commit, push, or merge.
Do not write files outside this directory.
Do not use the web.
"""


async def run_builder(args: argparse.Namespace) -> int:
    load_dotenv()
    worktree = Path(args.worktree).resolve()
    ticket_text = Path(args.ticket).read_text()
    plan_text = Path(args.plan).read_text() if args.plan else ""
    research_text = Path(args.research).read_text() if args.research else ""
    repair_reason = args.repair_reason or ""
    nc, js = await connect_js(args.nats_url)
    task_id = args.task_id
    try:
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_BUILDER,
                SUBJECTS["factory.agent.started"],
                {"role": "builder", "worktree": str(worktree), "pid": os.getpid()},
            ),
        )
        from claude_agent_sdk import ClaudeAgentOptions, query

        options = ClaudeAgentOptions(
            cwd=str(worktree),
            system_prompt=BUILDER_SYSTEM,
            permission_mode="acceptEdits",
            max_turns=args.max_turns,
            allowed_tools=BUILDER_ALLOWED_TOOLS,
            disallowed_tools=["WebSearch", "WebFetch"],
            can_use_tool=_make_guard(worktree),
            hooks=_make_hooks(js, task_id, worktree),
            model=os.environ.get("FACTORY_MODEL") or None,
            setting_sources=[],
        )
        prompt = (
            "Implement the following ticket in this repository.\n\n"
            f"{ticket_text}\n\n"
            "Plan:\n"
            f"{plan_text}\n"
        )
        if research_text:
            prompt += f"\nResearch notes:\n{research_text}\n"
        if repair_reason:
            prompt += (
                "\nThe previous attempt was rejected. Repair using this reason "
                f"from the evidence log:\n{repair_reason}\n"
            )
        async for _message in query(prompt=prompt, options=options):
            # Hooks already published tool/file evidence. The message
            # stream itself is builder context and must not leak out.
            pass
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
        print(f"builder failed: {exc}", file=sys.stderr)
        return 1
    finally:
        await nc.close()


def main() -> None:
    raise SystemExit(asyncio.run(run_builder(parse_args())))


if __name__ == "__main__":
    main()
