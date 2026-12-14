"""Shared agent harness: policies, evidence hooks, and guards."""

import re
from pathlib import Path

import pytest

from agents.harness import (
    WRITE_TOOLS,
    AgentText,
    builder_write_policy,
    fallback_options,
    file_change_payload,
    is_provider_error,
    make_hooks,
    make_pre_tool_hook,
    read_only_policy,
    run_query_with_fallback,
)
from agents.harness import (
    tester_write_policy as make_tester_policy,
)
from orchestrator.worktree import create_worktree, ensure_git_repo


def _worktree(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "utils.py").write_text("")
    tests = repo / "tests"
    tests.mkdir()
    (tests / "__init__.py").write_text("")
    ensure_git_repo(repo)
    return create_worktree(repo, "task-1", tmp_path / "wt")


class FakeJS:
    def __init__(self) -> None:
        self.calls: list[tuple[str, bytes, dict | None]] = []

    async def publish(self, subject, payload, headers=None):
        self.calls.append((subject, payload, headers))


def test_builder_write_inside_worktree_allowed(tmp_path: Path):
    wt = _worktree(tmp_path)
    policy = builder_write_policy(wt)
    assert policy("Write", {"file_path": str(wt / "utils.py")}) == (True, "")


def test_builder_write_outside_worktree_denied(tmp_path: Path):
    wt = _worktree(tmp_path)
    policy = builder_write_policy(wt)
    allowed, reason = policy("Write", {"file_path": str(tmp_path / "escape.py")})
    assert allowed is False
    assert "worktree" in reason.lower()


def test_builder_write_under_tester_roots_denied(tmp_path: Path):
    wt = _worktree(tmp_path)
    policy = builder_write_policy(wt, ("tests",))
    allowed, reason = policy("Write", {"file_path": str(wt / "tests" / "test_utils.py")})
    assert allowed is False
    assert "write_roots" in reason.lower()


def test_builder_bash_cwd_outside_worktree_denied(tmp_path: Path):
    wt = _worktree(tmp_path)
    policy = builder_write_policy(wt)
    allowed, reason = policy("Bash", {"command": "ls", "cwd": str(tmp_path)})
    assert allowed is False
    assert "worktree" in reason.lower()


def test_builder_bash_git_commit_denied(tmp_path: Path):
    wt = _worktree(tmp_path)
    policy = builder_write_policy(wt)
    allowed, reason = policy("Bash", {"command": "git commit -am 'x'"})
    assert allowed is False
    assert "commit" in reason.lower()


@pytest.mark.parametrize(
    "command",
    [
        "git -C /somewhere commit -am x",
        "git --no-pager commit -am x",
        "git -c user.name=x commit -am x",
        "git${IFS}commit -am x",
        "git$'\\t'commit -am x",
        '"git" commit -am x',
        "g''it commit -am x",
        "$(echo git) commit -am x",
        "GIT PUSH origin main",
        "ls; git merge main",
    ],
)
def test_builder_bash_git_denied_forms(tmp_path: Path, command: str):
    wt = _worktree(tmp_path)
    policy = builder_write_policy(wt)
    allowed, reason = policy("Bash", {"command": command})
    assert allowed is False


def test_builder_bash_git_status_allowed(tmp_path: Path):
    wt = _worktree(tmp_path)
    policy = builder_write_policy(wt)
    assert policy("Bash", {"command": "git status --short"}) == (True, "")
    assert policy("Bash", {"command": "python -m pytest -q"}) == (True, "")


def test_builder_bash_cd_and_redirect_outside_worktree_denied(tmp_path: Path):
    wt = _worktree(tmp_path)
    policy = builder_write_policy(wt)
    assert policy("Bash", {"command": "cd /tmp && ls"})[0] is False
    assert policy("Bash", {"command": "echo x > /tmp/evil"})[0] is False
    assert policy("Bash", {"command": "echo x >../evil"})[0] is False
    assert policy("Bash", {"command": "cd tests && python -m pytest -q"}) == (True, "")
    assert policy("Bash", {"command": "echo x > notes.txt"}) == (True, "")


