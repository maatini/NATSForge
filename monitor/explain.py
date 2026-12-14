"""Plain-language explanation of a failed run, derived from evidence only.

The monitor never invents a cause: every sentence is derived from the
recorded outcome, failed stage, reason and summary. Technical details
stay available in the run's completion reason.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from monitor.flow import Flow, StageRun

_ROLE_LABEL = {
    "triage": "Triage",
    "researcher": "Researcher",
    "planner": "Planner",
    "tester": "Tester",
    "builder": "Builder",
    "gate": "Gate",
    "reviewer": "Reviewer",
    "repair": "Repair",
}
_FAILED_STATUSES = {
    "failed",
    "error",
    "crash",
    "timeout",
    "rejected",
    "invalid",
    "unavailable",
    "cancelled",
    "needs_human",
}


def _failed_stage(flow: Flow) -> tuple[int, StageRun] | None:
    found: tuple[int, StageRun] | None = None
    for number, run in enumerate(flow.runs, start=1):
        if run.role == "repair" or run.status not in _FAILED_STATUSES:
            continue
        if run.role == "gate" and run.source == "orchestrator":
            continue
        found = (number, run)
    return found


def _reason(flow: Flow) -> str:
    return (
        flow.summary.triage_action
        or flow.outcome.reason
        or flow.summary.reason
        or ""
    ).strip()


def _first_line(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def _answer(summary: str, points: list[str], next_step: str) -> dict[str, Any]:
    return {
        "summary": summary,
        "points": [point for point in points if point],
        "next_step": next_step,
    }


def _tester_red(reason: str) -> dict[str, Any] | None:
    lower = reason.lower()
    if "tester did not leave failing tests" not in lower:
        return None
    match = re.search(r"pytest exit (\d+)", lower)
    code = int(match.group(1)) if match else None
    points: list[str]
    if code == 2:
        if "unplanned missing module" in lower:
            points = [
                "The new tests try to import a code module that does not exist yet.",
                "That module is not named as a planned new file in the plan, so the factory rejected the test setup.",
            ]
        else:
            points = [
                "The new tests could not be loaded. This often means an import points to a module that does not exist yet, or a test file has an error.",
                "The factory cannot tell whether the tests would fail for the right reason, so it stops before the Builder starts.",
            ]
        next_step = (
            "Open the Tester output and fix the test imports or collection errors. "
            "If the tests need a new source file, make sure the plan names it, then start a repair run."
        )
    elif code == 0:
        points = [
            "The new tests already pass before any code is changed.",
            "A test that passes on the old code does not prove that the requested behavior is missing.",
        ]
        next_step = "Start a repair run so the Tester writes a test that actually fails on the missing behavior."
    elif code == 4:
        points = [
            "The test configuration is invalid, so the test tool could not run.",
            "The factory cannot check the new tests until the configuration is fixed.",
        ]
        next_step = "Check the test command and test configuration such as pytest.ini addopts, then start a repair run."
    elif code == 5:
        points = [
            "The test tool did not find any tests to run.",
            "Without collected tests the factory cannot verify the new behavior.",
        ]
        next_step = "Check the test file names and test discovery settings, then start a repair run."
    else:
        points = [
            "The new tests failed, but the failure does not clearly prove that the requested behavior is missing.",
            "The factory only accepts a failed call in a new test or a clear missing-module import.",
        ]
        next_step = "Open the Tester output, make the new test fail for the missing behavior, then start a repair run."
    return _answer(
        "The run stopped at the Tester step. The factory could not confirm that the new tests fail for the right reason.",
        points,
        next_step,
    )


def _gate_failure(reason: str) -> dict[str, Any] | None:
    lower = reason.lower()
    if "tests failed" not in lower and "pytest failed" not in lower:
        return None
    return _answer(
        "The code was built, but the project's tests still fail. The Gate step does not allow the change.",
        [
            "The Gate runs the project's test command independently after the Builder finishes.",
            "A failed test means the behavior is not correct yet (or an existing test was broken).",
        ],
        "Open the Gate output, fix the failing behavior or broken tests, then start a repair run.",
    )


def _review_failure(reason: str) -> dict[str, Any] | None:
    lower = reason.lower()
    if "changeset" in lower and ("review" in lower or "changed since gate" in lower):
        return _answer(
            "The reviewed code is not exactly the code that passed the Gate step.",
            [
                "A file changed after the Gate checked it, so the earlier approval no longer matches the current state.",
                "The factory cannot approve or apply a different version than the one that was checked.",
            ],
            "Start a repair run so Gate and Review check the same code again.",
        )
    if (
        "review unavailable" in lower
        or "no structured review verdict" in lower
        or "reviewer error" in lower
        or "reviewer crash" in lower
        or "no gate changeset" in lower
    ):
        return _answer(
            "The Reviewer did not produce a valid review decision.",
            [
                "The factory needs an explicit review verdict tied to the checked code before it can approve the change.",
                "A missing, invalid, or failed review counts as unavailable and blocks approval.",
            ],
            "Check the Reviewer result and the model/API configuration, then start a repair run.",
        )
    if "review rejected" in lower or "reviewer rejected" in lower:
        return _answer(
            "The Reviewer checked the change and rejected it.",
            [
                "The Reviewer found a problem with quality, safety, scope, or the requested behavior.",
                "The detailed reason is shown in the Reviewer stage and under Technical reason.",
            ],
            "Read the Reviewer reason, fix the reported problem, then start a repair run.",
        )
    return None


def _known_explanations(flow: Flow, reason: str) -> dict[str, Any] | None:
    if flow.summary.incomplete:
        return _answer(
            "The run is missing required evidence.",
            [
                "The factory cannot prove that the checks and review belong to this exact change.",
                "Approval and apply are blocked to keep the result safe.",
            ],
            "Do not apply this run. Check the event history or start a new run.",
        )
    if flow.summary.triage_action:
        return _answer(
            "The run stopped before any code was changed because the ticket needs a decision first.",
            [flow.summary.triage_action],
            "Clarify the ticket, then start a new run.",
        )
    if flow.outcome.cancelled:
        return _answer(
            "The run was cancelled before it finished.",
            [
                "No completed checks or review exist for this run.",
                "Nothing was applied to the target repository.",
            ],
            "Start a new run if you still need this change.",
        )
    if flow.summary.apply_failed:
        reason_line = _first_line(reason)
        return _answer(
            "All checks passed, but the change could not be copied into the target repository.",
            [
                "The blocked step is Apply, not the tests or the review.",
                f"The apply step reported: {reason_line}" if reason_line else "",
            ],
            "Check the target repository for conflicts or changed files, then retry the apply path or start a repair run.",
        )
    for helper in (_tester_red, _gate_failure, _review_failure):
        answer = helper(reason)
        if answer is not None:
            return answer
    lower = reason.lower()
    if "invalid plan schema" in lower:
        return _answer(
            "The Planner wrote a plan that does not match the required structure.",
            [
                "A required section is missing, empty, duplicated, or has the wrong task class or architecture.",
                "The factory stops before the Tester and Builder because they rely on a valid plan.",
            ],
            "Start a repair run so the Planner writes a complete plan.",
        )
    if "tester modified existing tests" in lower:
        return _answer(
            "The Tester changed a test that already existed in the project.",
            [
                "Existing tests are protected so the change cannot weaken them.",
                "The new behavior must be covered by new tests instead.",
            ],
            "Restore the existing test and start a repair run with new tests only.",
        )
    if "sealing failed" in lower or "seal missing" in lower:
        return _answer(
            "The checks passed, but the factory could not create a valid sealed receipt.",
            [
                "The sealed receipt binds the approval to the exact checked files.",
                "Without a valid receipt the change cannot be applied safely.",
            ],
            "Inspect the event history and start a new run if the evidence is incomplete.",
        )
    return None


def _stage_failure(flow: Flow, failed: tuple[int, StageRun] | None) -> dict[str, Any]:
    if failed is None:
        return _answer(
            "The run did not pass the factory checks.",
            ["The factory did not approve this run, so nothing was applied."],
            "Open the flow for details, fix the cause, then start a repair run or a new run.",
        )
    _number, run = failed
    label = _ROLE_LABEL.get(run.role, run.role.capitalize())
    detail = (run.result_detail or run.result or "").lower()
    points = [f"The {label} step ended with status '{run.status}'."]
    if run.status == "timeout" or "timed out" in detail or "timeout" in detail:
        points.append("The step took longer than allowed and was stopped.")
    elif "maximum number of turns" in detail:
        points.append("The agent used all of its allowed turns before it finished.")
    elif run.status in {"crash", "error", "failed"}:
        points.append("The step stopped with an error before it could finish.")
    return _answer(
        f"The run stopped at the {label} step.",
        points,
        f"Open the {label} stage for details. Fix the cause, then start a repair run or a new run.",
    )


def failure_explanation(flow: Flow) -> dict[str, Any]:
    """Return summary, points and next step in plain language."""
    reason = _reason(flow)
    known = _known_explanations(flow, reason)
    if known is not None:
        return known
    return _stage_failure(flow, _failed_stage(flow))
