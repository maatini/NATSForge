"""Reproducible QS evidence stays offline and never authorizes production."""

import copy
import hashlib
import json
from pathlib import Path

import pytest

from scripts.quality import review_bundle as bundle


@pytest.fixture
def generators(monkeypatch):
    calls = []

    def generate():
        calls.append(True)
        return {name: {"fixture": name} for name in bundle.REPORTS}

    monkeypatch.setattr(bundle, "generate", generate)
    monkeypatch.setattr(bundle, "source_identity", lambda: {"commit": "a" * 40})
    return calls


def test_freeze_runs_twice_and_pins_every_byte(tmp_path, generators):
    root = tmp_path / "bundle"
    manifest = bundle.freeze(root)
    assert len(generators) == 2
    assert manifest["scope"] == "offline calibration only"
    assert manifest["production_ready"] is False
    assert manifest["blockers"]
    for name in bundle.REPORTS:
        left = (root / "first" / name).read_bytes()
        assert left == (root / "repeat" / name).read_bytes()
        assert manifest["reports"][name] == hashlib.sha256(left).hexdigest()
    assert bundle.verify(root) == manifest
    assert json.loads((root / "manifest.json").read_text()) == manifest


def test_freeze_refuses_overwrite(tmp_path, generators):
    with pytest.raises(FileExistsError):
        bundle.freeze(tmp_path)
    assert not generators


def test_mismatch_keeps_diagnostics_without_completion_manifest(tmp_path, monkeypatch):
    count = 0

    def generate():
        nonlocal count
        count += 1
        return {name: {"run": count} for name in bundle.REPORTS}

    monkeypatch.setattr(bundle, "generate", generate)
    monkeypatch.setattr(bundle, "source_identity", lambda: {})
    root = tmp_path / "bundle"
    with pytest.raises(ValueError, match="not reproducible"):
        bundle.freeze(root)
    assert (root / "repeat" / bundle.REPORTS[0]).exists()
    assert not (root / "manifest.json").exists()


def test_source_drift_blocks_completion(tmp_path, generators, monkeypatch):
    identities = iter([{"commit": "before"}, {"commit": "after"}])
    monkeypatch.setattr(bundle, "source_identity", lambda: next(identities))
    with pytest.raises(ValueError, match="source changed"):
        bundle.freeze(tmp_path / "bundle")
    assert not (tmp_path / "bundle" / "manifest.json").exists()


@pytest.mark.parametrize("copy_name", ["first", "repeat"])
def test_verify_detects_tampering(tmp_path, generators, copy_name):
    root = tmp_path / "bundle"
    bundle.freeze(root)
    (root / copy_name / bundle.REPORTS[0]).write_text("{}")
    with pytest.raises(ValueError, match="checksum"):
        bundle.verify(root)


@pytest.mark.parametrize("change", ["approval", "path", "missing", "duplicate", "version"])
def test_manifest_is_closed_and_cannot_claim_approval(tmp_path, generators, change):
    root = tmp_path / "bundle"
    manifest = copy.deepcopy(bundle.freeze(root))
    if change == "approval":
        manifest["production_ready"] = True
    elif change == "path":
        manifest["reports"]["../../outside"] = "0" * 64
    elif change == "missing":
        manifest["reports"].pop(bundle.REPORTS[0])
    elif change == "version":
        manifest["version"] = -1
    raw = json.dumps(manifest)
    if change == "duplicate":
        raw = raw[:-1] + ', "version": 1}'
    (root / "manifest.json").write_text(raw)
    with pytest.raises(ValueError):
        bundle.verify(root)


def test_failed_generation_never_leaves_a_manifest(tmp_path, generators, monkeypatch):
    def fail():
        raise ValueError("inconclusive controls")

    monkeypatch.setattr(bundle, "generate", fail)
    with pytest.raises(ValueError, match="inconclusive"):
        bundle.freeze(tmp_path / "bundle")
    assert not (tmp_path / "bundle" / "manifest.json").exists()


def test_source_identity_records_dirty_inputs_not_credentials():
    identity = bundle.source_identity()
    assert len(identity["commit"]) == 40
    assert "requirements.txt" in identity["files"]
    assert "scripts/quality/review_bundle.py" in identity["files"]
    assert all(len(value) == 64 for value in identity["files"].values())
    assert not any(Path(path).name == ".env" for path in identity["files"])


def test_cli_freeze_and_verify(tmp_path, generators, capsys):
    from scripts.quality.__main__ import main

    root = tmp_path / "bundle"
    main(["review-freeze", str(root)])
    frozen = json.loads(capsys.readouterr().out)
    main(["review-verify", str(root)])
    assert json.loads(capsys.readouterr().out) == frozen
    main_args = ["review-freeze", str(root)]
    with pytest.raises(SystemExit) as exc:
        main(main_args)
    assert exc.value.code == 2
    (root / "manifest.json").unlink()
    with pytest.raises(SystemExit) as exc:
        main(["review-verify", str(root)])
    assert exc.value.code == 2


def test_symlink_report_is_not_validated(tmp_path, generators):
    root = tmp_path / "bundle"
    bundle.freeze(root)
    path = root / "repeat" / bundle.REPORTS[0]
    path.unlink()
    path.symlink_to(root / "first" / bundle.REPORTS[0])
    with pytest.raises(ValueError, match="symlinks"):
        bundle.verify(root)


def test_incomplete_report_set_cannot_complete(tmp_path, generators, monkeypatch):
    monkeypatch.setattr(bundle, "generate", lambda: {})
    with pytest.raises(ValueError, match="incomplete"):
        bundle.freeze(tmp_path / "bundle")
    assert not (tmp_path / "bundle" / "manifest.json").exists()


def test_generate_uses_full_pilot_gate_and_double_score(monkeypatch):
    calls = []

    def controls(cases):
        calls.append(len(cases))
        return {"cases": len(cases)}

    monkeypatch.setattr(bundle, "controls", controls)
    monkeypatch.setattr(bundle, "calibration", lambda: {"gate": True})
    monkeypatch.setattr(bundle, "schedule", lambda gate: {"plan": gate})
    monkeypatch.setattr(bundle, "optimistic", lambda plan: [plan])
    monkeypatch.setattr(bundle, "score", lambda plan, rows: {"rows": rows})
    result = bundle.generate()
    assert calls == [10, 30]
    assert set(result) == set(bundle.REPORTS)
    assert result["operator.json"] == {"plan": {"gate": True}}
    assert result["trial.json"] == {"rows": [{"plan": {"gate": True}}]}
