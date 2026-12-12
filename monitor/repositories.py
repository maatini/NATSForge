"""Discover selectable repositories and describe their test commands."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from orchestrator.policy import allowed_repo_roots


@dataclass(frozen=True)
class RepoOption:
    name: str
    path: Path
    test_hint: str = ""


def repo_test_hint(path: Path) -> str:
    """Best-effort test command guess from marker files (display only)."""
    try:
        if (path / "go.mod").is_file():
            return "go test ./..."
        if (
            (path / "pom.xml").is_file()
            or (path / "build.gradle").is_file()
            or (path / "build.gradle.kts").is_file()
        ):
            return "./mvnw test or mvn test"
        if (path / "package.json").is_file():
            return "npm test"
        if (path / "pyproject.toml").is_file() or (path / "pytest.ini").is_file():
            return "pytest"
        if (path / "Cargo.toml").is_file():
            return "cargo test"
    except OSError:
        return ""
    return ""


def discover_repos(factory_root: Path, extra: str | None = None) -> list[RepoOption]:
    """Repos the UI may start. Only directories under known roots qualify."""
    candidates = allowed_repo_roots(Path(factory_root), extra)
    options: list[RepoOption] = []
    seen: set[str] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if not resolved.is_dir() or resolved.name in seen:
            continue
        seen.add(resolved.name)
        options.append(RepoOption(resolved.name, resolved, repo_test_hint(resolved)))
    return options
