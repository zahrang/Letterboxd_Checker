"""Web API for the watchlist checker (FastAPI).

Run locally with:  python -m uvicorn app:app --reload
Then open http://127.0.0.1:8000 for the web page (API docs at /docs).

API keys come only from environment variables (a local .env file is loaded
into the environment by config.py). TMDB is the default backend; SerpApi is
only available when ENABLE_SERPAPI=1, so public visitors can't use up its quota.
"""

import mimetypes
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles

import checker
import config
import serpapi_backend
import tmdb_backend
from scraper import UserNotFound, WatchlistError, fetch_watchlist
from services import CANONICAL_SERVICES, check_my_services, normalise_region, split_title
from storage import Cache

# Letterboxd usernames are letters, numbers and underscores. Checking this also
# stops a crafted "username" from reaching other pages on letterboxd.com.
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{1,40}$")


class Backend(NamedTuple):
    lookup: Callable
    key_env: str      # environment variable holding the API key
    delay: float      # seconds each worker waits after a lookup
    workers: int      # concurrent lookups


BACKENDS = {
    "tmdb": Backend(tmdb_backend.lookup_details, "TMDB_API_KEY", 0.0, 8),
    "serpapi": Backend(serpapi_backend.lookup, "SERPAPI_KEY", 0.5, 2),
}
DEFAULT_BACKEND = "tmdb"

app = FastAPI(
    title="Letterboxd Watchlist Finder",
    description="Which films on a public Letterboxd watchlist are on your streaming services?",
)


@lru_cache(maxsize=1)
def get_cache():
    """One shared cache for all requests (thread-safe; see storage.Cache)."""
    return Cache(config.CACHE_FILE, config.CACHE_DAYS, prune_days=config.CACHE_PRUNE_DAYS)


def serpapi_enabled():
    return os.environ.get("ENABLE_SERPAPI") == "1"


def _bad_request(message):
    return HTTPException(status_code=422, detail=message)


def parse_services(raw):
    """'Netflix, Disney Plus' -> ['Netflix', 'Disney Plus']. Empty means every
    known service. Raises a 422 for names that aren't canonical."""
    names = [name.strip() for name in (raw or "").split(",") if name.strip()]
    if not names:
        return list(CANONICAL_SERVICES)
    problems = check_my_services(names)
    if problems:
        hints = [f"'{name}' (did you mean '{fix}'?)" if fix else f"'{name}'" for name, fix in problems]
        raise _bad_request(f"Unknown service(s): {', '.join(hints)}. See /api/services.")
    return list(dict.fromkeys(names))


def _match(title, services, wanted, details, letterboxd_url):
    name, year = split_title(title)
    return {
        "title": name,
        "year": int(year) if year else None,
        "services": [s for s in services if s in wanted],
        "poster_url": tmdb_backend.poster_url(details.get("poster_path")),
        "letterboxd_url": letterboxd_url,
    }


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/services")
def list_services():
    """Canonical service names accepted by /api/check."""
    return {"services": list(CANONICAL_SERVICES)}


@app.get("/api/check")
def check(
    username: str = Query(..., description="Letterboxd username (watchlist must be public)"),
    region: str = Query("GB", description="Two-letter country code"),
    services: Optional[str] = Query(None, description="Comma-separated canonical names; empty means all"),
    refresh: bool = Query(False, description="Ignore cached results"),
    backend: str = Query(DEFAULT_BACKEND, description="'tmdb', or 'serpapi' if enabled on the server"),
    cache: Cache = Depends(get_cache),
):
    """Which films on `username`'s watchlist are on the given services."""
    username = username.strip()
    if not USERNAME_PATTERN.fullmatch(username):
        raise _bad_request("username may only contain letters, numbers and underscores")
    try:
        region = normalise_region(region)
    except ValueError as e:
        raise _bad_request(str(e)) from e
    wanted = parse_services(services)
    if backend not in BACKENDS or (backend == "serpapi" and not serpapi_enabled()):
        allowed = ["tmdb", "serpapi"] if serpapi_enabled() else ["tmdb"]
        raise _bad_request(f"backend must be one of: {', '.join(allowed)}")

    chosen = BACKENDS[backend]
    api_key = os.environ.get(chosen.key_env)
    if not api_key:
        raise HTTPException(status_code=503, detail=f"{chosen.key_env} is not set on the server")

    try:
        watchlist = fetch_watchlist(username)
    except UserNotFound as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except WatchlistError as e:
        raise HTTPException(status_code=502, detail=f"Couldn't read the watchlist: {e}") from e

    try:
        result = checker.check_films(
            list(watchlist), chosen.lookup, api_key, backend, region, cache,
            refresh=refresh, delay=chosen.delay, max_workers=chosen.workers,
        )
    finally:
        cache.save()

    # Nothing to show because the backend failed: report that as an error.
    # (With some results, e.g. from the cache, return them plus stopped_reason.)
    if not result.results and result.stop_reason:
        raise HTTPException(status_code=503, detail=result.stop_reason)
    if not result.results and result.api_calls > 0:
        raise HTTPException(status_code=502, detail=f"Couldn't reach the {backend} backend")

    wanted_set = set(wanted)
    matches = [
        _match(title, found, wanted_set, result.details.get(title, {}), watchlist.get(title))
        for title, found in result.results.items()
        if wanted_set.intersection(found)
    ]
    return {
        "username": username,
        "region": region,
        "total_films": len(watchlist),
        "checked": len(result.results),
        "failed": result.failed,
        "matches": matches,
        "api_calls": result.api_calls,
        "stopped_reason": result.stop_reason,
    }


# The frontend (web/) is served from "/". Mounted last so the /api routes above
# take precedence; html=True serves index.html for "/".
WEB_DIR = Path(__file__).resolve().parent / "web"
mimetypes.add_type("application/manifest+json", ".webmanifest")  # not in Python's default table
app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
