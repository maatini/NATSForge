"""Fast, NATS-free units for pipeline helpers, worker commands, NATS client.

These pin decision logic that the integration-heavy suites only reach
slowly; policy matrices stay canonical in test_harness.py.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from nats.js.api import RetentionPolicy
from nats.js.errors import NotFoundError

from events.schema import (
    STREAM_MAX_AGE_SECONDS,
    STREAM_MAX_MSGS,
    STREAM_NAME,
    SUBJECTS,
    make_event,
)
from orchestrator import nats_client
from orchestrator.pipeline import (
    _has_type,
    _latest_gate,
    _latest_review,
    _latest_review_hash,
    gate_approved_hash,
)
from orchestrator.worker import CommandError, command_argv, parse_command

FACTORY_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _temp_factory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "factory"
    (root / "targets" / "target").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(sys.modules[__name__], "FACTORY_ROOT", root)
    return root


def _event(type_: str, payload=None, agent="verifier") -> dict:
    return make_event("task-1", agent, type_, payload or {})


def test_latest_gate_defaults_to_rejected():
    assert _latest_gate([]) == ("rejected", "no gate event published")
    assert _latest_gate([_event("factory.gate.passed", {"reason": "ok"})]) == (
        "passed",
        "ok",
    )
    events = [
        _event("factory.gate.passed", {"reason": "first"}),
        _event("factory.gate.rejected", {"reason": "second"}),
    ]
    assert _latest_gate(events) == ("rejected", "second")


def test_latest_review_variants_and_hash():
    assert _latest_review([]) == ("missing", "no review event published")
    events = [
        _event("factory.review.passed", {"reason": "good"}, agent="reviewer"),
        _event(
            "factory.review.needs_human",
            {"reason": "unsure", "changesetHash": "abc123"},
            agent="reviewer",
        ),
    ]
    assert _latest_review(events) == ("needs_human", "unsure")
    assert _latest_review_hash(events) == "abc123"
    passed_only = [_event("factory.gate.passed", {"changesetHash": "h1"})]
    assert gate_approved_hash(passed_only) == "h1"
    assert gate_approved_hash([]) == ""


def test_has_type():
    events = [_event("factory.task.created", agent="orchestrator")]
    assert _has_type(events, "factory.task.created") is True
    assert _has_type(events, "factory.task.completed") is False


# -- worker parse_command table ------------------------------------------


def _command_event(tmp_path: Path, overrides: dict | None = None, ticket_text="# T\n"):
    root = tmp_path / "wt"
    tickets = root / "_tickets"
    tickets.mkdir(parents=True, exist_ok=True)
    ticket = tickets / "ticket.md"
    ticket.write_text(ticket_text)
    payload = {
        "repo": str(FACTORY_ROOT / "targets" / "target"),
        "repoName": "target",
        "ticketPath": str(ticket),
        "reviewMode": "strict",
        "strategy": "auto",
    }
    payload.update(overrides or {})
    event = make_event(
        "task-9", "monitor", SUBJECTS["factory.command.requested"], payload
    )
    return event, root


@pytest.mark.parametrize(
    ("overrides", "ticket_text", "message"),
    [
        ({"ticketPath": ""}, "# T\n", "no ticketPath"),
        ({"researchMode": "sometimes"}, "# T\n", "research mode"),
        ({"repairOf": "not a valid id!"}, "# T\n", "repair"),
        ({"maxTurns": "abc"}, "# T\n", "max turns"),
        ({"timeout": 999999}, "# T\n", "timeout"),
        ({}, "", "empty"),
        ({}, "x" * 200_001, "too large"),
    ],
)
def test_parse_command_rejections(tmp_path, overrides, ticket_text, message):
    event, root = _command_event(tmp_path, overrides, ticket_text)
    with pytest.raises(CommandError, match=message):
        parse_command(event, factory_root=FACTORY_ROOT, worktree_root=root)


def test_parse_command_legacy_researcher_bool_maps_to_on(tmp_path):
    event, root = _command_event(tmp_path, {"researcher": True})
    spec = parse_command(event, factory_root=FACTORY_ROOT, worktree_root=root)
    assert spec.researcher is True
    assert spec.research_mode == "on"
    argv = command_argv(spec, worktree_root=root)
    assert "--researcher" in argv
    assert argv[argv.index("--research-mode") + 1] == "on"


# -- nats_client stream handling with a fake JetStream --------------------


def _stream_info(**overrides):
    config = {
        "subjects": ["factory.>"],
        "retention": RetentionPolicy.LIMITS,
        "max_msgs": STREAM_MAX_MSGS,
        "max_age": STREAM_MAX_AGE_SECONDS,
    }
    config.update(overrides)
    return SimpleNamespace(config=SimpleNamespace(**config))


class _FakeJS:
    def __init__(self, info=None, *, missing=False, fail_times=0):
        self._info = info
        self._missing = missing
        self._fail_times = fail_times
        self.added: list = []
        self.published: list = []

    async def stream_info(self, name):
        if self._missing:
            raise NotFoundError("no stream")
        return self._info

    async def add_stream(self, config):
        self.added.append(config)
        return config

    async def publish(self, subject, payload, headers=None):
        if self._fail_times > 0:
            self._fail_times -= 1
            raise RuntimeError("transient")
        self.published.append((subject, payload, headers))


async def test_ensure_stream_creates_missing_stream():
    js = _FakeJS(missing=True)
    await nats_client.ensure_stream(js)
    assert len(js.added) == 1
    assert js.added[0].name == STREAM_NAME
    assert js.added[0].duplicate_window is not None


async def test_ensure_stream_leaves_matching_stream_untouched():
    js = _FakeJS(info=_stream_info())
    await nats_client.ensure_stream(js)
    assert js.added == []


async def test_ensure_stream_warns_on_mismatch_without_replacing(caplog):
    js = _FakeJS(info=_stream_info(max_msgs=5))
    with caplog.at_level(logging.WARNING, logger="orchestrator.nats_client"):
        await nats_client.ensure_stream(js)
    assert js.added == []
    assert "max_msgs" in caplog.text


async def test_publish_event_retries_transient_errors():
    js = _FakeJS(fail_times=2)
    event = _event("factory.task.created", agent="orchestrator")
    await nats_client.publish_event(js, event, retries=3, retry_delay=0)
    assert len(js.published) == 1
    subject = js.published[0][0]
    assert subject == "factory.task-1.task.created"


async def test_publish_event_gives_up_after_retries():
    js = _FakeJS(fail_times=99)
    event = _event("factory.task.created", agent="orchestrator")
    with pytest.raises(RuntimeError, match="transient"):
        await nats_client.publish_event(js, event, retries=2, retry_delay=0)
    assert js.published == []


# -- PipelineState (pure checkpoint logic) ---------------------------------


def test_pipeline_state_roundtrip_and_save_load(tmp_path):
    from orchestrator.pipeline import PipelineState

    state = PipelineState(
        task_id="t1", stage="plan", changeset_hash="abc", repairs=2,
        applied=("a.py",),
        classification={
            "workIntent": "implement", "artifactType": "existing-change",
            "scope": "small", "risk": "low", "confidence": "high",
            "needsResearch": False, "researchReason": "",
            "rationale": "Small change.",
            "architecture": {
                "shape": "existing-tree", "layout": "existing-tree",
                "organization": "none", "alternatives": [],
                "rationale": "Keep the tree.",
            },
        },
    )
    restored = PipelineState.from_dict(state.to_dict())
    assert restored.task_id == "t1"
    assert restored.stage == "plan"
    assert restored.changeset_hash == "abc"
    assert restored.repairs == 2
    assert restored.applied == ("a.py",)
    assert restored.classification == {**state.classification, "reasonCode": None}

    path = tmp_path / "state.json"
    state.save(path)
    loaded = PipelineState.load(path)
    assert loaded.stage == state.stage
    assert loaded.classification == {**state.classification, "reasonCode": None}
    with pytest.raises(FileNotFoundError):
        PipelineState.load(tmp_path / "missing.json")
    broken = tmp_path / "broken.json"
    broken.write_text("{nope")
    from orchestrator.pipeline import StateError

    with pytest.raises(StateError):
        PipelineState.load(broken)


def test_ensure_checkpoint_matches(tmp_path):
    from orchestrator.changeset import changeset_hash, snapshot_changes
    from orchestrator.pipeline import (
        PipelineState,
        ensure_checkpoint_matches,
    )
    from orchestrator.worktree import ensure_git_repo

    worktree = tmp_path / "wt"
    worktree.mkdir()
    (worktree / "f.txt").write_text("x\n")
    ensure_git_repo(worktree)
    state = PipelineState(task_id="t", stage="created")
    ensure_checkpoint_matches(state, worktree)  # created stage always passes
    state.stage = "plan"
    state.changeset_hash = changeset_hash(snapshot_changes(worktree))
    ensure_checkpoint_matches(state, worktree)
    (worktree / "f.txt").write_text("changed\n")
    with pytest.raises(RuntimeError, match="changed since checkpoint"):
        ensure_checkpoint_matches(state, worktree)


def test_ensure_strategy_matches_fail_closed(tmp_path):
    from orchestrator.pipeline import PipelineState, ensure_strategy_matches
    from orchestrator.strategies import CATALOG_VERSION

    ok = PipelineState(task_id="t", strategy_hint="auto")
    ensure_strategy_matches(ok, "auto")
    with pytest.raises(Exception, match="hint differs"):
        ensure_strategy_matches(ok, "docs")
    stale = PipelineState(task_id="t", strategy_catalog_version=999)
    with pytest.raises(Exception, match="catalog version"):
        ensure_strategy_matches(stale, "auto")
    legacy = PipelineState(
        task_id="t", strategy_catalog_version=0, strategy_id="docs"
    )
    with pytest.raises(Exception, match="legacy checkpoint"):
        ensure_strategy_matches(legacy, "auto")
    assert CATALOG_VERSION >= 1


def test_pipeline_budgets_and_research_gate(tmp_path):
    from orchestrator.classification import parse_classification
    from orchestrator.pipeline import Pipeline

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "test_sample.py").write_text("def test_ok():\n    assert True\n")
    ticket = tmp_path / "ticket.md"
    ticket.write_text("# Ticket\n")
    pipeline = Pipeline(
        ticket=ticket, repo=repo, nats_url="nats://127.0.0.1:1",
        worktree_root=tmp_path / "wt", max_turns=5, timeout=30,
        cleanup=False, task_id="budget-1", planner="p", tester="t",
        builder="b", verifier="v", reviewer="r",
    )
    turns, timeout, repairs = pipeline._budgets()
    assert (turns, timeout, repairs) == (5, 30, 2)
    assert pipeline._role_turns("builder") >= 1
    assert pipeline._stage_timeout() == 30
    assert pipeline._research_module() == "agents.researcher"

    cls, errors = parse_classification(
        {
            "workIntent": "implement", "artifactType": "existing-change",
            "scope": "small", "risk": "low", "confidence": "high",
            "needsResearch": True, "researchReason": "open question",
            "rationale": "Small change.",
            "architecture": {
                "shape": "existing-tree", "layout": "existing-tree",
                "organization": "none", "alternatives": [],
                "rationale": "Keep the tree.",
            },
        }
    )
    assert errors == []
    pipeline.state.classification = None
    pipeline.state.research_required = True
    pipeline.research_mode = "auto"
    assert pipeline._research_required_now() is True
    pipeline.research_mode = "off"
    assert pipeline._research_required_now() is False
    pipeline.research_mode = "on"
    assert pipeline._research_required_now() is True
    signals = pipeline._classification_signals()
    assert signals.has_test_suite is True


# -- nats replay with a fake pull subscription ------------------------------


class _Msg:
    def __init__(self, data: bytes) -> None:
        self.data = data


class _FakeSub:
    def __init__(self, batches: list[list]) -> None:
        self._batches = list(batches)
        self.count = 0
        for batch in batches:
            for msg in batch:
                self.count += 1
                msg.metadata = SimpleNamespace(sequence=SimpleNamespace(stream=self.count))

    async def unsubscribe(self):
        pass

    async def fetch(self, batch, timeout=None):
        if not self._batches:
            raise TimeoutError("idle")
        return self._batches.pop(0)


class _FakePullJS:
    def __init__(self, subs: dict[str, _FakeSub]) -> None:
        self._subs = subs

    async def stream_info(self, name, subjects_filter):
        n = self._subs[subjects_filter].count
        return SimpleNamespace(state=SimpleNamespace(last_seq=n, subjects={subjects_filter: n}))

    async def pull_subscribe(self, subject, **kwargs):
        return self._subs[subject]


async def test_merge_events_dedupes_and_orders():
    from orchestrator.nats_client import _merge_events

    a = {"eventId": "1", "timestamp": "2026-01-01T00:00:02Z"}
    b = {"eventId": "2", "timestamp": "2026-01-01T00:00:01Z"}
    dup = {"eventId": "1", "timestamp": "2026-01-01T00:00:02Z"}
    merged = _merge_events([a], [dup, b])
    assert [e["eventId"] for e in merged] == ["2", "1"]


async def test_replay_task_events_scoped_filters_and_skips_junk():
    from events.schema import event_json
    from orchestrator.nats_client import replay_task_events

    mine = make_event("task-1", "orchestrator", SUBJECTS["factory.task.created"], {})
    other = make_event("task-2", "orchestrator", SUBJECTS["factory.task.created"], {})
    js = _FakePullJS(
        {
            "factory.task-1.>": _FakeSub(
                [[_Msg(event_json(mine)), _Msg(b"junk"), _Msg(event_json(other))]]
            ),
            "factory.*.*": _FakeSub([]),
        }
    )
    events = await replay_task_events(js, "task-1", idle_timeout=0)
    assert [e["taskId"] for e in events] == ["task-1"]


async def test_replay_task_events_legacy_fallback_when_scoped_empty():
    from events.schema import event_json
    from orchestrator.nats_client import replay_task_events

    legacy = make_event("task-1", "orchestrator", SUBJECTS["factory.task.created"], {})
    js = _FakePullJS(
        {
            "factory.task-1.>": _FakeSub([]),
            "factory.*.*": _FakeSub([[_Msg(event_json(legacy))]]),
        }
    )
    events = await replay_task_events(js, "task-1", idle_timeout=0)
    assert [e["type"] for e in events] == ["factory.task.created"]
