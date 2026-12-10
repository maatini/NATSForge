"""Make the project root importable regardless of where pytest is invoked.

A factory worktree lives inside a larger repository, so pytest may discover a
``pytest.ini`` outside the target project.  Adding the project root to
``sys.path`` here keeps the tests independent of that configuration.
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
