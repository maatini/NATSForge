"""run_triage (the LLM agent path) with a fake SDK and fake publish.

The deterministic classification rules are covered in test_triage.py /
test_classification.py; here only the agent entry point is exercised:
prompt assembly is faked away, but parsing, retry, sidecar writing and
event publishing must behave fail-closed.
"""

from __future__ import annotations

import hashlib
import json
import sys
import types
from pathlib import Path

import agents.triage as triage_agent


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
        self.kwargs = kwargs


class _Options:
    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs


class _FakeNC:
    closed = False

    async def close(self) -> None:
        self.closed = True


def _valid_payload(**overrides) -> dict:
    payload = {
        "workIntent": "implement",
        "artifactType": "existing-change",
        "scope": "small",
        "risk": "low",
        "confidence": "high",
        "needsResearch": False,
        "researchReason": "",
        "rationale": "Small, well-scoped change to the existing tree.",
        "architecture": {
            "shape": "existing-tree",
            "layout": "existing-tree",
            "organization": "none",
            "alternatives": [],
            "rationale": "Keep the current module layout.",
        },
    }
    payload.update(overrides)
    return payload


def _install(monkeypatch, replies: list[str]):
    published: list[dict] = []
    nc = _FakeNC()
    calls: list[str] = []

    async def fake_query(prompt=None, options=None):
        reply = replies[min(len(calls), len(replies) - 1)]
        calls.append(str(prompt))
        yield _AssistantMessage([_TextBlock(reply)])
        yield _ResultMessage(None)

    module = types.ModuleType("claude_agent_sdk")
    module.AssistantMessage = _AssistantMessage  # type: ignore[attr-defined]
    module.TextBlock = _TextBlock  # type: ignore[attr-defined]
    module.ResultMessage = _ResultMessage  # type: ignore[attr-defined]
    module.ClaudeAgentOptions = _Options  # type: ignore[attr-defined]
    module.HookMatcher = _HookMatcher  # type: ignore[attr-defined]
    module.query = fake_query  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", module)

    async def fake_connect(url):
        return nc, object()

    async def fake_publish(js, event):
        published.append(event)

    monkeypatch.setattr(triage_agent, "connect_js", fake_connect)
    monkeypatch.setattr(triage_agent, "publish_event", fake_publish)
    return published, calls, nc


def _args(tmp_path: Path, retries: int = 1):
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "tests" / "test_sample.py").write_text("def test_ok():\n    assert True\n")
    ticket = tmp_path / "ticket.md"
    ticket.write_text("# Add a helper\n")
    return triage_agent.parse_args(
        [
            "--task-id", "task-1",
            "--worktree", str(repo),
            "--ticket", str(ticket),
            "--nats-url", "nats://fake",
            "--output", str(tmp_path / "out" / "triage.json"),
            "--triage-retries", str(retries),
        ]
    )


async def test_run_triage_valid_reply_writes_sidecar_and_events(tmp_path, monkeypatch):
    published, calls, nc = _install(
        monkeypatch, [json.dumps(_valid_payload())]
    )
    args = _args(tmp_path)
    assert await triage_agent.run_triage(args) == 0
    output = Path(args.output)
    body = output.read_bytes()
    assert json.loads(body)["workIntent"] == "implement"
    types_seen = [event["type"] for event in published]
    assert types_seen == [
        "factory.agent.started",
        "factory.triage.assessed",
        "factory.agent.finished",
    ]
    assessed = published[1]["payload"]
    assert assessed["sha256"] == hashlib.sha256(body).hexdigest()
    assert assessed["workIntent"] == "implement"
    assert published[2]["payload"]["status"] == "ok"
    assert nc.closed is True
    assert len(calls) == 1


async def test_run_triage_invalid_reply_retries_then_fails_closed(tmp_path, monkeypatch):
    published, calls, _nc = _install(monkeypatch, ["not json", "still not json"])
    args = _args(tmp_path, retries=1)
    assert await triage_agent.run_triage(args) == 1
    assert len(calls) == 2
    assert not Path(args.output).exists()
    finished = published[-1]
    assert finished["type"] == "factory.agent.finished"
    assert finished["payload"]["status"] == "error"
    assert "invalid classification" in finished["payload"]["error"]


async def test_run_triage_retry_can_recover(tmp_path, monkeypatch):
    published, calls, _nc = _install(
        monkeypatch, ["garbage", json.dumps(_valid_payload())]
    )
    args = _args(tmp_path, retries=1)
    assert await triage_agent.run_triage(args) == 0
    assert len(calls) == 2
    assert Path(args.output).exists()
    assert published[-1]["payload"]["status"] == "ok"


async def test_run_triage_cross_field_invalid_fails_closed(tmp_path, monkeypatch):
    _install(
        monkeypatch,
        [json.dumps(_valid_payload(needsResearch=True, researchReason=""))],
    )
    args = _args(tmp_path, retries=0)
    assert await triage_agent.run_triage(args) == 1
    assert not Path(args.output).exists()
