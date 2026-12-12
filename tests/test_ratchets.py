"""Keep the local quality check in sync with CI after module splits."""

import json

from scripts import check_ratchets as checks


def test_nested_modules_are_checked(tmp_path, monkeypatch):
    monkeypatch.setattr(checks, "ROOT", tmp_path)
    router = tmp_path / "monitor/routes/new.py"
    router.parent.mkdir(parents=True)
    router.write_text("def large():\n" + "    pass\n" * checks.FUNCTION_LINE_BUDGET)
    assert any("monitor/routes/new.py" in error for error in checks.check_sources())


def test_missing_coverage_modules_are_errors(tmp_path):
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"files": {}}))
    errors = checks.check_coverage(report)
    for module in ("orchestrator/stages_plan.py", "orchestrator/apply.py"):
        assert any(module in error for error in errors)
