"""The standard suite must never contact a provider or a Docker daemon."""

import json
from pathlib import Path

import pytest

from orchestrator.main import parse_args
from orchestrator.models import LLM_ROLES
from scripts.live import plan, task
from scripts.live.__main__ import main
from scripts.quality.catalog import CASES


def profile(model):
    return {role: dict(model=model, effort="medium") for role in LLM_ROLES}


def settings():
    return dict(
        profiles={"A": profile("example")},
        prices={"example": dict(input=1, output=2, cache_read=0.1, cache_write=1.25)},
        budget=dict(turns=30, timeout=300, repairs=1),
        limit_usd=1.0,
        network="live-isolated",
        gateway="http://proxy:8080",
        runner="sha256:" + "1" * 64,
        judge="sha256:" + "2" * 64,
    )


def test_preview_has_no_side_effects(tmp_path, monkeypatch, capsys):
    import subprocess

    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: pytest.fail("unexpected process")
    )
    monkeypatch.setenv("LIVE_GATEWAY_TOKEN", "DO-NOT-PRINT")
    assert main(["smoke"]) == 0
    dry = capsys.readouterr().out
    assert "DO-NOT-PRINT" not in dry
    assert json.loads(dry)["cases"] == [
        "search-v4",
        "unique-v4",
        "labels-v4",
        "clamp-v4",
        "export-v4",
    ]
    assert main(["smoke", "--execute", "--output", str(tmp_path / "new")]) == 2
    assert not (tmp_path / "new").exists()


def test_config_and_pairing():
    config = settings()
    assert len(plan.schedule("full", config, 1, "f" * 32)) == 30
    assert len(plan.schedule("regression", config, 1, "f" * 32)) == 10
    config["profiles"]["B"] = profile("second")
    with pytest.raises(ValueError):
        plan.schedule("compare", config, 1, "f" * 32)
    config["prices"]["second"] = config["prices"]["example"]
    rows = plan.schedule("compare", config, 3, "f" * 32)
    assert len(rows) == len({r["task_id"] for r in rows}) == 180
    assert [r["profile"] for r in rows[:4]] == ["A", "B", "B", "A"]
    assert rows[0]["input_sha256"] == rows[1]["input_sha256"]
    for key, value in [
        ("network", "host"),
        ("gateway", "http://name:password@proxy:80"),
        ("limit_usd", float("nan")),
        ("judge", config["runner"]),
        ("runner", "latest"),
        ("api_key", "no-keys"),
    ]:
        with pytest.raises(ValueError):
            plan.schedule("compare", {**config, key: value}, 1, "f" * 32)


def test_live_runner_stream_limit_is_local_even_on_failure(tmp_path, monkeypatch):
    import os
    from unittest.mock import MagicMock

    cfg = settings()
    payload = plan.request(plan.schedule("smoke", cfg, 1, "0" * 32)[0], cfg)
    server = MagicMock()
    server.poll.return_value = None
    monkeypatch.setattr(task.subprocess, "Popen", MagicMock(return_value=server))
    server.__enter__.return_value = server
    monkeypatch.setattr(task.socket, "create_connection", MagicMock())
    run = MagicMock(side_effect=OSError("CLI unavailable"))
    monkeypatch.setattr(task.subprocess, "run", run)
    key = "FACTORY_STREAM_MAX_BYTES"
    monkeypatch.setenv(key, "2147483648")
    with pytest.raises(OSError, match="CLI unavailable"):
        task.execute(dict(payload, gateway_token="test"), tmp_path)
    assert 0 < int(run.call_args.kwargs["env"][key]) <= 256 * 1024 * 1024
    assert os.environ[key] == "2147483648"
    server.terminate.assert_called_once()


def test_real_parser_and_blind_request(tmp_path):
    cfg = settings()
    slot = plan.schedule("smoke", cfg, 1, "0" * 32)[0]
    payload = plan.request(slot, cfg)
    assert "criteria" not in payload and "case" not in payload
    assert (
        payload["ticket"] == CASES[0].ticket
        and payload["baseline"] == CASES[0].baseline
    )
    spec = task.spec_for(payload, tmp_path)
    args = parse_args(spec.to_argv())
    assert not args.apply and not args.cleanup and args.strategy == "auto"
    assert args.research_mode == "off" and args.review_mode == "strict"
    assert args.task_id == slot["task_id"] and args.builder == "agents.builder"
    assert args.verifier == "agents.verifier" and args.reviewer == "agents.reviewer"
    assert not (tmp_path / "repo" / ".git").exists()


