"""Sidecar reads are sandboxed to allowed roots plus the event path."""

from pathlib import Path

from events.schema import AGENT_ORCHESTRATOR, AGENT_PLANNER, SUBJECTS, make_event
from monitor.sidecars import READ_CAP, read_sidecar


def test_reads_plan_under_meta(tmp_path: Path):
    task_id = "task-a"
    worktree_root = tmp_path / "worktrees"
    plan = worktree_root / "_meta" / task_id / "plan.md"
    plan.parent.mkdir(parents=True)
    plan.write_text("do the thing\n")
    events = [
        make_event(
            task_id,
            AGENT_PLANNER,
            SUBJECTS["factory.plan.published"],
            {"path": str(plan), "chars": 13},
        )
    ]
    assert read_sidecar("plan", events, worktree_root) == "do the thing\n"


def test_reads_ticket_at_created_path(tmp_path: Path):
    worktree_root = tmp_path / "worktrees"
    worktree_root.mkdir()
    ticket = tmp_path / "tickets" / "sample.md"
    ticket.parent.mkdir()
    ticket.write_text("implement add()\n")
    events = [
        make_event(
            "task-a",
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"ticketPath": str(ticket)},
        )
    ]
    assert (
        read_sidecar("ticket", events, worktree_root, ticket_roots=[tmp_path])
        == "implement add()\n"
    )


def test_denies_etc_passwd(tmp_path: Path):
    worktree_root = tmp_path / "worktrees"
    worktree_root.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("nope")
    events = [
        make_event(
            "task-a",
            AGENT_PLANNER,
            SUBJECTS["factory.plan.published"],
            {"path": str(secret)},
        )
    ]
    assert read_sidecar("plan", events, worktree_root) is None


def test_denies_other_task_ticket(tmp_path: Path):
    worktree_root = tmp_path / "worktrees"
    worktree_root.mkdir()
    ticket_a = tmp_path / "a.md"
    ticket_a.write_text("ticket A")
    events_b = [
        make_event(
            "task-b",
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"ticketPath": str(tmp_path / "b.md")},
        )
    ]
    assert (
        read_sidecar("ticket", events_b, worktree_root, ticket_roots=[tmp_path]) is None
    )
    # Even if we point kind=ticket at A's file via a forged plan path, ticket
    # reads only use this task's ticketPath.
    forged = [
        make_event(
            "task-b",
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"ticketPath": str(tmp_path / "b.md")},
        ),
        make_event(
            "task-b",
            AGENT_PLANNER,
            SUBJECTS["factory.plan.published"],
            {"path": str(ticket_a)},
        ),
    ]
    assert read_sidecar("ticket", forged, worktree_root, ticket_roots=[tmp_path]) is None


def test_missing_file_returns_none(tmp_path: Path):
    worktree_root = tmp_path / "worktrees"
    worktree_root.mkdir()
    events = [
        make_event(
            "task-a",
            AGENT_PLANNER,
            SUBJECTS["factory.plan.published"],
            {"path": str(worktree_root / "_meta" / "task-a" / "plan.md")},
        )
    ]
    assert read_sidecar("plan", events, worktree_root) is None


def test_truncates_over_cap(tmp_path: Path):
    worktree_root = tmp_path / "worktrees"
    plan = worktree_root / "_meta" / "task-a" / "plan.md"
    plan.parent.mkdir(parents=True)
    plan.write_bytes(b"a" * (READ_CAP + 50))
    events = [
        make_event(
            "task-a",
            AGENT_PLANNER,
            SUBJECTS["factory.plan.published"],
            {"path": str(plan)},
        )
    ]
    text = read_sidecar("plan", events, worktree_root)
    assert text is not None
    assert text.endswith("… truncated")
    assert len(text.encode()) > READ_CAP
    assert text.startswith("a" * 16)


def _ticket_events(path: Path) -> list[dict[str, object]]:
    return [
        make_event(
            "task-a",
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"ticketPath": str(path)},
        )
    ]


def test_denies_ticket_outside_allowed_roots(tmp_path: Path):
    worktree_root = tmp_path / "worktrees"
    worktree_root.mkdir()
    ticket = tmp_path / "ticket.md"
    ticket.write_text("implement add()\n")
    other_root = tmp_path / "other"
    other_root.mkdir()
    events = _ticket_events(ticket)
    assert read_sidecar("ticket", events, worktree_root, ticket_roots=[other_root]) is None


def test_denies_ticket_without_configured_roots(tmp_path: Path):
    worktree_root = tmp_path / "worktrees"
    worktree_root.mkdir()
    ticket = tmp_path / "ticket.md"
    ticket.write_text("implement add()\n")
    assert read_sidecar("ticket", _ticket_events(ticket), worktree_root) is None


def test_denies_forged_ticket_path_outside_roots(tmp_path: Path):
    worktree_root = tmp_path / "worktrees"
    worktree_root.mkdir()
    forged = _ticket_events(Path("/etc/passwd"))
    assert read_sidecar("ticket", forged, worktree_root, ticket_roots=[tmp_path]) is None


def test_denies_ticket_symlink_escaping_allowed_root(tmp_path: Path):
    worktree_root = tmp_path / "worktrees"
    worktree_root.mkdir()
    allowed = tmp_path / "tickets"
    allowed.mkdir()
    outside = tmp_path / "outside.md"
    outside.write_text("secret\n")
    link = allowed / "link.md"
    link.symlink_to(outside)
    events = _ticket_events(link)
    assert read_sidecar("ticket", events, worktree_root, ticket_roots=[allowed]) is None
