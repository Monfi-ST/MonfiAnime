"""Limitador de ventanas deslizantes: p.ej. como mucho 240/min y 3/s a la vez."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Callable


class RateLimiter:
    def __init__(
        self,
        limit: int,
        period: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
        burst: tuple[int, float] | None = None,
    ) -> None:
        """`burst=(n, segundos)` añade una segunda ventana más corta."""
        self.windows = [(limit, period)] + ([burst] if burst else [])
        self.clock = clock
        self._calls: deque[float] = deque()
        self._lock = asyncio.Lock()

    def _wait_time(self, now: float) -> float:
        longest = max(p for _, p in self.windows)
        while self._calls and now - self._calls[0] >= longest:
            self._calls.popleft()
        wait = 0.0
        for limit, period in self.windows:
            recent = [t for t in self._calls if now - t < period]
            if len(recent) >= limit:
                wait = max(wait, period - (now - recent[-limit]))
        return wait

    def wait(self) -> float:
        """Segundos hasta que haya hueco."""
        return max(0.0, self._wait_time(self.clock()))

    async def acquire(self) -> None:
        async with self._lock:
            while (wait := self._wait_time(self.clock())) > 0:
                await asyncio.sleep(wait)
            self._calls.append(self.clock())
