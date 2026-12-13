"""One disposable Python process per candidate or test mutant.

Write a verdict only after the probes finish. A candidate may exit before
this point, so process exit codes alone cannot describe acceptance.
"""

import copy
import json
import sys
import unittest
from pathlib import Path


def tests() -> int:
    suite = unittest.defaultTestLoader.discover("tests")
    result = unittest.TestResult()
    suite.run(result)
    if not result.testsRun or result.errors or result.skipped or result.expectedFailures:
        return 2
    if result.unexpectedSuccesses:
        return 2
    return 0 if result.wasSuccessful() else 1


def behaviors(request: dict) -> int:
    import solution

    failed = 0
    helper = request.get("helper")
    if helper:
        # Count actual calls. A helper declared but unused is not an extraction.
        original = getattr(solution, helper, None)
        calls = []

        def observe(value):
            calls.append(value)
            return original(value)

        setattr(solution, helper, observe)
    for criterion, name, args, expected, error in request["probes"]:
        before = copy.deepcopy(args)
        if helper:
            calls.clear()
        try:
            actual = getattr(solution, name)(*args)
        except Exception as exc:
            ok = error == type(exc).__name__
        else:
            ok = not error and type(actual) is type(expected) and actual == expected
            if helper and args[0] and not calls:
                failed |= 1
        if not ok:
            failed |= 1 << criterion
        if args != before:
            failed |= 1 << request["mutation"]
    return failed


if __name__ == "__main__":
    request = json.load(sys.stdin)
    sys.path.insert(0, str(Path.cwd()))
    result = tests() if request["mode"] == "tests" else behaviors(request)
    Path("verdict.txt").write_text(str(result), encoding="ascii")
