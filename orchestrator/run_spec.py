"""One run specification for every launcher (CLI, worker, monitor).

Before this module, three entry points each built orchestrator argv by
hand: ``orchestrator.main.parse_args``, the worker's ``command_argv``
and the monitor's ``RunManager.start``. They drifted in details
(research-mode emission, legacy ``researcher`` bool). Now every
launcher validates into a :class:`RunSpec` at its own boundary (with
its own error type) and :meth:`RunSpec.to_argv` is the single argv
builder. The CLI flag surface is unchanged.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FACTORY_ROOT = Path(__file__).resolve().parents[1]

DEFAULT_NATS_URL = "nats://127.0.0.1:4222"
DEFAULT_WORKTREE_ROOT = FACTORY_ROOT / ".factory-worktrees"
DEFAULT_RESEARCHER_MODULE = "agents.researcher"

# Flag name -> RunSpec attribute, for the module-selectable agent roles.
AGENT_MODULE_FLAGS: tuple[tuple[str, str, str], ...] = (
    ("--planner", "planner", "agents.planner"),
    ("--tester", "tester", "agents.tester"),
    ("--builder", "builder", "agents.builder"),
    ("--verifier", "verifier", "agents.verifier"),
    ("--reviewer", "reviewer", "agents.reviewer"),
    ("--triage", "triage_agent", "agents.triage"),
)


@dataclass(frozen=True)
class RunSpec:
    """Everything one factory run needs, independent of how it was launched."""

    ticket: Path
    repo: Path
    task_id: str = ""
    worktree_root: Path = DEFAULT_WORKTREE_ROOT
    nats_url: str = DEFAULT_NATS_URL
    max_turns: int | None = None
    timeout: int | None = None
    max_repairs: int | None = None
    cleanup: bool = False
    apply: bool = False
    planner: str = "agents.planner"
    tester: str = "agents.tester"
    builder: str = "agents.builder"
    verifier: str = "agents.verifier"
    reviewer: str = "agents.reviewer"
    triage_agent: str = "agents.triage"
    researcher_module: str | None = None
    review_mode: str = "strict"
    repair_reason: str | None = None
    repair_of: str | None = None
    strategy: str = "auto"
    research_mode: str | None = None
    # Worker transport fields (not flags): the command event identity.
    event_id: str = ""
    repo_name: str = ""
    requested: dict[str, Any] = field(default_factory=dict)

    explicit: frozenset[str] | None = field(default=None, compare=False, repr=False)

    def supplied(self, name: str) -> bool:
        if self.explicit is not None:
            return name in self.explicit
        return getattr(self, name) != self.__dataclass_fields__[name].default

    def order_options(self) -> dict[str, Any]:
        """Only workload settings. Never persist URLs, queue payloads or credentials."""
        fields = (
            "max_turns", "timeout", "max_repairs", "apply", "review_mode",
            "strategy", "research_mode", "researcher_module", "repair_reason", "repair_of",
            *(attr for _, attr, _ in AGENT_MODULE_FLAGS),
        )
        return {key: getattr(self, key) for key in fields}

    def __post_init__(self) -> None:
        object.__setattr__(self, "ticket", Path(self.ticket))
        object.__setattr__(self, "repo", Path(self.repo))
        object.__setattr__(self, "worktree_root", Path(self.worktree_root))
        object.__setattr__(self, "triage_agent", self.triage_agent or "agents.triage")
        if self.task_id is None:
            object.__setattr__(self, "task_id", "")
        if not self.repo_name and self.repo.name:
            object.__setattr__(self, "repo_name", self.repo.name)

    @property
    def researcher(self) -> bool:
        """Legacy worker view: True when a researcher module is configured."""
        return self.researcher_module is not None

    @classmethod
    def from_kwargs(cls, data: dict[str, Any]) -> RunSpec:
        """Build from the legacy ``Pipeline(**kwargs)`` parameter names."""
        values = dict(data)
        if "researcher" in values:
            values["researcher_module"] = values.pop("researcher")
        known = {name for name in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        unknown = sorted(set(values) - known)
        if unknown:
            raise TypeError(f"unknown run parameters: {', '.join(unknown)}")
        values.setdefault("explicit", frozenset(k for k, v in values.items() if v is not None))
        return cls(**values)

    @classmethod
    def from_namespace(cls, args: Any) -> RunSpec:
        """Build from the ``orchestrator.main`` argparse namespace."""
        return cls(
            explicit=frozenset(
                {"triage": "triage_agent", "researcher": "researcher_module"}.get(k, k)
                for k in args.supplied
            ) if hasattr(args, "supplied") else None,
            ticket=Path(args.ticket),
            repo=Path(args.repo),
            task_id=args.task_id,
            worktree_root=Path(args.worktree_root),
            nats_url=args.nats_url,
            max_turns=args.max_turns,
            timeout=args.timeout,
            max_repairs=args.max_repairs,
            cleanup=args.cleanup,
            apply=args.apply,
            planner=args.planner,
            tester=args.tester,
            builder=args.builder,
            verifier=args.verifier,
            reviewer=args.reviewer,
            triage_agent=args.triage,
            researcher_module=args.researcher,
            review_mode=args.review_mode,
            repair_reason=args.repair_reason,
            repair_of=args.repair_of,
            strategy=args.strategy,
            research_mode=args.research_mode,
        )

    def to_argv(
        self,
        *,
        python: str | None = None,
        module: str = "orchestrator.main",
        nats_url: str | None = None,
    ) -> list[str]:
        """The one argv builder. Flags only, unless ``python`` is given.

        ``nats_url`` is emitted only when explicitly passed (the worker
        forwards its own URL); in-process launches use ``spec.nats_url``
        and subprocess launches inherit it from the environment.
        """
        argv: list[str] = []
        if python is not None:
            argv += [python, "-m", module]
        argv += ["--ticket", str(self.ticket), "--repo", str(self.repo)]
        if self.task_id:
            argv += ["--task-id", self.task_id]
        argv += ["--worktree-root", str(self.worktree_root)]
        if nats_url:
            argv += ["--nats-url", nats_url]
        argv += ["--review-mode", self.review_mode]
        if self.max_turns is not None:
            argv += ["--max-turns", str(self.max_turns)]
        if self.timeout is not None:
            argv += ["--timeout", str(self.timeout)]
        if self.max_repairs is not None:
            argv += ["--max-repairs", str(self.max_repairs)]
        if self.cleanup:
            argv.append("--cleanup")
        if self.apply:
            argv.append("--apply")
        for flag, attr, default in AGENT_MODULE_FLAGS:
            value = getattr(self, attr)
            if value and (value != default or self.supplied(attr)):
                argv += [flag, str(value)]
        # Researcher: the module flag only travels with an explicit
        # "on" (or an unresolved mode, which the pipeline resolves to
        # "on"); "auto" without "on" is fully described by omitting
        # both flags, exactly as the worker historically did.
        if self.researcher_module and self.research_mode in (None, "on", "auto"):
            argv.append("--researcher")
            if self.researcher_module != DEFAULT_RESEARCHER_MODULE:
                argv.append(self.researcher_module)
        if self.research_mode is not None and self.research_mode != "auto":
            argv += ["--research-mode", self.research_mode]
        elif self.research_mode == "auto" and (
            self.researcher_module or (self.explicit and self.supplied("research_mode"))
        ):
            # Monitor subprocess launches historically spelled this out;
            # keep it so "module available, classification decides"
            # stays distinct from "no researcher".
            argv += ["--research-mode", "auto"]
        if self.strategy != "auto" or self.supplied("strategy"):
            argv += ["--strategy", self.strategy]
        if self.repair_reason:
            argv += ["--repair-reason", self.repair_reason]
        if self.repair_of:
            argv += ["--repair-of", self.repair_of]
        return argv


def default_nats_url() -> str:
    return os.environ.get("NATS_URL", DEFAULT_NATS_URL)
