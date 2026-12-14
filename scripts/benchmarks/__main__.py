"""Offline pilot tools. No launcher, provider access, apply or foreign test execution."""

import argparse
import json
import subprocess
import sys
import uuid
from pathlib import Path

from orchestrator.pipeline_state import PipelineState
from scripts.benchmarks import lite, preflight, report, snapshot, verify


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser(
        "import", help="prepare a NEW private operator directory"
    )
    prepare.add_argument("root", type=Path)
    source = prepare.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--download", action="store_true", help="fetch from Hugging Face"
    )
    source.add_argument(
        "--archive", type=Path, help="reuse pinned dataset.json and tasks.json"
    )
    export = commands.add_parser(
        "export", help="inside the isolated factory, after task completion"
    )
    export.add_argument("worktree", type=Path)
    export.add_argument("checkpoint", type=Path)
    export.add_argument("output", type=Path)
    for name in ("jobs", "validate", "smoke", "candidate", "report"):
        cmd = commands.add_parser(name)
        cmd.add_argument("root", type=Path)
        if name in ("candidate", "report"):
            cmd.add_argument("--protocol-sha256", required=True)
        if name == "candidate":
            cmd.add_argument("task_id")
    check = commands.add_parser(
        "recheck", help="compare the reconstructed patch in the isolated evaluator"
    )
    check.add_argument("worktree", type=Path)
    check.add_argument("job", type=Path)
    return cli


def _prepare(args):
    root = args.root.resolve()
    if root.is_relative_to(Path(__file__).resolve().parents[2]):
        raise ValueError("keep operator data outside the factory repository")
    if args.download:
        rows = lite.download()
        tasks = lite.download(lite.TASK_DATASET, lite.TASK_REVISION, lite.TASK_SHA)
    else:
        rows = lite.read(args.archive / "dataset.json")
        tasks = lite.read(args.archive / "tasks.json")
    suite = lite.prepare(root, rows, tasks)
    preflight.templates(root, suite)
    return dict(
        status="draft", suite_sha256=lite.digest(suite), cases=len(suite["cases"])
    )


def _export(args):
    state = PipelineState.load(args.checkpoint)
    if not state.delivered or args.output.resolve().is_relative_to(
        args.worktree.resolve()
    ):
        raise ValueError("require completion and output outside worktree")
    patch = snapshot.export(
        args.worktree, state.order["baseCommit"], state.changeset_hash
    )
    with args.output.open("xb") as fp:
        fp.write(patch.encode())
    return dict(patch_sha256=lite.sha(patch), changeset_hash=state.changeset_hash)


def execute(args):
    if args.command == "import":
        return _prepare(args)
    if args.command == "recheck":
        job = lite.read(args.job)
        return dict(
            changeset_hash=snapshot.recheck(args.worktree, job, job["protected_paths"])
        )
    if args.command == "export":
        return _export(args)
    root = args.root
    suite, rows, _ = lite.archive(root)
    settings = preflight.settings(root, suite)
    if args.command == "jobs":
        return verify.jobs(suite, settings)
    calibration = verify.calibrate(
        suite, rows, settings, lite.read(root / "controls.json")
    )
    if args.command == "validate":
        return calibration
    protocol_path = root / "protocol.json"
    if args.command == "smoke":
        config = lite.read(root / "config.json")
        plan = report.protocol(suite, calibration, config, uuid.uuid4().hex)
        lite.write(protocol_path, plan)
        return dict(
            status="planned_only",
            protocol_sha256=lite.digest(plan),
            schedule=plan["schedule"],
        )
    plan = lite.read(protocol_path)
    if lite.digest(plan) != verify.require_hash(args.protocol_sha256):
        raise ValueError("protocol digest mismatch")
    report.check_protocol(plan, suite, calibration)
    if args.command == "candidate":
        for slot in plan["schedule"]:
            if slot["task_id"] == args.task_id:
                job, _ = report.candidate(
                    root / args.task_id, plan, slot, suite, settings, rows
                )
                return job
        raise ValueError("unknown task")
    return report.evaluate(root, plan, suite, rows, settings, calibration)


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result = execute(args)
        print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
        return int(
            isinstance(result, dict)
            and (result.get("validated") is False or result.get("stop", False))
        )
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        subprocess.SubprocessError,
    ) as error:
        print(f"benchmark: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
