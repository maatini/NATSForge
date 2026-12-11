"""Pure Pomodoro timer state machine.

Never reads a clock and does no I/O: every time-dependent method
receives ``now`` (monotonic seconds) from the caller.
"""

PRESETS = {
    "classic": {"focus": 25 * 60, "short_break": 5 * 60, "long_break": 15 * 60},
    "deep": {"focus": 50 * 60, "short_break": 10 * 60, "long_break": 20 * 60},
    "mini": {"focus": 5 * 60, "short_break": 1 * 60, "long_break": 3 * 60},
}


class Timer:
    def __init__(self, preset="classic"):
        if preset not in PRESETS:
            preset = "classic"
        self.preset = preset
        self.durations = dict(PRESETS[preset])
        self.phase = "focus"
        self.running = False
        self.round = 1
        self.completed = 0
        self.history = []
        self._remaining = float(self.durations["focus"])
        self._deadline = None

    # -- derived values -------------------------------------------------

    def _remaining_float(self, now):
        if self.running:
            return max(0.0, float(self._deadline - now))
        return max(0.0, float(self._remaining))

    def remaining_at(self, now):
        return int(self._remaining_float(now))

    def progress_at(self, now):
        total = self.durations[self.phase]
        if not total:
            return 0.0
        remaining = self._remaining_float(now)
        progress = 1.0 - (remaining / total)
        return min(1.0, max(0.0, progress))

    # -- transitions ------------------------------------------------------

    def _go_next(self):
        if self.phase == "focus":
            self.phase = "long_break" if self.round == 4 else "short_break"
        elif self.phase == "short_break":
            self.phase = "focus"
            self.round += 1
        elif self.phase == "long_break":
            self.phase = "focus"
            self.round = 1

    def _become_idle_ready(self):
        self.running = False
        self._deadline = None
        self._remaining = float(self.durations[self.phase])

    def _advance_if_due(self, now):
        if not self.running or self._deadline is None:
            return
        if now < self._deadline:
            return
        if self.phase == "focus":
            self.completed += 1
            self.history.append({"minutes": self.durations["focus"] // 60})
        self._go_next()
        self._become_idle_ready()

    # -- controls ---------------------------------------------------------

    def start(self, now):
        if self.running:
            return
        self._deadline = float(now) + float(self._remaining)
        self.running = True

    def pause(self, now):
        if not self.running:
            return
        self._remaining = self._remaining_float(now)
        self.running = False
        self._deadline = None

    def tick(self, now):
        self._advance_if_due(now)

    def reset(self):
        self.phase = "focus"
        self.round = 1
        self._become_idle_ready()

    def skip(self):
        self._go_next()
        self._become_idle_ready()

    def set_preset(self, name):
        if name not in PRESETS:
            return
        if self.running:
            return
        if float(self._remaining) != float(self.durations[self.phase]):
            return
        self.preset = name
        self.durations = dict(PRESETS[name])
        self._remaining = float(self.durations[self.phase])
