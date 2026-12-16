"""Freeze repeatable trusted QS controls; never launch models or authorize release."""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
from pathlib import Path

from orchestrator.acceptance import unique_fields
from scripts.quality.catalog import CASES, QUALITY_VERSION
from scripts.quality.report import controls
from scripts.quality.review_cases import REVIEW_VERSION
from scripts.quality.review_experiment import optimistic, schedule, score
from scripts.quality.review_gate import calibration

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ("pilot.json", "full.json", "gate.json", "operator.json", "trial.json")
BLOCKERS = (
    "QS-0: two independent humans must resolve disputed expected verdicts",
    "QS-1: the operator must confirm proposed contracts as new task inputs",
    "QS-0/3: reserve unseen task families outside all reviewer contexts",
    "QS-2: demonstrate isolated execution and trustworthy evidence provenance",
    "QS-3: approve thresholds, pinned model, effort, pricing and provider cost cap",
    "QS-3: run and assess a real paired comparison; doubles prove no model benefit",
    "QS-4: select a variant based on the comparison before production integration",
    "QS-4: require replay/resume/apply checks and a separate activation GO",
)


def encoded(value: dict) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False,
                       allow_nan=False) + "\n").encode("utf-8")


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def source_identity() -> dict:
    """Record actual source bytes, including dirty/new modules, without reading secrets."""
    commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    paths = {ROOT / name for name in ("requirements.txt", "pyproject.toml", "mise.toml")}
    for directory in ("agents", "events", "orchestrator", "scripts/quality"):
        paths.update((ROOT / directory).rglob("*.py"))
    files = {path.relative_to(ROOT).as_posix(): sha256(path.read_bytes())
             for path in sorted(paths)}
    return {
        "commit": commit,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "quality_version": QUALITY_VERSION,
        "review_version": REVIEW_VERSION,
        "files": files,
    }


def generate() -> dict[str, dict]:
    """Only built-in trusted fixtures; no caller-supplied code or commands."""
    pilot = controls(CASES[:10])
    full = controls(CASES)
    gate = calibration()
    plan = schedule(gate)
    return dict(zip(REPORTS, (pilot, full, gate, plan, score(plan, optimistic(plan))),
                    strict=True))


def freeze(root: Path) -> dict:
    """Keep failed runs for diagnosis, but publish a manifest only after both agree."""
    root.mkdir(parents=True, exist_ok=False)
    before = source_identity()
    hashes = []
    for name in ("first", "repeat"):
        directory = root / name
        directory.mkdir()
        reports = generate()
        if set(reports) != set(REPORTS):
            raise ValueError("incomplete calibration reports")
        current = {}
        for report in REPORTS:
            raw = encoded(reports[report])
            with (directory / report).open("xb") as output:
                output.write(raw)
            current[report] = sha256(raw)
        hashes.append(current)
    if before != source_identity():
        raise ValueError("source changed during calibration; start a new bundle")
    if hashes[0] != hashes[1]:
        changed = [name for name in REPORTS if hashes[0][name] != hashes[1][name]]
        raise ValueError(f"controls not reproducible: {', '.join(changed)}")
    manifest = dict(
        version=1,
        scope="offline calibration only",
        source=before,
        reports=hashes[0],
        production_ready=False,
        blockers=list(BLOCKERS),
    )
    with (root / "manifest.json").open("xb") as output:
        output.write(encoded(manifest))
    return manifest


def verify(root: Path) -> dict:
    """Verify fixed bundle paths. Integrity is not authentication or approval."""
    manifest = json.loads((root / "manifest.json").read_bytes(), object_pairs_hook=unique_fields)
    if (
        not isinstance(manifest, dict)
        or set(manifest) != {
            "version", "scope", "source", "reports", "production_ready", "blockers"
        }
        or type(manifest["version"]) is not int or manifest["version"] != 1
        or manifest["scope"] != "offline calibration only"
        or manifest["production_ready"] is not False
        or manifest["blockers"] != list(BLOCKERS)
        or not isinstance(manifest["source"], dict)
        or not isinstance(manifest["reports"], dict)
        or set(manifest["reports"]) != set(REPORTS)
    ):
        raise ValueError("invalid offline manifest")
    for name in REPORTS:
        expected = manifest["reports"][name]
        for copy in ("first", "repeat"):
            path = root / copy / name
            if path.is_symlink() or path.parent.is_symlink():
                raise ValueError("bundle reports must not be symlinks")
            if sha256(path.read_bytes()) != expected:
                raise ValueError(f"bundle checksum mismatch: {copy}/{name}")
    return manifest
