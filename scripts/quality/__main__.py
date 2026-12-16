"""Prepare inputs or assess trusted finished snapshots, without invoking the factory."""

import argparse
import hashlib
import json
from pathlib import Path

from orchestrator.acceptance import unique_fields
from scripts.quality.catalog import CASES
from scripts.quality.checks import Unchecked
from scripts.quality.report import compare, controls, prepare
from scripts.quality.review_bundle import freeze, verify
from scripts.quality.review_experiment import optimistic, schedule, score
from scripts.quality.review_gate import calibration


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    export = sub.add_parser(
        "prepare", help="write new input trees for the existing CLI"
    )
    export.add_argument("directory", type=Path)
    export.add_argument(
        "--protocol", type=Path, help="local settings for an offline paired schedule"
    )
    sub.add_parser(
        "review-controls", help="run offline merge fixtures through the gate"
    )
    for action, help_text in (
        ("review-freeze", "repeat all trusted QS controls and freeze an offline bundle"),
        ("review-verify", "verify an offline bundle without running any code from it"),
    ):
        command = sub.add_parser(action, help=help_text)
        command.add_argument("directory", type=Path)
    trial = sub.add_parser(
        "review-trial", help="compare all-pass doubles on a pinned control report"
    )
    trial.add_argument("controls", type=Path)
    trial.add_argument(
        "--sha256", required=True, help="expected SHA-256 of the control report"
    )
    trial.add_argument(
        "--plan", type=Path, help="write operator-only schedule and answer key"
    )
    calibrate = sub.add_parser(
        "controls", help="calibrate with known good and bad results"
    )
    for command in (calibrate, export):
        command.add_argument(
            "--full", action="store_true", help="30 cases instead of the pilot"
        )
    evaluate = sub.add_parser("compare", help="execute tests on trusted snapshots only")
    evaluate.add_argument("snapshots", type=Path)
    evaluate.add_argument(
        "--protocol", type=Path, help="check the complete prepared protocol.json"
    )
    args = parser.parse_args(argv)
    try:
        protocol = None
        if getattr(args, "protocol", None):
            protocol = json.loads(args.protocol.read_text(encoding="utf-8"))
            if not isinstance(protocol, dict):
                raise ValueError("protocol must be a JSON object")
        if args.action == "review-freeze":
            report = freeze(args.directory)
        elif args.action == "review-verify":
            report = verify(args.directory)
        elif args.action == "review-controls":
            report = calibration()
        elif args.action == "review-trial":
            raw = args.controls.read_bytes()
            if hashlib.sha256(raw).hexdigest() != args.sha256:
                raise ValueError("review control checksum mismatch")
            try:
                plan = schedule(json.loads(raw, object_pairs_hook=unique_fields))
                report = score(plan, optimistic(plan))
            except (KeyError, TypeError, Unchecked) as exc:
                raise ValueError(
                    f"invalid or unchecked review controls: {exc}"
                ) from exc
            if args.plan:
                with args.plan.open("x", encoding="utf-8") as out:
                    json.dump(plan, out, sort_keys=True, indent=2)
        elif args.action == "compare":
            report = compare(
                json.loads(args.snapshots.read_text(encoding="utf-8")),
                protocol=protocol,
            )
        else:
            cases = CASES if args.full else CASES[:10]
            if args.action == "prepare":
                prepare(args.directory, cases, protocol=protocol)
                return
            report = controls(cases)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False))


if __name__ == "__main__":
    main()
