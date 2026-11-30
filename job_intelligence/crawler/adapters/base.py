from abc import ABC, abstractmethod
import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field
import random
import time
import math
from urllib.parse import urlsplit

import httpx

from job_intelligence.crawler.types import AdapterPage


class AdapterError(RuntimeError):
    retryable = False


class RetryableAdapterError(AdapterError):
    retryable = True


class RateLimited(RetryableAdapterError):
    pass


class ParseFailure(AdapterError):
    pass


@dataclass
class AdapterMetrics:
    requests: int = 0
    successes: int = 0
    failures: int = 0
    rate_limited: int = 0
    timeouts: int = 0
    latency_ms: list[float] = field(default_factory=list)

    def summary(self) -> dict[str, float | int]:
        return {"requests": self.requests, "successes": self.successes, "failures": self.failures,
            "rate_limited": self.rate_limited, "timeouts": self.timeouts, **summarize_latencies(self.latency_ms)}


def summarize_latencies(latency_ms: list[float]) -> dict[str, float | int]:
    values = sorted(latency_ms)
    percentile = lambda p: round(values[max(0, math.ceil(len(values) * p) - 1)], 2) if values else 0
    return {"latency_ms_total": round(sum(values), 2), "latency_ms_max": round(values[-1], 2) if values else 0,
        "latency_ms_p50": percentile(.50), "latency_ms_p95": percentile(.95), "latency_ms_p99": percentile(.99)}


class HostRateLimiter:
    def __init__(self, minimum_interval_seconds: float = 0.25) -> None:
        self.minimum_interval = minimum_interval_seconds
        self._locks: dict[str, asyncio.Lock] = {}
        self._last_request: dict[str, float] = {}

    async def wait(self, url: str) -> None:
        host = urlsplit(url).netloc
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            remaining = self.minimum_interval - (time.monotonic() - self._last_request.get(host, 0))
            if remaining > 0: await asyncio.sleep(remaining)
            self._last_request[host] = time.monotonic()


class BaseAdapter(ABC):
    provider: str

    def __init__(self, client: httpx.AsyncClient, page_size: int = 100,
                 limiter: HostRateLimiter | None = None, max_retries: int = 3) -> None:
        if page_size < 1:
            raise ValueError("page_size must be positive")
        self.client = client
        self.page_size = page_size
        self.limiter = limiter or HostRateLimiter()
        self.max_retries = max_retries
        self.metrics = AdapterMetrics()

    async def request(self, method: str, url: str, **kwargs) -> httpx.Response:
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            await self.limiter.wait(url)
            self.metrics.requests += 1
            started = time.monotonic()
            try:
                response = await self.client.request(method, url, **kwargs)
                self.metrics.latency_ms.append((time.monotonic() - started) * 1000)
                if response.status_code == 429:
                    self.metrics.rate_limited += 1
                    if attempt == self.max_retries:
                        self.metrics.failures += 1
                        raise RateLimited(f"Rate limited: {url}")
                    retry_after = response.headers.get("Retry-After", "")
                    delay = float(retry_after) if retry_after.replace(".", "", 1).isdigit() else 2 ** attempt
                    await asyncio.sleep(min(delay, 60)); continue
                if response.status_code >= 500:
                    if attempt == self.max_retries:
                        self.metrics.failures += 1
                        raise RetryableAdapterError(f"HTTP {response.status_code}: {url}")
                    await asyncio.sleep(min((2 ** attempt) + random.random(), 30)); continue
                response.raise_for_status()
                self.metrics.successes += 1
                return response
            except httpx.HTTPStatusError:
                self.metrics.failures += 1
                raise
            except httpx.TimeoutException as exc:
                self.metrics.latency_ms.append((time.monotonic() - started) * 1000)
                self.metrics.timeouts += 1; last_error = exc
                if attempt == self.max_retries: break
                await asyncio.sleep(min((2 ** attempt) + random.random(), 30))
            except httpx.TransportError as exc:
                self.metrics.latency_ms.append((time.monotonic() - started) * 1000)
                last_error = exc
                if attempt == self.max_retries: break
                await asyncio.sleep(min((2 ** attempt) + random.random(), 30))
        self.metrics.failures += 1
        raise RetryableAdapterError(f"Transport failed after retries: {url}") from last_error

    @abstractmethod
    async def fetch_page(self, tenant: str, cursor: Mapping[str, object] | None = None) -> AdapterPage:
        raise NotImplementedError
