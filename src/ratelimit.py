"""Stop calling an API that has said it is rate-limited.

A short Retry-After (<= MAX_WAIT_SECONDS) is waited out. A longer one blocks the
source: one warning line, then every call fails fast with `Blocked` until the
time has passed. The time is kept in `rate_limits.json`, so the next run skips
the source too instead of hitting the quota early.
"""

from __future__ import annotations

import json
import logging
import time
from email.utils import parsedate_to_datetime

from src.config import DATA_DIR

log = logging.getLogger(__name__)

STATE_PATH = DATA_DIR / "rate_limits.json"
MAX_WAIT_SECONDS = 60
DEFAULT_BLOCK_SECONDS = 600  # when the API says "busy" without saying for how long


class Blocked(Exception):
    """The source is rate-limited; don't call it until `until` (epoch seconds)."""

    def __init__(self, source: str, until: float):
        self.source = source
        self.until = until
        super().__init__(
            f"{source} rate-limited until {time.strftime('%Y-%m-%d %H:%M', time.localtime(until))}"
        )


def _load() -> dict:
    try:
        return json.loads(STATE_PATH.read_text())
    except (OSError, ValueError):
        return {}


def check(source: str) -> None:
    """Raise `Blocked` if `source` is still blocked (by this run or an earlier one)."""
    until = _load().get(source, 0)
    if until > time.time():
        raise Blocked(source, until)


def block(source: str, seconds: float) -> Blocked:
    """Record that `source` is blocked for `seconds`, log it once, return the error to raise."""
    until = time.time() + seconds
    state = _load()
    state[source] = until
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(json.dumps(state))
    except OSError as e:
        log.debug(f"Rate-limit state write failed: {e}")
    err = Blocked(source, until)
    log.warning(f"{err}; skipping {source} until then")
    return err


def wait_or_block(source: str, seconds: float) -> None:
    """Sleep through a short limit; block the source (and raise) for a long one."""
    if seconds <= MAX_WAIT_SECONDS:
        time.sleep(seconds)
        return
    raise block(source, seconds)


def retry_after(headers, default: float = DEFAULT_BLOCK_SECONDS) -> float:
    """Seconds from Retry-After (seconds or HTTP date) or X-RateLimit-Reset-In."""
    headers = headers or {}
    value = headers.get("Retry-After") or headers.get("X-RateLimit-Reset-In")
    if not value:
        return default
    try:
        return max(float(value), 0.0)
    except ValueError:
        pass
    try:
        return max(parsedate_to_datetime(value).timestamp() - time.time(), 0.0)
    except (TypeError, ValueError):
        return default
