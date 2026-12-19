"""Runtime helpers: auth configuration, rate limits, concurrency, metrics, logs."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from typing import Any

from .errors import DeskError

logger = logging.getLogger("plain_language_desk.events")


def configured_tokens() -> list[str]:
    tokens: list[str] = []
    primary = os.environ.get("AUTH_TOKEN", "").strip()
    if primary:
        tokens.append(primary)
    extra = os.environ.get("AUTH_TOKENS", "")
    for item in extra.split(","):
        item = item.strip()
        if item and item not in tokens:
            tokens.append(item)
    return tokens


def anonymous_allowed() -> bool:
    if os.environ.get("ALLOW_ANONYMOUS", "") == "1":
        return True
    host = os.environ.get("HOST", "0.0.0.0").strip().lower()
    return host in ("127.0.0.1", "localhost", "::1")


def token_fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------------------
# Rate limiting


_RATE_BUCKETS: dict[str, tuple[int, deque[float]]] = {}
_RATE_LOCK = threading.Lock()


def _rate_limit() -> int:
    raw = os.environ.get("RATE_LIMIT_PER_MINUTE", "300").strip()
    try:
        value = int(raw)
    except ValueError:
        value = 300
    return max(0, value)


def check_rate_limit(key: str) -> tuple[bool, int]:
    limit = _rate_limit()
    if limit == 0:
        return True, 0
    now = time.monotonic()
    with _RATE_LOCK:
        existing = _RATE_BUCKETS.get(key)
        if existing is None or existing[0] != limit:
            bucket = deque()
            _RATE_BUCKETS[key] = (limit, bucket)
        else:
            bucket = existing[1]
        while bucket and now - bucket[0] > 60.0:
            bucket.popleft()
        if len(bucket) >= limit:
            retry_after = max(1, int(60.0 - (now - bucket[0])) + 1)
            return False, retry_after
        bucket.append(now)
        return True, 0


def clear_rate_limits() -> None:
    with _RATE_LOCK:
        _RATE_BUCKETS.clear()


# ---------------------------------------------------------------------------
# Concurrency limits


_SEMAPHORES: dict[tuple[int, str], tuple[int, asyncio.Semaphore]] = {}


def _semaphore(name: str) -> asyncio.Semaphore:
    raw_name = {
        "scores": "MAX_CONCURRENT_SCORES",
        "model_calls": "MAX_CONCURRENT_MODEL_CALLS",
    }.get(name, name)
    default = 8
    try:
        limit = max(1, int(os.environ.get(raw_name, str(default))))
    except ValueError:
        limit = default
    loop = asyncio.get_running_loop()
    key = (id(loop), name)
    existing = _SEMAPHORES.get(key)
    if existing is None or existing[0] != limit:
        sem = asyncio.Semaphore(limit)
        _SEMAPHORES[key] = (limit, sem)
        return sem
    return existing[1]


@asynccontextmanager
async def concurrency_slot(name: str):
    try:
        wait_timeout = float(os.environ.get("CONCURRENCY_QUEUE_TIMEOUT", "5"))
    except ValueError:
        wait_timeout = 5.0
    wait_timeout = max(0.05, min(wait_timeout, 60.0))
    sem = _semaphore(name)
    try:
        await asyncio.wait_for(sem.acquire(), timeout=wait_timeout)
    except asyncio.TimeoutError:
        metrics.inc("concurrency_rejections_total", labels={"slot": name})
        raise DeskError("server_busy", "The service is at its concurrency limit.", 429,
                        {"retry_after": 1})
    try:
        yield
    finally:
        sem.release()


# ---------------------------------------------------------------------------
# Metrics


class Metrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)
        self._gauges: dict[str, float] = {}
        self._histograms: dict[tuple[str, tuple[tuple[str, str], ...]], list[float]] = defaultdict(list)
        self._hist_max = 5000

    def inc(self, name: str, value: float = 1.0, labels: dict[str, str] | None = None) -> None:
        key = (name, tuple(sorted((labels or {}).items())))
        with self._lock:
            self._counters[key] += value

    def gauge_set(self, name: str, value: float) -> None:
        with self._lock:
            self._gauges[name] = value

    def adjust_gauge(self, name: str, delta: float) -> None:
        with self._lock:
            self._gauges[name] = self._gauges.get(name, 0.0) + delta

    def observe(self, name: str, value: float, labels: dict[str, str] | None = None) -> None:
        key = (name, tuple(sorted((labels or {}).items())))
        with self._lock:
            bucket = self._histograms[key]
            bucket.append(value)
            if len(bucket) > self._hist_max:
                del bucket[: len(bucket) - self._hist_max]

    def reset(self) -> None:
        with self._lock:
            self._counters.clear()
            self._gauges.clear()
            self._histograms.clear()

    @staticmethod
    def _labels(items: tuple[tuple[str, str], ...]) -> str:
        if not items:
            return ""
        escaped = []
        for key, value in items:
            clean = str(value).replace("\\", "\\\\").replace('"', '\\"')
            escaped.append(f'{key}="{clean}"')
        return "{" + ",".join(escaped) + "}"

    def render(self) -> str:
        lines: list[str] = []
        with self._lock:
            counters = dict(self._counters)
            gauges = dict(self._gauges)
            histograms = {key: list(value) for key, value in self._histograms.items()}
        for (name, labels), value in sorted(counters.items()):
            lines.append(f"# TYPE {name} counter")
            lines.append(f"{name}{self._labels(labels)} {value:g}")
        for name, value in sorted(gauges.items()):
            lines.append(f"# TYPE {name} gauge")
            lines.append(f"{name} {value:g}")
        for (name, labels), values in sorted(histograms.items()):
            lines.append(f"# TYPE {name} summary")
            count = len(values)
            total = sum(values)
            lines.append(f"{name}_count{self._labels(labels)} {count}")
            lines.append(f"{name}_sum{self._labels(labels)} {total:.6f}")
        return "\n".join(lines) + ("\n" if lines else "")


metrics = Metrics()


def reset_runtime_state() -> None:
    clear_rate_limits()
    metrics.reset()


def log_event(event: str, **fields: Any) -> None:
    record = {"event": event, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **fields}
    logger.info(json.dumps(record, sort_keys=True, default=str))
