"""Offline controls for the Lite pilot. No dataset, runtime or provider required."""

import json
from copy import deepcopy

import pytest

from scripts.benchmarks import lite, report, verify


def row(n):
    return {
        "instance_id": f"owner__repo{n % 3}-{n}",
        "repo": f"owner/repo{n % 3}",
        "base_commit": "a" * 40,
        "version": "2",
        "problem_statement": "Issue\nExample",
        "FAIL_TO_PASS": '["bug"]',
        "PASS_TO_PASS": '["old"]',
        "test_patch": "diff --git a/secret-test b/secret-test",
        "patch": "secret-fix",
        "hints_text": "private-hint",
    }


@pytest.fixture
def suite():
    rows = [row(i) for i in range(10)]
    tickets = {r["instance_id"]: [["Issue", "Fix the issue."]] for r in rows}
    return lite.select(rows, tickets)


def test_select_stable_balanced_and_blind(suite):
    rows = [row(i) for i in reversed(range(10))]
    tickets = {r["instance_id"]: [["Issue", "Fix the issue."]] for r in rows}
    assert lite.select(rows, tickets) == suite
    assert len(suite["cases"]) == 5
    assert len({c["repo"] for c in suite["cases"]}) == 3
    for secret in ("secret-test", "secret-fix", "private-hint", '"old"', '"bug"'):
        assert secret not in json.dumps(suite)
    with pytest.raises(ValueError):
        lite.select(rows + [rows[0]], tickets)
    with pytest.raises(ValueError):
        lite.select(rows[:4], tickets)
    with pytest.raises(ValueError):
        lite.select(rows, {key: [["not in issue", "Fix."]] for key in tickets})


def test_wrong_dataset_or_duplicate_json_field_rejected(tmp_path):
    with pytest.raises(ValueError, match="dataset"):
        lite.checked([row(1)])
    path = tmp_path / "input"
    path.write_text('{"a":1,"a":2}')
    with pytest.raises(ValueError):
        lite.read(path)


def test_empty_or_overlapping_tests():
    for value in ("[]", '["old"]', '["a", "a"]', "[null]"):
        with pytest.raises(ValueError):
            lite.tests({**row(1), "FAIL_TO_PASS": value})


def test_recorded_pilot():
    cases = lite.read(lite.MANIFEST)["cases"]
    assert [c["instance_id"] for c in cases] == [
        "django__django-13220",
        "sympy__sympy-18621",
        "django__django-15202",
        "astropy__astropy-12907",
        "sympy__sympy-11400",
    ]
    assert sum(c["fail_count"] for c in cases) == 11
    assert sum(c["pass_count"] for c in cases) == 64


def observation(binding, i, bug="PASSED", old="PASSED"):
    return dict(
        binding=binding,
        run_id=f"run-{i}",
        log_sha256=lite.sha(str(i)),
        status="completed",
        tests=[["bug", bug], ["old", old]],
    )


@pytest.mark.parametrize(
    "bad",
    [
        [],
        [["bug", "PASSED"]],
        [["bug", "PASSED"]] * 2,
        [["old", "SKIPPED"], ["bug", "PASSED"]],
        [["bug", "ERROR"], ["old", "PASSED"]],
        [["bug", "PASSED"], ["old", "PASSED"], ["extra", "PASSED"]],
    ],
)
def test_incomplete_or_unexpected_results_are_not_red_or_green(bad):
    binding = {"case": "test"}
    runs = [observation(binding, i) for i in range(2)]
    runs[1]["tests"] = bad
    assert verify.judge(row(1), binding, runs)["result"] == "unchecked"


def test_repeat_must_be_fresh_consistent_and_bound():
    binding = {"case": "test"}
    one, two = [observation(binding, i) for i in range(2)]
    two["tests"].reverse()
    assert verify.judge(row(1), binding, [one, two])["result"] == "passed"
    for invalid in [
        one,
        dict(two, status="timeout"),
        dict(two, binding={}),
        observation(binding, 1, "FAILED"),
    ]:
        assert verify.judge(row(1), binding, [one, invalid])["result"] == "unchecked"
    for r in (one, two):
        r["tests"] = [["bug", "PASSED"], ["old", "FAILED"]]
    result = verify.judge(row(1), binding, [one, two])
    assert result["result"] == "failed" and result["regressions"] == ["old"]


