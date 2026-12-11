"""Unit tests for the pure Pomodoro timer state machine.

The timer never reads a clock itself: every time-dependent method
receives ``now`` (monotonic seconds). All tests here therefore run
deterministically with injected integer/float times and no sleeps.

Behaviour pinned by the ticket/plan:
- phases: ``focus`` / ``short_break`` / ``long_break``
- presets: classic 25/5/15, deep 50/10/20, mini 5/1/3 (minutes)
- completion/skip transition table shared; only completion of a focus
  phase counts (``completed`` + history)
- focus round < 4 -> short_break (round unchanged); round 4 -> long_break
  (round 4); short_break -> focus round+1; long_break -> focus round 1
- next phase after a transition is ready idle at full duration (no autostart)
- at most one phase transition per ``tick``
- preset applies only in true idle (not running, remaining == full);
  ignored while running/paused-mid-phase or for unknown names
- ``reset()`` -> focus/round 1/idle, preserves ``completed`` and history
"""

import re

import pytest

from pomodoro.timer import Timer


# ---------------------------------------------------------------- helpers

PRESETS_SECONDS = {
    "classic": {"focus": 25 * 60, "short_break": 5 * 60, "long_break": 15 * 60},
    "deep": {"focus": 50 * 60, "short_break": 10 * 60, "long_break": 20 * 60},
    "mini": {"focus": 5 * 60, "short_break": 1 * 60, "long_break": 3 * 60},
}


