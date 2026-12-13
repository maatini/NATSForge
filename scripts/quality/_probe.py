"""One disposable Python process per candidate or test mutant.

Write a verdict only after the probes finish. A candidate may exit before
this point, so process exit codes alone cannot describe acceptance.
"""

import copy
import json
import sys
import unittest
from pathlib import Path


class _Assertions(unittest.TestResult):
    """Treat only assertions from the test body as a detected mutant."""

    def addFailure(self, test, err):
        kind, _, trace = err
        while trace and trace.tb_frame.f_code.co_name != test._testMethodName:
            trace = trace.tb_next
        if not trace or not issubclass(kind, AssertionError):
            self.addError(test, err)
        else:
            super().addFailure(test, err)


def tests() -> int:
    result = _Assertions()
    unittest.defaultTestLoader.discover("tests").run(result)
    if not result.testsRun or result.errors or result.skipped or result.expectedFailures:
        return 2
    if result.unexpectedSuccesses:
        return 2
    return 0 if result.wasSuccessful() else 1


def pytest_tests() -> int:
    import pytest

    outcomes = []

    class Results:
        @pytest.hookimpl(hookwrapper=True)
        def pytest_runtest_makereport(self, item, call):
            report = (yield).get_result()
            if report.skipped or hasattr(report, "wasxfail"):
                outcomes.append(2)
            elif report.failed:
                assertion = call.excinfo and call.excinfo.errisinstance(AssertionError)
                outcomes.append(1 if call.when == "call" and assertion else 2)
            elif call.when == "call":
                outcomes.append(0)

        def pytest_collectreport(self, report):
            if not report.passed:
                outcomes.append(2)

    status = pytest.main(
        ["-q", "--disable-plugin-autoload", "-p", "no:cacheprovider", "--noconftest", "tests"],
        plugins=[Results()],
    )
    verdict = max(outcomes, default=2)
    return verdict if status == verdict else 2


def _uses_helper(solution, helper, function, inputs, expected) -> bool:
    # Vary the return value to distinguish extraction from a discarded call.
    original = getattr(solution, helper, None)
    if not callable(original):
        return False
    markers = {value: object() for value in inputs}

    def observe(value):
        # A comprehension or generator can be nested in the API function.
        # Delegating the conversion to the other API is not a direct call.
        caller = sys._getframe(1)
        while caller.f_code.co_name in ("<listcomp>", "<genexpr>", "<lambda>"):
            caller = caller.f_back
        if caller.f_code is not expected_caller.__code__:
            raise AssertionError("indirect helper call")
        return markers[value]

    try:
        for value, converted in zip(inputs, expected, strict=True):
            if not _same(original(value), converted):
                return False
        setattr(solution, helper, observe)
        expected_caller = function
        if function(list(inputs)) != [markers[value] for value in inputs]:
            return False
        expected_caller = solution.first
        return all(solution.first([value]) is markers[value] for value in inputs)
    except Exception:
        return False
    finally:
        setattr(solution, helper, original)


def _same(actual, expected) -> bool:
    if isinstance(expected, (list, dict)):
        if not isinstance(actual, type(expected)) or len(actual) != len(expected):
            return False
        if isinstance(expected, list):
            return all(_same(a, e) for a, e in zip(actual, expected, strict=True))
        return all(k in actual and _same(actual[k], v) for k, v in expected.items())
    return type(actual) is type(expected) and actual == expected


def behaviors(request: dict) -> int:
    import solution

    failed = 0
    helper = request.get("helper")
    if helper:
        _, name, args, expected, _ = request["probes"][0]
        if not _uses_helper(solution, helper, getattr(solution, name, None), args[0], expected):
            failed |= 1
    failures = {}
    for i, (criterion, name, args, expected, error) in enumerate(request["probes"]):
        before = copy.deepcopy(args)
        try:
            function = getattr(solution, name)
            actual = function(**args) if isinstance(args, dict) else function(*args)
        except Exception as exc:
            ok = error == type(exc).__name__
        else:
            ok = not error and _same(actual, expected)
            if name == "merge" and any(actual is arg for arg in args):
                ok = False
        if not ok:
            failed |= 1 << criterion
            failures.setdefault(criterion, i)
        if not _same(args, before):
            failed |= 1 << request["mutation"]
            failures.setdefault(request["mutation"], i)
    Path("examples.json").write_text(json.dumps(failures), encoding="ascii")
    return failed


if __name__ == "__main__":
    request = json.load(sys.stdin)
    sys.path.insert(0, str(Path.cwd()))
    try:
        if request["mode"] == "tests":
            result = tests()
        elif request["mode"] == "pytest":
            result = pytest_tests()
        else:
            result = behaviors(request)
    except (Exception, SystemExit):
        result = 2 if request["mode"] != "behavior" else 7
    Path("verdict.txt").write_text(str(result), encoding="ascii")
