"""Planner and reviewer agent entry points with a fake SDK (no NATS, no model).

Policy guards stay canonical in test_harness.py; these cover the
entry-point flow: publish started, ask once (retry once), publish the
terminal event, write sidecars — fail-closed throughout.
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import agents.planner as planner_agent
import agents.reviewer as reviewer_agent
from events.schema import make_event
from orchestrator.changeset import changeset_hash, snapshot_changes
from orchestrator.worktree import ensure_git_repo


class _TextBlock:
    def __init__(self, text: str) -> None:
        self.text = text


class _AssistantMessage:
    def __init__(self, content: list) -> None:
        self.content = content


class _ResultMessage:
    def __init__(self, result: str | None = None) -> None:
        self.result = result


class _HookMatcher:
    def __init__(self, hooks=None, **kwargs) -> None:
        self.hooks = hooks or []


class _Options:
    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs


class _FakeNC:
    async def close(self) -> None:
        return None


def _install(
    monkeypatch,
    module,
    replies: list[str],
    events: list | None = None,
    *,
    assistant_text: bool = True,
    result_text: bool = False,
):
    published: list[dict] = []
    calls: list[str] = []

    async def fake_query(prompt=None, options=None):
        calls.append(str(prompt))
        reply = replies[min(len(calls) - 1, len(replies) - 1)]
        if assistant_text:
            yield _AssistantMessage([_TextBlock(reply)])
        yield _ResultMessage(reply if result_text else None)

    sdk = types.ModuleType("claude_agent_sdk")
    sdk.AssistantMessage = _AssistantMessage  # type: ignore[attr-defined]
    sdk.TextBlock = _TextBlock  # type: ignore[attr-defined]
    sdk.ResultMessage = _ResultMessage  # type: ignore[attr-defined]
    sdk.HookMatcher = _HookMatcher  # type: ignore[attr-defined]
    sdk.ClaudeAgentOptions = _Options  # type: ignore[attr-defined]
    sdk.query = fake_query  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", sdk)

    async def fake_connect(url):
        return _FakeNC(), object()

    async def fake_publish(js, event):
        published.append(event)

    monkeypatch.setattr(module, "connect_js", fake_connect)
    monkeypatch.setattr(module, "publish_event", fake_publish)
    if events is not None:
        async def fake_replay(js, task_id):
            return events

        monkeypatch.setattr(module, "replay_task_events", fake_replay)
    return published, calls


VALID_PLAN = """# Plan

## Task type
task_class: existing-change
architecture: existing-tree
existing-change — follow the ticket as a small change.

## Architecture
existing tree: keep the current module layout.

## Layers
not layered because this is not a web-app or service.

## Simplicity
one file changes; no new abstractions.

