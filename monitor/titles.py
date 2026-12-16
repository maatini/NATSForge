"""Local display labels only: never copy ticket prose into paths or command events."""

from __future__ import annotations

import re

LIMIT = 100
_GENERIC = {
    "ticket",
    "task",
    "aufgabe",
    "anforderungen",
    "requirements",
    "description",
    "beschreibung",
    "ziel",
    "goal",
    "acceptance criteria",
    "akzeptanzkriterien",
}
_UUID = re.compile(r"^(?:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}(?:-|$))+", re.I)


def clean_title(value: object) -> str:
    if not isinstance(value, str):
        return ""
    text = " ".join(value.split())
    text = "".join(c for c in text if c.isprintable())
    return text if len(text) <= LIMIT else text[: LIMIT - 1].rstrip() + "…"


def suggest_title(ticket: str) -> str:
    first = ""
    fence = ""
    for raw in ticket.splitlines():
        line = raw.strip()
        if line.startswith(("```", "~~~")):
            if not fence or line.startswith(fence):
                fence = "" if fence else line[:3]
            continue
        if fence or not line or line.startswith(("<", ">", "!", "|", "---")):
            continue
        heading = re.match(r"^#{1,6}\s+", line)
        text = re.sub(r"^(?:#{1,6}|[-*+])\s+", "", line).strip(" *#`")
        if not text or text.rstrip(":").casefold() in _GENERIC:
            continue
        if heading:
            return clean_title(text)
        first = first or text
    return clean_title(first)


def filename_title(name: str | None, task_id: str) -> str:
    stem = re.sub(r"\.(?:md|markdown|txt)$", "", name or "", flags=re.I)
    stem = _UUID.sub("", stem.removeprefix(task_id + "-"))
    label = clean_title(re.sub(r"[-_]+", " ", stem))
    if not label or label.casefold() in _GENERIC or stem == task_id:
        return f"Run {task_id[:8]}"
    return label[:1].upper() + label[1:]
