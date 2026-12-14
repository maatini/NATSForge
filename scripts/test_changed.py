"""Run the fast tests affected by the current working-tree changes.

The suite stays in one directory (tests import each other and docs link to
individual files), but a local change does not need all of it. This tool
maps changed paths to tests through the static import graph of the project
packages and a few explicit fallbacks:

- changed source module -> tests importing it directly or through a module
  that imports it (transitively)
- changed test file -> that test plus tests importing it
- monitor templates/static -> tests importing any monitor module
- docs/README/AGENTS -> the documentation/README tests
- shared config, fixtures or helpers -> the full fast suite

Use ``mise run test:changed`` or:
``python scripts/test_changed.py [--base REF] [--list] [--all] [-- pytest args]``
"""

from __future__ import annotations

import argparse
import ast
import subprocess
import sys
from collections import defaultdict, deque
from collections.abc import Iterable, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE_PACKAGES = ("agents", "events", "monitor", "orchestrator", "scripts")

# Changes here can affect any test, so select the full fast suite.
FULL_SUITE_PREFIXES = (
    ".github/",
    "tests/fakes/",
)
FULL_SUITE_FILES = {
    "pyproject.toml",
    "pytest.ini",
    "requirements.txt",
    "mise.toml",
    "scripts/check_ratchets.py",
    "tests/conftest.py",
    "tests/fake_orchestrator.py",
    "tests/monitor_events.py",
}
DOC_FILES = {"README.md", "AGENTS.md"}
DOC_TEST_FILES = (
    "tests/test_docs_hardening.py",
    "tests/test_seed.py",
    "tests/test_orchestrator.py",
)


def module_name(rel_path: str | Path) -> str | None:
    """Dotted module name for a project package or test Python file."""
    path = Path(rel_path).as_posix().lstrip("./")
    if not path.endswith(".py"):
        return None
    parts = path[:-3].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    if not parts:
        return None
    return ".".join(parts)


def _known_project_modules(root: Path) -> set[str]:
    known: set[str] = set()
    for package in SOURCE_PACKAGES:
        base = root / package
        if not base.is_dir():
            continue
        for path in base.rglob("*.py"):
            rel = path.relative_to(root).as_posix()
            if "__pycache__" in rel.split("/"):
                continue
            name = module_name(rel)
            if name:
                known.add(name)
    tests_dir = root / "tests"
    if tests_dir.is_dir():
        for path in tests_dir.rglob("*.py"):
            rel = path.relative_to(root).as_posix()
            if "__pycache__" in rel.split("/"):
                continue
            name = module_name(rel)
            if name:
                known.add(name)
    return known


def _is_project_module(name: str, known: set[str]) -> bool:
    top = name.split(".", 1)[0]
    return top in SOURCE_PACKAGES or top == "tests"


