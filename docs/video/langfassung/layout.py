"""Render offline reference frames and print the director's copy. No host UI."""

import base64
import json
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from playwright.sync_api import sync_playwright
from preview import capture_form, encode

BASE = Path(__file__).resolve().parent
PROJECT = BASE.parents[2]
WORK = BASE.parent / "build" / "langfassung"
OUTPUT = BASE.parent / "dist"
MONITOR = PROJECT / "monitor"
TIMER = PROJECT / "examples" / "pomodoro" / "pomodoro"


def data_url(path, content_type):
    data = base64.b64encode(path.read_bytes()).decode()
    return f"data:{content_type};base64,{data}"


def captures(browser, timings):
    page = browser.new_page(viewport={"width": 1280, "height": 720}, offline=True, device_scale_factor=1.5)
    env = Environment(loader=FileSystemLoader(TIMER / "templates"), autoescape=True)
    fragment = env.get_template("partials/timer.html")
    for title, phase, seconds, number in [
        ("Fokus", "focus", 1500, 1), ("Lange Pause", "long_break", 900, 4)
    ]:
        body = fragment.render(
            phase=phase, phase_label=title, remaining=seconds, round_no=number, completed=0,
            preset="classic", time_display=f"{seconds // 60}:00", ring_radius=52,
            ring_circumference=326.73, ring_offset=326.73, running=False, history=[],
        )
        page.set_content("<!doctype html><style>"+(TIMER / "static/app.css").read_text()+"</style>"+body)
        page.locator("#timer").screenshot(path=WORK / (phase+".png"))
    env = Environment(loader=FileSystemLoader(MONITOR / "templates"), autoescape=True)
    styles = "".join((MONITOR / "static" / f).read_text() for f in
                     ("app.css", "css/workspace.css", "css/run.css"))
    body = env.get_template("partials/new_run.html").render(
        repos=[{"name":"pomodoro", "path":"examples/pomodoro", "test_hint":"pytest"},
               {"name":"pomodoro-film", "path":"examples/pomodoro-film", "test_hint":"pytest"}],
        examples=[{"name":"pomodoro-timer.md"}],
    ).replace('<script src="/static/js/new-run.js" defer></script>', "")
    page.set_content('<!doctype html><html data-theme="dark"><style>'+styles+'</style><main>'+body+'</main>')
    page.locator("#new-run").evaluate("el=>el.open=true")
    page.add_script_tag(content=(MONITOR / "static/js/new-run.js").read_text())
    capture_form(page, WORK, BASE / "kompakt.md", timings)
    page.evaluate("document.querySelectorAll('.focus-shot').forEach(e=>e.classList.remove('focus-shot'))")
    page.locator("#film").evaluate("el=>el.remove()")
    page.locator("#ticket").evaluate("el=>{el.scrollTop=0;el.setSelectionRange(0,0)}")
    assert page.locator("#run-review-mode").input_value() == "strict"
    assert not page.locator("#run-create-repo").is_checked()
    page.locator("#new-run").screenshot(path=WORK / "form.png")
    page.close()


def clock(t):
    return f"{round(t)//60:02}:{round(t)%60:02}"


def main():
    timings = json.loads((WORK / "timing.json").read_text())
    env = Environment(loader=FileSystemLoader(BASE), autoescape=select_autoescape(["html"]))
    env.filters["clock"] = clock
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        captures(browser, timings)
        data = env.get_template("buch.html").render(
            **timings, audio=data_url(OUTPUT / "NATSForge-Langfassung.m4a","audio/mp4"),
            figures={k:data_url(WORK / (k+".png"), "image/png") for k in ("focus","long_break","form")},
            ticket=(BASE / "kompakt.md").read_text(),
        )
        path = OUTPUT / "Drehbuch.html"
        path.write_text(data)
        page = browser.new_page(offline=True)
        page.goto(path.as_uri())
        page.wait_for_function("document.querySelector('audio').readyState >= 1")
        assert page.locator("article").count() == 36
        page.locator("article button").nth(9).click()
        page.wait_for_function("document.querySelector('audio').currentTime > 60")
        page.evaluate("document.querySelector('audio').pause()")
        page.emulate_media(media="print")
        page.pdf(path=OUTPUT / "Drehbuch.pdf", print_background=True, prefer_css_page_size=True)
        browser.close()
    encode(WORK, OUTPUT)


if __name__ == "__main__":
    main()
