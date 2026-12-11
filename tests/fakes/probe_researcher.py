"""Thin shim: the pipeline calls one script per role (see _command)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fake_turns_probe import main  # noqa: E402

if __name__ == "__main__":
    sys.argv += ["--probe-role", "researcher"]
    main()