def test_cost_tracking_with_cache_and_missing_result():
    rates = settings()["prices"]
    roles = [dict(role="tester", model="example", effort="medium")]
    usage = [
        dict(
            role="tester",
            model="example",
            input=100,
            output=50,
            cache_read=50,
            cache_write=20,
        )
    ]
    assert plan.cost(roles, usage, profile("example"), rates) == pytest.approx(0.00023)
    for bad in (
        [],
        usage * 2,
        [dict(usage[0], input=-1)],
        [dict(usage[0], model="unknown")],
    ):
        assert plan.cost(roles, bad, profile("example"), rates) is None
    assert plan.cost([], [], profile("example"), rates) is None


def test_no_leaking_unsupported_worktree_files(tmp_path):
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "solution.py").write_text("pass")
    (tree / ".git").write_text("private git metadata")
    assert task.files(tree) == {"solution.py": "pass"}
    (tree / "escape").symlink_to(tmp_path)
    with pytest.raises(ValueError):
        task.files(tree)


def test_meter_opt_in_only_and_never_prints_messages(monkeypatch, capsys):
    from types import SimpleNamespace

    from agents.harness import _measure_usage

    msg = SimpleNamespace(
        usage={"input_tokens": 7, "output_tokens": 8, "secret": "do-not-print"},
        result="private",
    )
    _measure_usage(msg, "builder", "example")
    data = capsys.readouterr().err
    assert "do-not-print" not in data and "private" not in data
    assert task.measurements(data) == [
        dict(
            role="builder",
            model="example",
            input=7,
            output=8,
            cache_read=0,
            cache_write=0,
        )
    ]


def test_budget_or_unmetered_run_stops_before_next_slot(tmp_path, monkeypatch):
    from scripts.live import runner

    cfg = settings()
    monkeypatch.setattr(runner, "preflight", lambda *_: None)
    calls = []

    def fake(*args):
        calls.append(True)
        return dict(cost_usd=1.0, status="complete")

    monkeypatch.setattr(runner, "one", fake)
    result = runner.run("smoke", cfg, tmp_path / "measured", 1, "token")
    assert len(calls) == 1 and result["stop"] == "budget_exhausted"
    monkeypatch.setattr(
        runner, "one", lambda *_: dict(cost_usd=None, status="complete")
    )
    result = runner.run("smoke", cfg, tmp_path / "unmetered", 1, "token")
    assert result["stop"] == "unknown_cost" and len(result["runs"]) == 1
    assert "token" not in (tmp_path / "unmetered" / "protocol.json").read_text()


def test_no_privileged_docker_or_credential_arguments():
    from scripts.live import runner

    cfg = settings()
    for mode in ("runner", "judge"):
        argv = runner.container(cfg, mode, "demo")
        for required in (
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pull=never",
        ):
            assert required in argv
        assert "--volume" not in argv and "--privileged" not in argv
        assert "--network=" + ("none" if mode == "judge" else cfg["network"]) in argv
        assert argv[-1] == cfg[mode]


async def test_live_history_does_not_create_missing_stream(nats_url, monkeypatch):
    from nats.js.errors import NotFoundError

    monkeypatch.setattr(task, "NATS", nats_url)
    with pytest.raises(NotFoundError):
        await task.history("missing-run")