def test_tester_bash_redirect_restricted_to_write_roots(tmp_path: Path):
    wt = _worktree(tmp_path)
    policy = make_tester_policy(wt, ("tests",))
    assert policy("Bash", {"command": "echo x > tests/out.txt"}) == (True, "")
    assert policy("Bash", {"command": "echo x > utils.py"})[0] is False
    assert policy("Bash", {"command": "echo x > /tmp/evil"})[0] is False


def test_builder_bash_redirect_into_tester_roots_denied(tmp_path: Path):
    wt = _worktree(tmp_path)
    policy = builder_write_policy(wt, ("tests",))
    assert policy("Bash", {"command": "echo x > tests/evil.py"})[0] is False


def test_write_without_path_denied(tmp_path: Path):
    wt = _worktree(tmp_path)
    assert builder_write_policy(wt)("Write", {})[0] is False
    assert make_tester_policy(wt, ("tests",))("Write", {})[0] is False


def test_tester_write_under_tests_allowed(tmp_path: Path):
    wt = _worktree(tmp_path)
    policy = make_tester_policy(wt, ("tests",))
    assert policy("Write", {"file_path": str(wt / "tests" / "test_utils.py")}) == (True, "")


def test_tester_write_utils_denied(tmp_path: Path):
    wt = _worktree(tmp_path)
    policy = make_tester_policy(wt, ("tests",))
    allowed, reason = policy("Write", {"file_path": str(wt / "utils.py")})
    assert allowed is False
    assert "write_roots" in reason.lower()


def test_tester_write_outside_worktree_denied(tmp_path: Path):
    wt = _worktree(tmp_path)
    policy = make_tester_policy(wt, ("tests",))
    allowed, _reason = policy("Write", {"file_path": str(tmp_path / "escape.py")})
    assert allowed is False


def test_read_only_policy_allows_read_inside_worktree(tmp_path: Path):
    wt = _worktree(tmp_path)
    policy = read_only_policy(wt)
    assert policy("Read", {"file_path": str(wt / "utils.py")}) == (True, "")
    assert policy("Read", {"path": "utils.py"}) == (True, "")


def test_read_only_policy_denies_read_outside_worktree(tmp_path: Path):
    wt = _worktree(tmp_path)
    policy = read_only_policy(wt)
    allowed, reason = policy("Read", {"file_path": str(tmp_path / "escape.py")})
    assert allowed is False
    assert "outside" in reason.lower()


def test_read_only_policy_denies_glob_escape_patterns(tmp_path: Path):
    wt = _worktree(tmp_path)
    policy = read_only_policy(wt)
    parent, reason = policy("Glob", {"pattern": "../**/*.py"})
    assert parent is False
    assert "pattern" in reason.lower()
    absolute, _reason = policy("Glob", {"pattern": "/etc/**/*"})
    assert absolute is False
    windows, _reason = policy("Glob", {"pattern": "C:/Users/x/**/*.txt"})
    assert windows is False
    home, _reason = policy("Glob", {"pattern": "~/secret/**"})
    assert home is False
    grep_glob, _reason = policy("Grep", {"pattern": "x", "glob": "/etc/**"})
    assert grep_glob is False


def test_read_only_policy_denies_grep_outside_worktree(tmp_path: Path):
    wt = _worktree(tmp_path)
    policy = read_only_policy(wt)
    allowed, reason = policy("Grep", {"pattern": "secret", "path": str(tmp_path)})
    assert allowed is False
    assert "outside" in reason.lower()


