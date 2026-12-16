"""Test conflicts and protected-test mutations stop before another builder/gate."""

import hashlib
import json
from unittest.mock import AsyncMock, Mock

import pytest

from orchestrator import stages_build, stages_plan
from orchestrator.changeset import FileEntry
from tests.test_pipeline_stages import pipeline as pipeline

CONFLICT = (
    "def test_history():\n"
    '    assert "Sitzung" not in parsed.text\n'
    '    assert "Noch keine abgeschlossenen Sitzungen" in parsed.text\n'
)


def _locked_test(p, source="def test_ok(): assert True\n"):
    path = p.repo / "tests/test_history.py"
    path.parent.mkdir(exist_ok=True)
    path.write_text(source)
    lock = {
        str(path.relative_to(p.repo)): hashlib.sha256(path.read_bytes()).hexdigest()
    }
    p.paths.lock.write_text(json.dumps(lock))
    return path


async def test_conflicting_tester_output_never_executes_red_or_reaches_lock(
    pipeline, monkeypatch
):
    p = pipeline
    path = p.repo / "tests/test_history.py"

    async def write(*_):
        path.parent.mkdir()
        path.write_text(CONFLICT)
        return 0, "", False

    monkeypatch.setattr(stages_plan, "_run_process", write)
    monkeypatch.setattr(
        stages_plan,
        "snapshot_changes",
        lambda _: (
            FileEntry(
                "tests/test_history.py",
                hashlib.sha256(path.read_bytes()).hexdigest(),
                "write",
            ),
        ),
    )
    red = Mock(side_effect=AssertionError("conflicting tests must not execute"))
    monkeypatch.setattr(stages_plan, "run_command", red)
    assert not await p._test()
    assert "test contract conflict" in p.state.reason
    assert not p.paths.lock.exists()
    red.assert_not_called()
    stages_build._run_process.assert_not_awaited()


@pytest.mark.parametrize("bad", ["missing", "changed", "conflicting", "invalid"])
async def test_protected_tests_are_checked_before_first_builder(pipeline, bad):
    p = pipeline
    if bad != "missing":
        path = _locked_test(
            p, CONFLICT if bad == "conflicting" else "def test_ok(): assert True\n"
        )
        if bad == "changed":
            path.write_text("# changed")
        if bad == "invalid":
            p.paths.lock.write_text("[]")
    assert not await p._build_gate()
    assert p.state.builder_attempts == p.state.repairs == 0
    stages_build._run_process.assert_not_awaited()


async def test_builder_mutation_stops_before_verifier_or_repair(pipeline):
    p = pipeline
    path = _locked_test(p)

    async def mutate(cmd, timeout, env, role):
        assert role == "builder"
        path.write_text('raise RuntimeError("never execute compromised tests")\n')
        return 0, "", False

    stages_build._run_process.side_effect = mutate
    assert not await p._build_gate()
    assert p.state.builder_attempts == 1 and p.state.repairs == 0
    assert p.state.reason.startswith("tester lock violated:")
    assert not any(e["type"] == "factory.repair.started" for e in p.js)


async def test_repeated_failed_changeset_stops_even_when_duration_changes(
    pipeline, monkeypatch
):
    p = pipeline
    _locked_test(p)
    p.state.effective_max_repairs = 3
    verify = AsyncMock()

    async def rejected(*_):
        p.state.gate = "rejected"
        p.state.reason = f"tests failed: 2 failed in 0.{p.state.builder_attempts}s"
        return "pytest failed"

    verify.side_effect = rejected
    monkeypatch.setattr(p, "_verify_attempt", verify)
    assert not await p._build_gate()
    assert p.state.builder_attempts == 2 and p.state.repairs == 1
    assert "no progress" in p.state.reason


async def test_changed_changesets_keep_the_repair_budget(pipeline, monkeypatch):
    p = pipeline
    _locked_test(p)
    p.state.effective_max_repairs = 3
    monkeypatch.setattr(
        stages_build,
        "snapshot_changes",
        lambda _: (FileEntry("product.py", str(p.state.builder_attempts), "write"),),
    )
    monkeypatch.setattr(p, "_verify_attempt", AsyncMock(return_value="pytest failed"))
    assert not await p._build_gate()
    assert p.state.builder_attempts == 4 and p.state.repairs == 3


async def test_builder_cannot_replace_the_lock_to_hide_its_test_edit(pipeline):
    p = pipeline
    path = _locked_test(p)
    p.state.order = {"testContractVersion": 1}
    p.state.files[p.paths.lock.name] = hashlib.sha256(
        p.paths.lock.read_bytes()
    ).hexdigest()

    async def mutate(cmd, timeout, env, role):
        assert role == "builder"
        path.write_text("def test_weakened(): assert True\n")
        p.paths.lock.write_text(
            json.dumps(
                {
                    "tests/test_history.py": hashlib.sha256(
                        path.read_bytes()
                    ).hexdigest(),
                }
            )
        )
        return 0, "", False

    stages_build._run_process.side_effect = mutate
    assert not await p._build_gate()
    assert "lock differs from checkpoint" in p.state.reason
    assert p.state.builder_attempts == 1 and p.state.repairs == 0


async def test_verifier_time_mutation_cannot_enter_repair(pipeline, monkeypatch):
    p = pipeline
    path = _locked_test(p)

    async def verify(*_):
        path.write_text("# changed during verifier")
        p.state.gate = "rejected"
        p.state.reason = "tests failed"

    monkeypatch.setattr(p, "_verify_attempt", verify)
    assert not await p._build_gate()
    assert p.state.builder_attempts == 1 and p.state.repairs == 0
    assert p.state.reason.startswith("tester lock violated:")


async def test_builder_cannot_inject_a_new_conftest(pipeline):
    p = pipeline
    path = _locked_test(p)

    async def inject(cmd, timeout, env, role):
        assert role == "builder"
        (path.parent / "conftest.py").write_text(
            "# would change collection or fixtures"
        )
        return 0, "", False

    stages_build._run_process.side_effect = inject
    assert not await p._build_gate()
    assert p.state.builder_attempts == 1 and p.state.repairs == 0
    assert "tester lock violated: tests/conftest.py" in p.state.reason
