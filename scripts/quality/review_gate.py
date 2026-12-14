"""Offline characterization of trusted v4 fixtures. Never publish or replay approval events."""

import platform
import tempfile
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from agents.verifier import evaluate_worktree
from orchestrator.acceptance import contract_for, verifier_input
from orchestrator.changeset import (
    changeset_hash,
    freeze_paths,
    lock_after_tester,
    snapshot_changes,
    valid_path,
)
from orchestrator.target_contract import (
    gate_is_green,
    load_contract,
    run_command,
    run_tester_command,
)
from orchestrator.worktree import ensure_git_repo
from scripts.quality.catalog import QUALITY_VERSION, Case
from scripts.quality.checks import Unchecked, assess
from scripts.quality.review_cases import (
    MERGE,
    REVIEW_VERSION,
    candidate_set,
    comparison,
    digest,
    technical_findings,
)


def _write(root: Path, files: dict[str, str]) -> None:
    for key, text in files.items():
        if not valid_path(key):
            raise ValueError(f"bad fixture path: {key}")
        path = root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())


def _completed(result) -> None:
    if not result.completed or result.exit_code not in (0, 1, 2, 5):
        raise ValueError(
            f"inconclusive test execution: {result.execution_error or result.exit_code}"
        )


def check_candidate(case: Case, files: dict[str, str]) -> dict:
    """Trusted fixtures only. Real RED, baseline, tests and verifier, synthetic builder log."""
    with tempfile.TemporaryDirectory(prefix="factory-review-") as tmp:
        root = Path(tmp).resolve()
        _write(root, case.baseline)
        ensure_git_repo(root)
        # Exclude only ephemeral Python caches, without changing catalog inputs.
        (root / ".git/info/exclude").write_text("__pycache__/\n.pytest_cache/\n")
        target = load_contract(root)
        contract = contract_for(case.ticket.encode(), case.strategy)
        lock = None
        if case.strategy == "implement":
            tests = {k: v for k, v in files.items() if k.startswith("tests/")}
            if not tests:
                return dict(gate="not_reached", reason="missing tester files")
            _write(root, tests)
            red = run_tester_command(root, target, timeout=15)
            _completed(red)
            if reason := target.red_rejection(red, set(tests)):
                return dict(gate="not_reached", reason=reason)
            lock = lock_after_tester(root, target.write_roots, snapshot_changes(root))
        elif case.strategy == "refactor":
            baseline = run_command(root, target.command, timeout=15)
            _completed(baseline)
            if not gate_is_green(target.command, baseline, target.green_exit_codes):
                raise ValueError(f"{case.id}: broken reference baseline")
            lock = freeze_paths(root, target.write_roots)
        for path in case.baseline.keys() - files.keys():
            (root / path).unlink()
        _write(root, files)
        entries = snapshot_changes(root)
        event = dict(
            type="factory.changeset",
            payload=dict(
                hash=changeset_hash(entries), files=[asdict(item) for item in entries]
            ),
        )
        result = run_command(root, target.command, timeout=15)
        _completed(result)
        gate, reason, live, _ = evaluate_worktree(
            root,
            gate_is_green(target.command, result, target.green_exit_codes),
            [event],
            lock,
            strategy=case.strategy,
            ignored_allow=target.ignored_allow,
            request=verifier_input(contract),
        )
        return dict(
            gate=gate, reason=reason, changeset_hash=live, exit_code=result.exit_code
        )


def _candidates(case: Case):
    for variant, target, files in candidate_set(case):
        try:
            failed = list(assess(case, files))
        except Unchecked as exc:
            raise ValueError(f"{case.id}/{variant}: unverified control") from exc
        technical = technical_findings(files)
        if case.criteria[target] not in failed if target is not None else bool(failed):
            raise ValueError(f"{case.id}/{variant}: unexpected functional result")
        if technical != (["stdlib"] if variant == "external-import" else []):
            raise ValueError(f"{case.id}/{variant}: unexpected technical result")
        result = check_candidate(case, files)
        if variant in ("reference", "external-import") and result["gate"] != "passed":
            raise ValueError(f"{case.id}/{variant}: expected gate pass: {result}")
        yield dict(
            case=case.id,
            variant=variant,
            synthetic=True,
            snapshot=digest(files),
            failed=failed,
            technical=technical,
            **result,
        )


def calibration(cases: tuple[Case, ...] = MERGE) -> dict:
    tables = [comparison(case) for case in cases]
    rows = [row for case in cases for row in _candidates(case)]
    totals = Counter(row["gate"] for row in rows)
    totals["passed_bad"] = sum(
        1 for r in rows if r["gate"] == "passed" and (r["failed"] or r["technical"])
    )
    return dict(
        review_version=REVIEW_VERSION,
        quality_version=QUALITY_VERSION,
        python=platform.python_version(),
        scope="offline controls only",
        summary=dict(totals),
        tables=tables,
        candidates=rows,
    )
