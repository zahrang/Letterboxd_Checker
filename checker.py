"""The lookup loop shared by the CLI (main.py) and the web API (app.py).

Checks each film against a backend, reusing fresh cache entries, and returns
the results as data. It never prints: callers get progress through callbacks.
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Optional

from services import BackendUnavailable, FilmInfo, LookupFailed

DEFAULT_WORKERS = 4


@dataclass
class CheckResult:
    results: dict = field(default_factory=dict)   # {title: [every recognised service]}, watchlist order
    failed: list = field(default_factory=list)    # titles that couldn't be checked, watchlist order
    changes: dict = field(default_factory=dict)   # {title: (gained, lost)} vs. the previous lookup
    details: dict = field(default_factory=dict)   # {title: {"tmdb_id": ..., "poster_path": ...}} when known
    api_calls: int = 0                             # lookups attempted (successful or LookupFailed)
    succeeded: int = 0                             # lookups that returned an answer
    stop_reason: Optional[str] = None              # set if a BackendUnavailable error or the time limit stopped the run
    timed_out: bool = False                        # True if the time limit stopped the run


def _split(result):
    """A backend returns either a list of services or a FilmInfo."""
    if isinstance(result, FilmInfo):
        return list(result.services), result.details()
    return list(result), {}


def check_films(films, lookup, api_key, backend, region, cache, *, refresh=False, delay=0.0,
                max_workers=DEFAULT_WORKERS, on_done=None, on_failed=None, time_limit=None,
                clock=time.monotonic):
    """Find which services each film in `films` is on.

    - Fresh cache entries are reused (unless `refresh`); new answers are cached,
      including "on nothing", but failed lookups aren't, so they're retried later.
    - Up to `max_workers` lookups run at once; each worker waits `delay` seconds
      after a lookup, to stay within the backend's rate limit.
    - A BackendUnavailable error (bad key, quota used up) stops new lookups.
      Lookups already in progress finish; films not yet looked up count as failed.
    - With `time_limit` (seconds), no new lookup starts once it has passed; the
      result has timed_out=True and the unchecked films count as failed. Answers
      found so far are cached, so running the check again picks up the rest.

    `on_done(title)` is called once per film when it's resolved, and
    `on_failed(title, error)` for each LookupFailed. Both run in the calling
    thread, so they can safely update a UI.
    """
    out = CheckResult()
    found, failed, changes, details = {}, set(), {}, {}
    stop = threading.Event()
    stop_reasons = []
    deadline = clock() + time_limit if time_limit is not None else None
    timed_out = threading.Event()

    pending = []
    for title in films:
        cached = None if refresh else cache.get(backend, region, title)
        if cached is None:
            pending.append(title)
            continue
        found[title] = cached
        extra = cache.details(backend, region, title)
        if extra:
            details[title] = extra
        if on_done:
            on_done(title)

    def look_up(title):
        """Runs in a worker thread. Returns (outcome, payload)."""
        if stop.is_set():
            return "skipped", None
        if deadline is not None and clock() >= deadline:
            timed_out.set()
            return "timed_out", None
        try:
            services, extra = _split(lookup(title, region, api_key))
        except LookupFailed as e:
            return "failed", e
        except BackendUnavailable as e:
            stop_reasons.append(str(e))
            stop.set()
            return "stopped", e
        before = cache.previous(backend, region, title)
        cache.put(backend, region, title, services, **extra)
        if delay:
            time.sleep(delay)
        return "ok", (services, before, extra)

    unchecked = 0  # films skipped because of the time limit
    if pending:
        pool = ThreadPoolExecutor(max_workers=max(1, max_workers))
        try:
            futures = {pool.submit(look_up, title): title for title in pending}
            for future in as_completed(futures):
                title = futures[future]
                outcome, payload = future.result()
                if outcome == "ok":
                    services, before, extra = payload
                    out.api_calls += 1
                    out.succeeded += 1
                    found[title] = services
                    if extra:
                        details[title] = extra
                    if before is not None and set(before) != set(services):
                        changes[title] = ([s for s in services if s not in before],
                                          [s for s in before if s not in services])
                elif outcome == "failed":
                    out.api_calls += 1
                    failed.add(title)
                    if on_failed:
                        on_failed(title, payload)
                else:  # "stopped", "skipped" or "timed_out"
                    failed.add(title)
                    if outcome == "timed_out":
                        unchecked += 1
                if on_done:
                    on_done(title)
        except BaseException:
            # e.g. Ctrl+C: don't start anything new, and let running lookups
            # finish so the caller can save the cache safely.
            stop.set()
            pool.shutdown(wait=True, cancel_futures=True)
            raise
        pool.shutdown(wait=True)

    # Report everything in watchlist order, whatever order lookups finished in.
    out.results = {t: found[t] for t in films if t in found}
    out.failed = [t for t in films if t in failed]
    out.changes = {t: changes[t] for t in films if t in changes}
    out.details = {t: details[t] for t in films if t in details}
    out.timed_out = timed_out.is_set()
    if stop_reasons:
        out.stop_reason = stop_reasons[0]
    elif out.timed_out:
        out.stop_reason = (f"Time limit reached before {unchecked} films were checked. "
                           "Run the check again to finish them; results so far are saved.")
    return out