def controls(suite):
    rows = {r["instance_id"]: r for r in map(row, range(10))}
    settings = {
        "images": {c["instance_id"]: "b" * 64 for c in suite["cases"]},
        "isolation_report_sha256": "c" * 64,
        "regression": {
            "instance_id": suite["cases"][0]["instance_id"],
            "patch_sha256": "d" * 64,
            "failures": ["old"],
        },
    }
    jobs = verify.jobs(suite, settings)
    observations = []
    for i, job in enumerate(jobs):
        observations.append(
            observation(
                job,
                i,
                "FAILED" if job["kind"] == "empty" else "PASSED",
                "FAILED" if job["kind"] == "regression" else "PASSED",
            )
        )
    return rows, settings, observations


def test_cannot_freeze_without_both_controls_and_real_regression(suite):
    rows, settings, observations = controls(suite)
    assert len(observations) == 22
    result = verify.calibrate(suite, rows, settings, observations)
    assert result["validated"] and result["checks"] == 22
    for kind in ("empty", "reference", "regression"):
        bad = deepcopy(observations)
        for run in bad:
            if run["binding"]["kind"] == kind:
                for test in run["tests"]:
                    test[1] = "FAILED" if kind == "reference" else "PASSED"
        assert not verify.calibrate(suite, rows, settings, bad)["validated"]
    for bad in (observations[:-1], observations + observations[:1]):
        with pytest.raises(ValueError):
            verify.calibrate(suite, rows, settings, bad)
    with pytest.raises(ValueError):
        verify.jobs(suite, dict(settings, images={}))


def test_denominators_include_missing_candidate_but_not_in_matrix():
    records = []
    for passed, result, count in [
        (True, "passed", 6),
        (True, "failed", 2),
        (False, "passed", 1),
        (False, "failed", 2),
        (False, "unchecked", 1),
    ]:
        for _ in range(count):
            decision = "passed" if passed else "rejected"
            records.append(
                dict(
                    decision=decision,
                    gate=decision,
                    review="not_reached",
                    result=result,
                    repairs=0,
                    cost_usd=1,
                    seconds=2,
                    regressions=[],
                    evidence=True,
                    tester=None,
                )
            )
    summary = report.metrics(records)
    assert summary["delivered"] == [6, 12]
    assert summary["decision"]["false_approvals"] == [2, 8]
    assert summary["decision"]["false_acceptance"] == [2, 4]
    assert summary["decision"]["possible_false_rejection"] == [1, 7]
    assert summary["review"]["false_approvals"] == [0, 0]
    assert summary["cost_per_delivery_usd"] == 2
    records[-1]["cost_usd"] = None
    assert report.metrics(records)["cost_per_delivery_usd"] is None


def test_export_checks_hash_and_includes_new_and_deleted_files(tmp_path):
    import subprocess

    from orchestrator.changeset import changeset_hash, snapshot_changes
    from orchestrator.worktree import ensure_git_repo
    from scripts.benchmarks.snapshot import export

    (tmp_path / "old.py").write_text("removed\n")
    ensure_git_repo(tmp_path)
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True
    ).strip()
    (tmp_path / "old.py").unlink()
    (tmp_path / "new.py").write_text("added\n")
    expected = changeset_hash(snapshot_changes(tmp_path))
    patch = export(tmp_path, head, expected)
    assert "deleted file" in patch and "+added" in patch
    with pytest.raises(ValueError):
        export(tmp_path, "0" * 40, expected)
    (tmp_path / "new.py").write_text("drift")
    with pytest.raises(ValueError):
        export(tmp_path, head, expected)


