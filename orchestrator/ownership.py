"""Non-blocking local ownership of a stable lock file, released on close."""

import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


@contextmanager
def exclusive_owner(path: Path, error: type[ValueError]) -> Iterator[None]:
    if path.resolve() != path:
        raise error("redirected owner lock")
    with path.open("a+b") as handle:
        try:
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise error("cannot confirm exclusive owner") from exc
        yield
