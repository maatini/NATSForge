"""Read official test output in a separately provisioned, trusted SWE-bench environment.

Does not import or execute the submission. Never install a harness from a target repo.
"""

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

from scripts.benchmarks import lite


def observation(job, meta, patch, log, statuses):
    fields = ["instance_id", "image_sha256", "base_commit"]
    if job["kind"] == "candidate":
        fields += ["changeset_hash"]
    if any(job[key] != meta[key] for key in fields) or job["patch_sha256"] != lite.sha(
        patch
    ):
        raise ValueError("wrong artifact or environment")
    return dict(
        binding=job,
        run_id=meta["run_id"],
        status=meta["status"],
        log_sha256=hashlib.sha256(log.read_bytes()).hexdigest(),
        tests=[[key, value] for key, value in sorted(statuses.items())],
    )


def parse(task, log):
    # These imports belong to the external evaluator only, not the factory venv.
    from swebench.harness import grading
    from swebench.harness.utils import make_test_spec

    checkout = Path(grading.__file__).resolve().parents[2]
    revision = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=checkout, text=True
    )
    if revision.strip() != lite.HARNESS or subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=no"], cwd=checkout
    ):
        raise ValueError("use a clean checkout of the pinned harness")
    statuses, ok = grading.get_logs_eval(make_test_spec(task), str(log))
    if not ok:
        return {}
    return statuses


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    root = args.run
    suite, _, tasks = lite.archive(args.archive)
    job = lite.read(root / "job.json")
    if (
        job["suite_sha256"] != lite.digest(suite)
        or job["harness_commit"] != lite.HARNESS
    ):
        raise ValueError("wrong suite or harness")
    log = root / "test_output.txt"
    meta = lite.read(root / "metadata.json")
    patch = (root / "patch.diff").read_bytes().decode("utf-8")
    statuses = (
        parse(tasks[job["instance_id"]], log) if meta["status"] == "completed" else {}
    )
    print(json.dumps(observation(job, meta, patch, log, statuses), sort_keys=True))


if __name__ == "__main__":
    main()
