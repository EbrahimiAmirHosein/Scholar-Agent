"""One polite HTTP client for every provider: identifies you, retries, backs off, caches."""

import hashlib
import json
import sqlite3
import threading
import time
from typing import Any

import httpx

from scholar_agent.config import get_settings

RETRY_STATUSES = {429, 500, 502, 503, 504}


class Cache:
    """Tiny SQLite cache so repeated runs do not hit the APIs again.

    The agent runs tool calls in parallel threads. One sqlite3 connection is NOT safe to use
    from several threads at once (reads can return another thread's row), so every access
    goes through a lock."""

    def __init__(self, path, ttl_days: int):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS cache (k TEXT PRIMARY KEY, v TEXT, t REAL)")
        self.ttl = ttl_days * 86400

    @staticmethod
    def key(url: str, params: dict | None, accept: str) -> str:
        raw = json.dumps([url, sorted((params or {}).items()), accept], default=str)
        return hashlib.sha256(raw.encode()).hexdigest()

    def get(self, k: str) -> str | None:
        with self.lock:
            row = self.db.execute("SELECT v, t FROM cache WHERE k=?", (k,)).fetchone()
        if row and time.time() - row[1] < self.ttl:
            return row[0]
        return None

    def set(self, k: str, v: str) -> None:
        with self.lock:
            self.db.execute("REPLACE INTO cache VALUES (?,?,?)", (k, v, time.time()))
            self.db.commit()


class PoliteClient:
    def __init__(self, cache: Cache | None = None):
        s = get_settings()
        self.settings = s
        self.client = httpx.Client(
            timeout=s.http_timeout,
            follow_redirects=True,
            headers={"User-Agent": f"scholar-agent/0.1 (mailto:{s.contact_email})"},
        )
        self.cache = cache if cache is not None else Cache(s.cache_path, s.cache_ttl_days)

    def get_text(self, url: str, params: dict | None = None, headers: dict | None = None,
                 use_cache: bool = True) -> str | None:
        """GET a URL; return body text, or None on 404. Retries 429/5xx with backoff."""
        accept = (headers or {}).get("Accept", "")
        k = Cache.key(url, params, accept)
        if use_cache and (hit := self.cache.get(k)) is not None:
            return hit

        delay = 1.0
        for attempt in range(self.settings.max_retries + 1):
            try:
                r = self.client.get(url, params=params, headers=headers)
            except httpx.TransportError:
                if attempt == self.settings.max_retries:
                    raise
                time.sleep(delay)
                delay *= 2
                continue
            if r.status_code == 404:
                return None
            if r.status_code in RETRY_STATUSES and attempt < self.settings.max_retries:
                try:
                    wait = float(r.headers.get("Retry-After", delay))
                except ValueError:  # Retry-After may be an HTTP date; fall back to our own backoff
                    wait = delay
                time.sleep(min(wait, 60))
                delay *= 2
                continue
            r.raise_for_status()
            if use_cache:
                self.cache.set(k, r.text)
            return r.text
        return None

    def get_json(self, url: str, params: dict | None = None, headers: dict | None = None) -> Any:
        text = self.get_text(url, params=params, headers=headers)
        return json.loads(text) if text is not None else None


_client: PoliteClient | None = None
_client_lock = threading.Lock()


def get_client() -> PoliteClient:
    global _client
    with _client_lock:  # parallel tool calls must not each build their own client
        if _client is None:
            _client = PoliteClient()
    return _client