async def test_live_capture_replays_real_cli_with_fake_roles_and_real_gate(
    nats_url, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    import subprocess
    import sys
    from dataclasses import replace

    monkeypatch.setattr(task, "NATS", nats_url)
    root = Path(__file__).resolve().parents[1]
    payload = plan.request(
        plan.schedule("smoke", settings(), 1, "c" * 32)[0], settings()
    )
    payload.update(
        ticket=(root / "examples/sample_ticket.md").read_text(),
        baseline={"utils.py": "# test\n", "tests/__init__.py": ""},
    )
    fake = {
        ("triage_agent" if role == "triage" else role): str(
            root / "tests" / "fakes" / f"fake_{role}.py"
        )
        for role in ("triage", "tester", "builder", "planner", "reviewer")
    }
    spec = replace(task.spec_for(payload, tmp_path), nats_url=nats_url, **fake)
    result = subprocess.run(
        spec.to_argv(python=sys.executable, nats_url=nats_url),
        capture_output=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    events = await task.history(spec.task_id)
    delivery = task.collect(spec, 0, events, [])
    assert delivery["approved"] and delivery["successful"]
    assert "def add" in delivery["files"]["utils.py"]
    assert "def add" not in (spec.repo / "utils.py").read_text()
    with pytest.raises(ValueError):
        task.collect(spec, 0, events[:-1], [])


def test_live_reports_replay_and_detect_drift(tmp_path, monkeypatch):
    from scripts.live import runner
    from scripts.quality.examples import reference
    from scripts.quality.report import compare

    unique_token = "secret-token-restricted"

    def fake(cfg, mode, payload, timeout):
        if mode == "judge":
            assert unique_token not in json.dumps(payload)
            return compare(payload)
        assert payload["gateway_token"] == unique_token
        case = next(c for c in CASES if c.ticket == payload["ticket"])
        approved = case.strategy != "test-only"
        return dict(
            task_id=payload["task_id"],
            successful=True,
            approved=approved,
            classified=case.strategy,
            repairs=0,
            files=reference(case, True),
            gate="passed",
            review="passed",
            roles=[dict(role="planner", model="example")],
            usage=[
                dict(
                    role="planner",
                    model="example",
                    input=20,
                    output=5,
                    cache_read=0,
                    cache_write=0,
                )
            ],
            completion_id="fake",
            changeset_hash="hash",
        )

    monkeypatch.setattr(runner, "_invoke", fake)
    monkeypatch.setattr(runner, "preflight", lambda *_: None)
    root = tmp_path / "report"
    result = runner.run("smoke", settings(), root, 1, unique_token)
    assert result["stop"] is None
    summary = runner.report(root)
    assert summary["complete"] and summary["total"]["end_to_end"] == [5, 5]
    assert summary["token_totals"]["A"]["planner"]["input"] == 100
    assert summary["total"]["cost_usd"] == pytest.approx(0.00015)
    assert all(unique_token not in p.read_text() for p in root.iterdir())
    path = root / (result["runs"][0]["task_id"] + ".json")
    path.write_text("{}")
    with pytest.raises(ValueError):
        runner.report(root)


def test_auth_and_matching_budget_are_required(tmp_path, monkeypatch):
    from scripts.live import runner

    monkeypatch.setattr(runner, "run", lambda *_: pytest.fail("not authorized"))
    cfg = tmp_path / "settings.json"
    cfg.write_text(json.dumps(settings()))
    args = [
        "smoke",
        "--execute",
        "--config",
        str(cfg),
        "--output",
        str(tmp_path / "new"),
    ]
    monkeypatch.setenv("LIVE_GATEWAY_TOKEN", "limited-secret")
    assert main(args + ["--confirm-limit-usd", "1"]) == 2
    assert main(args + ["--confirm-limit-usd", "2", "--provider-cap-confirmed"]) == 2
    monkeypatch.delenv("LIVE_GATEWAY_TOKEN")
    assert main(args + ["--confirm-limit-usd", "1", "--provider-cap-confirmed"]) == 2


async def test_real_sdk_message_meter_is_off_by_default(monkeypatch, capsys):
    from claude_agent_sdk import ClaudeAgentOptions, ResultMessage

    from agents import harness

    monkeypatch.setattr(harness, "fallback_options", lambda *args: None)
    opts = ClaudeAgentOptions(model="example")

    async def stream(**kwargs):
        yield ResultMessage(
            subtype="success",
            duration_ms=1,
            duration_api_ms=1,
            is_error=False,
            num_turns=1,
            session_id="session",
            result="private text",
            usage={"input_tokens": 2, "output_tokens": 7},
        )

    monkeypatch.delenv("FACTORY_LIVE_METER", raising=False)
    await harness.run_query_with_fallback(
        stream, prompt="private", options=opts, role="tester"
    )
    assert capsys.readouterr().err == ""
    monkeypatch.setenv("FACTORY_LIVE_METER", "1")
    await harness.run_query_with_fallback(
        stream, prompt="private", options=opts, role="tester"
    )
    text = capsys.readouterr().err
    assert "private" not in text and task.measurements(text)[0]["output"] == 7


def test_model_usage_drift_is_unmetered(capsys):
    from types import SimpleNamespace

    from agents.harness import _measure_usage

    msg = SimpleNamespace(
        usage={"input_tokens": 3, "output_tokens": 1}, model_usage={"other-model": {}}
    )
    _measure_usage(msg, "builder", "wanted")
    assert not task.measurements(capsys.readouterr().err)


def test_docker_preflight_blocks_wrong_network_and_swapped_images(monkeypatch):
    import subprocess

    from scripts.live import runner

    cfg = settings()
    net = dict(Internal=False, Driver="bridge", Containers={"1": dict(Name="proxy")})

    def inspect(argv, **kwargs):
        if argv[1] == "network":
            return json.dumps([net])
        return json.dumps(
            [dict(Id=argv[-1], Config={"Labels": {"natsforge.live": "judge"}})]
        )

    monkeypatch.setattr(subprocess, "check_output", inspect)
    with pytest.raises(ValueError, match="bridge"):
        runner.preflight(cfg)
    net["Internal"] = True
    with pytest.raises(ValueError, match="image"):
        runner.preflight(cfg)