def test_read_only_policy_denies_bash_and_writes(tmp_path: Path):
    wt = _worktree(tmp_path)
    policy = read_only_policy(wt)
    for tool in ("Bash", "Write", "Edit", "WebSearch", "WebFetch"):
        allowed, reason = policy(tool, {"command": "ls"})
        assert allowed is False
        assert "read-only" in reason.lower()


def test_file_change_payload_shape(tmp_path: Path):
    wt = _worktree(tmp_path)
    (wt / "utils.py").write_text("print('hi')\n")
    payload = file_change_payload(wt, str(wt / "utils.py"))
    assert payload["path"] == "utils.py"
    assert isinstance(payload["diffSize"], int)
    assert payload["diffSize"] > 0
    assert re.fullmatch(r"[0-9a-f]{16}", payload["diffHash"])


async def test_pre_tool_hook_publishes_tool_call(tmp_path: Path):
    _worktree(tmp_path)
    js = FakeJS()
    hook = make_pre_tool_hook(js, "task-1", "builder")
    result = await hook(
        {"tool_name": "Read", "tool_input": {"file_path": "utils.py"}}, "tu-1", None
    )
    assert result == {}
    assert len(js.calls) == 1
    subject, payload, headers = js.calls[0]
    assert subject == "factory.task-1.tool.call"
    assert headers["Factory-Agent-Id"] == "builder"
    assert b'"toolUseId":"tu-1"' in payload
    assert b'"tool":"Read"' in payload


