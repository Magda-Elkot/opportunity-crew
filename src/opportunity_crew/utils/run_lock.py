"""One run at a time per store: a scheduled run and a click in the UI must not overlap.

The lock is a file created atomically next to the store. A lock left behind by a crashed run
is taken over when its process is gone or it is older than `max_age`.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

DEFAULT_MAX_AGE = 6 * 3600
UNWRITTEN_GRACE = 60  # seconds a new lock file may stay empty


class RunLocked(RuntimeError):
    """Another run holds the lock for this store."""


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # it exists but belongs to someone else
        return True
    except OSError:
        return False
    return True


class RunLock:
    def __init__(self, path: Path, max_age: float = DEFAULT_MAX_AGE) -> None:
        self.path = path
        self.max_age = max_age
        self._held = False

    def _stale(self) -> bool:
        try:
            text = self.path.read_text(encoding="utf-8").split()
            age = time.time() - self.path.stat().st_mtime
        except FileNotFoundError:
            return True
        except (OSError, ValueError):
            return False  # unreadable: never take over a lock we cannot read
        pid = int(text[0]) if text and text[0].isdigit() else None
        if pid is None:
            # Just created and not written yet, or damaged: only an old one is abandoned.
            return age > UNWRITTEN_GRACE
        return age > self.max_age or not _alive(pid)

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            except FileExistsError:
                if not self._stale():
                    raise RunLocked(
                        f"another run is in progress (lock {self.path}); try again when it ends"
                    ) from None
                self.path.unlink(missing_ok=True)
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(f"{os.getpid()} {int(time.time())}\n")
            self._held = True
            return
        raise RunLocked(f"could not take the lock {self.path}")

    def release(self) -> None:
        if self._held:
            self.path.unlink(missing_ok=True)
            self._held = False

    def __enter__(self) -> RunLock:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()
