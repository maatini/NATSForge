"""Independent, fail-closed grading of evidence from the isolated evaluator."""

import re
from collections import Counter

from scripts.benchmarks import lite


def require_hash(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{64}", value):
        raise ValueError("expected SHA-256")
    return value


def binding(suite, settings, case, kind, patch):
    key = case["instance_id"]
    return dict(
        suite_sha256=lite.digest(suite),
        settings_sha256=lite.digest(settings),
        harness_commit=suite["harness_commit"],
        image_sha256=require_hash(settings["images"][key]),
        instance_id=key,
        base_commit=case["base_commit"],
        test_patch_sha256=case["test_patch_sha256"],
        patch_sha256=require_hash(patch),
        kind=kind,
    )


def jobs(suite, settings):
    keys = {c["instance_id"] for c in suite["cases"]}
    if set(settings["images"]) != keys:
        raise ValueError("need one frozen image per instance")
    require_hash(settings["isolation_report_sha256"])
    regression = settings["regression"]
    if regression["instance_id"] not in keys or not regression["failures"]:
        raise ValueError("missing regression control")
    result = []
    for case in suite["cases"]:
        patches = {"empty": lite.sha(""), "reference": case["reference_sha256"]}
        if case["instance_id"] == regression["instance_id"]:
            if regression["patch_sha256"] in patches.values():
                raise ValueError("regression needs a distinct control patch")
            patches["regression"] = regression["patch_sha256"]
        for kind, patch in patches.items():
            result.extend([binding(suite, settings, case, kind, patch)] * 2)
    return result


def run_ids(runs):
    ids = [r["run_id"] for r in runs]
    if not all(isinstance(s, str) and s.strip() for s in ids) or len(set(ids)) != len(
        ids
    ):
        raise ValueError("missing or duplicate run ID")
    return ids


def _status(expected, job, run):
    if run["binding"] != job:
        raise ValueError("wrong binding")
    if run["status"] != "completed":
        raise ValueError(f"incomplete run: {run['status']}")
    require_hash(run["log_sha256"])
    raw = run["tests"]
    if not isinstance(raw, list) or not all(
        isinstance(pair, list) and len(pair) == 2 for pair in raw
    ):
        raise ValueError("malformed results")
    statuses = dict(raw)
    if len(statuses) != len(raw) or set(statuses) != expected:
        raise ValueError("missing, duplicate or unexpected test ID")
    if set(statuses.values()) - {"FAILED", "PASSED"}:
        raise ValueError("not all tests have a binary result")
    return statuses


def judge(row, job, runs):
    """Never infer failure from absence, or success from an empty collection."""
    try:
        fail, keep = lite.tests(row)
        if len(runs) != 2:
            raise ValueError("two independent runs required")
        run_ids(runs)
        first, second = [_status(set(fail + keep), job, run) for run in runs]
        if first != second:
            raise ValueError("unstable results")
    except (ValueError, KeyError, TypeError) as error:
        return dict(
            result="unchecked", reason=str(error), regressions=None, failures=None
        )
    failures = [test for test in fail if first[test] == "FAILED"]
    regressions = [test for test in keep if first[test] == "FAILED"]
    return dict(
        result="failed" if failures or regressions else "passed",
        failures=failures,
        regressions=regressions,
    )


def calibrate(suite, rows, settings, observations):
    plan = jobs(suite, settings)
    run_ids(observations)
    if Counter(lite.digest(job) for job in plan) != Counter(
        lite.digest(run["binding"]) for run in observations
    ):
        raise ValueError("incomplete or foreign calibration")
    results = []
    for job in plan[::2]:
        key, kind = job["instance_id"], job["kind"]
        source = rows[key]
        case = next(c for c in suite["cases"] if c["instance_id"] == key)
        if lite.digest(source) != case["row_sha256"]:
            raise ValueError("wrong case data")
        fail, keep = lite.tests(source)
        result = judge(source, job, [r for r in observations if r["binding"] == job])
        expected = (
            sorted(settings["regression"]["failures"]) if kind == "regression" else []
        )
        valid = (
            result["failures"] == (fail if kind == "empty" else [])
            and result["regressions"] == expected
            and set(expected) <= set(keep)
        )
        results.append(dict(instance_id=key, kind=kind, valid=valid, **result))
    return dict(
        validated=all(r["valid"] for r in results),
        checks=len(observations),
        controls_sha256=lite.digest(sorted(observations, key=lambda r: r["run_id"])),
        suite_sha256=lite.digest(suite),
        settings_sha256=lite.digest(settings),
        results=results,
    )
