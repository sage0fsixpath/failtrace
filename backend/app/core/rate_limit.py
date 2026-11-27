"""Small in-process sliding-window rate limiter.

Adequate for a single API instance. With several instances, replace with a shared store
(PostgreSQL or Redis) — documented in docs/deployment.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request


class RateLimiter:
    def __init__(self, limit: int, window_seconds: float) -> None:
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] > self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                raise HTTPException(429, "Too many requests; try again later")
            hits.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


auth_limiter = RateLimiter(limit=10, window_seconds=60)
upload_limiter = RateLimiter(limit=30, window_seconds=60)


def client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"
