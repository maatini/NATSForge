"""Full stage output as a hashed sidecar artifact.

``factory.output.published`` stays small: it carries the artifact path,
the character count and the SHA-256 of the *complete* text. The text
itself lives next to the plan in the task sidecar, inside the configured
worktree root. Oversized output is cut at the tail, and the event says so;
truncation is never silent.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from pathlib import Path
from typing import Any

MAX_OUTPUT_BYTES = 1_000_000

def _safe_part(value: str) -> str:
    part = re.sub(r"[^a-z0-9_-]+", "-", str(value or "").lower()).strip("-")
    return part[:48] or "output"


def write_output(output_dir: Path | str, role: str, kind: str, text: str) -> dict[str, Any]:
    """Write ``text`` below ``output_dir`` and return its evidence fields."""
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    full = text or ""
    raw = full.encode("utf-8", errors="replace")
    captured = raw
    truncated = len(raw) > MAX_OUTPUT_BYTES
    if truncated:
        captured = raw[-MAX_OUTPUT_BYTES:]
        # Keep the tail readable even when the cut lands mid-character.
        head = "… output truncated by the factory, showing the last {} bytes …\n".format(
            len(captured)
        )
        captured = head.encode("utf-8") + captured
    name = f"{_safe_part(role)}-{_safe_part(kind)}-{uuid.uuid4().hex[:12]}.log"
    path = directory / name
    path.write_bytes(captured)
    return {
        "path": str(path),
        "chars": len(full),
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "truncated": truncated,
        "capturedChars": len(captured.decode("utf-8", errors="replace")),
    }