## Steps
1. Add the failing test.
2. Implement the change.
"""


def _planner_args(tmp_path: Path, extra: list[str] | None = None):
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    ticket = tmp_path / "ticket.md"
    ticket.write_text("# Ticket\n")
    argv = [
        "--task-id", "task-1",
        "--worktree", str(repo),
        "--ticket", str(ticket),
        "--nats-url", "nats://fake",
        "--output", str(tmp_path / "out" / "plan.md"),
        "--planner-retries", "1",
    ]
    return planner_agent.parse_args(argv + (extra or []))


async def test_planner_valid_plan_publishes_and_writes(tmp_path, monkeypatch):
    import hashlib

    published, _calls = _install(monkeypatch, planner_agent, [VALID_PLAN])
    args = _planner_args(tmp_path)
    assert await planner_agent.run_planner(args) == 0
    assert Path(args.output).read_text().strip() == VALID_PLAN.strip()
    assert published[1]["payload"]["planHash"] == hashlib.sha256(Path(args.output).read_bytes()).hexdigest()
    assert [e["type"] for e in published] == [
        "factory.agent.started",
        "factory.plan.published",
        "factory.agent.finished",
    ]


async def test_planner_deduplicates_assistant_and_result_text(tmp_path, monkeypatch):
    published, _calls = _install(
        monkeypatch,
        planner_agent,
        [VALID_PLAN],
        assistant_text=True,
        result_text=True,
    )
    args = _planner_args(tmp_path)
    assert await planner_agent.run_planner(args) == 0
    written = Path(args.output).read_text()
    assert written.count("## Task type") == 1
    assert written.strip() == VALID_PLAN.strip()
    assert published[-1]["payload"]["status"] == "ok"


async def test_planner_result_only_text_is_fallback(tmp_path, monkeypatch):
    published, _calls = _install(
        monkeypatch,
        planner_agent,
        [VALID_PLAN],
        assistant_text=False,
        result_text=True,
    )
    args = _planner_args(tmp_path)
    assert await planner_agent.run_planner(args) == 0
    assert Path(args.output).read_text().strip() == VALID_PLAN.strip()
    assert published[-1]["payload"]["status"] == "ok"


async def test_planner_invalid_plan_retries_once_then_recovers(tmp_path, monkeypatch):
    published, calls = _install(monkeypatch, planner_agent, ["# no headings", VALID_PLAN])
    args = _planner_args(tmp_path)
    assert await planner_agent.run_planner(args) == 0
    assert len(calls) == 2
    assert published[-1]["payload"]["status"] == "ok"


async def test_planner_invalid_plan_fails_closed(tmp_path, monkeypatch):
    published, calls = _install(monkeypatch, planner_agent, ["# no headings"])
    args = _planner_args(tmp_path)
    assert await planner_agent.run_planner(args) == 1
    assert len(calls) == 2
    assert not Path(args.output).exists()
    assert published[-1]["payload"]["status"] == "error"


async def test_planner_prompt_fences_research_and_triage(tmp_path, monkeypatch):
    _published, calls = _install(monkeypatch, planner_agent, [VALID_PLAN])
    research = tmp_path / "research.md"
    research.write_text("RESEARCH_SENTINEL")
    triage = tmp_path / "triage.json"
    triage.write_text('{"artifactType": "existing-change"}')
    args = _planner_args(
        tmp_path, ["--research", str(research), "--triage", str(triage)]
    )
    assert await planner_agent.run_planner(args) == 0
    assert "RESEARCH_SENTINEL" in calls[0]
    assert "existing-change" in calls[0]


def _reviewer_setup(tmp_path: Path):
    worktree = tmp_path / "wt"
    worktree.mkdir()
    (worktree / "mod.txt").write_text("old\n")
    ensure_git_repo(worktree)
    (worktree / "mod.txt").write_text("new\n")
    expected = changeset_hash(snapshot_changes(worktree))
    return worktree, expected


def _reviewer_args(worktree: Path):
    return reviewer_agent.parse_args(
        [
            "--task-id", "task-1",
            "--worktree", str(worktree),
            "--nats-url", "nats://fake",
        ]
    )


def _gate_event(changeset_hash: str) -> dict:
    return make_event(
        "task-1",
        "verifier",
        "factory.gate.passed",
        {"reason": "tests passed", "changesetHash": changeset_hash},
    )


async def test_reviewer_passed_verdict(tmp_path, monkeypatch):
    worktree, expected = _reviewer_setup(tmp_path)
    reply = (
        "Checked carefully.\n"
        + json.dumps(
            {"verdict": "passed", "reason": "looks good", "changesetHash": expected}
        )
    )
    published, calls = _install(
        monkeypatch, reviewer_agent, [reply], events=[_gate_event(expected)]
    )
    monkeypatch.setattr(reviewer_agent, "role_has_key", lambda role: True)
    assert await reviewer_agent.run_reviewer(_reviewer_args(worktree)) == 0
    assert len(calls) == 1
    review = published[-1]
    assert review["type"] == "factory.review.passed"
    assert review["payload"]["changesetHash"] == expected
    assert review["payload"]["reason"] == "looks good"


async def test_reviewer_without_gate_hash_is_unavailable(tmp_path, monkeypatch):
    worktree, _expected = _reviewer_setup(tmp_path)
    published, calls = _install(monkeypatch, reviewer_agent, ["unused"], events=[])
    monkeypatch.setattr(reviewer_agent, "role_has_key", lambda role: True)
    assert await reviewer_agent.run_reviewer(_reviewer_args(worktree)) == 1
    assert calls == []
    assert published[-1]["type"] == "factory.review.unavailable"
    assert published[-1]["payload"]["reason"] == "no gate changeset"


async def test_reviewer_gate_hash_mismatch_is_unavailable(tmp_path, monkeypatch):
    worktree, _expected = _reviewer_setup(tmp_path)
    published, calls = _install(
        monkeypatch, reviewer_agent, ["unused"], events=[_gate_event("stale-hash")]
    )
    monkeypatch.setattr(reviewer_agent, "role_has_key", lambda role: True)
    assert await reviewer_agent.run_reviewer(_reviewer_args(worktree)) == 1
    assert calls == []
    assert published[-1]["payload"]["reason"] == "changeset changed since gate"


async def test_reviewer_unstructured_reply_is_unavailable(tmp_path, monkeypatch):
    worktree, expected = _reviewer_setup(tmp_path)
    published, _calls = _install(
        monkeypatch,
        reviewer_agent,
        ["I think it looks fine, no JSON here."],
        events=[_gate_event(expected)],
    )
    monkeypatch.setattr(reviewer_agent, "role_has_key", lambda role: True)
    assert await reviewer_agent.run_reviewer(_reviewer_args(worktree)) == 1
    assert published[-1]["type"] == "factory.review.unavailable"
    assert published[-1]["payload"]["reason"] == "no structured review verdict"


async def test_reviewer_no_key_strict_mode_is_unavailable(tmp_path, monkeypatch):
    worktree, expected = _reviewer_setup(tmp_path)
    published, calls = _install(
        monkeypatch, reviewer_agent, ["unused"], events=[_gate_event(expected)]
    )
    monkeypatch.setattr(reviewer_agent, "role_has_key", lambda role: False)
    monkeypatch.setenv("FACTORY_REVIEW_MODE", "strict")
    assert await reviewer_agent.run_reviewer(_reviewer_args(worktree)) == 1
    assert calls == []
    assert published[-1]["type"] == "factory.review.unavailable"
    assert "no ANTHROPIC_API_KEY" in published[-1]["payload"]["reason"]
