"""Filtering and grouping for the task list.

This is a pure projection over ``TaskSummary`` objects. Nothing here
writes to the stream, the sidecars, or a worktree; the dashboard only
decides what the evidence view shows.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping
from urllib.parse import urlencode

from monitor.flow import parse_timestamp
from monitor.status import TaskSummary

STATUS_LABELS = {
    "all": "all",
    "active": "running",
    "human": "awaiting human",
    "failed": "failed",
    "done": "done",
    "cancelled": "cancelled",
}
SINCE_LABELS = {
    "all": "any time",
    "24h": "last 24 h",
    "7d": "last 7 days",
    "30d": "last 30 days",
}
_SINCE_WINDOWS = {
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}


@dataclass(frozen=True)
class TaskQuery:
    status: str = "all"
    repo: str = ""
    since: str = "all"
    q: str = ""

    @classmethod
    def from_mapping(cls, values: Mapping[str, str]) -> "TaskQuery":
        status = str(values.get("status") or "all").strip().lower()
        if status not in STATUS_LABELS:
            status = "all"
        since = str(values.get("since") or "all").strip().lower()
        if since not in SINCE_LABELS:
            since = "all"
        return cls(
            status=status,
            repo=str(values.get("repo") or "").strip(),
            since=since,
            q=str(values.get("q") or "").strip(),
        )

    def params(self, **overrides: str) -> dict[str, str]:
        values = {
            "status": self.status,
            "repo": self.repo,
            "since": self.since,
            "q": self.q,
        }
        values.update(overrides)
        return {key: value for key, value in values.items() if value and value != "all"}


def task_status(task: TaskSummary) -> str:
    if task.cancelled:
        return "cancelled"
    if not task.completed:
        return "active"
    if task.review == "needs_human" and task.human == "missing":
        return "human"
    if task.merge_allowed:
        return "done"
    return "failed"


def failure_label(task: TaskSummary) -> str:
    if task.gate != "passed":
        return f"gate {task.gate}"
    if task.review != "passed":
        return f"review {task.review}"
    return "blocked"


def _repo_name(path: str | None) -> str:
    if not path:
        return ""
    return Path(str(path)).name


def _matches_repo(task: TaskSummary, repo: str) -> bool:
    if not repo:
        return True
    if not task.repo:
        return False
    return repo in {task.repo, _repo_name(task.repo)}


def _matches_time(task: TaskSummary, since: str, now: datetime) -> bool:
    window = _SINCE_WINDOWS.get(since)
    if window is None:
        return True
    created = parse_timestamp(task.created_at)
    if created is None:
        return False
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return created >= now - window


def _matches_text(task: TaskSummary, query: str) -> bool:
    if not query:
        return True
    needle = query.casefold()
    haystack = " ".join(
        str(value or "")
        for value in (task.task_id, task.ticket_name, task.ticket_path, task.repo)
    ).casefold()
    return needle in haystack


def dashboard_view(
    tasks: Iterable[TaskSummary],
    query: TaskQuery,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    scoped = [
        task
        for task in tasks
        if _matches_repo(task, query.repo)
        and _matches_time(task, query.since, now)
        and _matches_text(task, query.q)
    ]
    scoped.sort(key=lambda item: item.created_at or "", reverse=True)

    counts = Counter(task_status(task) for task in scoped)
    counts["all"] = len(scoped)

    status_options = []
    for key, label in STATUS_LABELS.items():
        status_options.append(
            {
                "key": key,
                "label": label,
                "count": counts.get(key, 0),
                "active": key == query.status,
                "href": "/?" + urlencode(query.params(status=key)),
            }
        )

    selected = [
        task for task in scoped if query.status == "all" or task_status(task) == query.status
    ]

    grouped: dict[str, list[TaskSummary]] = {}
    for task in scoped:
        if task_status(task) != "failed":
            continue
        grouped.setdefault(failure_label(task), []).append(task)
    failures = [
        {
            "label": label,
            "count": len(items),
            "tasks": items,
            "href": "/?" + urlencode(query.params(status="failed")),
        }
        for label, items in sorted(grouped.items(), key=lambda item: (-len(item[1]), item[0]))
    ]

    repos = sorted(
        {
            name
            for name in (_repo_name(task.repo) for task in tasks)
            if name
        }
    )
    since_options = [
        {
            "key": key,
            "label": label,
            "active": key == query.since,
            "href": "/?" + urlencode(query.params(since=key)),
        }
        for key, label in SINCE_LABELS.items()
    ]
    return {
        "tasks": selected,
        "query": query,
        "counts": dict(counts),
        "status_options": status_options,
        "since_options": since_options,
        "failures": failures,
        "repos": repos,
        "total": len(scoped),
        "unfiltered": not (query.repo or query.q or query.since != "all" or query.status != "all"),
    }
