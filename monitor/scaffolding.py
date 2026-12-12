"""Detect the requested stack and create missing target project files."""

from __future__ import annotations

import re
from pathlib import Path

from monitor.run_types import RunRequestError

_REPO_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")

PYTEST_INI_TEXT = "[pytest]\npythonpath = .\ntestpaths = tests\n"
GITIGNORE_TEXT = "__pycache__/\n*.py[cod]\n.pytest_cache/\n.venv/\n"

# Stacks a "Create new target" scaffold can lay down. The stack is
# detected from the ticket text (see detect_target_stack); Python is the
# fallback so a ticket naming no stack keeps today's behaviour.
TARGET_STACKS = ("python", "go", "java", "node", "rust")

_STACK_PATTERNS: dict[str, re.Pattern[str]] = {
    "go": re.compile(
        r"\bgolang\b|\bgo\.mod\b|\bgo\s+test\b|(?<![A-Za-z0-9_])Go(?![A-Za-z0-9_])"
    ),
    "java": re.compile(
        r"\bjava\b|\bmaven\b|\bgradle\b|\bspring\s+boot\b|\bpom\.xml\b|junit",
        re.IGNORECASE,
    ),
    "node": re.compile(
        r"\bnode\.?js\b|\bnpm\b|\btypescript\b|\bpackage\.json\b", re.IGNORECASE
    ),
    "rust": re.compile(r"\brand\b|\bcargo\b|\bCargo\.toml\b", re.IGNORECASE),
    "python": re.compile(
        r"\bpython\b|\bpytest\b|\bfastapi\b|__main__\.py|\bpyproject\.toml\b"
        r"|\brequirements\.txt\b",
        re.IGNORECASE,
    ),
}
# Strong file-name signals outrank prose mentions: a ticket naming
# pom.xml means Java even when the prose also says "Go" elsewhere.
_STACK_FILE_SIGNALS: tuple[tuple[str, str], ...] = (
    ("go.mod", "go"),
    ("pom.xml", "java"),
    ("build.gradle", "java"),
    ("build.gradle.kts", "java"),
    ("package.json", "node"),
    ("Cargo.toml", "rust"),
    ("pyproject.toml", "python"),
    ("requirements.txt", "python"),
    ("pytest.ini", "python"),
)
# Marker file present in an existing folder -> the stack that folder
# already declares. None means the folder declares no stack yet.
_MARKER_STACKS: tuple[tuple[str, str], ...] = (
    ("go.mod", "go"),
    ("pom.xml", "java"),
    ("build.gradle", "java"),
    ("build.gradle.kts", "java"),
    ("package.json", "node"),
    ("Cargo.toml", "rust"),
    ("pyproject.toml", "python"),
    ("pytest.ini", "python"),
)


def detect_target_stack(ticket_text: str) -> str:
    """Stack a new target should declare, named by the ticket text.

    Deterministic regex scan, first strong file-name signal wins, then
    prose mentions in go/java/node/rust/python order; no signal falls
    back to ``python`` (the factory default). This steers only
    *scaffolded* targets — for existing repos the ``factory.toml``
    contract, not the ticket, stays authoritative.
    """
    text = str(ticket_text or "")
    lowered = text.lower()
    for marker, stack in _STACK_FILE_SIGNALS:
        if marker.lower() in lowered:
            return stack
    for stack in ("go", "java", "node", "rust", "python"):
        if _STACK_PATTERNS[stack].search(text):
            return stack
    return "python"


def _existing_marker_stack(target: Path) -> str | None:
    for marker, stack in _MARKER_STACKS:
        if (target / marker).is_file():
            return stack
    return None


def factory_toml_text(stack: str, name: str = "") -> str:
    """Explicit gate/tester contract for a scaffolded target.

    Mirrors the semantics ``load_contract`` would otherwise derive:
    Python keeps green ``0`` plus tester-red ``0``/``5`` (the pytest
    default); every other stack gates on its native test command with
    green ``0`` only. ``name`` is currently informational only.
    """
    if stack not in TARGET_STACKS:
        raise RunRequestError(f"Unknown target stack: {stack}.")
    # The deterministic gate rejects ignored worktree files fail-closed.
    # Stacks whose test command writes a gitignored build directory must
    # therefore allow exactly that directory, or the gate would reject
    # its own build byproducts ("ignored file in changeset: target/").
    ignored_allow = ""
    if stack == "python":
        command = 'command = ["python3", "-m", "pytest", "-q"]'
        reds = "tester_red_exit_codes = [0, 5]\n"
        roots = 'write_roots = ["tests"]'
    elif stack == "go":
        command = 'command = ["go", "test", "./..."]'
        reds = ""
        roots = 'write_roots = ["."]'
    elif stack == "java":
        command = 'command = ["mvn", "test"]'
        reds = ""
        roots = 'write_roots = ["src/test"]'
        ignored_allow = 'ignored_allow = ["target/"]\n'
    elif stack == "node":
        command = 'command = ["npm", "test"]'
        reds = ""
        roots = 'write_roots = ["tests"]'
        ignored_allow = 'ignored_allow = ["node_modules/", "dist/"]\n'
    else:  # rust
        command = 'command = ["cargo", "test"]'
        reds = ""
        roots = 'write_roots = ["tests"]'
        ignored_allow = 'ignored_allow = ["target/"]\n'
    return (
        '# Written by "Create new target" in the monitor; edit freely.\n'
        f"# Stack: {stack}\n"
        "[gate]\n"
        f"{command}\n"
        "green_exit_codes = [0]\n"
        f"{ignored_allow}"
        "\n"
        "[tester]\n"
        f"{roots}\n"
        f"{reds}"
    )


