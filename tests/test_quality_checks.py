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
        assert case.id.endswith("-v4")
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
    assert case.id == "search-v4"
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
        "assert set(os.listdir('.')) <= {'solution.py', 'tests'}\n"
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


def test_search_v1_asymmetric_casefold_and_missing_tests_are_independent():
    case = CASES[0]
    files = reference(case, good=True)
    files["solution.py"] = files["solution.py"].replace("query.casefold()", "query.lower()")
    assert assess(case, files) == (case.criteria[0], case.criteria[3])
    files = reference(case, good=True)
    del files["tests/test_solution.py"]
    assert assess(case, files) == case.criteria[3:5]


def test_search_alternative_solution_and_pytest_tests_must_detect_a_real_defect():
    case = CASES[0]
    files = {
        "solution.py": (
            "def search(items, query):\n"
            "    needle = str.casefold(query)\n"
            "    return list(filter(lambda s: needle in s.casefold(), items))\n"
        ),
        "tests/test_search.py": (
            "from solution import search\n"
            "def test_exact():\n    assert search(['Paris'], 'Paris') == ['Paris']\n"
        ),
    }
    assert assess(case, files) == (case.criteria[4],)
    files["tests/test_search.py"] += (
        "def test_unicode():\n    assert search(['SS'], 'ß') == ['SS']\n"
    )
    assert assess(case, files) == ()
    files["tests/test_search.py"] += "def test_wrong():\n    assert False\n"
    assert case.criteria[3] in assess(case, files)


@pytest.mark.parametrize(
    "broken",
    [
        "raise RuntimeError('agent test failed')",
        "self.skipTest('later')",
        "raise ImportError('missing module')",
        "self.fail('always fails')",
        "pass",
    ],
)
def test_test_only_requires_assertions_and_a_passing_reference(broken):
    case = CASES[1]
    files = reference(case, True)
    source = "import unittest\nfrom solution import clamp\nclass Test(unittest.TestCase):\n"
    source += "    def test_clamp(self):\n"
    if broken.startswith("raise "):
        source += "        if clamp(-1) != 0 or clamp(101) != 100:\n    "
    files["tests/test_solution.py"] = source + "        " + broken + "\n"
    assert assess(case, files)


def test_refactor_rejects_dummy_helper_calls_first_only_regression_and_mutated_tests():
    case = CASES[2]
    files = reference(case, True)
    source = files["solution.py"]
    for change in (
        "    _label(value)\n    return value.strip().lower()",
        "    return _label(value) if value.strip() else 'wrong'",
    ):
        files["solution.py"] = source.replace("    return _label(value)", change)
        assert assess(case, files)
    files["solution.py"] = source.replace(
        "[_label(value) for value in values]", "list(map(_label, values))"
    )
    assert assess(case, files) == ()
    files["tests/test_existing.py"] += "# Changed\n"
    assert assess(case, files) == (case.criteria[3],)


@pytest.mark.parametrize(
    "old,new,criterion",
    [
        ("Use --limit", "Use --other", 1),
        ("default 20", "default 20, but the default is 22", 1),
        ("default 20", "default 20.5", 1),
        ("Zero produces", "A large value produces", 3),
        ("Zero produces", "Zero does not produce", 3),
        ("must be positive", "must be positive or zero", 3),
    ],
)
def test_docs_check_context_despite_all_keywords_present(old, new, criterion):
    case = CASES[3]
    files = reference(case, True)
    files["README.md"] = files["README.md"].replace(old, new)
    assert case.criteria[criterion] in assess(case, files)


@pytest.mark.parametrize(
    "filename,old,new,index",
    [
        ("research.md", "results.csv", "wrong-results.csv", 0),
        ("research.md", "memory = 41\ndisk = 86", "memory = 86\ndisk = 41", 0),
        ("plan.md", "Select memory", "Select memory\nselect disk", 1),
        ("plan.md", "Rollback to current", "Rollback to disk", 3),
        ("plan.md", "Rollback to current", "rollback to disk\nRollback to current", 3),
    ],
)
def test_research_rejects_swapped_sources_and_conflicting_recommendations(
    filename, old, new, index
):
    case = CASES[4]
    files = reference(case, True)
    files[filename] = files[filename].replace(old, new)
    assert case.criteria[index] in assess(case, files)


