"""Check the host prerequisites for NATSForge on Linux, macOS, and Windows.

The factory itself is plain Python and git. NATS JetStream is the only
extra service; it runs either in Docker (default, see compose.yaml) or
as a native nats-server. This script reports which option the host has.
"""

from __future__ import annotations

import platform
import shutil
import socket
import subprocess
import sys
from pathlib import Path


def _run(args: list[str], timeout: float = 10.0) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            args,
            text=True,
            capture_output=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def _line(check: str, status: str, detail: str = "") -> None:
    suffix = f"  {detail}" if detail else ""
    print(f"{check:<14}{status}{suffix}")


def _port_open(host: str, port: int, timeout: float = 0.2) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    problems: list[str] = []
    notes: list[str] = []

    print("NATSForge doctor")
    machine = platform.machine() or "unknown"
    _line("platform", f"{platform.system()} {platform.release()} ({machine})")
    _line("root", str(root))

    if sys.version_info >= (3, 11):
        _line("python", "ok", platform.python_version())
    else:
        _line("python", "too old", f"{platform.python_version()} (need 3.11+)")
        problems.append("python 3.11+ is required")

    git = shutil.which("git")
    if git:
        version = _run([git, "--version"])
        detail = version.stdout.strip() if version and version.returncode == 0 else git
        _line("git", "ok", detail)
    else:
        _line("git", "missing")
        problems.append("git is required (worktrees and diffs)")

    docker = shutil.which("docker")
    docker_ok = False
    compose_ok = False
    if docker:
        info = _run([docker, "info", "--format", "{{.ServerVersion}}"], timeout=20)
        docker_ok = bool(info and info.returncode == 0)
        compose = _run([docker, "compose", "version", "--short"])
        compose_version = compose.stdout.strip() if compose and compose.returncode == 0 else ""
        compose_ok = docker_ok and bool(compose_version)
        if compose_ok:
            _line("docker", "ok", f"engine {info.stdout.strip()}, compose {compose_version}")
        elif docker_ok:
            _line("docker", "no compose", "install the docker compose plugin")
        else:
            _line("docker", "not running", "start Docker Desktop or dockerd")
    else:
        _line("docker", "missing")

    if docker_ok:
        _line("sandbox", "docker optional", "FACTORY_SANDBOX=docker wraps the frozen test command")
    else:
        _line("sandbox", "process", "Docker optional for FACTORY_SANDBOX=docker")

    native = shutil.which("nats-server")
    if native:
        version = _run([native, "--version"])
        detail = version.stdout.strip() if version and version.returncode == 0 else native
        _line("nats-server", "ok", detail)
    else:
        _line("nats-server", "not found", "(optional)")

    if (root / "compose.yaml").is_file():
        _line("compose.yaml", "ok")
    else:
        _line("compose.yaml", "missing")
        problems.append("compose.yaml is missing")

    if docker_ok and compose_ok:
        _line("nats backend", "docker", "start with: mise run nats")
    elif native:
        _line("nats backend", "native", "start with: mise run nats:native")
        notes.append("Docker with Compose is unavailable; the native nats-server fallback will be used")
    else:
        _line("nats backend", "none")
        problems.append("start Docker (recommended) or install nats-server")

    env_file = root / ".env"
    if env_file.is_file():
        _line(".env", "present")
    else:
        _line(".env", "missing", "copy .env.example to .env")
        notes.append("copy .env.example to .env and add ANTHROPIC_API_KEY")

    venv = root / ".venv"
    if venv.is_dir():
        _line("venv", "present", str(venv))
    else:
        _line("venv", "missing", "run: mise install && mise run install")
        notes.append("create the venv with: mise install && mise run install")

    if _port_open("127.0.0.1", 4222):
        _line("nats :4222", "listening")
    else:
        _line("nats :4222", "closed", "mise run nats")

    if (root / "targets" / "target").is_dir():
        _line("targets", "target present", "targets/target")
    else:
        _line("targets", "missing", "mise run seed")
        notes.append("create the sample target with: mise run seed (or New project in the monitor)")

    for note in notes:
        print(f"note: {note}")
    for problem in problems:
        print(f"error: {problem}")
    if problems:
        return 1
    print("ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
