"""
Progress lines for long-running pipeline stages, so a CI log shows how far a
stage is and when it should finish instead of sitting silent for an hour.
"""

import time
from typing import Callable


def format_duration(seconds: float) -> str:
    seconds = int(max(0, round(seconds)))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


class ProgressLogger:
    """Logs "label: done/total (pct%) | elapsed | ETA | detail".

    A line is written every `every` completed items, whenever `every_seconds`
    have passed since the last line (a heartbeat for slow items), and on
    completion. The ETA is a simple average over the items done so far.
    """

    def __init__(self, logger, label: str, total: int, every: int = 1,
                 every_seconds: float = 60, clock: Callable[[], float] = time.monotonic):
        self.logger = logger
        self.label = label
        self.total = total
        self.every = max(1, every)
        self.every_seconds = every_seconds
        self.clock = clock
        self.done = 0
        self.start = clock()
        self._last_log = self.start
        self._last_logged_done = -1

    def _line(self, detail: str) -> str:
        elapsed = self.clock() - self.start
        pct = 100 * self.done / self.total if self.total else 100
        eta = "?" if self.done == 0 else format_duration(elapsed / self.done * (self.total - self.done))
        line = f"{self.label}: {self.done}/{self.total} ({pct:.0f}%) | elapsed {format_duration(elapsed)} | ETA {eta}"
        return f"{line} | {detail}" if detail else line

    def advance(self, n: int = 1, detail: str = ""):
        self.done += n
        now = self.clock()
        if (self.done % self.every == 0 or now - self._last_log >= self.every_seconds
                or self.done >= self.total):
            self.logger.info(self._line(detail))
            self._last_log = now
            self._last_logged_done = self.done

    def finish(self, detail: str = ""):
        """Final line (skipped if advance() already logged the completed state)."""
        if self._last_logged_done != self.done or self.done < self.total:
            self.logger.info(self._line(detail))
