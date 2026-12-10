"""Shared fixtures. A real NATS server is the evidence store for integration tests.

The suite prefers a native ``nats-server`` binary. When it is not on
PATH, it starts the same image as ``compose.yaml`` in Docker instead, so
the project runs on any host with either one. Set ``NATS_TEST_BACKEND``
to ``docker`` or ``native`` to force a backend.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import socket
import subprocess
import time
import uuid
from collections.abc import Iterator

import nats
import pytest

from events.schema import STREAM_NAME

NATS_TEST_IMAGE = os.environ.get("NATS_TEST_IMAGE", "nats:2.11-alpine")
NATS_HOST = "127.0.0.1"


def _free_port() -> int:
    sock = socket.socket()
    sock.bind((NATS_HOST, 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _wait_for_port(port: int, timeout: float = 5.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection((NATS_HOST, port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"nats-server did not listen on {port} within {timeout}s")


def _ensure_image(image: str) -> None:
    inspect = subprocess.run(
        ["docker", "image", "inspect", image],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if inspect.returncode == 0:
        return
    print(f"[tests] pulling {image} (one-time)", flush=True)
    subprocess.run(["docker", "pull", image], check=True)


def _docker_port(name: str, container_port: int = 4222, timeout: float = 20.0) -> int:
    deadline = time.time() + timeout
    while time.time() < deadline:
        proc = subprocess.run(
            ["docker", "port", name, f"{container_port}/tcp"],
            text=True,
            capture_output=True,
        )
        lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
        if proc.returncode == 0 and lines:
            return int(lines[-1].rsplit(":", 1)[1])
        time.sleep(0.1)
    raise RuntimeError(f"docker did not publish port {container_port} for {name}")


@pytest.fixture(scope="session")
def _nats_server_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """One NATS JetStream server for the whole session.

    A server per test added startup churn to every integration case. The
    FACTORY stream is still deleted before each test, so every test sees
    the same clean evidence log as before.
    """
    backend = os.environ.get("NATS_TEST_BACKEND", "auto").strip().lower()
    native = shutil.which("nats-server")
    if backend not in {"auto", "docker", "native"}:
        raise RuntimeError(f"NATS_TEST_BACKEND must be auto, docker, or native (got {backend})")
    if backend == "native" and not native:
        raise RuntimeError("NATS_TEST_BACKEND=native but nats-server is not on PATH")
    if not shutil.which("docker") and not native:
        raise RuntimeError(
            "tests need nats-server on PATH or Docker; "
            "install one of them or set NATS_TEST_BACKEND"
        )
    if backend == "native" or (backend == "auto" and native):
        port = _free_port()
        store = tmp_path_factory.mktemp("nats-store")
        proc = subprocess.Popen(
            [
                "nats-server",
                "-js",
                "-p",
                str(port),
                "-sd",
                str(store),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_for_port(port)
            yield f"nats://{NATS_HOST}:{port}"
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        return

    _ensure_image(NATS_TEST_IMAGE)
    name = f"natsforge-test-{uuid.uuid4().hex[:10]}"
    subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "-d",
            "--name",
            name,
            "-p",
            f"{NATS_HOST}::4222",
            NATS_TEST_IMAGE,
            "-js",
            "-sd",
            "/data",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    try:
        port = _docker_port(name)
        _wait_for_port(port, timeout=30.0)
        yield f"nats://{NATS_HOST}:{port}"
    finally:
        subprocess.run(
            ["docker", "rm", "-f", name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


async def _delete_factory_stream(url: str) -> None:
    nc = await nats.connect(url)
    try:
        try:
            await nc.jetstream().delete_stream(STREAM_NAME)
        except nats.js.errors.NotFoundError:
            pass
    finally:
        await nc.close()


def _reset_factory_stream(url: str) -> None:
    asyncio.run(_delete_factory_stream(url))


@pytest.fixture()
def nats_url(_nats_server_url: str) -> Iterator[str]:
    """Function-scoped clean FACTORY stream on the session server."""
    _reset_factory_stream(_nats_server_url)
    yield _nats_server_url


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    """Mark every test that asks for the live NATS fixture.

    ``pytest -m "not integration"`` then gives a fast, fully offline run;
    ``pytest -m integration`` runs only the evidence-store tests.
    """
    for item in items:
        if "nats_url" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.integration)
