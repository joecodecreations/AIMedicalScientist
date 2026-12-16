"""Shared async HTTP client, on-disk SHA-256 JSON cache, and rate limiter."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx

USER_AGENT = "AIMedicalScientist/2.0 (https://github.com/joecodecreations/AIMedicalScientist)"
RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


class SourceError(RuntimeError):
    """Raised when a remote biomedical data source cannot be retrieved."""


def truncate_text(text: str, max_chars: int = 1500) -> str:
    """Collapse excessive whitespace and truncate text cleanly to max_chars."""
    cleaned = " ".join(text.split())
    if len(cleaned) <= max_chars:
        return cleaned
    cutoff = cleaned.rfind(" ", 0, max_chars - 3)
    if cutoff < max_chars // 2:
        cutoff = max_chars - 3
    return cleaned[:cutoff].rstrip(" ,;:") + "..."


class AsyncRateLimiter:
    """Polite async rate limiter enforcing a maximum number of requests per second."""

    def __init__(self, rate_per_second: float) -> None:
        if rate_per_second <= 0:
            raise ValueError("rate_per_second must be positive")
        self._min_interval = 1.0 / rate_per_second
        self._lock = asyncio.Lock()
        self._next_allowed = 0.0

    async def acquire(self) -> None:
        """Wait until the next request slot is available."""
        async with self._lock:
            now = time.monotonic()
            wait = self._next_allowed - now
            if wait > 0:
                await asyncio.sleep(wait)
                now = time.monotonic()
            self._next_allowed = max(now, self._next_allowed) + self._min_interval


class DiskCache:
    """On-disk JSON response cache keyed by SHA-256 of URL and sorted query params."""

    def __init__(self, cache_dir: Path, ttl_days: int = 7) -> None:
        self.cache_dir = cache_dir
        self.ttl_seconds = max(0, ttl_days) * 86400

    @staticmethod
    def make_key(url: str, params: Mapping[str, Any] | None = None) -> str:
        """Compute deterministic SHA-256 cache key from URL and parameters."""
        normalized_params = sorted(
            ((str(k), str(v)) for k, v in (params or {}).items() if v is not None),
            key=lambda item: item[0],
        )
        raw = json.dumps({"url": url, "params": normalized_params}, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _path_for(self, key: str) -> Path:
        return self.cache_dir / f"{key}.json"

    def get(self, url: str, params: Mapping[str, Any] | None = None) -> tuple[bool, int, Any]:
        """Look up a cached entry. Returns (hit, status_code, payload)."""
        if self.ttl_seconds <= 0:
            return False, 0, None
        path = self._path_for(self.make_key(url, params))
        if not path.exists():
            return False, 0, None
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            ts = float(record["ts"])
            if time.time() - ts > self.ttl_seconds:
                return False, 0, None
            return True, int(record["status"]), record["payload"]
        except (OSError, KeyError, ValueError, TypeError):
            return False, 0, None

    def set(
        self,
        url: str,
        params: Mapping[str, Any] | None,
        *,
        status: int,
        payload: Any,
    ) -> None:
        """Persist a response entry atomically to disk."""
        if self.ttl_seconds <= 0:
            return
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self._path_for(self.make_key(url, params))
        tmp_path = path.with_suffix(f".{time.time_ns()}.tmp")
        record = {"ts": time.time(), "status": status, "payload": payload}
        try:
            tmp_path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
            tmp_path.replace(path)
        except OSError:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)


def _canonical_json(payload: Any) -> str:
    """Serialize a JSON-compatible payload deterministically for cache keying."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class HTTPClient:
    """Async HTTP client with caching, rate limiting, and retry/backoff on 429/5xx."""

    def __init__(
        self,
        *,
        cache: DiskCache | None = None,
        use_cache: bool = True,
        timeout: float = 30.0,
        max_retries: int = 3,
        backoff_base: float = 0.6,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.cache = cache
        self.use_cache = use_cache
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self._client = httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT},
            timeout=httpx.Timeout(timeout),
            follow_redirects=True,
            transport=transport,
        )

    async def __aenter__(self) -> HTTPClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _request_with_retry(
        self,
        url: str,
        params: Mapping[str, Any] | None = None,
        *,
        method: str = "GET",
        json_body: Any = None,
        rate_limiter: AsyncRateLimiter | None = None,
        timeout: float | None = None,
    ) -> httpx.Response:
        last_error: Exception | None = None
        req_timeout: float | httpx.Timeout | httpx._client.UseClientDefault = (
            timeout if timeout is not None else httpx.USE_CLIENT_DEFAULT
        )
        for attempt in range(self.max_retries + 1):
            if rate_limiter is not None:
                await rate_limiter.acquire()
            try:
                if method == "POST":
                    response = await self._client.post(
                        url, params=params, json=json_body, timeout=req_timeout
                    )
                else:
                    response = await self._client.get(url, params=params, timeout=req_timeout)
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt < self.max_retries:
                    await asyncio.sleep(self.backoff_base * (2**attempt))
                    continue
                raise SourceError(f"HTTP request failed for {url}: {exc}") from exc

            if response.status_code in RETRYABLE_STATUS_CODES and attempt < self.max_retries:
                retry_after = response.headers.get("Retry-After")
                delay = self.backoff_base * (2**attempt)
                if retry_after:
                    with contextlib.suppress(ValueError):
                        delay = min(max(float(retry_after), 0.1), 10.0)
                await asyncio.sleep(delay)
                continue

            return response

        raise SourceError(f"Exhausted retries for {url}: {last_error}")

    async def get_json(
        self,
        url: str,
        params: Mapping[str, Any] | None = None,
        *,
        rate_limiter: AsyncRateLimiter | None = None,
        allow_404: bool = False,
        use_cache: bool | None = None,
        timeout: float | None = None,
    ) -> Any:
        """Fetch JSON with optional caching, rate limiting, and 404 handling."""
        effective_cache = self.use_cache if use_cache is None else use_cache
        if effective_cache and self.cache is not None:
            hit, status, payload = self.cache.get(url, params)
            if hit:
                if status == 404 and allow_404:
                    return None
                if 200 <= status < 300:
                    return payload

        response = await self._request_with_retry(
            url, params, rate_limiter=rate_limiter, timeout=timeout
        )
        if response.status_code == 404 and allow_404:
            if effective_cache and self.cache is not None:
                self.cache.set(url, params, status=404, payload=None)
            return None
        if response.status_code >= 400:
            raise SourceError(f"HTTP {response.status_code} from {url}")
        try:
            data = response.json()
        except ValueError as exc:
            raise SourceError(f"Invalid JSON returned by {url}: {exc}") from exc

        if effective_cache and self.cache is not None:
            self.cache.set(url, params, status=response.status_code, payload=data)
        return data

    async def get_text(
        self,
        url: str,
        params: Mapping[str, Any] | None = None,
        *,
        rate_limiter: AsyncRateLimiter | None = None,
        allow_404: bool = False,
        use_cache: bool | None = None,
        timeout: float | None = None,
    ) -> str | None:
        """Fetch raw text/XML with optional caching, rate limiting, and 404 handling."""
        effective_cache = self.use_cache if use_cache is None else use_cache
        if effective_cache and self.cache is not None:
            hit, status, payload = self.cache.get(url, params)
            if hit:
                if status == 404 and allow_404:
                    return None
                if 200 <= status < 300 and isinstance(payload, str):
                    return payload

        response = await self._request_with_retry(
            url, params, rate_limiter=rate_limiter, timeout=timeout
        )
        if response.status_code == 404 and allow_404:
            if effective_cache and self.cache is not None:
                self.cache.set(url, params, status=404, payload=None)
            return None
        if response.status_code >= 400:
            raise SourceError(f"HTTP {response.status_code} from {url}")
        text = response.text
        if effective_cache and self.cache is not None:
            self.cache.set(url, params, status=response.status_code, payload=text)
        return text

    async def post_json(
        self,
        url: str,
        json: Any = None,
        *,
        params: Mapping[str, Any] | None = None,
        rate_limiter: AsyncRateLimiter | None = None,
        allow_404: bool = False,
        use_cache: bool | None = None,
        timeout: float | None = None,
    ) -> Any:
        """POST a JSON payload and parse JSON response with body-keyed disk caching."""
        effective_cache = self.use_cache if use_cache is None else use_cache
        cache_params: dict[str, Any] = {"__method__": "POST", "__body__": _canonical_json(json)}
        if params:
            for k, v in params.items():
                if v is not None:
                    cache_params[f"param:{k}"] = v

        if effective_cache and self.cache is not None:
            hit, status, payload = self.cache.get(url, cache_params)
            if hit:
                if status == 404 and allow_404:
                    return None
                if 200 <= status < 300:
                    return payload

        response = await self._request_with_retry(
            url,
            params,
            method="POST",
            json_body=json,
            rate_limiter=rate_limiter,
            timeout=timeout,
        )
        if response.status_code == 404 and allow_404:
            if effective_cache and self.cache is not None:
                self.cache.set(url, cache_params, status=404, payload=None)
            return None
        if response.status_code >= 400:
            raise SourceError(f"HTTP {response.status_code} from {url}")
        try:
            data = response.json()
        except ValueError as exc:
            raise SourceError(f"Invalid JSON returned by {url}: {exc}") from exc

        if effective_cache and self.cache is not None:
            self.cache.set(url, cache_params, status=response.status_code, payload=data)
        return data

    async def get_bytes(
        self,
        url: str,
        params: Mapping[str, Any] | None = None,
        *,
        rate_limiter: AsyncRateLimiter | None = None,
        max_bytes: int | None = None,
        allow_404: bool = False,
    ) -> tuple[bytes, str] | None:
        """Fetch raw bytes (uncached) with optional max size check. Returns (data, content_type)."""
        response = await self._request_with_retry(url, params, rate_limiter=rate_limiter)
        if response.status_code == 404 and allow_404:
            return None
        if response.status_code >= 400:
            raise SourceError(f"HTTP {response.status_code} from {url}")
        if max_bytes is not None:
            content_length = response.headers.get("Content-Length")
            if content_length and content_length.isdigit() and int(content_length) > max_bytes:
                raise SourceError(f"Response from {url} exceeds max size of {max_bytes} bytes")
        data = response.content
        if max_bytes is not None and len(data) > max_bytes:
            raise SourceError(f"Response from {url} exceeds max size of {max_bytes} bytes")
        content_type = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        return data, content_type
