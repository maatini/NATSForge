"""Local development files for New project. Never activate tools in the monitor."""

from __future__ import annotations

import json
import shlex

from monitor.run_types import RunRequestError

_MISE_MIN_VERSION = "2026.12.9"
ENVIRONMENT_LABELS = {"none": "None (default)", "mise": "mise — mise.toml"}

# Only these fixed tool and command literals enter the generated task.
_MISE_TOOLS = {
    "python": {"python": "3.11.18", "uv": "0.13.15"},
    "go": {"go": "1.27.5"},
    "java": {"java": "temurin-17.0.21+9", "maven": "3.9.16"},
    "node": {"node": "24.24.0"},
    "rust": {"rust": "1.100.1"},
}

_STACK_GUIDES = {
    "python": (
        "python --version",
        "uv runs pytest in an isolated environment, not the factory venv. "
        "Add further test dependencies with `--with` in the task. "
        "pytest exits with code 5 until tests exist under `tests/`.",
    ),
    "go": ("go version", "Add a Go package and a `_test.go` file before testing."),
    "java": (
        "mvn --version",
        "Add your test framework to `pom.xml` and tests under `src/test/java/`. "
        "Maven can succeed with no tests.",
    ),
    "node": (
        "node --version",
        "Add Node tests under `tests/` (.js, .cjs or .mjs). "
        "Run `mise exec -- npm install` if you add dependencies.",
    ),
    "rust": (
        "cargo --version",
        "Install a system C linker (e.g. build-essential on Debian). "
        "Add `src/lib.rs` or `src/main.rs` and tests before running Cargo.",
    ),
}


def _guide(stack: str) -> str:
    check, note = _STACK_GUIDES[stack]
    return f"""# Local development with mise

Use [mise](https://mise.jdx.dev/) {_MISE_MIN_VERSION} or newer. Review `mise.toml`
and project code before running commands, including after applying changes.

## Inside the factory checkout

Start a clean shell **outside** the checkout without factory secrets or an
active virtual environment. Set the search boundary **before** entering the
project. It stops parent config discovery, not already exported variables.
Replace both placeholders below (POSIX shell):

```sh
export MISE_CEILING_PATHS=/absolute/path/to/NATSForge/targets
cd "$MISE_CEILING_PATHS/<project-name>"
```

## Setup and tests

For a standalone copy, just open the project root in a clean shell.
For either layout, check that `mise config ls` does not list the factory's
`mise.toml`. Stop if it does. Then run:

```sh
mise trust mise.toml
mise install
mise exec -- {check}
mise run test
```

The first run may download tools and dependencies. {note}

This task runs local tests only. Factory runs still require their own tools
and use the target test contract, not this mise task.
"""


def environment_files(
    environment: str, stack: str, command: tuple[str, ...]
) -> list[tuple[str, str]]:
    if environment == "none":
        return []
    if environment != "mise" or stack not in _MISE_TOOLS:
        raise RunRequestError("Unsupported development environment for this stack.")
    tools = _MISE_TOOLS[stack]
    if stack == "python":
        command = (
            "uv",
            "run",
            "--no-project",
            "--isolated",
            "--python",
            tools["python"],
            "--with",
            "pytest==9.2.0",
            *command,
        )
    versions = "\n".join(f'{tool} = "{version}"' for tool, version in tools.items())
    config = (
        f'min_version = "{_MISE_MIN_VERSION}"\n\n'
        f"[tools]\n{versions}\n\n"
        f"[tasks.test]\nrun = {json.dumps(shlex.join(command))}\n"
    )
    return [("mise.toml", config), ("DEVELOPMENT.md", _guide(stack))]
