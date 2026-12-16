from pathlib import Path

from fastapi.testclient import TestClient

from events.schema import AGENT_ORCHESTRATOR, make_event
from monitor.app import create_app
from monitor.index import EventIndex
from monitor.titles import filename_title, suggest_title
from tests.test_monitor_runs import _collect, _queue_manager


def test_title_ignores_boilerplate_and_code_and_prefers_heading():
    assert (
        suggest_title("# Ticket\nIntro\n## API für Gäste\nDetails") == "API für Gäste"
    )
    assert suggest_title("```\n# ignored\n```\n# Aufgabe\n- Fix login") == "Fix login"
    assert suggest_title("# Task\n## Requirements\n") == ""
    assert len(suggest_title("A" * 200)) <= 100


def test_legacy_titles_remove_uuid_and_keep_acronyms():
    prefix = "8a454431-4d82-4534-8ea4-056ac04b6835-"
    assert filename_title(prefix + "fix_API-login.md", "abc") == "Fix API login"
    assert filename_title(prefix + "ticket.md", "123456789") == "Run 12345678"
    assert filename_title(None, "abc") == "Run abc"


async def test_local_title_survives_restart_search_and_repair_without_publication(
    tmp_path: Path,
):
    manager = _queue_manager(tmp_path)
    events = []
    manager.publisher = _collect(events)
    handle = await manager.start(
        ticket="# Task\n## Benutzer prüfen\nPrivate body", repo="target-a"
    )
    assert handle.run_title == "Benutzer prüfen"
    assert "Benutzer" not in str(events)
    assert "Private body" not in str(events)
    assert handle.ticket_path.name == f"{handle.task_id}-ticket.md"
    manager._record(handle, "exited", exit_code=1)
    manager._runs.clear()
    manager.restore()
    manager.publisher = _collect(events)
    repair = await manager.repair(handle.task_id)
    assert repair.run_title == "Benutzer prüfen"
    assert repair.ticket_path.name == f"{repair.task_id}-ticket.md"
    index = EventIndex()
    for key, subject, payload in events:
        index.ingest(make_event(key, AGENT_ORCHESTRATOR, subject, payload))
    client = TestClient(create_app(index=index, runs=manager))
    home = client.get("/", params={"q": "Benutzer prüfen"}).text
    assert "Benutzer prüfen</a>" in home
    assert f"Repair of {handle.task_id[:8]}" in home
    assert "<h1>Benutzer prüfen</h1>" in client.get(f"/tasks/{repair.task_id}").text


def test_manual_title_wins_is_escaped_and_not_in_filename(tmp_path: Path):
    manager = _queue_manager(tmp_path)
    client = TestClient(create_app(index=EventIndex(), runs=manager))
    events = []
    manager.publisher = _collect(events)
    res = client.post(
        "/tasks",
        data={
            "token": client.app.state.command_token,
            "run_title": "Fix <API>",
            "ticket": "# Other",
            "repo": "target-a",
        },
    )
    assert "Fix &lt;API&gt;" in res.text
    assert "Fix" not in str(events)
