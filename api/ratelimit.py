"""A sliding-window rate limiter held in memory. The service runs as one process, so this is enough."""

from __future__ import annotations

import math
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable

from fastapi import HTTPException

WINDOW_SECONDS = 60.0


class RateLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()
        self._next_sweep = 0.0

    def check(self, bucket: str, limit: int) -> None:
        """Count one request against ``bucket``, or raise a 429 that says how long to wait."""
        now = self.clock()
        with self._lock:
            if now >= self._next_sweep:
                stale = [key for key, hits in self._hits.items() if not hits or now - hits[-1] >= WINDOW_SECONDS]
                for key in stale:
                    del self._hits[key]
                self._next_sweep = now + WINDOW_SECONDS
            hits = self._hits[bucket]
            while hits and now - hits[0] >= WINDOW_SECONDS:
                hits.popleft()
            if len(hits) >= limit:
                wait = math.ceil(WINDOW_SECONDS - (now - hits[0]))
                raise HTTPException(429, "Rate limit reached. Try again shortly.", {"Retry-After": str(max(wait, 1))})
            hits.append(now)
