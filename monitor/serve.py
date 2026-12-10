"""Start the localhost monitor UI on every platform.

`mise run ui` calls this module instead of a shell command with
POSIX-only `${VAR:-default}` expansion, so Linux, macOS, and Windows use
the same entry point.
"""

from __future__ import annotations

import argparse
import os

import uvicorn


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the localhost monitor UI")
    parser.add_argument(
        "--queue",
        action="store_true",
        help="Publish commands only; a separate orchestrator.worker runs them",
    )
    return parser.parse_args(argv)


def main() -> None:
    args = parse_args()
    if args.queue:
        os.environ["FACTORY_RUN_LAUNCHER"] = "queue"
    uvicorn.run(
        "monitor.app:app",
        host="127.0.0.1",
        port=int(os.environ.get("MONITOR_PORT", "8765")),
    )


if __name__ == "__main__":
    main()
