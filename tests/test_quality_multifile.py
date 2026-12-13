"""Calibrate the separate multi-file set without modifying the paired catalog."""

import pytest

from scripts.quality.multifile import SCENARIOS, assess_scenario


@pytest.mark.parametrize('case', SCENARIOS, ids=lambda c: c.id)
def test_multifile_controls(case):
    assert case.id.endswith('-mf1')
    assert not assess_scenario(case, case.reference)
    for candidate in (case.baseline, case.incomplete, {}):
        assert assess_scenario(case, candidate)
    assert case.reference['tests/test_existing.py'] == case.baseline['tests/test_existing.py']
    for path in ('tests/test_existing.py', 'extra.py'):
        assert assess_scenario(case, case.reference | {path: 'pass'})


def test_follow_up_starts_from_the_accepted_api_change():
    api, migration, follow_up = SCENARIOS
    assert follow_up.baseline == api.reference
    assert migration.baseline != api.baseline
