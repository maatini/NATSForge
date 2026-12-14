"""Create the unsolved Python sample under targets/target."""

from __future__ import annotations

from monitor.scaffolding import seed_sample_target
from orchestrator.pipeline import FACTORY_ROOT


def main() -> None:
    path = seed_sample_target(FACTORY_ROOT)
    print(path)


if __name__ == "__main__":
    main()