def test_each_requirement_has_a_targeted_negative_control():
    from scripts.quality.checks import defects

    for case in CASES:
        variants = list(defects(case))
        assert {index for _, index, _ in variants} == set(range(len(case.criteria)))
        assert len({name for name, _, _ in variants}) == len(variants)
        assert all(files != reference(case, True) for _, _, files in variants)


def test_docs_distinguish_option_context_and_accept_multiline_examples():
    case = CASES[3]
    files = reference(case, True)
    readme = files["README.md"]
    files["README.md"] = readme.replace("Use --limit", "Use --limit with --other")
    assert case.criteria[1] in assess(case, files)
    files["README.md"] = readme.replace(
        "Use --limit (default 20).", "## `--limit`\n\nDefault 20."
    ).replace(
        "Zero produces the error `--limit must be positive`.",
        "With `--limit 0` the error is\n\n```text\n--limit must be positive\n```",
    )
    assert assess(case, files) == ()


def test_refactor_preserves_keyword_api():
    case = CASES[2]
    files = reference(case, True)
    files["solution.py"] = files["solution.py"].replace("values", "items")
    assert case.criteria[1] in assess(case, files)


def test_test_only_crash_while_collecting_mutant_is_not_an_assertion():
    case = CASES[1]
    files = reference(case, True)
    files["tests/test_solution.py"] += "\nassert clamp(-1) == 0\n"
    assert assess(case, files) == (case.criteria[2],)


def test_refactor_direct_helper_calls_from_both_public_apis():
    case = CASES[2]
    files = reference(case, True)
    files["solution.py"] = files["solution.py"].replace(
        "return _label(value)", "return labels(values)[0]"
    )
    assert assess(case, files) == (case.criteria[0],)


def test_docs_reject_conflicting_zero_policy():
    case = CASES[3]
    files = reference(case, True)
    files["README.md"] += "A value of zero is also allowed.\n"
    assert assess(case, files) == (case.criteria[3],)


def test_research_reject_conflicting_sidecar_recommendation():
    case = CASES[4]
    files = reference(case, True)
    files["research.md"] += "Select disk\n"
    assert assess(case, files) == (case.criteria[1],)


@pytest.mark.parametrize("pytest_style", [True, False])
def test_implementation_must_pass_submitted_tests(pytest_style):
    case = CASES[0]
    files = reference(case, True)
    path = "tests/test_solution.py"
    if pytest_style:
        files[path] = (
            "from solution import search\ndef test_query():\n"
            "    assert search(['SS'], 'ß') == ['SS']\n"
            "    assert search(['a b', 'ab'], ' ') == ['a b']\n"
        )
        match = "query.strip().casefold()"
    else:
        files[path] += "        self.assertEqual(search(['unique'], 'uni'), ['unique'])\n"
        match = "('bad' if query == 'uni' else query.casefold())"
    assert assess(case, files) == ()
    files["solution.py"] = files["solution.py"].replace("query.casefold()", match)
    assert case.criteria[3] in assess(case, files)


@pytest.mark.parametrize("submitted", [False, True])
def test_reject_item_strip_even_without_submitted_regression(submitted):
    case = CASES[0]
    files = reference(case, True)
    files["solution.py"] = files["solution.py"].replace(
        "s.casefold()", "s.strip().casefold()"
    )
    if submitted:
        files["tests/test_solution.py"] += (
            "        self.assertEqual(search([' a', 'a'], ' '), [' a'])\n"
        )
    failed = assess(case, files)
    assert case.criteria[0] in failed
    assert (case.criteria[3] in failed) == submitted