def imported_modules(path: Path, known: set[str]) -> set[str]:
    """Project modules referenced by ``path`` (including parent packages)."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return set()
    imported: set[str] = set()

    def add(name: str) -> None:
        if not name or not _is_project_module(name, known):
            return
        parts = name.split(".")
        for index in range(1, len(parts) + 1):
            candidate = ".".join(parts[:index])
            if candidate in known:
                imported.add(candidate)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level or not node.module:
                continue
            add(node.module)
            for alias in node.names:
                if alias.name == "*":
                    continue
                candidate = f"{node.module}.{alias.name}"
                if candidate in known:
                    add(candidate)
    return imported


def _dependency_map(root: Path, known: set[str]) -> dict[str, set[str]]:
    deps: dict[str, set[str]] = {}
    for package in SOURCE_PACKAGES:
        base = root / package
        if not base.is_dir():
            continue
        for path in base.rglob("*.py"):
            rel = path.relative_to(root).as_posix()
            if "__pycache__" in rel.split("/"):
                continue
            name = module_name(rel)
            if not name:
                continue
            deps[name] = imported_modules(path, known) - {name}
    return deps


def _test_import_map(root: Path, known: set[str]) -> dict[str, set[str]]:
    imports: dict[str, set[str]] = {}
    for path in sorted((root / "tests").glob("test_*.py")):
        imports[path.relative_to(root).as_posix()] = imported_modules(path, known)
    return imports


def _fast_test_files(root: Path) -> list[str]:
    return sorted(
        path.relative_to(root).as_posix()
        for path in (root / "tests").glob("test_*.py")
    )


def _selected_all_fast(root: Path, known: set[str]) -> list[str]:
    return _fast_test_files(root)


def _affected_source_modules(
    changed: Iterable[str],
    deps: dict[str, set[str]],
) -> set[str]:
    reverse: dict[str, set[str]] = defaultdict(set)
    for module, imported in deps.items():
        for dependency in imported:
            reverse[dependency].add(module)
    affected: set[str] = set()
    queue: deque[str] = deque()
    for path in changed:
        name = module_name(path)
        if name and (path.endswith(".py")):
            queue.append(name)
    while queue:
        module = queue.popleft()
        if module in affected:
            continue
        affected.add(module)
        for dependent in reverse.get(module, ()):
            if dependent not in affected:
                queue.append(dependent)
    return affected


def _classify_changed_paths(
    paths: set[str],
    all_tests: list[str],
    selected: set[str],
    root: Path,
) -> tuple[list[str], bool, bool]:
    """Split paths into source selections, docs and full-suite fallbacks."""
    source_changes: list[str] = []
    doc_changed = False
    for path in paths:
        if path.startswith("tests/") and path.endswith(".py"):
            if path in all_tests:
                selected.add(path)
            continue
        if path in DOC_FILES or path.startswith("docs/") or path.endswith(".md"):
            doc_changed = True
            continue
        if path.startswith(("monitor/templates/", "monitor/static/")):
            source_changes.append("monitor/__all__")
            continue
        if path.startswith("examples/"):
            return source_changes, doc_changed, True
        if path.startswith("benchmarks/"):
            bench = "tests/test_benchmarks.py"
            if (root / bench).is_file():
                selected.add(bench)
                continue
            return source_changes, doc_changed, True
        if path.endswith(".py") and path.split("/", 1)[0] in SOURCE_PACKAGES:
            source_changes.append(path)
            continue
        # Unknown paths (tooling, data, docs assets) fail safe: full suite.
        return source_changes, doc_changed, True
    return source_changes, doc_changed, False


def select_tests(changed_paths: Iterable[str], *, root: Path = ROOT) -> list[str]:
    """Return test files affected by ``changed_paths`` (sorted, relative).

    Unknown or shared paths fall back to the full fast suite instead of
    silently skipping coverage.
    """
    paths = {
        Path(path).as_posix().lstrip("./")
        for path in changed_paths
        if str(path).strip()
    }
    if not paths:
        return []
    all_tests = _fast_test_files(root)
    known = _known_project_modules(root)

    # Shared fixtures/helpers/config: be conservative and run everything.
    for path in paths:
        if path in FULL_SUITE_FILES or path.startswith(FULL_SUITE_PREFIXES):
            return all_tests
        if path.startswith("tests/") and path.endswith(".py") and "/test_" not in path:
            return all_tests

    selected: set[str] = set()
    source_changes, doc_changed, fallback = _classify_changed_paths(
        paths, all_tests, selected, root
    )
    if fallback:
        return all_tests
    if doc_changed:
        selected.update(
            test for test in DOC_TEST_FILES if (root / test).is_file()
        )

    deps = _dependency_map(root, known)
    test_imports = _test_import_map(root, known)

    if "monitor/__all__" in source_changes:
        selected.update(
            test
            for test, imports in test_imports.items()
            if any(
                module.startswith("monitor.") or module == "monitor"
                for module in imports
            )
        )

    real_source = [path for path in source_changes if path != "monitor/__all__"]
    affected = _affected_source_modules(real_source, deps)
    for test, imports in test_imports.items():
        if imports & affected:
            selected.add(test)

    # A changed test can also be imported by another test module.
    changed_tests = {path for path in paths if path in all_tests}
    if changed_tests:
        selected.update(changed_tests)
        changed_test_modules = {module_name(path) for path in changed_tests}
        for test, imports in test_imports.items():
            if imports & changed_test_modules:
                selected.add(test)

    if not selected:
        return all_tests
    return sorted(selected)

def git_changed_paths(root: Path = ROOT, base: str | None = None) -> list[str]:
    """Tracked changes relative to ``base`` (default HEAD) plus untracked files."""
    def run(*args: str) -> str:
        result = subprocess.run(
            ["git", *args],
            cwd=root,
            text=True,
            capture_output=True,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or "git command failed")
        return result.stdout

    ref = f"{base}" if base else "HEAD"
    tracked = run("diff", "--name-only", ref)
    untracked = run("ls-files", "--others", "--exclude-standard")
    return sorted({line.strip() for line in (tracked + "\n" + untracked).splitlines() if line.strip()})


def main(argv: Sequence[str] | None = None, *, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", help="Compare against this ref instead of HEAD")
    parser.add_argument("--list", action="store_true", help="Print test files only")
    parser.add_argument("--all", action="store_true", help="Ignore changes; full fast suite")
    parser.add_argument(
        "pytest_args",
        nargs=argparse.REMAINDER,
        help="Extra pytest arguments after --",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    extra = list(args.pytest_args)
    if extra and extra[0] == "--":
        extra = extra[1:]

    if args.all:
        selected = _fast_test_files(root)
        print(f"selected {len(selected)} test files (full fast suite)")
    else:
        try:
            changed = git_changed_paths(root, args.base)
        except RuntimeError as exc:
            print(f"test_changed: {exc}", file=sys.stderr)
            return 2
        if not changed:
            print("test_changed: no changed files; nothing to run")
            return 0
        selected = select_tests(changed, root=root)
        if not selected:
            print("test_changed: no affected tests selected")
            return 0
        print(
            f"test_changed: {len(changed)} changed file(s) -> "
            f"{len(selected)} test file(s)"
        )
        if len(selected) == len(_fast_test_files(root)):
            print("test_changed: falling back to the full fast suite")

    if args.list:
        print("\n".join(selected))
        return 0
    command = [sys.executable, "-m", "pytest", *selected, "-q", "-m", "not integration"]
    command.extend(extra)
    return subprocess.call(command, cwd=root)


if __name__ == "__main__":
    raise SystemExit(main())
