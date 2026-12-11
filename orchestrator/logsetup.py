"""Shared logging configuration for every entry point.

One format and one level variable (``FACTORY_LOG_LEVEL``) for the CLI,
the worker, the monitor process and the agent subprocesses. Operator
*presentation* (the CLI result summary, dry-run listings, monitor
notification delivery) keeps using ``print`` — that is output, not logs.
"""

from __future__ import annotations

import logging
import os

LOG_FORMAT = "%(levelname)s %(name)s: %(message)s"


def configure_logging(default_level: str = "INFO") -> None:
    """Configure root logging once; safe to call from every entry point."""
    level_name = os.environ.get("FACTORY_LOG_LEVEL", default_level).upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(level=level, format=LOG_FORMAT)
