"""Prepare inputs or assess trusted finished snapshots, without invoking the factory."""

import argparse
import json
from pathlib import Path

from scripts.quality.catalog import CASES
from scripts.quality.report import compare, controls, prepare


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    export = sub.add_parser("prepare", help="write new input trees for the existing CLI")
    export.add_argument("directory", type=Path)
    export.add_argument(
        "--protocol", type=Path, help="local settings for an offline paired schedule"
    )
    calibrate = sub.add_parser("controls", help="calibrate with known good and bad results")
    for command in (calibrate, export):
        command.add_argument("--full", action="store_true", help="30 cases instead of the pilot")
    evaluate = sub.add_parser("compare", help="execute tests on trusted snapshots only")
    evaluate.add_argument("snapshots", type=Path)
    evaluate.add_argument("--protocol", type=Path, help="check the complete prepared protocol.json")
    args = parser.parse_args(argv)
    try:
        protocol = None
        if getattr(args, "protocol", None):
            protocol = json.loads(args.protocol.read_text(encoding="utf-8"))
            if not isinstance(protocol, dict):
                raise ValueError("protocol must be a JSON object")
        if args.action == "compare":
            report = compare(
                json.loads(args.snapshots.read_text(encoding="utf-8")), protocol=protocol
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
