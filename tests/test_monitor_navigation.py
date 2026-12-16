"""Project navigation with stable counts is a pure projection of evidence."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from events.schema import AGENT_ORCHESTRATOR, SUBJECTS, make_event
from monitor.app import create_app
from monitor.dashboard import project_navigation
from monitor.index import EventIndex
from monitor.runs import RunManager
from monitor.status import TaskSummary
from orchestrator.outcome import decide_outcome

NOW = "2026-12-10T12:00:00+00:00"


def _summary(
    task_id: str,
    repo: str = "/repos/alpha",
    *,
    ticket: str = "ticket.md",
    created_at: str = NOW,
    gate: str = "passed",
    review: str = "passed",
) -> TaskSummary:
    return TaskSummary(
        task_id=task_id,
        created_at=created_at,
        ticket_path=f"/tickets/{ticket}",
        repo=repo,
        worktree=None,
        stage="done",
        gate=gate,
        review=review,
        repairs=0,
        event_count=1,
        completed=True,
        roles=(),
        ticket_name=ticket,
        outcome=decide_outcome(
            strategy_id="implement",
            completed=True,
            gate=gate,
            review=review,
            sealed=True,
            human_approved=False,
            aborted=False,
        ),
    )


def test_project_navigation_counts_runs_for_configured_projects():
    tasks = [
        _summary(
            "alpha-new",
            "/repos/alpha",
            ticket="new.md",
            created_at="2026-12-10T11:00:00+00:00",
        ),
        _summary("beta-1", "/repos/beta", ticket="beta.md"),
        _summary(
            "alpha-old",
            "/repos/alpha",
            ticket="old.md",
            created_at="2026-12-10T10:00:00+00:00",
        ),
    ]
    groups = project_navigation(
        tasks,
        ["beta", "alpha", "empty"],
        current_task_id="alpha-old",
        selected_repo="alpha",
    )
    assert [group["name"] for group in groups] == ["beta", "alpha", "empty"]
    by_name = {group["name"]: group for group in groups}
    assert by_name["alpha"]["run_count"] == 2
    assert "runs" not in by_name["alpha"]
    assert by_name["alpha"]["selected"] is True
    assert by_name["alpha"]["href"] == "/?repo=alpha"
    assert by_name["empty"]["run_count"] == 0
    assert by_name["empty"]["selected"] is False
    assert by_name["beta"]["selected"] is False


def test_project_navigation_adds_task_projects_and_unassigned_runs():
    tasks = [
        _summary("gamma-1", "/repos/gamma"),
        _summary("orphan-1", ""),
    ]
    groups = project_navigation(tasks, ["alpha"])
    assert [group["name"] for group in groups] == ["alpha", "Unassigned", "gamma"]
    by_name = {group["name"]: group for group in groups}
    assert by_name["Unassigned"]["repo"] == ""
    assert by_name["Unassigned"]["href"] == "/"
    assert by_name["Unassigned"]["run_count"] == 1


def _client(tmp_path: Path) -> tuple[TestClient, EventIndex]:
    factory = tmp_path / "factory"
    (factory / "targets" / "alpha").mkdir(parents=True)
    (factory / "targets" / "empty").mkdir()
    manager = RunManager(
        factory_root=factory,
        worktree_root=tmp_path / "wt",
        nats_url="nats://example:4222",
    )
    index = EventIndex()
    for task_id, repo, ticket in [
        ("alpha-1", "/repos/alpha", "alpha.md"),
        ("beta-1", "/repos/beta", "beta.md"),
    ]:
        events = [
            make_event(
                task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS["factory.task.created"],
                {"ticketPath": f"/tickets/{ticket}", "repo": repo},
            ),
            make_event(
                task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS["factory.gate.rejected"],
                {"reason": "red"},
            ),
            make_event(
                task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS["factory.task.completed"],
                {"gate": "rejected", "review": "missing"},
            ),
        ]
        for event in events:
            index.ingest(event)
    return TestClient(create_app(index=index, runs=manager)), index


def test_sidebar_only_shows_projects_and_counts(tmp_path: Path):
    client, _index = _client(tmp_path)
    nav = client.get("/").text.split("</nav>", 1)[0]
    assert "<h2>Projects</h2>" in nav
    assert "/tasks/" not in nav
    assert (
        nav.index('data-project="alpha"')
        < nav.index('data-project="empty"')
        < nav.index('data-project="beta"')
    )
    assert nav.count('<span class="nav-run-count">1</span>') == 2
    assert 'href="/?repo=empty"' in nav
    assert '<span class="nav-run-count">0</span>' in nav
    detail = client.get("/tasks/alpha-1").text
    assert (
        'aria-current="true"'
        in detail.split('data-project="alpha"')[1].split("</section>")[0]
    )
    assert "<h1>Alpha</h1>" in detail


def test_dashboard_refresh_keeps_project_totals_independent_of_filters(tmp_path: Path):
    client, index = _client(tmp_path)
    page = client.get("/").text
    assert page.count('id="nav-projects"') == 1
    assert "hx-swap-oob" not in page
    index.ingest(
        make_event(
            "alpha-2",
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"ticketPath": "/tickets/new.md", "repo": "/repos/alpha"},
        )
    )
    for query in ("repo=alpha", "q=no-match", "status=failed"):
        partial = client.get("/partials/tasks?" + query).text
        assert partial.count('id="nav-projects"') == 1
        tree = partial.split('id="nav-projects"', 1)[1]
        assert 'hx-swap-oob="outerHTML"' in tree
        assert '<span class="nav-run-count">2</span>' in tree
        assert '<span class="nav-run-count">1</span>' in tree
        assert "/tasks/" not in tree