async def test_pre_tool_hook_denies_on_policy(tmp_path: Path):
    wt = _worktree(tmp_path)
    js = FakeJS()
    policy = builder_write_policy(wt)
    hook = make_pre_tool_hook(js, "task-1", "builder", policy)
    result = await hook(
        {"tool_name": "Write", "tool_input": {"file_path": str(tmp_path / "x.py")}},
        "tu-2",
        None,
    )
    assert result["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert result["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
    assert result["hookSpecificOutput"]["permissionDecisionReason"]
    assert js.calls[0][0] == "factory.task-1.tool.call"


async def test_post_tool_hook_publishes_file_changed(tmp_path: Path):
    wt = _worktree(tmp_path)
    (wt / "utils.py").write_text("x = 1\n")
    js = FakeJS()
    hooks = make_hooks(js, "task-1", "builder", worktree=wt)
    post = hooks["PostToolUse"][0].hooks[0]
    await post(
        {"tool_name": "Write", "tool_input": {"file_path": str(wt / "utils.py")}},
        "tu-3",
        None,
    )
    assert js.calls[0][0] == "factory.task-1.file.changed"


def test_make_hooks_pre_and_post(tmp_path: Path):
    wt = _worktree(tmp_path)
    with_post = make_hooks(FakeJS(), "task-1", "builder", worktree=wt)
    assert set(with_post) == {"PreToolUse", "PostToolUse"}
    without_post = make_hooks(FakeJS(), "task-1", "planner")
    assert set(without_post) == {"PreToolUse"}


def test_write_tools_constant():
    assert {"Write", "Edit", "NotebookEdit"} == WRITE_TOOLS


# --- cross-provider session fallback (run_query_with_fallback) ---


class _Opts:
    def __init__(self, model=None, env=None, fallback_model=None):
        self.model = model
        self.env = env or {}
        self.fallback_model = fallback_model


def _install_fallback(monkeypatch, session):
    monkeypatch.setattr(
        "agents.harness.agent_fallback_session", lambda role: session
    )


async def test_run_query_retries_once_on_provider_error_with_fallback_session(
    monkeypatch,
):
    _install_fallback(
        monkeypatch,
        ("fb-model", {"ANTHROPIC_BASE_URL": "https://fb.example", "ANTHROPIC_API_KEY": "k"}),
    )
    seen_models: list[str | None] = []
    seen_envs: list[dict] = []

    async def fake_query(prompt=None, options=None):
        seen_models.append(options.model)
        seen_envs.append(dict(options.env))
        if len(seen_models) == 1:
            yield "partial"
            raise RuntimeError(
                "Claude Code returned an error result: API Error: 429 rate limited"
            )
        yield "ok"

    collected: list[str] = []
    await run_query_with_fallback(
        fake_query,
        prompt="p",
        options=_Opts(model="primary"),
        role="tester",
        on_message=collected.append,
        reset=collected.clear,
    )
    assert seen_models == ["primary", "fb-model"]
    assert seen_envs[1]["ANTHROPIC_BASE_URL"] == "https://fb.example"
    # The failed attempt's partial output was discarded via reset.
    assert collected == ["ok"]


async def test_run_query_does_not_retry_non_provider_errors(monkeypatch):
    _install_fallback(monkeypatch, ("fb-model", {}))
    calls = 0

    async def fake_query(prompt=None, options=None):
        nonlocal calls
        calls += 1
        raise ValueError("plan invalid: missing section")
        yield  # pragma: no cover - makes this an async generator

    with pytest.raises(ValueError, match="plan invalid"):
        await run_query_with_fallback(
            fake_query, prompt="p", options=_Opts(model="primary"), role="tester"
        )
    assert calls == 1


async def test_run_query_without_fallback_binding_propagates_provider_error(
    monkeypatch,
):
    _install_fallback(monkeypatch, None)
    calls = 0

    async def fake_query(prompt=None, options=None):
        nonlocal calls
        calls += 1
        raise RuntimeError("API Error: 503 service unavailable")
        yield  # pragma: no cover

    with pytest.raises(RuntimeError, match="503"):
        await run_query_with_fallback(
            fake_query, prompt="p", options=_Opts(model="primary"), role="tester"
        )
    assert calls == 1


def test_is_provider_error_classification():
    assert is_provider_error(RuntimeError("API Error: 429 too many requests"))
    assert is_provider_error(RuntimeError("API Error: 503 overloaded"))
    assert is_provider_error(
        RuntimeError("API Error: 404 deepseek-flash is not a valid model ID")
    )
    assert is_provider_error(
        RuntimeError("API Error: 400 foo is not a valid model ID")
    )
    # A plain bad-request (e.g. overlong prompt) is not a provider
    # failure another upstream would fix, and a random bug neither.
    assert not is_provider_error(RuntimeError("API Error: 400 prompt too long"))
    assert not is_provider_error(ValueError("invalid classification"))


def test_fallback_options_copies_and_overrides(monkeypatch):
    _install_fallback(monkeypatch, ("fb-model", {"ANTHROPIC_BASE_URL": "https://fb"}))
    primary = _Opts(model="primary", env={"A": "1"}, fallback_model="sdk-fallback")
    fb = fallback_options(primary, "tester")
    assert fb is not None
    assert fb.model == "fb-model"
    assert fb.env == {"ANTHROPIC_BASE_URL": "https://fb"}
    assert fb.fallback_model is None
    # The primary options object is untouched.
    assert primary.model == "primary"
    assert primary.env == {"A": "1"}
    assert primary.fallback_model == "sdk-fallback"


def test_agent_text_prefers_assistant_and_deduplicates_result():
    answer = AgentText()
    answer.add_assistant("plan")
    answer.add_result("plan")
    assert answer.value() == "plan"


def test_agent_text_assistant_wins_over_different_result():
    answer = AgentText()
    answer.add_assistant("assistant answer")
    answer.add_result("different final result")
    assert answer.value() == "assistant answer"


def test_agent_text_result_only_fallback_and_clear():
    answer = AgentText()
    answer.add_result("result only")
    assert answer.value() == "result only"
    answer.clear()
    assert answer.value() == ""


def test_agent_text_joins_assistant_chunks_and_ignores_empty():
    answer = AgentText()
    answer.add_assistant("")
    answer.add_assistant("first")
    answer.add_assistant("second")
    answer.add_result(None)
    assert answer.value() == "first\nsecond"
