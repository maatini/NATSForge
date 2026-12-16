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
from monitor.status import TaskSummary, progress_view
from orchestrator.stream_config import positive_setting

STATUS_LABELS = {
    "all": "all",
    "active": "running",
    "queued": "queued",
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
SORT_LABELS = {
    "newest": "newest first",
    "oldest": "oldest first",
    "longest": "longest running",
}
# Active tasks older than this surface in the attention inbox.
LONG_RUNNING_S = 15 * 60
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
    sort: str = "newest"
    failure: str = ""
    page: int = 1

    @classmethod
    def from_mapping(cls, values: Mapping[str, str]) -> "TaskQuery":
        status = str(values.get("status") or "all").strip().lower()
        if status not in STATUS_LABELS:
            status = "all"
        since = str(values.get("since") or "all").strip().lower()
        if since not in SINCE_LABELS:
            since = "all"
        sort = str(values.get("sort") or "newest").strip().lower()
        if sort not in SORT_LABELS:
            sort = "newest"
        page = str(values.get("page", "1"))
        return cls(
            page=max(1, int(page))
            if page.isascii() and page.isdigit() and len(page) <= 9
            else 1,
            status=status,
            repo=str(values.get("repo") or "").strip(),
            since=since,
            q=str(values.get("q") or "").strip(),
            sort=sort,
            failure=str(values.get("failure") or "") if status == "failed" else "",
        )

    def params(self, **overrides: str) -> dict[str, str]:
        values = {
            "status": self.status,
            "repo": self.repo,
            "since": self.since,
            "q": self.q,
            "sort": self.sort,
            "failure": self.failure,
        }
        values.update(overrides)
        return {
            key: value
            for key, value in values.items()
            if value and value not in ("all", "newest")
        }


def task_status(task: TaskSummary) -> str:
    if task.incomplete:
        return "failed"
    if task.cancelled:
        return "cancelled"
    if not task.completed:
        return "queued" if task.stage == "queued" else "active"
    if task.awaiting_human:
        return "human"
    return "done" if task.outcome.success else "failed"


def failure_label(task: TaskSummary) -> str:
    if task.incomplete:
        return "Incomplete evidence"
    if task.apply_failed:
        return "Apply failed"
    if task.triage_action:
        return task.triage_action
    if task.triage_reason_code:
        outcome = task.triage_outcome or "reject"
        return f"triage {outcome} {task.triage_reason_code}"
    if task.triage_outcome == "reject":
        return "triage reject"
    if task.output_strategy:
        return "Output incomplete"
    if task.gate != "passed":
        return f"gate {task.gate}"
    if task.review == "needs_human" and task.human != "missing":
        return f"human {task.human}"
    if task.review not in {"passed", "needs_human"}:
        return f"review {task.review}"
    return "Seal missing or invalid"

def project_navigation(
    tasks: Iterable[TaskSummary],
    project_names: Iterable[str] = (),
    *,
    current_task_id: str = "",
    selected_repo: str = "",
) -> list[dict[str, Any]]:
    """One stable count per project, independent of filters and pagination."""
    counts: Counter[str] = Counter()
    current_repo = ""
    for task in tasks:
        name = _repo_name(task.repo) or "Unassigned"
        counts[name] += 1
        if current_task_id and task.task_id == current_task_id:
            current_repo = name
    names = list(dict.fromkeys(name for name in project_names if name))
    names.extend(sorted(counts.keys() - set(names)))
    return [
        {
            "name": name,
            "repo": name if name != "Unassigned" else "",
            "href": "/?" + urlencode({"repo": name}) if name != "Unassigned" else "/",
            "selected": name in (selected_repo, current_repo),
            "run_count": counts[name],
        }
        for name in names
    ]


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
        for value in (task.task_id, task.run_title, task.ticket_name, task.ticket_path, task.repo)
    ).casefold()
    return needle in haystack


def dashboard_view(
    tasks: Iterable[TaskSummary],
    query: TaskQuery,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    tasks = list(tasks)
    scoped = [
        task
        for task in tasks
        if _matches_repo(task, query.repo)
        and _matches_time(task, query.since, now)
        and _matches_text(task, query.q)
    ]
    if query.sort == "oldest":
        scoped.sort(key=lambda item: item.created_at or "")
    elif query.sort == "longest":
        scoped.sort(
            key=lambda item: (
                item.duration_s if item.duration_s is not None else -1.0,
                item.created_at or "",
            ),
            reverse=True,
        )
    else:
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
                "href": "/?" + urlencode(query.params(status=key, failure="")),
            }
        )

    selected = [
        task
        for task in scoped
        if query.status == "all" or task_status(task) == query.status
    ]

    if query.failure:
        selected = [task for task in selected if failure_label(task) == query.failure]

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
            "href": "/?" + urlencode(query.params(status="failed", failure=label)),
        }
        for label, items in sorted(
            grouped.items(), key=lambda item: (-len(item[1]), item[0])
        )
    ]

    repos = sorted({name for name in (_repo_name(task.repo) for task in tasks) if name})
    since_options = [
        {
            "key": key,
            "label": label,
            "active": key == query.since,
            "href": "/?" + urlencode(query.params(since=key)),
        }
        for key, label in SINCE_LABELS.items()
    ]
    sort_options = [
        {
            "key": key,
            "label": label,
            "active": key == query.sort,
            "href": "/?" + urlencode(query.params(sort=key)),
        }
        for key, label in SORT_LABELS.items()
    ]

    def _age_s(task: TaskSummary) -> float | None:
        created = parse_timestamp(task.created_at)
        if created is None:
            return None
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        return (now - created).total_seconds()

    inbox_human = [task for task in scoped if task_status(task) == "human"][:5]
    inbox_long = [
        task
        for task in scoped
        if task_status(task) == "active"
        and (
            (_age_s(task) or 0) >= LONG_RUNNING_S
            or (task.duration_s or 0) >= LONG_RUNNING_S
        )
    ][:5]
    inbox_failed = [task for task in scoped if task_status(task) == "failed"][:5]
    inbox = {
        "human": inbox_human,
        "long_running": inbox_long,
        "failed": inbox_failed,
        "total": len(inbox_human) + len(inbox_long) + len(inbox_failed),
    }
    active = [task for task in selected if not task.completed and not task.cancelled]
    history = [task for task in selected if task.completed or task.cancelled]
    size = positive_setting("FACTORY_MONITOR_HISTORY_PAGE_SIZE", 50, 1000)
    pages = max(1, (len(history) + size - 1) // size)
    page = min(query.page, pages)
    visible = history[(page - 1) * size : page * size]
    shown = active + visible if pages > 1 else selected
    return {
        "tasks": shown,
        "all_tasks": tasks,
        "history_total": len(history),
        "pages": pages,
        "page": page,
        "prev": "/?" + urlencode(query.params(page=str(page - 1))),
        "next": "/?" + urlencode(query.params(page=str(page + 1))),
        "active": active,
        "history": visible,
        "status": {task.task_id: task_status(task) for task in shown},
        "failure_labels": {
            t.task_id: failure_label(t) for t in shown if task_status(t) == "failed"
        },
        "progress": {task.task_id: progress_view(task, now=now) for task in shown},
        "query": query,
        "counts": dict(counts),
        "status_options": status_options,
        "since_options": since_options,
        "sort_options": sort_options,
        "failures": failures,
        "inbox": inbox,
        "repos": repos,
        "total": len(scoped),
        "unfiltered": not (
            query.repo or query.q or query.since != "all" or query.status != "all"
        ),
    }
