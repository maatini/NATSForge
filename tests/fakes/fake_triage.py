"""LLM-free triage agent used by pipeline tests.

Writes triage.json outside the worktree and publishes
factory.triage.assessed. NATS remains the only evidence log.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from events.schema import SUBJECTS, make_event
from orchestrator.nats_client import connect_js, publish_event


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--ticket", required=True)
    parser.add_argument("--nats-url", required=True)
    parser.add_argument("--max-turns", type=int, default=12)
    parser.add_argument("--output", required=True)
    parser.add_argument("--effort", default=None)
    parser.add_argument("--triage-retries", type=int, default=1)
    parser.add_argument("--has-write-roots", action="store_true", default=True)
    return parser.parse_args(argv)


def _needs_research() -> bool:
    return os.environ.get("FAKE_TRIAGE_NEEDS_RESEARCH", "0") in {"1", "true", "True"}


def build_classification() -> dict[str, Any]:
    reason_code = os.environ.get("FAKE_TRIAGE_REASON_CODE", "")
    classification: dict[str, Any] = {
        "workIntent": os.environ.get("FAKE_TRIAGE_WORK_INTENT", "implement"),
        "artifactType": os.environ.get(
            "FAKE_TRIAGE_ARTIFACT_TYPE", "existing-change"
        ),
        "scope": os.environ.get("FAKE_TRIAGE_SCOPE", "small"),
        "risk": os.environ.get("FAKE_TRIAGE_RISK", "low"),
        "confidence": os.environ.get("FAKE_TRIAGE_CONFIDENCE", "high"),
        "needsResearch": _needs_research(),
        "researchReason": os.environ.get("FAKE_TRIAGE_RESEARCH_REASON", ""),
        "rationale": os.environ.get(
            "FAKE_TRIAGE_RATIONALE",
            "Small, well-scoped change to the existing tree.",
        ),
        "architecture": {
            "shape": os.environ.get("FAKE_TRIAGE_ARCH_SHAPE", "existing-tree"),
            "layout": os.environ.get(
                "FAKE_TRIAGE_ARCH_LAYOUT", "existing-tree"
            ),
            "organization": os.environ.get("FAKE_TRIAGE_ARCH_ORG", "none"),
            "alternatives": [],
            "rationale": "Keep the current module layout.",
        },
    }
    if reason_code:
        classification["reasonCode"] = reason_code
    return classification


async def _publish_assessed(js, task_id: str, payload: dict[str, Any]) -> None:
    """Publish factory.triage.assessed when the schema knows the type."""
    try:
        event = make_event(task_id, "triage", "factory.triage.assessed", payload)
    except ValueError:
        return
    await publish_event(js, event)


async def run(args: argparse.Namespace) -> int:
    nc, js = await connect_js(args.nats_url)
    task_id = args.task_id
    output = Path(args.output)
    try:
        await publish_event(
            js,
            make_event(
                task_id,
                "triage",
                SUBJECTS["factory.agent.started"],
                {"role": "triage", "pid": os.getpid()},
            ),
        )
        classification = build_classification()
        body = json.dumps(classification, indent=2, ensure_ascii=False) + "\n"
        encoded = body.encode("utf-8")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(encoded)
        arch = classification.get("architecture")
        arch = arch if isinstance(arch, dict) else {}
        await _publish_assessed(
            js,
            task_id,
            {
                "workIntent": classification.get("workIntent"),
                "artifactType": classification.get("artifactType"),
                "scope": classification.get("scope"),
                "risk": classification.get("risk"),
                "confidence": classification.get("confidence"),
                "needsResearch": classification.get("needsResearch"),
                "architectureShape": arch.get("shape"),
                "architectureLayout": arch.get("layout"),
                "path": str(output),
                "sha256": hashlib.sha256(encoded).hexdigest(),
                "chars": len(body),
            },
        )
        await publish_event(
            js,
            make_event(
                task_id,
                "triage",
                SUBJECTS["factory.agent.finished"],
                {"role": "triage", "status": "ok"},
            ),
        )
        print("fake triage: classification published", flush=True)
        return 0
    except Exception as exc:
        await publish_event(
            js,
            make_event(
                task_id,
                "triage",
                SUBJECTS["factory.agent.finished"],
                {"role": "triage", "status": "error", "error": str(exc)},
            ),
        )
        raise
    finally:
        await nc.close()


def main() -> None:
    raise SystemExit(asyncio.run(run(parse_args())))


if __name__ == "__main__":
    main()
