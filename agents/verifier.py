"""Independent verifier agent.

Isolation (enforced, not just documented):

1. The orchestrator starts this file as a *separate process*. It does
   not inherit the builder's Claude session, memory, or PID.
2. There is no `--ticket` CLI flag. The verifier never receives the
   original ticket text from the orchestrator.
3. This module does not import `agents.builder`. It cannot reach the
   builder's functions or closures.
4. The only inputs are: the git worktree (diff + tests) and the NATS
   FACTORY stream (replay of this task's events). JetStream is the
   independent evidence source.

The verifier publishes `factory.verifier.started` and then exactly one
of `factory.gate.passed` / `factory.gate.rejected`.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
from pathlib import Path

from dotenv import load_dotenv

from events.schema import AGENT_VERIFIER, SUBJECTS, make_event
from orchestrator.nats_client import connect_js, publish_event, replay_task_events
from orchestrator.worktree import git_diff


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Factory verifier agent (fresh context)")
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--nats-url", required=True)
    parser.add_argument("--max-turns", type=int, default=20)
    return parser.parse_args(argv)


def run_pytest(worktree: Path) -> tuple[bool, str]:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=worktree,
        text=True,
        capture_output=True,
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode == 0, output[-2000:]


VERIFIER_SYSTEM = """You are an independent quality-gate verifier.
You do not have the builder's conversation or hidden notes.
You receive a git diff and the NATS event chain for this task.
Run tests if needed, then decide PASS or REJECT.
Print exactly one final line:
GATE: PASSED <short reason>
or
GATE: REJECTED <short reason>
Reject if tests fail, if the diff is empty, or if events do not cover the file changes.
"""


def parse_gate_line(text: str) -> tuple[str, str] | None:
    for line in reversed(text.splitlines()):
        stripped = line.strip()
        if stripped.startswith("GATE: PASSED"):
            return "passed", stripped[len("GATE: PASSED") :].strip()
        if stripped.startswith("GATE: REJECTED"):
            return "rejected", stripped[len("GATE: REJECTED") :].strip()
    return None


async def _ask_claude(worktree: Path, diff: str, events: list, max_turns: int) -> tuple[str, str] | None:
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
        "Run pytest in this directory if tests exist, then print the GATE line."
    )
    options = ClaudeAgentOptions(
        cwd=str(worktree),
        system_prompt=VERIFIER_SYSTEM,
        permission_mode="acceptEdits",
        max_turns=max_turns,
        allowed_tools=["Read", "Glob", "Grep", "Bash"],
        disallowed_tools=["Write", "Edit", "NotebookEdit", "WebSearch", "WebFetch"],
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
    return parse_gate_line("\n".join(chunks))


async def run_verifier(args: argparse.Namespace) -> int:
    load_dotenv()
    worktree = Path(args.worktree).resolve()
    nc, js = await connect_js(args.nats_url)
    task_id = args.task_id
    try:
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_VERIFIER,
                SUBJECTS["factory.verifier.started"],
                {"worktree": str(worktree), "pid": os.getpid()},
            ),
        )
        # Evidence comes from JetStream + the worktree, never from builder memory.
        events = await replay_task_events(js, task_id)
        diff = git_diff(worktree)
        tests_ok, test_output = run_pytest(worktree)

        gate = "rejected"
        reason = ""
        if not tests_ok:
            gate = "rejected"
            reason = f"pytest failed:\n{test_output}"
        elif os.environ.get("FACTORY_DETERMINISTIC") == "1" or not os.environ.get("ANTHROPIC_API_KEY"):
            # Deterministic fallback: tests are the hard gate when no LLM is configured.
            gate = "passed"
            reason = "pytest passed (deterministic verifier; no ANTHROPIC_API_KEY)"
        else:
            llm = await _ask_claude(worktree, diff, events, args.max_turns)
            if llm is None:
                gate = "passed" if tests_ok else "rejected"
                reason = "pytest passed; LLM did not emit a GATE line"
            else:
                gate, reason = llm
                if not tests_ok:
                    gate = "rejected"
                    reason = f"pytest failed (overrides LLM): {test_output}"

        subject = SUBJECTS["factory.gate.passed"] if gate == "passed" else SUBJECTS["factory.gate.rejected"]
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_VERIFIER,
                subject,
                {"reason": reason, "eventCount": len(events), "diffChars": len(diff)},
            ),
        )
        return 0 if gate == "passed" else 1
    except Exception as exc:
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_VERIFIER,
                SUBJECTS["factory.gate.rejected"],
                {"reason": f"verifier crash: {exc}"},
            ),
        )
        print(f"verifier failed: {exc}", file=sys.stderr)
        return 1
    finally:
        await nc.close()


def main() -> None:
    raise SystemExit(asyncio.run(run_verifier(parse_args())))


if __name__ == "__main__":
    main()
