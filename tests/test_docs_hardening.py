"""Docs must name the hardening knobs so operators can find them."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def test_readme_mentions_review_mode_and_sandbox():
    for needle in (
        "FACTORY_REVIEW_MODE",
        "FACTORY_SANDBOX",
        "receipt",
        "THREAT-MODEL",
    ):
        assert needle in README, f"README.md must mention {needle}"


def test_readme_does_not_claim_missing_review_is_pass():
    for phrase in (
        "Schweigen gilt als Bestanden",
        "fällt der Reviewer auf Bestanden zurück",
        "fehlender API-Key gelten als Bestanden",
    ):
        assert phrase not in README, f"README.md must not claim fail-open review: {phrase}"