def test_smoke_protocol_rejects_bad_calibration_and_schedule_drift(suite):
    rows, settings, observations = controls(suite)
    calibration = verify.calibrate(suite, rows, settings, observations)
    config = dict(
        commit="f" * 40,
        models_sha256=lite.digest(dict(routingHash="a" * 64)),
        limit_usd=5,
        budget=dict(timeout=600, max_repairs=1, max_turns=40),
        approvals_sha256="e" * 64,
    )
    plan = report.protocol(suite, calibration, config, "b" * 32)
    assert len({slot["task_id"] for slot in plan["schedule"]}) == 5
    assert not plan["options"]["apply"] and plan["options"]["research_mode"] == "off"
    with pytest.raises(ValueError):
        report.protocol(suite, dict(calibration, validated=False), config, "b" * 32)
    with pytest.raises(ValueError):
        report.protocol(suite, calibration, dict(config, limit_usd=0), "b" * 32)
    plan["schedule"][0]["task_id"] = plan["schedule"][1]["task_id"]
    with pytest.raises(ValueError):
        report.check_protocol(plan, suite, calibration)


def test_real_evidence_for_bound_candidate_without_pipeline(tmp_path, suite):
    from pathlib import Path

    from events.schema import make_event
    from orchestrator.acceptance import contract_for
    from orchestrator.apply import Receipt
    from orchestrator.changeset import FileEntry, changeset_hash
    from orchestrator.nats_client import history_hashes
    from orchestrator.pipeline_state import PipelineState
    from orchestrator.sealing import seal_payload
    from scripts.benchmarks.snapshot import decisions

    case = suite["cases"][0]
    contract = contract_for(case["ticket"].encode(), "implement")
    files = (FileEntry("fix.py", "b" * 64, "write"),)
    change = changeset_hash(files)
    task = "smoke-test"
    gate = make_event(
        task,
        "verifier",
        "factory.gate.passed",
        dict(
            changesetHash=change,
            acceptance=dict(contractHash=case["contract_hash"], results={}),
        ),
    )
    review = make_event(
        task,
        "reviewer",
        "factory.review.passed",
        dict(
            changesetHash=change,
            acceptance=dict(
                contractHash=case["contract_hash"],
                results={c["id"]: "VERIFIED" for c in contract["criteria"]},
            ),
        ),
    )
    receipt = Receipt(
        task,
        change,
        files,
        {},
        gate["eventId"],
        review["eventId"],
        "passed",
        str(tmp_path),
        change,
    )
    target = tmp_path / "receipt.json"
    lite.write(target, receipt.to_dict())
    done = make_event(
        task,
        "orchestrator",
        "factory.task.completed",
        dict(gate="passed", review="passed", strategyId="implement", retryable=False),
    )
    state = PipelineState(
        task,
        stage="done",
        changeset_hash=change,
        gate="passed",
        review="passed",
        review_hash=change,
        acceptance=contract,
        order={"repo": str(tmp_path)},
        completion=done,
        delivered=True,
    )
    events = [
        make_event(
            task,
            "orchestrator",
            "factory.task.created",
            {"orderHash": lite.digest(state.order)},
        ),
        gate,
        review,
        make_event(task, "orchestrator", "factory.run.sealed", seal_payload(receipt)),
        done,
    ]
    state.evidence = history_hashes(events[:-1])
    assert decisions(events, state, target)["decision"] == "passed"
    with pytest.raises(ValueError):
        decisions(events[:-1], state, target)
    with pytest.raises(ValueError):
        decisions(events, state, Path("no-receipt.json"))
    review["payload"]["changesetHash"] = "0" * 64
    with pytest.raises(ValueError):
        decisions(events, state, target)
    gate["agentId"] = "orchestrator"
    with pytest.raises(ValueError):
        decisions(events, state, target)


def test_bridge_rejects_mismatched_executable_dataset():
    source = row(1)
    task = dict(
        source,
        FAIL_TO_PASS=["bug"],
        PASS_TO_PASS=["old"],
        eval_script="official",
        image="fixture",
        log_parser="parser",
        eval_type="type",
    )
    assert lite.match_task(source, task) == task
    for change in (
        dict(FAIL_TO_PASS=["other"]),
        dict(base_commit="b" * 40),
        dict(test_patch="different"),
        dict(eval_script=""),
    ):
        with pytest.raises(ValueError):
            lite.match_task(source, dict(task, **change))