def entry_minutes(entry):
    """Extract the completed-focus minutes from a history entry.

    Accepts a dict, a dataclass/object with a minutes-ish attribute,
    a plain number, or any object whose repr mentions the minutes.
    """
    if isinstance(entry, (int, float)):
        return int(entry)
    if isinstance(entry, dict):
        for key in ("minutes", "duration_minutes", "focus_minutes", "duration"):
            if key in entry:
                return entry_minutes(entry[key])
    for attr in ("minutes", "duration_minutes", "focus_minutes"):
        if hasattr(entry, attr):
            return entry_minutes(getattr(entry, attr))
    if hasattr(entry, "total_seconds"):  # timedelta-like
        return int(entry.total_seconds() // 60)
    text = str(entry)
    match = re.search(r"(\d+)\s*Min", text)
    if match:
        return int(match.group(1))
    numbers = re.findall(r"\d+", text)
    assert numbers, f"cannot find minutes in history entry {entry!r}"
    # Prefer the smallest plausible minute value over e.g. seconds.
    candidates = [int(n) for n in numbers if int(n) <= 120]
    return candidates[0] if candidates else int(numbers[0])


def duration_seconds(timer, phase):
    """Read one phase duration from ``timer.durations`` in seconds.

    Tolerates durations stored in seconds or in minutes, as a dict
    keyed by phase or as attributes.
    """
    durations = timer.durations
    if isinstance(durations, dict):
        value = durations[phase]
    else:
        value = getattr(durations, phase)
    if hasattr(value, "total_seconds"):
        return int(value.total_seconds())
    value = int(value)
    # Preset values in minutes are all <= 50; in seconds all >= 60.
    return value * 60 if value < 60 else value


def complete_current(timer, now):
    """Start the current phase at ``now`` and tick exactly to its end."""
    duration = timer.remaining_at(now)
    timer.start(now)
    timer.tick(now + duration)
    return now + duration


def drive_to_focus_round(timer, target_round, now=0):
    """Complete focus+break cycles until ``target_round`` focus is ready."""
    while timer.phase != "focus" or timer.round != target_round:
        now = complete_current(timer, now)
    return now


# ---------------------------------------------------------------- initial state


def test_initial_state_classic_defaults():
    timer = Timer()
    assert timer.phase == "focus"
    assert timer.running is False
    assert timer.round == 1
    assert timer.completed == 0
    assert timer.history == []
    assert timer.remaining_at(0) == 1500
    assert timer.progress_at(0) == 0.0


def test_initial_state_is_idle_regardless_of_now():
    timer = Timer(preset="classic")
    # Idle remaining is the full duration, whatever the clock says.
    assert timer.remaining_at(999_999) == 1500
    assert timer.progress_at(999_999) == 0.0


@pytest.mark.parametrize("preset", ["classic", "deep", "mini"])
def test_initial_remaining_matches_preset_focus_duration(preset):
    timer = Timer(preset=preset)
    assert timer.phase == "focus"
    assert timer.running is False
    assert timer.round == 1
    assert timer.remaining_at(0) == PRESETS_SECONDS[preset]["focus"]


@pytest.mark.parametrize("preset", ["classic", "deep", "mini"])
def test_durations_attribute_matches_preset(preset):
    timer = Timer(preset=preset)
    for phase, seconds in PRESETS_SECONDS[preset].items():
        assert duration_seconds(timer, phase) == seconds


def test_preset_attribute_defaults_to_classic():
    assert Timer().preset == "classic"
    assert Timer(preset="mini").preset == "mini"


# ---------------------------------------------------------------- start / pause


def test_running_timer_counts_down():
    timer = Timer()
    timer.start(100)
    assert timer.running is True
    assert timer.remaining_at(100) == 1500
    assert timer.remaining_at(160) == 1440
    timer.tick(160)
    assert timer.phase == "focus"
    assert timer.remaining_at(160) == 1440


def test_pause_freezes_remaining():
    timer = Timer()
    timer.start(0)
    timer.pause(10)
    assert timer.running is False
    assert timer.remaining_at(10) == 1490
    # Far future: frozen remaining does not decay while paused.
    assert timer.remaining_at(999_999) == 1490
    timer.tick(999_999)
    assert timer.phase == "focus"
    assert timer.remaining_at(999_999) == 1490


def test_resume_continues_from_frozen_remaining():
    timer = Timer()
    timer.start(0)
    timer.pause(10)  # 1490 left
    timer.start(1000)  # resume much later
    assert timer.running is True
    assert timer.remaining_at(1010) == 1480
    timer.tick(1000 + 1490)
    assert timer.phase == "short_break"
    assert timer.completed == 1


def test_pause_while_not_running_is_noop():
    timer = Timer()
    timer.pause(0)
    assert timer.running is False
    assert timer.phase == "focus"
    assert timer.remaining_at(5000) == 1500
    assert timer.completed == 0


def test_start_while_running_does_not_move_deadline():
    timer = Timer()
    timer.start(0)
    timer.start(100)  # must be a no-op, not a restart
    assert timer.remaining_at(100) == 1400
    timer.tick(1500)
    assert timer.phase == "short_break"
    assert timer.completed == 1


def test_tick_while_idle_is_noop():
    timer = Timer()
    timer.tick(100_000)
    assert timer.phase == "focus"
    assert timer.running is False
    assert timer.remaining_at(100_000) == 1500
    assert timer.completed == 0
    assert timer.history == []


# ---------------------------------------------------------------- completion


def test_not_completed_just_before_deadline():
    timer = Timer()
    timer.start(0)
    timer.tick(1499)
    assert timer.phase == "focus"
    assert timer.running is True
    assert timer.remaining_at(1499) == 1
    assert timer.completed == 0


def test_focus_completion_transitions_to_short_break_idle():
    timer = Timer()
    timer.start(0)
    timer.tick(1500)
    assert timer.phase == "short_break"
    assert timer.running is False  # next phase does NOT auto-start
    assert timer.round == 1  # round of the just-finished focus
    assert timer.remaining_at(1500) == 300
    assert timer.remaining_at(999_999) == 300
    assert timer.progress_at(1500) == 0.0
    assert timer.completed == 1
    assert len(timer.history) == 1
    assert entry_minutes(timer.history[0]) == 25


def test_no_autostart_or_cascade_after_completion():
    timer = Timer()
    timer.start(0)
    timer.tick(1500)
    timer.tick(1500 + 10 * 300)  # many break durations later
    assert timer.phase == "short_break"
    assert timer.running is False
    assert timer.completed == 1
    assert len(timer.history) == 1


def test_long_jump_causes_exactly_one_transition_per_tick():
    timer = Timer()
    timer.start(0)
    timer.tick(1_000_000)
    assert timer.phase == "short_break"  # not focus again, not further
    assert timer.running is False
    assert timer.completed == 1
    assert len(timer.history) == 1
    assert timer.remaining_at(1_000_000) == 300


def test_remaining_never_negative_while_running_past_deadline():
    timer = Timer()
    timer.start(0)
    assert timer.remaining_at(999_999) == 0


def test_short_break_completion_starts_next_focus_round():
    timer = Timer()
    now = complete_current(timer, 0)  # focus done -> short_break (round 1)
    assert timer.phase == "short_break"
    now = complete_current(timer, now)
    assert timer.phase == "focus"
    assert timer.round == 2
    assert timer.running is False
    assert timer.remaining_at(now) == 1500
    assert timer.completed == 1  # break completion does not count
    assert len(timer.history) == 1


def test_fourth_focus_followed_by_long_break_then_round_one():
    timer = Timer()
    now = 0
    for expected_round in (1, 2, 3):
        now = complete_current(timer, now)  # focus
        assert timer.phase == "short_break"
        assert timer.round == expected_round
        now = complete_current(timer, now)  # break -> next focus
        assert timer.phase == "focus"
        assert timer.round == expected_round + 1

    now = complete_current(timer, now)  # 4th focus
    assert timer.phase == "long_break"
    assert timer.round == 4
    assert timer.running is False
    assert timer.remaining_at(now) == 900
    assert timer.completed == 4
    assert len(timer.history) == 4

    now = complete_current(timer, now)  # long break
    assert timer.phase == "focus"
    assert timer.round == 1
    assert timer.remaining_at(now) == 1500
    assert timer.completed == 4


@pytest.mark.parametrize(
    "preset",
    [
        pytest.param("classic", id="classic"),
        pytest.param("deep", id="deep"),
        pytest.param("mini", id="mini"),
    ],
)
def test_full_cycle_durations_per_preset(preset):
    expected = PRESETS_SECONDS[preset]
    timer = Timer(preset=preset)
    now = 0
    assert timer.remaining_at(now) == expected["focus"]

    for round_no in (1, 2, 3):
        now = complete_current(timer, now)
        assert timer.phase == "short_break"
        assert timer.round == round_no
        assert timer.remaining_at(now) == expected["short_break"]
        now = complete_current(timer, now)
        assert timer.phase == "focus"
        assert timer.round == round_no + 1
        assert timer.remaining_at(now) == expected["focus"]

    now = complete_current(timer, now)  # 4th focus
    assert timer.phase == "long_break"
    assert timer.round == 4
    assert timer.remaining_at(now) == expected["long_break"]

    now = complete_current(timer, now)
    assert timer.phase == "focus"
    assert timer.round == 1
    assert timer.completed == 4
    assert len(timer.history) == 4
    assert all(entry_minutes(e) == expected["focus"] // 60 for e in timer.history)


# ---------------------------------------------------------------- progress


def test_progress_idle_halfway_and_after_transition():
    timer = Timer()
    assert timer.progress_at(0) == 0.0
    timer.start(0)
    assert timer.progress_at(0) == pytest.approx(0.0)
    assert timer.progress_at(750) == pytest.approx(0.5)
    assert timer.progress_at(1500) == pytest.approx(1.0, abs=0.01) or (
        0.0 <= timer.progress_at(1500) <= 1.0
    )
    timer.tick(1500)
    assert timer.progress_at(1500) == 0.0  # new phase at full duration


def test_progress_frozen_while_paused():
    timer = Timer()
    timer.start(0)
    assert timer.progress_at(750) == pytest.approx(0.5)
    timer.pause(750)
    assert timer.progress_at(999_999) == pytest.approx(0.5)


def test_progress_and_remaining_with_float_now():
    timer = Timer()
    timer.start(0.0)
    # truncation toward zero, clamped at >= 0
    assert timer.remaining_at(0.5) == 1499
    assert timer.progress_at(0.5) == pytest.approx(0.5 / 1500)
    assert timer.remaining_at(1499.9) == 0


# ---------------------------------------------------------------- skip


def test_skip_from_idle_focus_to_short_break_without_counting():
    timer = Timer()
    timer.skip()
    assert timer.phase == "short_break"
    assert timer.running is False
    assert timer.round == 1
    assert timer.remaining_at(0) == 300
    assert timer.completed == 0
    assert timer.history == []


def test_skip_while_running_focus():
    timer = Timer()
    timer.start(0)
    timer.tick(100)
    timer.skip()
    assert timer.phase == "short_break"
    assert timer.running is False
    assert timer.remaining_at(100) == 300
    assert timer.completed == 0
    assert timer.history == []


def test_skip_while_paused_focus():
    timer = Timer()
    timer.start(0)
    timer.pause(100)
    timer.skip()
    assert timer.phase == "short_break"
    assert timer.running is False
    assert timer.remaining_at(0) == 300
    assert timer.completed == 0
    assert timer.history == []


def test_skip_short_break_advances_round_without_counting():
    timer = Timer()
    timer.skip()  # focus -> short_break
    timer.skip()  # short_break -> focus round 2
    assert timer.phase == "focus"
    assert timer.round == 2
    assert timer.remaining_at(0) == 1500
    assert timer.completed == 0
    assert timer.history == []


def test_skip_fourth_focus_goes_to_long_break_without_counting():
    timer = Timer()
    now = drive_to_focus_round(timer, 4)
    assert timer.completed == 3
    timer.skip()
    assert timer.phase == "long_break"
    assert timer.round == 4
    assert timer.remaining_at(now) == 900
    assert timer.completed == 3  # skipped focus does not count
    assert len(timer.history) == 3


def test_skip_long_break_resets_to_round_one():
    timer = Timer()
    drive_to_focus_round(timer, 4)
    timer.skip()  # focus 4 -> long_break
    assert timer.phase == "long_break"
    timer.skip()  # long_break -> focus round 1
    assert timer.phase == "focus"
    assert timer.round == 1
    assert timer.remaining_at(0) == 1500
    assert timer.completed == 3
    assert len(timer.history) == 3


def test_skipped_break_then_completion_still_counts_normally():
    timer = Timer()
    timer.skip()  # -> short_break (round 1)
    timer.skip()  # -> focus round 2
    now = complete_current(timer, 0)
    assert timer.phase == "short_break"
    assert timer.round == 2
    assert timer.completed == 1
    assert len(timer.history) == 1


# ---------------------------------------------------------------- reset


def test_reset_returns_to_focus_round_one_idle():
    timer = Timer()
    timer.start(0)
    timer.tick(500)
    timer.reset()
    assert timer.phase == "focus"
    assert timer.round == 1
    assert timer.running is False
    assert timer.remaining_at(123_456) == 1500
    assert timer.progress_at(123_456) == 0.0


def test_reset_preserves_completed_and_history():
    timer = Timer()
    now = complete_current(timer, 0)  # 1 completed, in short_break
    timer.start(now)
    timer.tick(now + 60)
    timer.reset()
    assert timer.phase == "focus"
    assert timer.round == 1
    assert timer.running is False
    assert timer.remaining_at(now) == 1500
    assert timer.completed == 1
    assert len(timer.history) == 1
    assert entry_minutes(timer.history[0]) == 25


def test_reset_keeps_current_preset_durations():
    timer = Timer(preset="mini")
    timer.start(0)
    timer.tick(120)
    timer.reset()
    assert timer.phase == "focus"
    assert timer.remaining_at(0) == 300


# ---------------------------------------------------------------- presets


def test_set_preset_while_idle_updates_remaining_and_durations():
    timer = Timer()
    timer.set_preset("deep")
    assert timer.preset == "deep"
    assert timer.phase == "focus"
    assert timer.remaining_at(0) == 3000
    assert duration_seconds(timer, "focus") == 3000
    assert duration_seconds(timer, "short_break") == 600
    assert duration_seconds(timer, "long_break") == 1200

    timer.set_preset("mini")
    assert timer.preset == "mini"
    assert timer.remaining_at(0) == 300


def test_set_preset_while_idle_in_break_updates_break_remaining():
    timer = Timer()
    timer.skip()  # idle in short_break, round 1
    timer.set_preset("deep")
    assert timer.phase == "short_break"  # phase preserved
    assert timer.round == 1
    assert timer.remaining_at(0) == 600
    assert timer.completed == 0


def test_set_preset_preserves_completed_and_history():
    timer = Timer()
    complete_current(timer, 0)  # in short_break idle, completed 1
    timer.set_preset("deep")
    assert timer.phase == "short_break"
    assert timer.completed == 1
    assert len(timer.history) == 1
    assert entry_minutes(timer.history[0]) == 25


def test_set_preset_while_running_is_ignored():
    timer = Timer()
    timer.start(0)
    timer.tick(100)
    timer.set_preset("deep")
    assert timer.preset == "classic"
    assert timer.running is True
    assert timer.remaining_at(100) == 1400
    assert duration_seconds(timer, "focus") == 1500
    # and the phase still completes on the classic schedule
    timer.tick(1500)
    assert timer.phase == "short_break"
    assert timer.remaining_at(1500) == 300


def test_set_preset_while_paused_mid_phase_is_ignored():
    timer = Timer()
    timer.start(0)
    timer.pause(10)  # paused with 1490 left: not true idle
    timer.set_preset("deep")
    assert timer.preset == "classic"
    assert timer.remaining_at(999_999) == 1490
    assert duration_seconds(timer, "focus") == 1500


def test_set_preset_unknown_name_changes_nothing():
    timer = Timer()
    timer.set_preset("nope")
    assert timer.preset == "classic"
    assert timer.phase == "focus"
    assert timer.remaining_at(0) == 1500

    timer.set_preset("")
    assert timer.preset == "classic"
    assert timer.remaining_at(0) == 1500


def test_preset_applies_again_after_reset_to_idle():
    timer = Timer()
    timer.start(0)
    timer.pause(10)
    timer.set_preset("deep")  # ignored while paused mid-phase
    assert timer.remaining_at(0) == 1490
    timer.reset()  # true idle again
    timer.set_preset("deep")
    assert timer.preset == "deep"
    assert timer.remaining_at(0) == 3000


def test_completed_focus_minutes_follow_active_preset():
    timer = Timer(preset="deep")
    complete_current(timer, 0)
    assert entry_minutes(timer.history[0]) == 50

    mini = Timer(preset="mini")
    complete_current(mini, 0)
    assert entry_minutes(mini.history[0]) == 5


# ---------------------------------------------------------------- history


def test_history_keeps_full_list_beyond_ten_entries():
    timer = Timer(preset="mini")
    now = 0
    for i in range(12):
        assert timer.phase == "focus"
        now = complete_current(timer, now)
        assert timer.completed == i + 1
        assert timer.phase in ("short_break", "long_break")
        now = complete_current(timer, now)  # finish the break
    assert timer.completed == 12
    assert len(timer.history) == 12
    assert all(entry_minutes(e) == 5 for e in timer.history)


def test_break_completions_add_no_history():
    timer = Timer()
    now = complete_current(timer, 0)  # focus -> history 1
    now = complete_current(timer, now)  # short_break -> focus
    assert len(timer.history) == 1
    now = complete_current(timer, now)  # focus -> history 2
    assert len(timer.history) == 2
    assert timer.completed == 2


def test_history_entries_are_in_completion_order():
    timer = Timer()
    now = complete_current(timer, 0)  # classic 25 min focus completes
    # idle in short_break: switch preset, finish break, complete a mini focus
    timer.set_preset("mini")
    now = complete_current(timer, now)  # mini short break (60s)
    assert timer.phase == "focus"
    now = complete_current(timer, now)  # mini focus (5 min)
    assert [entry_minutes(e) for e in timer.history] == [25, 5]
