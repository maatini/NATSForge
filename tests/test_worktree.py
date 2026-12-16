"""git worktree isolation: builder writes only in a detached tree."""

from pathlib import Path

import pytest

from orchestrator.worktree import (
    create_worktree,
    ensure_git_repo,
    git_diff,
    remove_worktree,
    resolve_inside_worktree,
)


def _init_repo(path: Path, files: dict[str, str]) -> Path:
    path.mkdir(parents=True)
    for rel, content in files.items():
        dest = path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content)
    ensure_git_repo(path)
    return path


def test_ensure_git_repo_is_idempotent(tmp_path: Path):
    repo = tmp_path / "target"
    repo.mkdir()
    (repo / "utils.py").write_text("# empty\n")
    ensure_git_repo(repo)
    ensure_git_repo(repo)
    assert (repo / ".git").exists()


def test_create_worktree_is_isolated_copy_of_head(tmp_path: Path):
    repo = _init_repo(tmp_path / "repo", {"utils.py": "def noop():\n    return None\n"})
    root = tmp_path / "worktrees"
    wt = create_worktree(repo, task_id="task-abc", worktree_root=root)

    assert wt.exists()
    assert (wt / "utils.py").read_text() == "def noop():\n    return None\n"
    # Mutating the worktree must not change the original repo.
    (wt / "utils.py").write_text("def add(a, b):\n    return a + b\n")
    assert (repo / "utils.py").read_text() == "def noop():\n    return None\n"


def test_git_diff_reports_worktree_changes(tmp_path: Path):
    repo = _init_repo(tmp_path / "repo", {"utils.py": "x = 1\n"})
    wt = create_worktree(repo, "t1", tmp_path / "wt")
    (wt / "utils.py").write_text("x = 2\n")
    diff = git_diff(wt)
    assert "utils.py" in diff
    assert "+x = 2" in diff


def test_git_diff_omits_untracked_binary_files(tmp_path: Path):
    repo = _init_repo(tmp_path / "repo", {"utils.py": "x = 1\n"})
    wt = create_worktree(repo, "t-bin", tmp_path / "wt")
    cache = wt / "__pycache__"
    cache.mkdir()
    (cache / "utils.cpython-311.pyc").write_bytes(b"\x16\x0d\x0d\n\x00\xff")
    (wt / "tests").mkdir()
    (wt / "tests" / "test_utils.py").write_text("def test_add():\n    assert True\n")
    diff = git_diff(wt)
    assert "tests/test_utils.py" in diff
    assert "+def test_add()" in diff
    assert "__pycache__" not in diff
    assert ".pyc" not in diff


def test_sample_target_has_bytecode_gitignore(tmp_path: Path):
    from monitor.scaffolding import write_sample_target

    dest = write_sample_target(tmp_path / "t")
    text = (dest / ".gitignore").read_text()
    assert "__pycache__/" in text
    assert "*.py[cod]" in text
    assert ".pytest_cache/" in text


def test_remove_worktree_cleans_up(tmp_path: Path):
    repo = _init_repo(tmp_path / "repo", {"a.txt": "a\n"})
    wt = create_worktree(repo, "t-clean", tmp_path / "wt")
    assert wt.exists()
    remove_worktree(repo, wt, "t-clean")
    assert not wt.exists()


def test_non_git_source_is_not_mutated(tmp_path: Path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "utils.py").write_text("def noop():\n    pass\n")
    wt = create_worktree(src, "from-plain", tmp_path / "wt")
    assert not (src / ".git").exists()
    assert (wt / "utils.py").read_text() == "def noop():\n    pass\n"
    (wt / "utils.py").write_text("changed\n")
    assert (src / "utils.py").read_text() == "def noop():\n    pass\n"


def test_resolve_inside_worktree_rejects_escape(tmp_path: Path):
    repo = _init_repo(tmp_path / "repo", {"utils.py": ""})
    wt = create_worktree(repo, "t2", tmp_path / "wt")
    inside = resolve_inside_worktree(wt, str(wt / "utils.py"))
    assert inside.name == "utils.py"
    try:
        resolve_inside_worktree(wt, str(tmp_path / "secret.txt"))
        assert False, "escape should be rejected"
    except ValueError:
        pass


@pytest.mark.parametrize(
    ("stack", "directory"),
    [
        ("rust", "target"),
        ("java", "target"),
        ("python", ".venv"),
        ("python", ".pytest_cache"),
        ("node", "node_modules"),
    ],
)
def test_mise_followup_skips_local_build_cache_before_copy(
    tmp_path: Path, stack: str, directory: str
):
    from monitor.scaffolding import scaffold_target_repo

    repo = scaffold_target_repo(tmp_path, "demo", stack, environment="mise")
    cache = repo / directory
    cache.mkdir()
    (cache / "link").symlink_to(tmp_path / "missing")
    (repo / "mise.lock").write_text("keep")
    root = tmp_path / "wt"
    wt = create_worktree(repo, "after-test", root)
    assert not (root / "_sources/after-test" / directory).exists()
    assert (wt / "mise.lock").read_text() == "keep"
    assert (wt / "mise.toml").is_file() and (wt / "DEVELOPMENT.md").is_file()
    assert (cache / "link").is_symlink()


def test_mise_followup_keeps_nonignored_target_directory(tmp_path: Path):
    repo = tmp_path / "demo"
    (repo / "target").mkdir(parents=True)
    (repo / "target/data.txt").write_text("source")
    (repo / "mise.toml").write_text("[tools]\n")
    (repo / ".gitignore").write_text("target/\n!target/\n")
    wt = create_worktree(repo, "plain", tmp_path / "wt")
    assert (wt / "target/data.txt").read_text() == "source"
