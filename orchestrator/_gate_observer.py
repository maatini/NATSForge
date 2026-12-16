"""Read-only pytest observation for a single host gate. No verdict hooks."""

import hashlib
import json
import os
from pathlib import Path


class Observation:
    def __init__(self, path: str):
        self.path = Path(path)
        self.selected: list[str] = []
        self.finished: list[str] = []
        self.failed: list[str] = []
        self.incomplete = False

    def pytest_collection_finish(self, session):
        self.selected = sorted(item.nodeid for item in session.items)

    def pytest_runtest_logreport(self, report):
        if report.when == "call":
            self.finished.append(report.nodeid)
            if report.failed:
                self.failed.append(report.nodeid)
        elif report.failed:
            self.incomplete = True

    def pytest_sessionfinish(self, session, exitstatus):
        if (
            exitstatus != 1
            or self.incomplete
            or not 1 <= len(self.failed) <= 64
            or self.selected != sorted(self.finished)
            or len(self.selected) != len(set(self.selected))
        ):
            return
        scope = hashlib.sha256(json.dumps(self.selected).encode()).hexdigest()
        names = []
        for node in self.failed:
            base, bracket, params = node.partition("[")
            if bracket:
                base += "[#" + hashlib.sha256(params.encode()).hexdigest()[:16] + "]"
            names.append(base)
        try:
            with self.path.open("r+b") as handle:
                handle.write(json.dumps(dict(scope=scope, ids=sorted(names))).encode())
        except OSError:
            pass  # Diagnostics cannot change the exit status.


def pytest_configure(config):
    path = os.environ.pop("FACTORY_GATE_OBSERVER", "")
    if path:
        config.pluginmanager.register(Observation(path))
