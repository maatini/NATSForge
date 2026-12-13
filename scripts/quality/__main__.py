"""Prepare inputs or assess trusted finished snapshots, without invoking the factory."""

import argparse
import json
from pathlib import Path

from scripts.quality.catalog import CASES
from scripts.quality.report import compare, control, prepare


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    export = sub.add_parser("prepare", help="write new input trees for the existing CLI")
    export.add_argument("directory", type=Path)
    controls = sub.add_parser("controls", help="calibrate with known good and bad results")
    for command in (controls, export):
        command.add_argument("--full", action="store_true", help="30 cases instead of the pilot")
    evaluate = sub.add_parser("compare", help="execute tests on trusted snapshots only")
    evaluate.add_argument("snapshots", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "compare":
            report = compare(json.loads(args.snapshots.read_text(encoding="utf-8")))
        else:
            cases = CASES if args.full else CASES[:10]
            if args.action == "prepare":
                prepare(args.directory, cases)
                return
            report = compare([control(c, good) for c in cases for good in (True, False)])
            report["limits"].insert(0, "Synthetic controls only. All pipeline outcomes are simulated.")
            if any(bool(row["failed_criteria"]) != (row["profile"] == "negative")
                   for row in report["runs"]):
                parser.error("control result differs from the expected verdict")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False))


if __name__ == "__main__":
    main()