def _scaffold_files(stack: str, name: str) -> list[tuple[str, str]]:
    """(relative path, text) the scaffold adds when the file is missing."""
    files: list[tuple[str, str]] = [("factory.toml", factory_toml_text(stack, name))]
    if stack == "python":
        files += [
            ("pytest.ini", PYTEST_INI_TEXT),
            (".gitignore", GITIGNORE_TEXT),
            ("tests/__init__.py", ""),
        ]
    elif stack == "go":
        files += [
            ("go.mod", f"module {name}\n\ngo 1.22\n"),
            (".gitignore", ".DS_Store\n*.test\n"),
        ]
    elif stack == "java":
        files += [
            (
                "pom.xml",
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                "<project><modelVersion>4.0.0</modelVersion>"
                f"<groupId>factory</groupId><artifactId>{name}</artifactId>"
                "<version>0.1.0</version>"
                "<properties><maven.compiler.release>17</maven.compiler.release>"
                "<project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>"
                "</properties></project>\n",
            ),
            (".gitignore", "target/\n.classpath\n.project\n.settings/\n"),
            ("src/test/.gitkeep", ""),
        ]
    elif stack == "node":
        files += [
            (
                "package.json",
                "{\n"
                f'  "name": "{name}",\n'
                '  "private": true,\n'
                '  "version": "0.1.0",\n'
                '  "scripts": { "test": "node --test tests/" }\n'
                "}\n",
            ),
            (".gitignore", "node_modules/\ndist/\n.DS_Store\n"),
            ("tests/.gitkeep", ""),
        ]
    else:  # rust
        files += [
            (
                "Cargo.toml",
                f'[package]\nname = "{name}"\nversion = "0.1.0"\nedition = "2021"\n',
            ),
            (".gitignore", "/target\nCargo.lock\n"),
            ("tests/.gitkeep", ""),
        ]
    return files


def validate_repo_name(value: str) -> str:
    """One directory segment under ``examples/``; nothing path-shaped.

    Rejects path separators, ``..``, hidden names, and empty input so the
    scaffold can never escape the examples root.
    """
    name = str(value or "").strip()
    if not name or name in {".", ".."} or "/" in name or "\\" in name:
        raise RunRequestError(
            "New target name must be a single folder name, e.g. target-pomodoro."
        )
    if name.startswith("."):
        raise RunRequestError("New target name must not start with a dot.")
    if not _REPO_NAME_RE.fullmatch(name) or len(name) > 64:
        raise RunRequestError(
            "New target name may use only lowercase letters, digits, '-' "
            "and '_', and must start with a letter or digit (max 64 chars)."
        )
    return name


def scaffold_target_repo(factory_root: Path, name: str, stack: str = "python") -> Path:
    """Create ``examples/<name>`` as a complete target project.

    Writes the stack scaffold (``factory.toml`` gate/tester contract,
    the stack's marker file, ``.gitignore``, test-folder skeleton).
    Idempotent and additive: an existing directory keeps its files;
    only missing scaffold files are written and existing content is
    never overwritten. When the folder already declares a different
    stack via a marker file and has no ``factory.toml`` yet, the call
    refuses instead of silently contracting the wrong stack.
    """
    validated = validate_repo_name(name)
    if stack not in TARGET_STACKS:
        raise RunRequestError(f"Unknown target stack: {stack}.")
    examples_dir = Path(factory_root).resolve() / "examples"
    target = examples_dir / validated
    try:
        resolved = target.resolve()
        resolved.relative_to(examples_dir.resolve())
    except (OSError, ValueError) as exc:
        raise RunRequestError(
            "New target name must stay inside the examples folder."
        ) from exc
    if target.exists() and not target.is_dir():
        raise RunRequestError(f"Cannot create target {validated}: path is a file.")
    if target.is_dir() and not (target / "factory.toml").exists():
        declared = _existing_marker_stack(target)
        if declared is not None and declared != stack:
            raise RunRequestError(
                f"Target {validated} already declares a {declared} stack "
                f"(marker file present) but the ticket names {stack}; "
                "write a factory.toml for the declared stack or pick "
                "another target name."
            )
    for rel, text in _scaffold_files(stack, validated):
        path = target / rel
        if path.exists():
            continue
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        except OSError as exc:
            raise RunRequestError(
                f"Could not create target {validated}: {exc}"
            ) from exc
    return target
