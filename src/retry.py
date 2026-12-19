"""Small retry helper with exponential backoff."""
from __future__ import annotations

import logging
import time
from typing import Callable, TypeVar

log = logging.getLogger(__name__)
T = TypeVar("T")


class PermanentError(Exception):
    """An error that must not be retried (bad token, invalid video, ...)."""


class RetryError(Exception):
    """Raised when all retry attempts failed."""


def with_retry(
    fn: Callable[[], T],
    *,
    attempts: int = 3,
    base_delay: float = 5.0,
    what: str = "operation",
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    last: Exception | None = None
    for i in range(1, attempts + 1):
        try:
            return fn()
        except PermanentError:
            raise
        except Exception as exc:  # noqa: BLE001
            last = exc
            log.warning("%s failed (attempt %d/%d): %s", what, i, attempts, exc)
            if i < attempts:
                sleep(base_delay * 2 ** (i - 1))
    raise RetryError(f"{what} failed after {attempts} attempts: {last}") from last
