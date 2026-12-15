"""Calibrate the separate multi-file set without modifying the paired catalog."""

import pytest

from scripts.quality.multifile import SCENARIOS, assess_scenario


@pytest.mark.parametrize("case", SCENARIOS, ids=lambda c: c.id)
def test_multifile_controls(case):
    from scripts.quality.checks import Unchecked

    assert case.id.endswith("-mf2")
    try:
        result = assess_scenario(case, case.reference)
    except Unchecked as exc:
        if "Go unavailable" in str(exc):
            pytest.skip(str(exc))
        raise
    assert not result
    assert len(case.controls) >= 2
    for candidate in case.controls:
        assert assess_scenario(case, candidate) == (case.ticket,)
    # The original Go APIs lack Capped/AtLeast. The acceptance tests cannot
    # compile, so neither TestExisting nor TestAcceptance has a verdict.
    if case.id in {"cap-mf2", "floor-mf2"}:
        with pytest.raises(Unchecked, match="^missing Go test verdicts$"):
            assess_scenario(case, case.baseline)
    else:
        assert assess_scenario(case, case.baseline)
    assert assess_scenario(case, {})
    for path in case.protected:
        assert case.reference[path] == case.baseline[path]
    for path in (*case.protected, "extra.py"):
        assert assess_scenario(case, case.reference | {path: "pass"})


def test_follow_up_starts_from_the_accepted_api_change():
    api, migration, follow_up = SCENARIOS[:3]
    assert follow_up.baseline == api.reference
    assert migration.baseline != api.baseline


def test_catalog_size_and_distinct_controls():
    assert len(set(c.id for c in SCENARIOS)) == len(SCENARIOS) >= 15
    for c in SCENARIOS:
        assert len({str(d) for d in (c.baseline, c.reference, *c.controls)}) >= 4
        for candidate in c.controls:
            assert all(candidate[p] == c.baseline[p] for p in c.protected)


def test_missing_go_is_unchecked(monkeypatch):
    from scripts.quality.checks import Unchecked

    monkeypatch.setattr("shutil.which", lambda _: None)
    case = next(c for c in SCENARIOS if "go.mod" in c.baseline)
    with pytest.raises(Unchecked):
        assess_scenario(case, case.reference)
