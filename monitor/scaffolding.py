"""Detect the requested stack and create missing target project files."""

from __future__ import annotations

import json
import re
from pathlib import Path

from monitor.project_environments import environment_files
from monitor.run_types import RunRequestError

_REPO_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")

PYTEST_INI_TEXT = "[pytest]\npythonpath = .\ntestpaths = tests\n"
GITIGNORE_TEXT = "__pycache__/\n*.py[cod]\n.pytest_cache/\n.venv/\n"

# Stacks the monitor's "New project" scaffold can lay down. Python is
# the default so a project with no explicit choice still has the built-in
# pytest contract.
TARGET_STACKS = ("python", "go", "java", "node", "rust")
STACK_LABELS = {
    "python": "Python (pytest)",
    "go": "Go (go test)",
    "java": "Java (Maven)",
    "node": "Node.js (npm)",
    "rust": "Rust (cargo)",
}

_TEST_COMMANDS = {
    "python": ("python", "-m", "pytest", "-q"),
    "go": ("go", "test", "./..."),
    "java": ("mvn", "test"),
    "node": ("npm", "test"),
    "rust": ("cargo", "test"),
}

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
    """Explicit contracts are only needed for non-Python stacks."""
    if stack not in TARGET_STACKS or stack == "python":
        raise RunRequestError(f"No explicit test contract for stack: {stack}.")
    # The deterministic gate rejects ignored worktree files fail-closed.
    # Stacks whose test command writes a gitignored build directory must
    # therefore allow exactly that directory, or the gate would reject
    # its own build byproducts ("ignored file in changeset: target/").
    ignored_allow = ""
    if stack == "go":
        roots = 'write_roots = ["."]'
    elif stack == "java":
        roots = 'write_roots = ["src/test"]'
        ignored_allow = 'ignored_allow = ["target/"]\n'
    elif stack == "node":
        roots = 'write_roots = ["tests"]'
        ignored_allow = 'ignored_allow = ["node_modules/", "dist/"]\n'
    else:  # rust
        roots = 'write_roots = ["tests"]'
        ignored_allow = 'ignored_allow = ["target/"]\n'
    return (
        '# Written by "New project" in the monitor; edit freely.\n'
        f"# Stack: {stack}\n"
        "[gate]\n"
        f"command = {json.dumps(_TEST_COMMANDS[stack])}\n"
        "green_exit_codes = [0]\n"
        f"{ignored_allow}"
        "\n"
        "[tester]\n"
        f"{roots}\n"
    )


def _scaffold_files(stack: str, name: str, environment: str) -> list[tuple[str, str]]:
    """(relative path, text) the scaffold adds when the file is missing."""
    extras = environment_files(environment, stack, _TEST_COMMANDS[stack])
    # An explicit command bypasses the built-in pytest RED report check.
    files = [] if stack == "python" else [("factory.toml", factory_toml_text(stack, name))]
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
        # Node 24 expects a file pattern, not a directory. Keep legacy targets unchanged.
        test = (
            'node --test "tests/**/*.{js,cjs,mjs}"'
            if environment == "mise" else "node --test tests/"
        )
        files += [
            (
                "package.json",
                "{\n"
                f'  "name": "{name}",\n'
                '  "private": true,\n'
                '  "version": "0.1.0",\n'
                f'  "scripts": {{ "test": {json.dumps(test)} }}\n'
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
    return files + extras


def validate_repo_name(value: str) -> str:
    """One directory segment under ``targets/``; nothing path-shaped.

    Rejects path separators, ``..``, hidden names, and empty input so the
    scaffold can never escape the targets root.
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


def scaffold_target_repo(
    factory_root: Path, name: str, stack: str = "python", *, environment: str = "none"
) -> Path:
    """Create ``targets/<name>`` as a complete target project.

    Writes the stack scaffold (explicit contract for non-Python stacks,
    the stack's marker file, ``.gitignore``, test-folder skeleton).
    An environment requires a fresh directory. Without one the helper
    is additive: an existing directory keeps its files;
    only missing scaffold files are written and existing content is
    never overwritten. When the folder already declares a different
    stack via a marker file and has no ``factory.toml`` yet, the call
    refuses instead of silently contracting the wrong stack.
    """
    validated = validate_repo_name(name)
    if stack not in TARGET_STACKS:
        raise RunRequestError(f"Unknown target stack: {stack}.")
    files = _scaffold_files(stack, validated, environment)
    targets_dir = Path(factory_root).resolve() / "targets"
    target = targets_dir / validated
    try:
        resolved = target.resolve()
        resolved.relative_to(targets_dir.resolve())
    except (OSError, ValueError) as exc:
        raise RunRequestError(
            "New target name must stay inside the targets folder."
        ) from exc
    if environment != "none":
        try:
            target.mkdir(parents=True, exist_ok=False)
        except FileExistsError as exc:
            raise RunRequestError(f"Project {validated} already exists.") from exc
        except OSError as exc:
            raise RunRequestError(f"Could not create target {validated}: {exc}") from exc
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
    for rel, text in files:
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


SAMPLE_TARGET_GITIGNORE = "__pycache__/\n*.py[cod]\n.pytest_cache/\n"
SAMPLE_TARGET_UTILS = (
    '"""Sample target module. The sample ticket asks the builder to add add(a, b)."""\n'
)
SAMPLE_TARGET_TESTS_INIT = "# Sample target tests. The builder adds test_utils.py.\n"


def write_sample_target(dest: Path) -> Path:
    """Write the unsolved Python starter into ``dest`` (missing files only)."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    files = (
        (".gitignore", SAMPLE_TARGET_GITIGNORE),
        ("pytest.ini", PYTEST_INI_TEXT),
        ("tests/__init__.py", SAMPLE_TARGET_TESTS_INIT),
        ("utils.py", SAMPLE_TARGET_UTILS),
    )
    for rel, text in files:
        path = dest / rel
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return dest


def seed_sample_target(factory_root: Path) -> Path:
    """Create ``targets/target`` under the factory root if files are missing."""
    return write_sample_target(Path(factory_root) / "targets" / "target")