def test_observation_checks_actual_artifact_and_log(tmp_path):
    from scripts.benchmarks import bridge

    log = tmp_path / "output.log"
    log.write_text("results")
    job = dict(
        instance_id="abc",
        patch_sha256=lite.sha("diff"),
        image_sha256="f" * 64,
        base_commit="c" * 40,
        kind="candidate",
        changeset_hash="e" * 64,
    )
    metadata = dict(
        run_id="r1",
        image_sha256="f" * 64,
        instance_id="abc",
        base_commit="c" * 40,
        changeset_hash="e" * 64,
        status="completed",
    )
    parsed = bridge.observation(job, metadata, "diff", log, {"bug": "PASSED"})
    assert parsed["log_sha256"] == lite.sha("results")
    for key in ("changeset_hash", "image_sha256", "base_commit", "instance_id"):
        with pytest.raises(ValueError):
            bridge.observation(job, dict(metadata, **{key: "bad"}), "diff", log, {})
    with pytest.raises(ValueError):
        bridge.observation(job, metadata, "wrong diff", log, {})


def test_isolation_preflight_requires_all_probes_and_bound_manifest(suite):
    from scripts.benchmarks import preflight

    template = preflight.template(suite)
    with pytest.raises(ValueError):
        preflight.check(suite, template)
    template["probes"] = dict.fromkeys(preflight.PROBES, True)
    template["evidence_sha256"] = "f" * 64
    for limits in template["limits"].keys():
        template["limits"][limits] = 100
    preflight.check(suite, template)
    with pytest.raises(ValueError):
        preflight.check(suite, dict(template, suite_sha256="0" * 64))
    template["probes"]["no_host_access"] = "yes"
    with pytest.raises(ValueError):
        preflight.check(suite, template)


def test_pipeline_aborts_remain_in_report(tmp_path, suite):
    rows, settings, observations = controls(suite)
    calibration = verify.calibrate(suite, rows, settings, observations)
    config = dict(
        commit="f" * 40,
        models_sha256=lite.digest(dict(routingHash="a" * 64)),
        limit_usd=5,
        budget=dict(timeout=600, max_repairs=1, max_turns=40),
        approvals_sha256="e" * 64,
    )
    plan = report.protocol(suite, calibration, config, "b" * 32)
    for slot in plan["schedule"]:
        folder = tmp_path / slot["task_id"]
        folder.mkdir()
        lite.write(
            folder / "run.json",
            dict(
                task_id=slot["task_id"],
                commit=config["commit"],
                seconds=1,
                cost_usd=None,
                failure="no worktree",
            ),
        )
    result = report.evaluate(tmp_path, plan, suite, rows, settings, calibration)
    assert result["summary"]["delivered"] == [0, 5]
    assert result["stop"]
    (folder / "candidate.diff").write_text("must not disappear")
    with pytest.raises(ValueError):
        report.evaluate(tmp_path, plan, suite, rows, settings, calibration)


