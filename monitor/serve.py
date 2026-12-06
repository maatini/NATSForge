"""Start the localhost monitor UI on every platform.

`mise run ui` calls this module instead of a shell command with
POSIX-only `${VAR:-default}` expansion, so Linux, macOS, and Windows use
the same entry point.
"""

from __future__ import annotations

import os

import uvicorn


def main() -> None:
    uvicorn.run(
        "monitor.app:app",
        host="127.0.0.1",
        port=int(os.environ.get("MONITOR_PORT", "8765")),
    )


if __name__ == "__main__":
    main()
