"""Live v4 runs. Preview unless explicitly authorized; no automatic retries."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from scripts.benchmarks.lite import read, write
from scripts.live import plan, runner


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=[*plan.SUITES, "report"])
    parser.add_argument("--config", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--confirm-limit-usd", type=float)
    parser.add_argument("--provider-cap-confirmed", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.suite == "report":
            if not args.output or args.execute:
                raise ValueError("report needs --output, never --execute")
            data = runner.report(args.output)
        elif not args.execute:
            if not 1 <= args.repeats <= 10:
                raise ValueError("expected 1..10 repeats")
            cases = plan.SUITES[args.suite]
            profiles = 2 if args.suite == "compare" else 1
            data = dict(
                mode="preview",
                suite=args.suite,
                cases=[c.id for c in cases],
                starts=len(cases) * args.repeats * profiles,
                profiles=profiles,
            )
            if args.config:
                cfg = read(args.config)
                plan.validate(cfg, profiles)
                data.update(limit_usd=cfg["limit_usd"])
        else:
            if not args.config or not args.output or not args.provider_cap_confirmed:
                raise ValueError(
                    "require --config, fresh --output and --provider-cap-confirmed"
                )
            cfg = read(args.config)
            plan.validate(cfg, 2 if args.suite == "compare" else 1)
            if args.confirm_limit_usd != cfg["limit_usd"]:
                raise ValueError("confirm exact --confirm-limit-usd")
            token = os.environ.get("LIVE_GATEWAY_TOKEN", "")
            if not token.strip() or token in json.dumps(cfg):
                raise ValueError(
                    "need dedicated LIVE_GATEWAY_TOKEN outside configuration"
                )
            if args.output.resolve().is_relative_to(
                Path(__file__).resolve().parents[2]
            ):
                raise ValueError("use a private directory outside the checkout")
            runner.run(args.suite, cfg, args.output, args.repeats, token)
            data = runner.report(args.output)
            write(args.output / "report.json", data)
        print(json.dumps(data, indent=2, sort_keys=True, allow_nan=False))
        if data.get("stop") or (
            "total" in data and data["total"]["end_to_end"][0] != data["total"]["runs"]
        ):
            return 1
        return 0
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OSError,
        subprocess.SubprocessError,
    ) as error:
        print(f"live suite: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
