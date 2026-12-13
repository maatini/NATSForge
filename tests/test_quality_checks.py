"""Controls for the offline acceptance catalog, independent of the factory gate."""

from collections import Counter

import pytest

from scripts.quality.catalog import CASES
from scripts.quality.checks import _run, assess, reference


def test_versioned_pilot_and_full_catalog_are_balanced():
    strategies = ("implement", "test-only", "refactor", "docs", "research-only")
    assert len({c.id for c in CASES}) == len(CASES) == 30
    for batch, count in ((CASES[:10], 2), (CASES, 6)):
        assert Counter(c.strategy for c in batch) == dict.fromkeys(strategies, count)
    for case in CASES:
        assert case.id.endswith("-v1")
        assert case.ticket and case.baseline and case.criteria


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_controls_distinguish_accepted_and_defective_results(case):
    original = case.baseline.copy()
    assert assess(case, reference(case, good=True)) == ()
    for candidate in (reference(case, good=False), {}, original):
        failed = assess(case, candidate)
        assert failed and set(failed) <= set(case.criteria)
    assert original == case.baseline


def test_search_rejects_case_sensitive_result_even_with_passing_agent_test():
    case = CASES[0]
    assert case.id == "search-v1"
    files = {
        "solution.py": "def search(items, query):\n    return [s for s in items if query in s]\n",
        "tests/test_solution.py": (
            "import unittest\nfrom solution import search\n"
            "class Example(unittest.TestCase):\n"
            "    def test_exact(self):\n        self.assertEqual(search(['Abc'], 'Abc'), ['Abc'])\n"
        ),
    }
    assert _run(files["solution.py"], tests=files["tests/test_solution.py"]) == 0
    assert case.criteria[0] in assess(case, files)


def test_probe_stages_only_the_solution_without_inheriting_the_operator_environment(
    tmp_path, monkeypatch
):
    case = CASES[0]
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("QUALITY_SENTINEL", "present")
    files = reference(case, good=True)
    files["solution.py"] = (
        "import os\n"
        "assert 'QUALITY_SENTINEL' not in os.environ\n"
        "assert os.listdir('.') == ['solution.py']\n"
        "open('generated.txt', 'w').close()\n"
    ) + files["solution.py"]
    assert assess(case, files) == ()
    assert not list(tmp_path.iterdir())
    for code in (0, 1, 40):
        assert assess(case, {"solution.py": f"raise SystemExit({code})"})


def test_test_only_requires_both_mutants_and_a_valid_test_suite():
    case = CASES[1]
    files = reference(case, good=False)
    assert assess(case, files) == (case.criteria[3],)
    for source in ("", "syntax error", "raise SystemExit(0)", "import unittest"):
        files["tests/test_solution.py"] = source
        assert case.criteria[1] in assess(case, files)
    files = reference(case, good=True)
    files["solution.py"] += "# Changed\n"
    assert assess(case, files) == (case.criteria[0],)


def test_docs_must_preserve_source_and_identify_exact_option_default():
    case = CASES[3]
    files = reference(case, good=True)
    files["README.md"] += "default 200\n"
    assert assess(case, files) == (case.criteria[1],)
    files = reference(case, good=True)
    files["export.py"] += "# extra\n"
    assert assess(case, files) == (case.criteria[0],)


def test_research_checks_measurements_decision_threshold_and_rollback_separately():
    case = CASES[4]
    for index, (path, old, new) in enumerate(
        (
            ("research.md", "memory = 41", "memory = 42"),
            ("plan.md", "Select memory", "Select memory\nSelect disk"),
            ("plan.md", "<= 50", "<= 51"),
            ("plan.md", "> 50", "> 51"),
            ("plan.md", "## Architecture", "## Missing"),
            ("results.csv", "memory,41", "memory,42"),
        )
    ):
        files = reference(case, good=True)
        files[path] = files[path].replace(old, new)
        assert assess(case, files) == (case.criteria[index],)
