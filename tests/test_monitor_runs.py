"""Starting runs from the monitor: validation, sidecar ticket, process console."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from events.schema import AGENT_ORCHESTRATOR, SUBJECTS, make_event
from monitor.app import create_app
from monitor.index import EventIndex
from monitor.runs import (
    RunHandle,
    RunManager,
    RunRequestError,
    discover_repos,
    scaffold_target_repo,
    slugify,
    validate_repo_name,
)
from monitor.scaffolding import detect_target_stack
from orchestrator.changeset import ignored_paths
from orchestrator.target_contract import load_contract
from orchestrator.worktree import ensure_git_repo


def _factory(tmp_path: Path) -> Path:
    factory = tmp_path / "factory"
    (factory / "targets" / "target-a").mkdir(parents=True)
    (factory / "targets" / "target-b").mkdir()
    (factory / "targets" / "README.md").write_text("not a repo")
    return factory


def _manager(tmp_path: Path, code: str = "print('hello from run')") -> RunManager:
    return RunManager(
        factory_root=_factory(tmp_path),
        worktree_root=tmp_path / "wt",
        nats_url="nats://example:4222",
        command_prefix=(sys.executable, "-c", code),
    )


def _collect(store: list) -> object:
    async def publish(task_id: str, subject: str, payload: dict) -> None:
        store.append((task_id, subject, payload))

    return publish


def test_discover_repos_lists_directories_only(tmp_path: Path):
    extra = tmp_path / "other"
    extra.mkdir()
    options = discover_repos(_factory(tmp_path), str(extra))
    assert [option.name for option in options] == ["target-a", "target-b", "other"]
    assert all(option.path.is_dir() for option in options)


def test_discover_repos_skips_duplicate_names(tmp_path: Path):
    factory = _factory(tmp_path)
    twin = tmp_path / "nested" / "target-a"
    twin.mkdir(parents=True)
    options = discover_repos(factory, str(twin))
    assert [option.name for option in options] == ["target-a", "target-b"]


def test_slugify_strips_path_unfriendly_characters():
    assert slugify("Add slugify!.md") == "add-slugify-md"
    assert slugify("") == "ticket"


def test_scaffold_target_repo_writes_python_pytest_scaffold(tmp_path: Path):
    factory = _factory(tmp_path)
    target = scaffold_target_repo(factory, "target-pomodoro")
    assert target == factory / "targets" / "target-pomodoro"
    assert (target / "pytest.ini").read_text() == (
        "[pytest]\npythonpath = .\ntestpaths = tests\n"
    )
    assert (target / ".gitignore").read_text() == (
        "__pycache__/\n*.py[cod]\n.pytest_cache/\n.venv/\n"
    )
    assert (target / "tests" / "__init__.py").read_text() == ""
    contract = load_contract(target)
    assert contract == load_contract(factory / "targets/target-a")
    assert contract.builtin_pytest
    assert contract.command[-2:] == ("pytest", "-q")
    assert contract.green_exit_codes == (0,)
    assert contract.tester_red_exit_codes == (0, 5)
    assert contract.write_roots == ("tests",)
    assert not (target / ".git").exists()
    # The new folder joins the discoverable repos for the next form render.
    assert "target-pomodoro" in [o.name for o in discover_repos(factory)]


@pytest.mark.parametrize(
    "stack, marker, command_tail, write_roots, ignored_allow",
    [
        # mvn/cargo test create target/ and npm installs create
        # node_modules/ inside the worktree; without an explicit
        # [gate].ignored_allow the deterministic gate would reject its
        # own build byproducts as "ignored file in changeset".
        ("go", "go.mod", ("go", "test", "./..."), (".",), ()),
        ("java", "pom.xml", ("mvn", "test"), ("src/test",), ("target/",)),
        ("node", "package.json", ("npm", "test"), ("tests",), ("node_modules/", "dist/")),
        ("rust", "Cargo.toml", ("cargo", "test"), ("tests",), ("target/",)),
    ],
)
def test_scaffold_target_repo_writes_stack_preset(
    tmp_path: Path,
    stack: str,
    marker: str,
    command_tail: tuple,
    write_roots: tuple,
    ignored_allow: tuple,
):
    factory = _factory(tmp_path)
    target = scaffold_target_repo(factory, f"target-{stack}", stack)
    assert (target / marker).is_file()
    assert (target / ".gitignore").is_file()
    contract = load_contract(target)
    assert contract.command == command_tail
    assert contract.green_exit_codes == (0,)
    assert contract.write_roots == write_roots
    assert contract.ignored_allow == ignored_allow


@pytest.mark.parametrize(
    "stack, byproduct",
    [
        ("java", "target/classes/factory/App.class"),
        ("node", "node_modules/left-pad/index.js"),
        ("node", "dist/main.js"),
        ("rust", "target/debug/web-app"),
    ],
)
def test_scaffold_contract_allows_stack_build_byproducts(
    tmp_path: Path, stack: str, byproduct: str
):
    """The gate rejects ignored files; the scaffold must allow its own builds.

    Regression for a Java run that passed `mvn test` but failed the gate
    with "ignored file in changeset: target/": the generated contract
    declared no ignored_allow, so the gate flagged the byproducts of its
    own test command.
    """
    factory = _factory(tmp_path)
    target = scaffold_target_repo(factory, f"target-{stack}", stack)
    ensure_git_repo(target)
    artifact = target / byproduct
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text("byproduct\n")
    contract = load_contract(target)
    assert ignored_paths(target) != ()
    assert ignored_paths(target, contract.ignored_allow) == ()


@pytest.mark.parametrize(
    "ticket, expected",
    [
        ("Baue ein Go-Spiel, Gate ist go test", "go"),
        ("impl in Go with a go.mod", "go"),
        ("Java Spring Boot service with Maven", "java"),
        ("Node.js + TypeScript frontend, npm test", "node"),
        ("Rust CLI, run cargo test", "rust"),
        ("Pomodoro mit FastAPI und pytest", "python"),
        ("uses pom.xml for the build", "java"),
        ("# Ticket\nBaue eine kleine App.", "python"),
        ("", "python"),
    ],
)
def test_detect_target_stack_from_ticket(ticket: str, expected: str):
    assert detect_target_stack(ticket) == expected


def test_scaffold_refuses_marker_contradicting_ticket_stack(tmp_path: Path):
    factory = _factory(tmp_path)
    existing = factory / "targets" / "target-confused"
    existing.mkdir()
    (existing / "go.mod").write_text("module confused\n")
    with pytest.raises(RunRequestError, match="already declares a go stack"):
        scaffold_target_repo(factory, "target-confused", "python")
    assert not (existing / "factory.toml").exists()


def test_scaffold_target_repo_is_idempotent_and_never_overwrites(tmp_path: Path):
    factory = _factory(tmp_path)
    existing = factory / "targets" / "target-custom"
    (existing / "tests").mkdir(parents=True)
    (existing / "pytest.ini").write_text("[pytest]\ncustom = 1\n")
    (existing / "keep.txt").write_text("mine\n")
    (existing / "factory.toml").write_text("# my contract\n")
    target = scaffold_target_repo(factory, "target-custom")
    assert target == existing
    assert (target / "pytest.ini").read_text() == "[pytest]\ncustom = 1\n"
    assert (target / "keep.txt").read_text() == "mine\n"
    assert (target / "factory.toml").read_text() == "# my contract\n"
    assert (target / ".gitignore").is_file()
    assert (target / "tests" / "__init__.py").is_file()
    # Second call is a no-op.
    scaffold_target_repo(factory, "target-custom")
    assert (target / "keep.txt").read_text() == "mine\n"


@pytest.mark.parametrize(
    "bad",
    ["", " ", ".", "..", "../evil", "a/b", "a\\b", ".hidden", "-lead",
     "_lead", "UPPER", "mit Umlaut", "a b", "a" * 65],
)
def test_validate_repo_name_rejects_unsafe_names(bad: str):
    with pytest.raises(RunRequestError):
        validate_repo_name(bad)


@pytest.mark.parametrize(
    "good", ["target-pomodoro", "a", "9lives", "my_target-2", "a" * 64]
)
def test_validate_repo_name_accepts_safe_names(good: str):
    assert validate_repo_name(good) == good
    assert validate_repo_name(f"  {good}  ") == good


def test_create_project_scaffolds_and_becomes_selectable(tmp_path: Path):
    manager = _manager(tmp_path)
    repo = manager.create_project("target-pomodoro", "python")
    target = tmp_path / "factory" / "targets" / "target-pomodoro"
    assert repo.name == "target-pomodoro"
    assert repo.path == target.resolve()
    assert (target / "pytest.ini").is_file()
    assert (target / "tests" / "__init__.py").is_file()
    assert load_contract(target).builtin_pytest
    assert "target-pomodoro" in [option.name for option in manager.repos()]


@pytest.mark.parametrize("stack, marker", [
    ("go", "go.mod"),
    ("java", "pom.xml"),
    ("node", "package.json"),
    ("rust", "Cargo.toml"),
])
def test_create_project_uses_selected_stack(tmp_path: Path, stack: str, marker: str):
    manager = _manager(tmp_path)
    repo = manager.create_project(f"target-{stack}", stack)
    assert (repo.path / marker).is_file()
    assert (repo.path / "factory.toml").is_file()
    assert repo.test_hint


def test_create_project_refuses_existing_folder_without_touching_it(tmp_path: Path):
    manager = _manager(tmp_path)
    existing = tmp_path / "factory" / "targets" / "target-a"
    (existing / "keep.txt").write_text("mine\n")
    with pytest.raises(RunRequestError, match="already exists"):
        manager.create_project("target-a", "python")
    assert (existing / "keep.txt").read_text() == "mine\n"
    assert not (existing / "pytest.ini").exists()


@pytest.mark.parametrize("bad", ["", "../evil", "Bad Name", ".hidden"])
def test_create_project_rejects_bad_names(tmp_path: Path, bad: str):
    manager = _manager(tmp_path)
    with pytest.raises(RunRequestError, match="New target name"):
        manager.create_project(bad, "python")
    assert not (tmp_path / "factory" / "evil").exists()


def test_create_project_rejects_unknown_stack(tmp_path: Path):
    manager = _manager(tmp_path)
    with pytest.raises(RunRequestError, match="Stack must be one of"):
        manager.create_project("target-new", "cobol")
    assert not (tmp_path / "factory" / "targets" / "target-new").exists()


async def test_start_requires_existing_repo_and_never_scaffolds(tmp_path: Path):
    manager = _manager(tmp_path, "print('hello from run')")
    events: list = []
    manager.publisher = _collect(events)
    with pytest.raises(RunRequestError, match="Repository not allowed"):
        await manager.start(ticket="# Ticket\n", repo="target-missing")
    assert events == []
    assert not (tmp_path / "factory" / "targets" / "target-missing").exists()


async def test_start_runs_in_project_created_with_new_project(tmp_path: Path):
    manager = _manager(tmp_path, "print('hello from run')")
    events: list = []
    manager.publisher = _collect(events)
    repo = manager.create_project("target-pomodoro", "python")
    handle = await manager.start(
        ticket="# Pomodoro\nBaue einen Timer\n",
        repo=repo.name,
    )
    assert handle.process is not None
    await asyncio.wait_for(handle.process.wait(), timeout=10)
    assert handle.repo == repo.path
    payload = events[0][2]
    assert payload["repoName"] == "target-pomodoro"
    assert "repoCreated" not in payload
    assert "repoStack" not in payload
    assert payload["strategy"] == handle.extra["strategy"] == "auto"
    assert "--strategy" not in handle.extra["cmd"]


async def test_stack_mismatch_on_existing_repo_keeps_auto_and_warns(tmp_path: Path):
    manager = _manager(tmp_path)
    events: list = []
    manager.publisher = _collect(events)
    handle = await manager.start(
        ticket="# Pomodoro\nLike the Go engine. HTMX via npm. No rand.\npytest.ini\n",
        repo="target-a",
        strategy="auto",
    )
    if handle.process is not None:
        await asyncio.wait_for(handle.process.wait(), timeout=10)
    payload = events[0][2]
    assert payload["preflightWarnings"] == handle.extra["preflightWarnings"]
    assert any("Go" in warning for warning in payload["preflightWarnings"])
    assert payload["strategy"] == handle.extra["strategy"] == "auto"
    assert "--strategy" not in handle.extra["cmd"]


async def test_start_writes_ticket_and_publishes_request(tmp_path: Path):
    manager = _manager(
        tmp_path,
        "import sys; print('hello from run'); print(sys.argv[1:]); sys.exit(3)",
    )
    events: list = []
    manager.publisher = _collect(events)
    handle = await manager.start(
        ticket="# Ticket\nDo it\n",
        ticket_name="feature.md",
        repo="target-a",
        researcher=True,
        review_mode="demo",
        max_turns=5,
        timeout=30,
    )
    code = await asyncio.wait_for(handle.process.wait(), timeout=10)

    assert code == 3
    assert handle.status() == "exited 3"
    assert handle.active is False
    assert handle.ticket_path.read_text() == "# Ticket\nDo it\n"
    assert handle.ticket_path.name.startswith(handle.task_id)
    assert handle.ticket_path.name.endswith("-feature.md")
    assert handle.exit_code == 3

    task_id, subject, payload = events[0]
    assert task_id == handle.task_id
    assert subject == "factory.command.requested"
    assert payload["repoName"] == "target-a"
    assert payload["reviewMode"] == "demo"
    assert payload["researcher"] is True
    assert payload["maxTurns"] == 5
    assert payload["timeout"] == 30

    tail = manager.tail(handle.task_id)
    assert "hello from run" in tail
    assert "--task-id" in tail
    assert handle.task_id in tail


async def test_start_rejects_empty_ticket_unknown_repo_and_bad_limits(tmp_path: Path):
    manager = _manager(tmp_path)
    manager.publisher = _collect([])
    with pytest.raises(RunRequestError, match="Paste the ticket"):
        await manager.start(ticket="   ", repo="target-a")
    with pytest.raises(RunRequestError, match="not allowed"):
        await manager.start(ticket="x", repo="../../etc")
    with pytest.raises(RunRequestError, match="Review mode"):
        await manager.start(ticket="x", repo="target-a", review_mode="yolo")
    with pytest.raises(RunRequestError, match="Max turns"):
        await manager.start(ticket="x", repo="target-a", max_turns="0")
    with pytest.raises(RunRequestError, match="Timeout"):
        await manager.start(ticket="x", repo="target-a", timeout="1")


async def test_start_blocked_when_marker_repo_has_no_factory_toml(tmp_path: Path):
    manager = _manager(tmp_path)
    events: list = []
    manager.publisher = _collect(events)
    (tmp_path / "factory" / "targets" / "target-a" / "go.mod").write_text(
        "module example.com/x\n"
    )
    with pytest.raises(RunRequestError, match=r"factory\.toml"):
        await manager.start(ticket="# Go\n", repo="target-a")
    assert events == []
    assert manager.active_count() == 0
    tickets = tmp_path / "wt" / "_tickets"
    assert not tickets.exists() or not list(tickets.glob("*.md"))


async def test_start_warns_when_go_ticket_targets_empty_repo(tmp_path: Path):
    manager = _manager(tmp_path, "print('hello from run')")
    events: list = []
    manager.publisher = _collect(events)
    handle = await manager.start(
        ticket="# Space Invaders\nImplementierung mit Go + HTMX\n",
        repo="target-a",
    )
    assert handle.process is not None
    await asyncio.wait_for(handle.process.wait(), timeout=10)
    warnings = handle.extra.get("preflightWarnings") or []
    assert any("Go" in warning for warning in warnings)
    assert "preflight warning" in manager.tail(handle.task_id)
    assert any(
        "Go" in warning for warning in events[0][2]["preflightWarnings"]
    )
    data = await _wait_register(manager, handle.task_id, "exited")
    assert any("Go" in warning for warning in data["preflightWarnings"])


async def test_start_limits_parallel_runs(tmp_path: Path):
    manager = RunManager(
        factory_root=_factory(tmp_path),
        worktree_root=tmp_path / "wt",
        nats_url="nats://example:4222",
        max_parallel=2,
        command_prefix=(sys.executable, "-c", "import time; time.sleep(30)"),
    )
    manager.publisher = _collect([])
    first = await manager.start(ticket="x", repo="target-a")
    second = await manager.start(ticket="x", repo="target-a")
    assert manager.active_count() == 2
    with pytest.raises(RunRequestError, match="wait for one"):
        await manager.start(ticket="x", repo="target-a")
    for handle in (first, second):
        handle.process.terminate()
        await asyncio.wait_for(handle.process.wait(), timeout=10)


async def test_spawn_failure_publishes_rejection(tmp_path: Path):
    manager = RunManager(
        factory_root=_factory(tmp_path),
        worktree_root=tmp_path / "wt",
        nats_url="nats://example:4222",
        command_prefix=(str(tmp_path / "missing-python"),),
    )
    events: list = []
    manager.publisher = _collect(events)
    with pytest.raises(RunRequestError, match="Could not start"):
        await manager.start(ticket="x", repo="target-a")
    subjects = [subject for _task, subject, _payload in events]
    assert subjects[0] == "factory.command.requested"
    assert subjects[-1] == "factory.command.rejected"
    assert manager.active_count() == 0


def _client(tmp_path: Path) -> tuple[TestClient, RunManager, list]:
    manager = _manager(tmp_path)
    events: list = []
    manager.publisher = _collect(events)
    app = create_app(index=EventIndex(), runs=manager)
    return TestClient(app), manager, events


def test_post_without_token_is_rejected(tmp_path: Path):
    client, _manager, _events = _client(tmp_path)
    response = client.post("/tasks", data={"ticket": "x", "repo": "target-a"})
    assert response.status_code == 400
    assert "invalid command token" in response.text


def test_post_shows_validation_errors(tmp_path: Path):
    client, _manager, _events = _client(tmp_path)
    token = client.app.state.command_token
    response = client.post(
        "/tasks",
        data={"token": token, "ticket": "", "repo": "target-a"},
    )
    assert response.status_code == 400
    assert "Paste the ticket markdown" in response.text
    assert "<details class=\"new-run\" id=\"new-run\" open>" in response.text


def test_post_starts_run_and_redirects_to_starting_page(tmp_path: Path):
    client, manager, events = _client(tmp_path)
    token = client.app.state.command_token
    response = client.post(
        "/tasks",
        data={
            "token": token,
            "ticket": "# Ticket\n\nBuild it.\n",
            "name": "demo.md",
            "repo": "target-a",
            "review_mode": "strict",
            "max_turns": "7",
            "timeout": "45",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    location = response.headers["location"]
    assert location.startswith("/tasks/")
    task_id = location.rsplit("/", 1)[-1]
    handle = manager.get(task_id)
    assert handle is not None
    assert handle.ticket_path.is_file()
    assert events[0][1] == "factory.command.requested"

    page = client.get(location)
    assert page.status_code == 200
    assert "Run starting" in page.text
    assert "Run console" in page.text

    console = client.get(f"/tasks/{task_id}/console")
    assert console.status_code == 200
    assert 'id="run-console"' in console.text


def test_unknown_run_still_404(tmp_path: Path):
    client, _manager, _events = _client(tmp_path)
    response = client.get("/tasks/does-not-exist")
    assert response.status_code == 404
    assert client.get("/tasks/does-not-exist/console").status_code == 404


def test_form_lists_allowed_repos(tmp_path: Path):
    client, _manager, _events = _client(tmp_path)
    page = client.get("/").text
    assert '<option value="target-a"' in page
    assert '<option value="target-b"' in page
    assert "README.md" not in page


def test_new_run_only_offers_existing_projects(tmp_path: Path):
    client, _manager, _events = _client(tmp_path)
    page = client.get("/").text
    assert 'name="create_repo"' not in page
    assert 'id="run-create-repo"' not in page
    assert "Create new target" not in page
    assert 'name="new_repo"' not in page
    assert 'id="run-new-repo"' not in page
    assert "Only existing projects are listed" in page
    assert 'src="/static/js/new-run.js"' in page
    js = client.get("/static/js/new-run.js").text
    assert "updateCreateRepo" not in js
    assert "new_repo" not in js


def test_page_offers_new_project_form(tmp_path: Path):
    client, _manager, _events = _client(tmp_path)
    page = client.get("/").text
    assert 'id="new-project"' in page
    assert 'action="/projects"' in page
    assert 'name="name"' in page
    assert 'id="project-name"' in page
    assert 'name="stack"' in page
    assert 'value="python"' in page
    assert 'value="go"' in page
    assert "New project" in page
    assert "data-new-project" in page
    assert 'href="/?panel=project#new-project"' in page
    assert "Creates targets/" in page


def test_panel_links_open_forms_without_javascript(tmp_path: Path):
    client, _manager, _events = _client(tmp_path)
    project = client.get("/?panel=project").text
    assert '<details class="new-run" id="new-project" open>' in project
    assert '<details class="new-run" id="new-run" >' in project
    run = client.get("/?panel=run").text
    assert '<details class="new-run" id="new-run" open>' in run
    assert '<details class="new-run" id="new-project" >' in run


def test_post_projects_creates_target_and_redirects_without_starting_run(tmp_path: Path):
    client, manager, events = _client(tmp_path)
    token = client.app.state.command_token
    response = client.post(
        "/projects",
        data={"token": token, "name": "target-pomodoro", "stack": "python"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/?created=target-pomodoro"
    target = tmp_path / "factory" / "targets" / "target-pomodoro"
    assert (target / "pytest.ini").is_file()
    assert (target / "tests" / "__init__.py").is_file()
    assert manager.active_count() == 0
    assert events == []

    page = client.get(response.headers["location"]).text
    assert "Created project targets/target-pomodoro" in page
    assert "DEVELOPMENT.md" not in page
    assert '<div class="apply-result tone-ok" role="status">' in page
    assert '<details class="new-run" id="new-run" open>' in page
    assert '<option value="target-pomodoro" data-hint="pytest" selected>' in page


def test_post_projects_creates_selected_stack(tmp_path: Path):
    client, _manager, _events = _client(tmp_path)
    token = client.app.state.command_token
    response = client.post(
        "/projects",
        data={"token": token, "name": "target-go", "stack": "go"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    target = tmp_path / "factory" / "targets" / "target-go"
    assert (target / "go.mod").is_file()
    assert (target / "factory.toml").is_file()


def test_post_projects_existing_folder_shows_error_and_keeps_files(tmp_path: Path):
    client, _manager, events = _client(tmp_path)
    token = client.app.state.command_token
    existing = tmp_path / "factory" / "targets" / "target-a"
    (existing / "keep.txt").write_text("mine\n")
    response = client.post(
        "/projects",
        data={"token": token, "name": "target-a", "stack": "python"},
    )
    assert response.status_code == 400
    assert "already exists" in response.text
    assert 'value="target-a"' in response.text
    assert (existing / "keep.txt").read_text() == "mine\n"
    assert events == []


def test_post_projects_bad_name_shows_error_and_preserves_form(tmp_path: Path):
    client, _manager, events = _client(tmp_path)
    token = client.app.state.command_token
    response = client.post(
        "/projects",
        data={"token": token, "name": "../evil", "stack": "go"},
    )
    assert response.status_code == 400
    assert "New target name" in response.text
    assert "../evil" in response.text
    assert '<option value="go" selected>' in response.text
    assert events == []
    assert not (tmp_path / "factory" / "evil").exists()


def test_post_projects_requires_command_token(tmp_path: Path):
    client, _manager, events = _client(tmp_path)
    response = client.post(
        "/projects",
        data={"name": "target-new", "stack": "python"},
    )
    assert response.status_code == 400
    assert "invalid command token" in response.text
    assert not (tmp_path / "factory" / "targets" / "target-new").exists()
    assert events == []


# -- run control: cancel, pause, resume, repair, register ---------------


def _sleeping_handle(
    *,
    task_id: str,
    tmp_path: Path,
    pid: int,
    state: str = "running",
) -> RunHandle:
    ticket = tmp_path / "wt" / "_tickets" / f"{task_id}-demo.md"
    ticket.parent.mkdir(parents=True, exist_ok=True)
    ticket.write_text("# Ticket\nDo it\n", encoding="utf-8")
    return RunHandle(
        task_id=task_id,
        ticket_path=ticket,
        ticket_name=ticket.name,
        repo=tmp_path / "factory" / "targets" / "target-a",
        log_path=tmp_path / "wt" / "_runs" / f"{task_id}.log",
        started_at=time.time(),
        pid=pid,
        state=state,
        extra={"reviewMode": "strict", "maxTurns": 20, "timeout": 600},
    )


def _spawn_sleeper() -> subprocess.Popen:
    kwargs: dict = {}
    if os.name != "nt":
        kwargs["start_new_session"] = True
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **kwargs,
    )


def _register(manager: RunManager, task_id: str) -> dict:
    return json.loads(manager.register_path(task_id).read_text(encoding="utf-8"))


async def _wait_register(manager: RunManager, task_id: str, state: str) -> dict:
    for _ in range(200):
        data = _register(manager, task_id)
        if data.get("state") == state:
            return data
        await asyncio.sleep(0.02)
    raise AssertionError(f"register never reached {state}: {_register(manager, task_id)}")


async def test_start_writes_run_register(tmp_path: Path):
    manager = _manager(tmp_path, "print('hello'); raise SystemExit(3)")
    manager.publisher = _collect([])
    handle = await manager.start(ticket="# T\n", ticket_name="demo.md", repo="target-a")
    await handle.process.wait()
    data = await _wait_register(manager, handle.task_id, "exited")
    assert data["pid"] == handle.pid
    assert data["exitCode"] == 3
    assert data["ticketPath"] == str(handle.ticket_path)
    assert data["repo"] == str(handle.repo)
    assert data["logPath"] == str(handle.log_path)


async def test_cancel_stops_process_group_and_publishes_event(tmp_path: Path):
    manager = RunManager(
        factory_root=_factory(tmp_path),
        worktree_root=tmp_path / "wt",
        nats_url="nats://example:4222",
        command_prefix=(sys.executable, "-c", "import time; time.sleep(60)"),
    )
    events: list = []
    manager.publisher = _collect(events)
    handle = await manager.start(ticket="x", repo="target-a")
    assert handle.active
    await manager.cancel(handle.task_id, reason="stop the demo")

    assert handle.active is False
    assert handle.state == "cancelled"
    assert handle.status() == "cancelled"
    task_id, subject, payload = events[-1]
    assert task_id == handle.task_id
    assert subject == "factory.task.cancelled"
    assert payload["reason"] == "stop the demo"
    assert payload["source"] == "monitor"
    assert payload["previousState"] == "running"
    assert payload["exitCode"] == handle.exit_code
    data = _register(manager, handle.task_id)
    assert data["state"] == "cancelled"
    assert data["cancelReason"] == "stop the demo"


async def test_cancel_rejects_finished_run(tmp_path: Path):
    manager = _manager(tmp_path, "raise SystemExit(0)")
    manager.publisher = _collect([])
    handle = await manager.start(ticket="x", repo="target-a")
    await handle.process.wait()
    await _wait_register(manager, handle.task_id, "exited")
    with pytest.raises(RunRequestError, match="already finished"):
        await manager.cancel(handle.task_id)


async def test_pause_and_resume_record_events(tmp_path: Path):
    manager = RunManager(
        factory_root=_factory(tmp_path),
        worktree_root=tmp_path / "wt",
        nats_url="nats://example:4222",
        command_prefix=(sys.executable, "-c", "import time; time.sleep(60)"),
    )
    events: list = []
    manager.publisher = _collect(events)
    handle = await manager.start(ticket="x", repo="target-a")
    await manager.pause(handle.task_id)

    assert handle.state == "paused"
    assert handle.status() == "paused"
    assert handle.active is True
    assert events[-1][1] == "factory.task.paused"
    if os.name != "nt":
        # Prefer /proc (no external `ps` binary needed); fall back to ps
        # where available, and skip the OS-level check where neither is.
        stat = ""
        proc_stat = Path(f"/proc/{handle.pid}/stat")
        if proc_stat.is_file():
            stat = proc_stat.read_text().rsplit(") ", 1)[1].split()[0]
        elif Path("/bin/ps").exists() or Path("/usr/bin/ps").exists():
            stat = subprocess.run(
                ["ps", "-o", "stat=", "-p", str(handle.pid)],
                text=True,
                capture_output=True,
                check=False,
            ).stdout.strip()
        if stat:
            assert stat.startswith("T")
    with pytest.raises(RunRequestError, match="already paused"):
        await manager.pause(handle.task_id)
    assert _register(manager, handle.task_id)["state"] == "paused"

    await manager.resume(handle.task_id)
    assert handle.state == "running"
    assert events[-1][1] == "factory.task.resumed"
    assert _register(manager, handle.task_id)["state"] == "running"
    await manager.cancel(handle.task_id)


async def test_repair_starts_new_run_with_reason(tmp_path: Path):
    manager = _manager(tmp_path, "raise SystemExit(0)")
    events: list = []
    manager.publisher = _collect(events)
    original = await manager.start(
        ticket="# Ticket\nFix it\n",
        ticket_name="fix.md",
        repo="target-a",
        review_mode="demo",
        max_turns=7,
        timeout=30,
    )
    await original.process.wait()
    await _wait_register(manager, original.task_id, "exited")

    repaired = await manager.repair(original.task_id, reason="gate rejected: no add()")
    await repaired.process.wait()

    assert repaired.task_id != original.task_id
    assert repaired.repair_of == original.task_id
    assert repaired.ticket_path.read_text() == "# Ticket\nFix it\n"
    assert repaired.extra["reviewMode"] == "demo"
    cmd = repaired.extra["cmd"]
    assert "--repair-reason" in cmd
    assert cmd[cmd.index("--repair-reason") + 1] == "gate rejected: no add()"
    assert cmd[cmd.index("--repair-of") + 1] == original.task_id
    task_id, subject, payload = events[1]
    assert task_id == repaired.task_id
    assert subject == "factory.command.requested"
    assert payload["command"] == "run.repair"
    assert payload["repairOf"] == original.task_id
    assert payload["repairReason"] == "gate rejected: no add()"
    assert _register(manager, repaired.task_id)["repairOf"] == original.task_id


async def test_repair_rejects_active_run(tmp_path: Path):
    manager = RunManager(
        factory_root=_factory(tmp_path),
        worktree_root=tmp_path / "wt",
        nats_url="nats://example:4222",
        command_prefix=(sys.executable, "-c", "import time; time.sleep(60)"),
    )
    manager.publisher = _collect([])
    handle = await manager.start(ticket="x", repo="target-a")
    with pytest.raises(RunRequestError, match="Stop the run"):
        await manager.repair(handle.task_id)
    await manager.cancel(handle.task_id)


async def test_restore_reads_persisted_register(tmp_path: Path):
    manager = _manager(tmp_path, "raise SystemExit(0)")
    manager.publisher = _collect([])
    handle = await manager.start(ticket="x", ticket_name="demo.md", repo="target-a")
    await handle.process.wait()
    await _wait_register(manager, handle.task_id, "exited")

    restored = RunManager(
        factory_root=manager.factory_root,
        worktree_root=manager.worktree_root,
        nats_url="nats://example:4222",
        command_prefix=manager.command_prefix,
    )
    assert restored.knows(handle.task_id)
    clone = restored.get(handle.task_id)
    assert clone is not None
    assert clone.status() == "exited 0"
    assert clone.active is False
    assert clone.ticket_path == handle.ticket_path
    assert clone.log_path == handle.log_path
    assert "hello from run" not in restored.tail(handle.task_id)  # exit 0 has no output


def test_restore_marks_dead_running_register_lost(tmp_path: Path):
    runs = tmp_path / "wt" / "_runs"
    runs.mkdir(parents=True)
    data = {
        "taskId": "dead-run",
        "state": "running",
        "pid": 2**31 - 1,
        "ticketPath": str(tmp_path / "t.md"),
        "repo": str(tmp_path / "repo"),
        "logPath": str(runs / "dead-run.log"),
        "startedAt": 1.0,
    }
    (runs / "dead-run.json").write_text(json.dumps(data), encoding="utf-8")
    manager = RunManager(
        factory_root=_factory(tmp_path),
        worktree_root=tmp_path / "wt",
        nats_url="nats://example:4222",
        command_prefix=(sys.executable, "-c", "pass"),
    )
    handle = manager.get("dead-run")
    assert handle is not None
    assert handle.state == "lost"
    assert handle.active is False
    assert "lost" in handle.status()


def test_control_endpoints_require_control_token(tmp_path: Path):
    client, manager, _events = _client(tmp_path)
    handle = _sleeping_handle(task_id="run-a", tmp_path=tmp_path, pid=2**31 - 1)
    manager._runs[handle.task_id] = handle
    for action in ("cancel", "pause", "resume"):
        response = client.post(f"/tasks/{handle.task_id}/{action}", data={"token": "nope"})
        assert response.status_code == 400
        assert "invalid control token" in response.text
    response = client.post(f"/tasks/{handle.task_id}/repair", data={"token": "nope"})
    assert response.status_code == 400


def test_cancel_endpoint_stops_process(tmp_path: Path):
    client, manager, events = _client(tmp_path)
    proc = _spawn_sleeper()
    try:
        handle = _sleeping_handle(task_id="run-cancel", tmp_path=tmp_path, pid=proc.pid)
        manager._runs[handle.task_id] = handle
        token = client.app.state.control_token
        response = client.post(
            f"/tasks/{handle.task_id}/cancel",
            data={"token": token, "reason": "ui stop"},
        )
        assert response.status_code == 200
        assert "Run cancelled." in response.text
        assert proc.wait(timeout=5) is not None
        assert handle.state == "cancelled"
        assert events[-1][1] == "factory.task.cancelled"
        assert events[-1][2]["reason"] == "ui stop"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_pause_endpoint_keeps_process_alive(tmp_path: Path):
    client, manager, events = _client(tmp_path)
    proc = _spawn_sleeper()
    try:
        handle = _sleeping_handle(task_id="run-pause", tmp_path=tmp_path, pid=proc.pid)
        manager._runs[handle.task_id] = handle
        token = client.app.state.control_token
        page = client.get(f"/tasks/{handle.task_id}")
        assert ">Pause<" in page.text
        assert ">Cancel<" in page.text
        assert "Repair as new run" not in page.text
        response = client.post(f"/tasks/{handle.task_id}/pause", data={"token": token})
        assert response.status_code == 200
        assert "Run paused." in response.text
        assert handle.state == "paused"
        assert proc.poll() is None
        assert events[-1][1] == "factory.task.paused"
        response = client.post(f"/tasks/{handle.task_id}/resume", data={"token": token})
        assert response.status_code == 200
        assert handle.state == "running"
        assert events[-1][1] == "factory.task.resumed"
        client.post(f"/tasks/{handle.task_id}/cancel", data={"token": token})
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_repair_endpoint_redirects_to_new_run(tmp_path: Path):
    client, manager, events = _client(tmp_path)
    handle = _sleeping_handle(
        task_id="run-repair", tmp_path=tmp_path, pid=2**31 - 1, state="exited"
    )
    handle.exit_code_value = 1
    manager._runs[handle.task_id] = handle
    page = client.get(f"/tasks/{handle.task_id}")
    assert page.status_code == 200
    assert "Repair as new run" in page.text
    token = client.app.state.control_token
    response = client.post(
        f"/tasks/{handle.task_id}/repair",
        data={"token": token, "reason": "try again"},
        follow_redirects=False,
    )
    assert response.status_code == 204
    location = response.headers["hx-redirect"]
    new_id = location.rsplit("/", 1)[-1]
    assert location == f"/tasks/{new_id}"
    started = manager.get(new_id)
    assert started is not None
    assert started.repair_of == handle.task_id
    assert events[-1][1] == "factory.command.requested"
    assert events[-1][2]["command"] == "run.repair"
    # The fake command exits on its own; nothing is left running.


def test_task_page_renders_run_console_and_repair(tmp_path: Path):
    client, manager, _events = _client(tmp_path)
    task_id = "run-page"
    client.app.state.index.ingest(
        make_event(
            task_id,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"ticketPath": str(tmp_path / "t.md"), "repo": str(tmp_path / "repo")},
        )
    )
    handle = _sleeping_handle(
        task_id=task_id, tmp_path=tmp_path, pid=2**31 - 1, state="exited"
    )
    handle.exit_code_value = 1
    manager._runs[task_id] = handle
    page = client.get(f"/tasks/{task_id}")
    assert page.status_code == 200
    assert "Run console" in page.text
    assert "exited 1" in page.text
    assert "Repair as new run" in page.text
    token = client.app.state.control_token
    assert f'name="token" value="{token}"' in page.text


# -- queue mode: the worker owns the process ---------------------------


def _queue_manager(tmp_path: Path) -> RunManager:
    return RunManager(
        factory_root=_factory(tmp_path),
        worktree_root=tmp_path / "wt",
        nats_url="nats://example:4222",
        launcher="queue",
    )


async def test_queue_start_publishes_without_spawning(tmp_path: Path):
    manager = _queue_manager(tmp_path)
    events: list = []
    manager.publisher = _collect(events)
    handle = await manager.start(
        ticket="# Ticket\nDo it\n",
        ticket_name="demo.md",
        repo="target-a",
        researcher=True,
        review_mode="demo",
        max_turns=4,
        timeout=30,
    )

    assert handle.process is None
    assert handle.pid is None
    assert handle.launcher == "queue"
    assert handle.state == "queued"
    assert handle.active is True
    assert handle.status() == "queued (waiting for the worker)"
    assert events[0][1] == "factory.command.requested"
    assert events[0][2]["repoName"] == "target-a"
    data = _register(manager, handle.task_id)
    assert data["state"] == "queued"
    assert data["launcher"] == "queue"
    assert data["pid"] is None


async def test_queue_handle_picks_up_worker_register_updates(tmp_path: Path):
    manager = _queue_manager(tmp_path)
    manager.publisher = _collect([])
    handle = await manager.start(ticket="x", repo="target-a")

    path = manager.register_path(handle.task_id)
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update({"state": "running", "pid": os.getpid()})
    path.write_text(json.dumps(data), encoding="utf-8")

    refreshed = manager.get(handle.task_id)
    assert refreshed is handle
    assert handle.state == "running"
    assert handle.pid == os.getpid()
    assert handle.status() == "running"

    data.update({"state": "exited", "exitCode": 0})
    path.write_text(json.dumps(data), encoding="utf-8")
    manager.get(handle.task_id)
    assert handle.state == "exited"
    assert handle.status() == "exited 0"


async def test_queue_cancel_before_worker_starts(tmp_path: Path):
    manager = _queue_manager(tmp_path)
    events: list = []
    manager.publisher = _collect(events)
    handle = await manager.start(ticket="x", repo="target-a")

    await manager.cancel(handle.task_id, reason="changed my mind")

    assert handle.state == "cancelled"
    assert handle.active is False
    task_id, subject, payload = events[-1]
    assert subject == "factory.task.cancelled"
    assert payload["previousState"] == "queued"
    assert payload["exitCode"] is None
    data = _register(manager, handle.task_id)
    assert data["state"] == "cancelled"
    assert data["cancelReason"] == "changed my mind"


async def test_queue_pause_rejects_queued_run(tmp_path: Path):
    manager = _queue_manager(tmp_path)
    manager.publisher = _collect([])
    handle = await manager.start(ticket="x", repo="target-a")
    with pytest.raises(RunRequestError, match="still queued"):
        await manager.pause(handle.task_id)


async def test_queue_publish_failure_marks_run_lost(tmp_path: Path):
    manager = _queue_manager(tmp_path)

    async def broken(_task_id: str, _subject: str, _payload: dict) -> None:
        raise RuntimeError("nats down")

    manager.publisher = broken
    with pytest.raises(RunRequestError, match="Could not publish"):
        await manager.start(ticket="x", repo="target-a")
    runs = list((tmp_path / "wt" / "_runs").glob("*.json"))
    assert len(runs) == 1
    data = json.loads(runs[0].read_text(encoding="utf-8"))
    assert data["state"] == "lost"
    assert "publish failed" in data["cancelReason"]


def test_queue_app_post_does_not_spawn_and_shows_queue_hint(tmp_path: Path):
    manager = _queue_manager(tmp_path)
    events: list = []
    manager.publisher = _collect(events)
    app = create_app(index=EventIndex(), runs=manager)
    client = TestClient(app)

    response = client.post(
        "/tasks",
        data={
            "token": app.state.command_token,
            "ticket": "# Ticket\n\nBuild it.\n",
            "name": "demo.md",
            "repo": "target-a",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    task_id = response.headers["location"].rsplit("/", 1)[-1]
    handle = manager.get(task_id)
    assert handle.process is None
    assert handle.state == "queued"
    page = client.get(response.headers["location"])
    assert page.status_code == 200
    assert "waiting for" in page.text
    assert "orchestrator.worker" in page.text


async def test_queue_accepts_more_pending_runs_than_parallel_limit(tmp_path: Path):
    manager = _queue_manager(tmp_path)
    manager.publisher = _collect([])
    handles = [
        await manager.start(ticket=f"x {index}", repo="target-a") for index in range(4)
    ]
    assert len({handle.task_id for handle in handles}) == 4
    assert manager.active_count() == 4
    assert manager.queued_count() == 4


# -- Catalog v3: research mode and optional budgets ---------------------------


async def test_start_forwards_research_mode_and_omits_empty_budgets(
    tmp_path: Path,
) -> None:
    manager = _manager(tmp_path)
    events: list = []
    manager.publisher = _collect(events)
    handle = await manager.start(
        ticket="# Ticket\n",
        repo="target-a",
        research_mode="on",
        max_turns="",
        timeout=None,
    )
    await handle.process.wait()
    payload = events[0][2]
    assert payload["researchMode"] == "on"
    assert "maxTurns" not in payload
    assert "timeout" not in payload
    cmd = handle.extra["cmd"]
    assert cmd[cmd.index("--research-mode") + 1] == "on"
    assert "--max-turns" not in cmd
    assert "--timeout" not in cmd
    assert handle.extra["researchMode"] == "on"
    assert handle.extra["maxTurns"] is None
    assert handle.extra["timeout"] is None


async def test_start_rejects_unknown_research_mode(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    manager.publisher = _collect([])
    with pytest.raises(RunRequestError, match="Research mode"):
        await manager.start(ticket="x", repo="target-a", research_mode="yolo")


async def test_queue_start_forwards_research_mode_without_cli_flag(
    tmp_path: Path,
) -> None:
    manager = _queue_manager(tmp_path)
    events: list = []
    manager.publisher = _collect(events)
    handle = await manager.start(ticket="x", repo="target-a", research_mode="off")
    assert handle.state == "queued"
    assert events[0][2]["researchMode"] == "off"
    assert "--research-mode" not in handle.extra["cmd"]


def test_new_project_optional_environment(tmp_path: Path):
    client, manager, events = _client(tmp_path)
    page = client.get("/").text
    assert 'name="environment"' in page
    assert '<option value="none" selected>' in page
    data = {"name": "demo", "stack": "go", "environment": "mise"}
    assert client.post("/projects", data=data).status_code == 400
    data["token"] = client.app.state.command_token
    invalid = client.post("/projects", data={**data, "environment": "unknown"})
    assert invalid.status_code == 400 and "environment" in invalid.text
    target = tmp_path / "factory/targets/demo"
    assert not target.exists()
    error = client.post("/projects", data={**data, "name": "target-a"})
    assert error.status_code == 400 and '<option value="mise" selected>' in error.text
    response = client.post("/projects", data=data)
    assert response.status_code == 200 and "DEVELOPMENT.md" in response.text
    assert (target / "mise.toml").is_file() and (target / "go.mod").is_file()
    assert manager.active_count() == 0 and not events
