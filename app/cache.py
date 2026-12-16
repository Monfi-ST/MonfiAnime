"""Caché en memoria con TTL."""

from __future__ import annotations

import time
from typing import Any


class TTLCache:
    def __init__(self, ttl: float, maxsize: int = 2048) -> None:
        self.ttl = ttl
        self.maxsize = maxsize
        self._data: dict[Any, tuple[float, Any]] = {}

    def get(self, key: Any) -> Any | None:
        hit = self._data.get(key)
        if hit is None:
            return None
        expires, value = hit
        if expires < time.monotonic():
            del self._data[key]
            return None
        return value

    def pop(self, key: Any) -> None:
        self._data.pop(key, None)

    def set(self, key: Any, value: Any) -> None:
        if len(self._data) >= self.maxsize:
            now = time.monotonic()
            self._data = {k: v for k, v in self._data.items() if v[0] >= now}
            if len(self._data) >= self.maxsize:
                self._data.pop(next(iter(self._data)))
        self._data[key] = (time.monotonic() + self.ttl, value)
