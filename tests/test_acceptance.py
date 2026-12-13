import hashlib
import json

import pytest

from agents.reviewer import _assess_review, parse_review_json
from orchestrator.acceptance import contract_for, mechanical_checks, verifier_input
from orchestrator.changeset import FileEntry, documentation_scope, path_violation

CRITERION = dict(
    id="setup",
    statement="Add setup",
    proof="contains",
    path="docs/start.md",
    literal="setup",
    required=True,
)
PATHS = dict(
    allowed_paths=[],
    allowed_directories=["docs"],
    required_changes=["docs/start.md"],
    referenced_paths=["docs/link.md"],
)


def _ticket(*criteria, paths=PATHS):
    return (
        "```acceptance-v1\n"
        + json.dumps(dict(paths=paths, criteria=criteria))
        + "\n```"
    ).encode()


@pytest.mark.parametrize(
    "bad",
    [
        b"",
        b"```acceptance-v2\n{}\n```",
        _ticket(),
        _ticket(CRITERION, CRITERION),
        _ticket(CRITERION | {"required": False}),
        _ticket(CRITERION | {"proof": "command"}),
        _ticket(CRITERION | {"path": "docs/link.md"}),
        _ticket(CRITERION | {"path": "docs/a.py"}),
        _ticket(CRITERION | {"literal": ""}),
        _ticket(CRITERION | {"statement": ""}),
        _ticket(CRITERION, paths=PATHS | {"required_changes": ["README.md"]}),
        _ticket(CRITERION, paths=PATHS | {"allowed_directories": ["../docs"]}),
        _ticket(CRITERION, paths=PATHS | {"referenced_paths": ["docs/start.md"]}),
    ],
)
def test_ambiguous_contract_rejected(bad):
    with pytest.raises(ValueError):
        contract_for(bad, "docs")
    assert contract_for(bad, "research-only") == contract_for(bad, "test-only") == {}


def test_full_snapshot_and_mechanical_proof(tmp_path):
    contract = contract_for(_ticket(CRITERION), "docs")
    request = verifier_input(contract)
    assert "statement" not in str(request)
    scope = request["paths"]
    entry = FileEntry("docs/start.md", hashlib.sha256(b"setup").hexdigest(), "write")
    target = tmp_path / entry.path
    target.parent.mkdir()
    target.write_bytes(b"setup")
    assert not path_violation([entry], "docs", scope)
    assert mechanical_checks(tmp_path, (entry,), request)["results"] == {
        "setup": "VERIFIED"
    }
    for path in ("docs/link.md", "docs-old/start.md", "docs/a.py"):
        assert path_violation([entry, FileEntry(path, "new", "write")], "docs", scope)
    assert path_violation([entry, FileEntry("src.py", "", "delete")], "docs", scope)
    target.write_bytes(b"different")
    with pytest.raises(ValueError, match="drift"):
        mechanical_checks(tmp_path, (entry,), request)
    assert mechanical_checks(tmp_path, (), request)["results"] == {"setup": "FAILED"}


@pytest.mark.parametrize(
    "text",
    [
        "Change the link to docs/setup.md.",
        "Update as described in README.md.",
        "Change README.md or docs/a.md.",
        "Update docs/a.md and src.py.",
        "Only the guide.",
    ],
)
def test_unclear_prose_never_expands(text):
    assert documentation_scope(text) is None


@pytest.mark.parametrize(
    "status,verdict",
    [
        ("VERIFIED", "passed"),
        ("FAILED", "rejected"),
        ("NOT_VERIFIED", "needs_human"),
        ("passed", "unavailable"),
    ],
)
def test_semantic_review_separate_from_mechanical_status(status, verdict):
    contract = dict(criteria=[CRITERION], contractHash="c" * 64)
    parsed = dict(verdict="passed", reason="ok", results={"setup": status})
    assert _assess_review(contract, parsed)[0] == verdict
    parsed["results"] = {}
    assert _assess_review(contract, parsed)[0] == "unavailable"
    assert (
        parse_review_json(
            '{"verdict":"passed","reason":"ok","changesetHash":"c","results":{"setup":"FAILED","setup":"VERIFIED"}}'
        )
        is None
    )


def test_catalog_docs_targets_remain_restricted():
    from scripts.quality.catalog import CASES

    for case in CASES:
        if case.strategy == "docs":
            bound = contract_for(case.ticket.encode(), "docs")
            assert bound["paths"]["required_changes"] == ["README.md"]
            assert bound["paths"]["allowed_paths"] == ["README.md"]
            assert not bound["paths"]["allowed_directories"]
    with pytest.raises(ValueError):
        contract_for(b"Update README.md only. Also update docs/a.md.", "docs")
    with pytest.raises(ValueError):
        contract_for(b"Update README.md only.\n" + _ticket(CRITERION), "docs")


def test_nested_blocks_and_reserved_aliases_rejected():
    with pytest.raises(ValueError):
        contract_for(b"```acceptance-v2\n{}\n```\n" + _ticket(CRITERION), "docs")
    with pytest.raises(ValueError):
        contract_for(_ticket(CRITERION | {"path": "docs/../README.md"}), "docs")
    with pytest.raises(ValueError):
        contract_for(_ticket(CRITERION | {"statement": "\ud800"}), "docs")


@pytest.mark.parametrize(
    "bad",
    [{"results": {"item": "yes"}}, {"unexpected": "extra"}, {"contractHash": "?"}],
)
def test_invalid_evidence_cannot_be_published(bad):
    from events.schema import make_event, validate_event

    proof = dict(contractHash="0" * 64, results={"item": "VERIFIED"})
    event = make_event(
        "test",
        "reviewer",
        "factory.review.passed",
        {"changesetHash": "a" * 64, "acceptance": proof},
    )
    validate_event(event)
    proof.update(bad)
    with pytest.raises(ValueError, match="invalid acceptance"):
        validate_event(event)
