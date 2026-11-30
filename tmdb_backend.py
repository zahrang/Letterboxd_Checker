"""TMDB backend: watch-provider data (sourced from JustWatch). Free, no monthly cap."""

import requests

import net
from services import BackendUnavailable, FilmInfo, LookupFailed, canonical_service, split_title

SEARCH_URL = "https://api.themoviedb.org/3/search/movie"
PROVIDERS_URL = "https://api.themoviedb.org/3/movie/{movie_id}/watch/providers"
IMAGE_URL = "https://image.tmdb.org/t/p/"
POSTER_SIZE = "w342"

# Subscription, free and free-with-ads. Rent/buy are deliberately excluded.
INCLUDED_TYPES = ("flatrate", "free", "ads")


def _get(url, params):
    try:
        response = net.get(url, params=params)  # retries 429/5xx with backoff
    except requests.RequestException as e:
        raise LookupFailed(f"network error: {e}") from e
    if response.status_code == 401:
        raise BackendUnavailable("TMDB rejected the API key")
    if response.status_code != 200:
        raise LookupFailed(f"TMDB HTTP {response.status_code}")
    try:
        return response.json()
    except ValueError as e:
        raise LookupFailed("TMDB returned non-JSON") from e


def parse_providers(region_data):
    """Turn one region's TMDB provider block into canonical service names."""
    services = []
    for kind in INCLUDED_TYPES:
        for provider in (region_data or {}).get(kind, []):
            service = canonical_service(provider.get("provider_name"))
            if service and service not in services:
                services.append(service)
    return services


def pick_by_year(results, year, tolerance=1):
    """From unfiltered search results, the first whose release year is within
    `tolerance` of `year` (Letterboxd sometimes uses the festival year, TMDB
    the release year). None if nothing is close enough."""
    best = None
    for result in results:
        released = (result.get("release_date") or "")[:4]
        if not released.isdigit():
            continue
        gap = abs(int(released) - int(year))
        if gap <= tolerance and (best is None or gap < best[0]):
            best = (gap, result)
    return best[1] if best else None


def find_movie(name, year, api_key):
    """Return the TMDB search result for the film, or None."""
    params = {"api_key": api_key, "query": name}
    if not year:
        results = _get(SEARCH_URL, params).get("results", [])
        return results[0] if results else None

    exact = _get(SEARCH_URL, {**params, "primary_release_year": year}).get("results", [])
    if exact:
        return exact[0]
    # No exact-year match: search without the year and accept year +/- 1.
    return pick_by_year(_get(SEARCH_URL, params).get("results", []), year)


def poster_url(poster_path, size=POSTER_SIZE):
    """Full image URL for a TMDB poster path, or None if there's no poster."""
    return f"{IMAGE_URL}{size}{poster_path}" if poster_path else None


def lookup_details(title, region, api_key):
    """Like lookup(), but returns a FilmInfo with the TMDB id and poster path too.

    The poster comes from the search result, so this makes no extra requests.
    """
    if not api_key:
        raise BackendUnavailable("TMDB_API_KEY environment variable is not set")

    name, year = split_title(title)
    movie = find_movie(name, year, api_key)
    if movie is None:
        return FilmInfo([])

    providers = _get(PROVIDERS_URL.format(movie_id=movie["id"]), {"api_key": api_key})
    services = parse_providers(providers.get("results", {}).get(region.upper()))
    return FilmInfo(services, movie.get("id"), movie.get("poster_path"))


def lookup(title, region, api_key):
    """Return every known service `title` is included on in `region`."""
    return lookup_details(title, region, api_key).services