def test_smoke_cli_replays_rejected_candidates_and_fails_on_stale_binding(
    suite, tmp_path, monkeypatch, capsys
):
    from events.schema import make_event
    from orchestrator.acceptance import contract_for
    from orchestrator.nats_client import history_hashes
    from orchestrator.pipeline_state import PipelineState
    from scripts.benchmarks import preflight
    from scripts.benchmarks.__main__ import main

    root = tmp_path
    rows, settings, _ = controls(suite)
    monkeypatch.setattr(lite, "archive", lambda _: (suite, rows, {}))
    proof = preflight.template(suite)
    proof.update(
        probes=dict.fromkeys(preflight.PROBES, True),
        evidence_sha256="e" * 64,
        limits=dict.fromkeys(preflight.LIMITS, 10),
    )
    lite.write(root / "isolation.json", proof)
    del settings["isolation_report_sha256"]
    lite.write(root / "settings.json", settings)
    config = dict(
        commit="f" * 40,
        models_sha256=lite.digest(dict(routingHash="a" * 64)),
        limit_usd=5,
        budget=dict(timeout=600, max_repairs=1, max_turns=40),
        approvals_sha256="e" * 64,
    )
    lite.write(root / "config.json", config)
    assert main(["jobs", str(root)]) == 0
    jobs = json.loads(capsys.readouterr().out)
    lite.write(
        root / "controls.json",
        [
            observation(
                job,
                i,
                "FAILED" if job["kind"] == "empty" else "PASSED",
                "FAILED" if job["kind"] == "regression" else "PASSED",
            )
            for i, job in enumerate(jobs)
        ],
    )
    assert main(["validate", str(root)]) == 0
    assert json.loads(capsys.readouterr().out)["validated"]
    assert main(["smoke", str(root)]) == 0
    checksum = json.loads(capsys.readouterr().out)["protocol_sha256"]
    args = [str(root), "--protocol-sha256", checksum]
    plan = lite.read(root / "protocol.json")
    for i, (slot, case) in enumerate(
        zip(plan["schedule"], suite["cases"], strict=True)
    ):
        task = slot["task_id"]
        folder = root / task
        folder.mkdir()
        order = dict(
            options=plan["options"],
            ticketSha256=case["ticket_sha256"],
            baseCommit=case["base_commit"],
            repoHead=case["base_commit"],
            contract=dict(builtin_pytest=True),
            models=dict(routingHash="a" * 64),
        )
        created = make_event(
            task,
            "orchestrator",
            "factory.task.created",
            {"orderHash": lite.digest(order)},
        )
        gate = make_event(
            task, "verifier", "factory.gate.rejected", {"changesetHash": "a" * 64}
        )
        done = make_event(
            task,
            "orchestrator",
            "factory.task.completed",
            dict(
                strategyId="implement",
                gate="rejected",
                review="missing",
                retryable=False,
            ),
        )
        state = PipelineState(
            task,
            stage="done",
            changeset_hash="a" * 64,
            delivered=True,
            completion=done,
            evidence=history_hashes([created, gate]),
            order=order,
            acceptance=contract_for(case["ticket"].encode(), "implement"),
        )
        state.save(folder / "state.json")
        lite.write(folder / "events.json", [created, gate, done])
        lite.write(
            folder / "run.json",
            dict(task_id=task, commit=config["commit"], seconds=2, cost_usd=0),
        )
        (folder / "candidate.diff").write_text("synthetic diff")
        assert main(["candidate", *args, task]) == 0
        binding = json.loads(capsys.readouterr().out)
        lite.write(
            folder / "results.json",
            [observation(binding, 100 + i * 2 + j) for j in range(2)],
        )
    assert main(["report", *args]) == 1
    summary = json.loads(capsys.readouterr().out)["summary"]
    assert summary["decision"]["C"] == 5
    assert summary["review"]["outside_matrix"] == 5
    assert summary["delivered"] == [0, 5]
    (folder / "candidate.diff").write_text("changed")
    assert main(["report", *args]) == 1
    assert json.loads(capsys.readouterr().out)["summary"]["checkability"] == [4, 5]
    (folder / "candidate.diff").write_text("synthetic diff")
    gate["payload"]["reason"] = "edited"
    (folder / "events.json").write_text(json.dumps([created, gate, done]))
    assert main(["candidate", *args, task]) == 2


def test_bound_patch_must_reconstruct_and_not_overwrite_hidden_tests(tmp_path):
    import subprocess

    from orchestrator.changeset import changeset_hash, snapshot_changes
    from orchestrator.worktree import ensure_git_repo
    from scripts.benchmarks import snapshot

    (tmp_path / "old.py").write_text("baseline\n")
    ensure_git_repo(tmp_path)
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True
    ).strip()
    (tmp_path / "new.py").write_text("added\n")
    expected = changeset_hash(snapshot_changes(tmp_path))
    job = dict(
        kind="candidate",
        base_commit=head,
        changeset_hash=expected,
        patch_sha256=lite.sha(snapshot.export(tmp_path, head, expected)),
    )
    assert snapshot.recheck(tmp_path, job, ["protected.py"]) == expected
    with pytest.raises(ValueError):
        snapshot.recheck(tmp_path, job, ["new.py"])
    with pytest.raises(ValueError):
        snapshot.recheck(tmp_path, dict(job, patch_sha256="0" * 64), [])
