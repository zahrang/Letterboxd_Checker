"""Saved state: last run's watchlist and the per-film availability cache.

The cache lives in memory and is persisted through a "store": a JSON file by
default (the CLI, local runs), or Upstash Redis for the web app, whose disk on
a free host is wiped on every restart.
"""

import json
import logging
import os
import threading
from datetime import datetime, timedelta, timezone

import requests

log = logging.getLogger(__name__)


def _load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return default


def _save_json(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)  # atomic, so a crash never leaves a half-written file


def load_watchlist(path, legacy_path=None):
    """Last run's watchlist (list of titles), or None if this is the first run.

    If `path` doesn't exist but `legacy_path` (the old single-user snapshot)
    does, that is moved to `path` and used instead.
    """
    if legacy_path and not os.path.exists(path) and os.path.exists(legacy_path):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        os.replace(legacy_path, path)
    return _load_json(path, None)


def save_watchlist(path, watchlist):
    _save_json(path, list(watchlist))


def compare_watchlists(old, new):
    """Return (added, removed) between two watchlists, in watchlist order."""
    old_set, new_set = set(old), set(new)
    added = [film for film in new if film not in old_set]
    removed = [film for film in old if film not in new_set]
    return added, removed


def _parse_time(entry):
    try:
        return datetime.fromisoformat(entry["checked_at"])
    except (KeyError, TypeError, ValueError):
        return None


class FileStore:
    """Persists the cache as a JSON file."""

    def __init__(self, path):
        self.path = path

    def load(self):
        return _load_json(self.path, {})

    def save(self, entries):
        _save_json(self.path, entries)


class UpstashStore:
    """Persists the cache as one JSON value in Upstash Redis, through its REST API
    (free tier; no Redis driver needed). Failures are logged, never raised: the
    app keeps working from memory and simply re-checks films after a restart."""

    def __init__(self, url, token, key="watchlist-finder:cache", timeout=10):
        self.url = url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {token}"}
        self.key = key
        self.timeout = timeout

    def _command(self, *args):
        response = requests.post(self.url, json=list(args), headers=self.headers, timeout=self.timeout)
        response.raise_for_status()
        return response.json().get("result")

    def load(self):
        try:
            raw = self._command("GET", self.key)
            entries = json.loads(raw) if raw else {}
            log.info("Loaded %d cache entries from Upstash", len(entries))
            return entries if isinstance(entries, dict) else {}
        except (requests.RequestException, ValueError) as e:
            log.warning("Couldn't load the cache from Upstash: %s", e)
            return {}

    def save(self, entries):
        try:
            self._command("SET", self.key, json.dumps(entries, ensure_ascii=False))
        except (requests.RequestException, ValueError) as e:
            log.warning("Couldn't save the cache to Upstash: %s", e)


class Cache:
    """Maps (backend, region, title) -> services found plus when it was checked.

    Stores every recognised service, not just yours, so editing MY_SERVICES
    never forces a re-check. Entries may also hold extra film details (e.g.
    tmdb_id, poster_path); code that only reads services ignores them.

    Safe to use from several threads (concurrent lookups write to it).
    """

    def __init__(self, path, max_age_days, prune_days=None, store=None):
        """`path` is the JSON file to use, unless another `store` is given."""
        self.store = store or FileStore(path)
        self.max_age = timedelta(days=max_age_days)
        self.prune_age = timedelta(days=prune_days) if prune_days else None
        self.entries = self.store.load()
        self._lock = threading.RLock()  # guards writes and iteration over entries
        self._save_lock = threading.Lock()  # one save at a time, so an older snapshot never lands last

    @staticmethod
    def key(backend, region, title):
        return f"{backend}|{region.upper()}|{title}"

    def get(self, backend, region, title, now=None):
        """Cached services if the entry is fresh, else None."""
        entry = self.entries.get(self.key(backend, region, title))
        if not entry:
            return None
        checked = _parse_time(entry)
        if checked is None:
            return None
        now = now or datetime.now(timezone.utc)
        if now - checked > self.max_age:
            return None
        return entry["services"]

    def previous(self, backend, region, title):
        """Last known services for a film, however old, or None if never checked."""
        entry = self.entries.get(self.key(backend, region, title))
        return entry.get("services") if entry else None

    def details(self, backend, region, title):
        """Extra film details stored with an entry (e.g. tmdb_id, poster_path), or {}."""
        entry = self.entries.get(self.key(backend, region, title)) or {}
        return {k: v for k, v in entry.items() if k not in ("services", "checked_at")}

    def put(self, backend, region, title, services, now=None, **details):
        """Store `services`; any non-None `details` are kept alongside them."""
        now = now or datetime.now(timezone.utc)
        entry = {"services": services, "checked_at": now.isoformat(timespec="seconds")}
        entry.update({k: v for k, v in details.items() if v is not None})
        with self._lock:
            self.entries[self.key(backend, region, title)] = entry

    def prune(self, now=None):
        """Drop entries older than prune_days. Returns how many were removed."""
        if self.prune_age is None:
            return 0
        now = now or datetime.now(timezone.utc)
        with self._lock:
            stale = [k for k, entry in self.entries.items()
                     if (_parse_time(entry) is None) or now - _parse_time(entry) > self.prune_age]
            for k in stale:
                del self.entries[k]
        return len(stale)

    def save(self):
        with self._save_lock:
            with self._lock:
                self.prune()
                snapshot = dict(self.entries)  # copy, so a slow upload doesn't block lookups
            self.store.save(snapshot)
