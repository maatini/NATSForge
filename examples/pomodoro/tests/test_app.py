"""HTTP tests for the Pomodoro HTMX app (``pomodoro/app.py``).

Apps are built via ``create_app(clock=fake)`` with a controllable fake
clock, so no test ever sleeps. Fragment assertions parse HTML
attributes instead of string-matching attribute order.
"""

import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pomodoro.app import create_app


# ---------------------------------------------------------------- helpers


class FakeClock:
    def __init__(self, now=0.0):
        self.now = float(now)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def make_client(start=0.0):
    clock = FakeClock(start)
    client = TestClient(create_app(clock=clock))
    return client, clock


class FragmentParser(HTMLParser):
    """Collect ``<main id="timer">`` attrs and hx-post targets."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.main_attrs = []
        self.hx_posts = set()
        self.buttons = []  # (attrs dict, text)
        self._current_button = None

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag == "main" and attr.get("id") == "timer":
            self.main_attrs.append(attr)
        if attr.get("hx-post"):
            self.hx_posts.add(attr["hx-post"])
        if tag == "button":
            self._current_button = (attr, [])

    def handle_data(self, data):
        if self._current_button is not None:
            self._current_button[1].append(data)

    def handle_endtag(self, tag):
        if tag == "button" and self._current_button is not None:
            attr, parts = self._current_button
            self.buttons.append((attr, "".join(parts).strip()))
            self._current_button = None


def parse(html):
    parser = FragmentParser()
    parser.feed(html)
    return parser


def timer_attrs(html):
    parser = parse(html)
    assert len(parser.main_attrs) == 1, (
        f"expected exactly one <main id=\"timer\">, "
        f"found {len(parser.main_attrs)} in: {html[:500]!r}"
    )
    return parser.main_attrs[0]


def assert_fragment(html):
    """Fragment contract: single root, no full-page scaffolding."""
    assert "<html" not in html.lower()
    assert "<!doctype" not in html.lower()
    attrs = timer_attrs(html)
    for name in (
        "data-phase",
        "data-running",
        "data-remaining",
        "data-round",
        "data-completed",
        "data-progress",
    ):
        assert name in attrs, f"missing {name} on #timer in {html[:500]!r}"
    assert attrs["data-phase"] in ("focus", "short_break", "long_break")
    assert attrs["data-running"] in ("true", "false")
    assert re.fullmatch(r"-?\d+", attrs["data-remaining"])
    assert int(attrs["data-remaining"]) >= 0
    assert 1 <= int(attrs["data-round"]) <= 4
    assert int(attrs["data-completed"]) >= 0
    assert 0.0 <= float(attrs["data-progress"]) <= 1.0
    # HTMX polling on the root itself
    assert attrs.get("hx-get") == "/timer"
    assert attrs.get("hx-trigger") == "every 1s"
    assert attrs.get("hx-swap") == "outerHTML"
    return attrs


def assert_attrs(html, *, phase=None, running=None, remaining=None,
                 round_=None, completed=None):
    attrs = assert_fragment(html)
    if phase is not None:
        assert attrs["data-phase"] == phase
    if running is not None:
        assert attrs["data-running"] == running
    if remaining is not None:
        assert int(attrs["data-remaining"]) == remaining
    if round_ is not None:
        assert int(attrs["data-round"]) == round_
    if completed is not None:
        assert int(attrs["data-completed"]) == completed
    return attrs


# ---------------------------------------------------------------- GET /


def test_index_returns_full_page_with_fragment():
    client, _ = make_client()
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers.get("content-type", "")
    html = response.text
    # full page, embedding the fragment root
    assert "<html" in html.lower()
    attrs = assert_fragment_without_html_check(html)
    assert attrs["data-phase"] == "focus"
    assert attrs["data-running"] == "false"
    assert int(attrs["data-remaining"]) == 1500
    assert int(attrs["data-round"]) == 1
    assert int(attrs["data-completed"]) == 0
    assert float(attrs["data-progress"]) == 0.0


def assert_fragment_without_html_check(html):
    attrs = timer_attrs(html)
    assert attrs.get("hx-get") == "/timer"
    assert attrs.get("hx-trigger") == "every 1s"
    assert attrs.get("hx-swap") == "outerHTML"
    return attrs


def test_index_has_german_labels_and_controls():
    client, _ = make_client()
    html = client.get("/").text
    # initial phase label (status as text, not colour only)
    assert "Fokus" in html
    for label in ("Start", "Pause", "Zurücksetzen", "Überspringen"):
        assert label in html, f"missing button label {label!r}"
    for chip in ("Klassik", "Tief", "Kurz"):
        assert chip in html, f"missing preset chip {chip!r}"
    # buttons/forms post to their routes targeting the root fragment
    parser = parse(html)
    for route in ("/timer/start", "/timer/pause", "/timer/reset", "/timer/skip"):
        assert route in html, f"no control posting to {route}"
        assert route in parser.hx_posts or f'hx-post="{route}"' in html
    assert "/timer/preset" in html
    assert "deep" in html and "mini" in html and "classic" in html


def test_phase_labels_for_breaks_appear_in_fragment():
    client, _ = make_client()
    # focus -> (skip) short break shows its German label
    html = client.post("/timer/skip").text
    assert_attrs(html, phase="short_break")
    assert "Kurze Pause" in html
    # drive to the long break with the mini preset via skip cycles:
    html = client.post("/timer/preset", data={"preset": "mini"}).text
    # (we are idle in the break at full duration, so the preset applies)
    # then skip through: break->F2->break->F3->break->F4->long break (6 skips)
    for _ in range(6):
        html = client.post("/timer/skip").text
    assert_attrs(html, phase="long_break", round_=4)
    assert "Lange Pause" in html


def test_index_loads_pinned_htmx_cdn_stylesheet_and_title_script():
    client, _ = make_client()
    html = client.get("/").text
    script_match = re.search(r'src="([^"]*htmx[^"]*)"', html)
    assert script_match, "HTMX CDN <script> tag missing"
    # pinned version, e.g. htmx.org@2.0.4 or htmx/2.0.4
    assert re.search(r"\d+\.\d+(\.\d+)?", script_match.group(1)), (
        f"HTMX src has no pinned version: {script_match.group(1)}"
    )
    assert "/static/app.css" in html, "stylesheet link to /static/app.css missing"
    # inline script keeping document.title in sync with remaining time
    assert "document.title" in html
    assert "Pomodoro" in html
    assert "htmx:afterSwap" in html


def test_index_shows_mmss_time_and_progress_ring():
    client, _ = make_client()
    html = client.get("/").text
    assert "25:00" in html
    assert "<svg" in html.lower()
    assert "<circle" in html.lower()


def test_preset_chips_have_aria_pressed_with_classic_active_initially():
    client, _ = make_client()
    parser = parse(client.get("/").text)
    chips = {}
    for attrs, text in parser.buttons:
        if text in ("Klassik", "Tief", "Kurz"):
            chips[text] = attrs.get("aria-pressed")
    assert set(chips) == {"Klassik", "Tief", "Kurz"}, (
        f"preset chips not found as buttons: {chips}"
    )
    assert chips["Klassik"] == "true"
    assert chips["Tief"] == "false"
    assert chips["Kurz"] == "false"


# ---------------------------------------------------------------- GET /timer


def test_get_timer_returns_only_fragment():
    client, clock = make_client()
    response = client.get("/timer")
    assert response.status_code == 200
    assert_attrs(
        response.text, phase="focus", running="false", remaining=1500,
        round_=1, completed=0,
    )


def test_get_timer_reflects_running_countdown():
    client, clock = make_client()
    client.post("/timer/start")
    clock.advance(61)
    html = client.get("/timer").text
    attrs = assert_attrs(html, phase="focus", running="true", remaining=1439)
    assert float(attrs["data-progress"]) == pytest.approx(61 / 1500)
    assert "23:59" in html


def test_tick_before_display_shows_phase_completion():
    client, clock = make_client()
    client.post("/timer/start")
    clock.advance(1500)  # exactly the focus deadline, no request in between
    html = client.get("/timer").text
    assert_attrs(
        html, phase="short_break", running="false", remaining=300,
        round_=1, completed=1,
    )


def test_tick_before_display_after_long_absence_single_transition():
    client, clock = make_client()
    client.post("/timer/start")
    clock.advance(10 * 1500)
    html = client.get("/timer").text
    # only one transition despite the long jump; next phase not auto-started
    assert_attrs(html, phase="short_break", running="false", remaining=300,
                 completed=1)


def test_apps_are_isolated():
    client_a, clock_a = make_client()
    client_b, _ = make_client()
    client_a.post("/timer/start")
    clock_a.advance(120)
    assert_attrs(client_a.get("/timer").text, running="true", remaining=1380)
    assert_attrs(client_b.get("/timer").text, running="false", remaining=1500)


def test_create_app_without_clock_uses_real_default():
    client = TestClient(create_app())
    assert_attrs(client.get("/timer").text, phase="focus", remaining=1500)


# ---------------------------------------------------------------- POST actions


def test_post_start_returns_running_fragment():
    client, _ = make_client()
    response = client.post("/timer/start")
    assert response.status_code == 200
    assert_attrs(response.text, phase="focus", running="true", remaining=1500)


def test_post_pause_freezes_remaining():
    client, clock = make_client()
    client.post("/timer/start")
    clock.advance(10)
    response = client.post("/timer/pause")
    assert_attrs(response.text, running="false", remaining=1490)
    clock.advance(5000)
    # polling must not decay a paused timer
    assert_attrs(client.get("/timer").text, running="false", remaining=1490,
                 phase="focus")


def test_post_pause_when_idle_is_noop():
    client, _ = make_client()
    assert_attrs(client.post("/timer/pause").text, running="false",
                 remaining=1500, phase="focus")


def test_post_reset_from_running_break_preserves_completed():
    client, clock = make_client()
    client.post("/timer/start")
    clock.advance(1500)
    client.get("/timer")  # tick into short_break, completed=1
    client.post("/timer/start")  # run the break
    clock.advance(42)
    response = client.post("/timer/reset")
    assert_attrs(response.text, phase="focus", running="false", remaining=1500,
                 round_=1, completed=1)


def test_post_skip_from_focus_without_counting():
    client, _ = make_client()
    response = client.post("/timer/skip")
    assert_attrs(response.text, phase="short_break", running="false",
                 remaining=300, round_=1, completed=0)
    response = client.post("/timer/skip")
    assert_attrs(response.text, phase="focus", running="false",
                 remaining=1500, round_=2, completed=0)


def test_post_skip_while_running():
    client, clock = make_client()
    client.post("/timer/start")
    clock.advance(300)
    response = client.post("/timer/skip")
    assert_attrs(response.text, phase="short_break", running="false",
                 remaining=300, completed=0)


def test_post_start_resumes_after_pause():
    client, clock = make_client()
    client.post("/timer/start")
    clock.advance(60)
    client.post("/timer/pause")
    clock.advance(10_000)
    response = client.post("/timer/start")
    assert_attrs(response.text, running="true", remaining=1440)
    clock.advance(60)
    assert_attrs(client.get("/timer").text, running="true", remaining=1380)


# ---------------------------------------------------------------- presets over HTTP


def test_post_preset_deep_while_idle_changes_remaining():
    client, _ = make_client()
    response = client.post("/timer/preset", data={"preset": "deep"})
    assert response.status_code == 200
    assert_attrs(response.text, phase="focus", running="false", remaining=3000)


def test_post_preset_mini_and_back_to_classic():
    client, _ = make_client()
    assert_attrs(client.post("/timer/preset", data={"preset": "mini"}).text,
                 remaining=300, phase="focus")
    assert_attrs(client.post("/timer/preset", data={"preset": "classic"}).text,
                 remaining=1500, phase="focus")


def test_post_preset_unknown_is_ignored():
    client, _ = make_client()
    assert_attrs(client.post("/timer/preset", data={"preset": "bogus"}).text,
                 remaining=1500, phase="focus", running="false")


def test_post_preset_while_running_is_ignored():
    client, clock = make_client()
    client.post("/timer/start")
    clock.advance(100)
    response = client.post("/timer/preset", data={"preset": "deep"})
    assert_attrs(response.text, running="true", remaining=1400)


def test_post_preset_while_paused_mid_phase_is_ignored():
    client, clock = make_client()
    client.post("/timer/start")
    clock.advance(10)
    client.post("/timer/pause")
    assert_attrs(client.post("/timer/preset", data={"preset": "deep"}).text,
                 running="false", remaining=1490)


def test_preset_chip_aria_pressed_follows_active_preset():
    client, _ = make_client()
    client.post("/timer/preset", data={"preset": "deep"})
    parser = parse(client.get("/timer").text)
    chips = {text: attrs.get("aria-pressed")
             for attrs, text in parser.buttons
             if text in ("Klassik", "Tief", "Kurz")}
    assert chips.get("Tief") == "true"
    assert chips.get("Klassik") == "false"


# ---------------------------------------------------------------- full HTTP cycle


def test_full_cycle_reaches_long_break_after_four_focus_phases():
    client, clock = make_client()
    client.post("/timer/preset", data={"preset": "mini"})

    for round_no in (1, 2, 3):
        client.post("/timer/start")
        clock.advance(300)
        assert_attrs(client.get("/timer").text, phase="short_break",
                     running="false", remaining=60, round_=round_no,
                     completed=round_no)
        client.post("/timer/start")
        clock.advance(60)
        assert_attrs(client.get("/timer").text, phase="focus",
                     running="false", remaining=300, round_=round_no + 1,
                     completed=round_no)

    client.post("/timer/start")
    clock.advance(300)
    assert_attrs(client.get("/timer").text, phase="long_break",
                 running="false", remaining=180, round_=4, completed=4)

    client.post("/timer/start")
    clock.advance(180)
    assert_attrs(client.get("/timer").text, phase="focus",
                 running="false", remaining=300, round_=1, completed=4)


# ---------------------------------------------------------------- history rendering


def test_history_empty_state_initially():
    client, _ = make_client()
    html = client.get("/timer").text
    assert "Noch keine abgeschlossenen Sitzungen" in html


def test_history_entry_after_completed_focus():
    client, clock = make_client()
    client.post("/timer/start")
    clock.advance(1500)
    html = client.get("/timer").text
    assert_attrs(html, phase="short_break", completed=1)
    assert re.search(r"25\s*Min\s*Fokus", html), (
        f"history entry like '25 Min Fokus' missing in {html[:800]!r}"
    )
    assert "Noch keine abgeschlossenen Sitzungen" not in html


def test_history_display_capped_at_ten_entries():
    client, clock = make_client()
    client.post("/timer/preset", data={"preset": "mini"})

    def finish_current_phase(duration):
        client.post("/timer/start")
        clock.advance(duration)
        return client.get("/timer").text

    html = ""
    for _ in range(12):
        html = finish_current_phase(300)  # focus completes
        attrs = assert_fragment(html)
        break_duration = 180 if attrs["data-phase"] == "long_break" else 60
        html = finish_current_phase(break_duration)

    assert_attrs(html, phase="focus", completed=12)
    entries = re.findall(r"\d+\s*Min\s*Fokus", html)
    assert len(entries) == 10, f"expected 10 displayed entries, got {entries!r}"


# ---------------------------------------------------------------- static CSS


def test_static_css_served_with_phase_accents_and_media_features():
    client, _ = make_client()
    response = client.get("/static/app.css")
    assert response.status_code == 200
    css = response.text
    assert "--accent" in css
    for phase in ("focus", "short_break", "long_break"):
        assert re.search(
            rf"data-phase\s*=\s*[\"']?{phase}\b", css
        ), f"no per-phase accent selector for {phase}"
    assert "prefers-color-scheme" in css and "dark" in css
    assert "prefers-reduced-motion" in css
    assert "tabular-nums" in css


def test_static_css_card_touch_targets_and_width():
    client, _ = make_client()
    css = client.get("/static/app.css").text
    assert "26rem" in css or "416px" in css  # card max ~26rem
    assert "44px" in css  # touch targets >= 44px


def test_requirements_file_lists_runtime_and_test_dependencies():
    requirements = Path(__file__).resolve().parent.parent / "requirements.txt"
    assert requirements.is_file(), "requirements.txt missing at project root"
    text = requirements.read_text(encoding="utf-8").lower()
    for package in ("fastapi", "uvicorn", "jinja2", "pytest", "httpx"):
        assert package in text, f"{package} missing from requirements.txt"
