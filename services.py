"""Shared helpers for turning provider names and film titles into a common form."""

import re
from typing import NamedTuple, Optional

# Provider names as they appear in SerpApi / TMDB -> one canonical name.
# Add-on channels (e.g. "MUBI Amazon Channel") are deliberately absent, so
# they never match.
SERVICE_ALIASES = {
    "Netflix": "Netflix",
    "Netflix basic with Ads": "Netflix",
    "Netflix Standard with Ads": "Netflix",
    "Amazon Prime Video": "Amazon Prime Video",
    "Amazon Prime Video with Ads": "Amazon Prime Video",
    "Prime Video": "Amazon Prime Video",
    "Disney+": "Disney Plus",
    "Disney Plus": "Disney Plus",
    "HBO Max": "HBO Max",
    "Max": "HBO Max",
    "Apple TV+": "Apple TV Plus",
    "Apple TV Plus": "Apple TV Plus",
    "Apple TV": "Apple TV Plus",  # Apple renamed Apple TV+ to "Apple TV" in 2025
    "BBC iPlayer": "BBC iPlayer",
    "BBC": "BBC iPlayer",
    "ITVX": "ITVX",
    "ITV Hub": "ITVX",
    "Channel 4": "Channel 4",
    "All 4": "Channel 4",
    "My5": "Channel 5",
    "Channel 5": "Channel 5",
    "Paramount+": "Paramount Plus",
    "Paramount Plus": "Paramount Plus",
    "Paramount+ Premium": "Paramount Plus",
    "Paramount Plus Premium": "Paramount Plus",
    "Paramount Plus Essential": "Paramount Plus",
    # Rentals/purchases on YouTube are already dropped by price/type, so plain
    # "YouTube" here only matches free or subscription listings.
    "YouTube Premium": "YouTube Premium",
    "YouTube": "YouTube Premium",
    "YouTube Free": "YouTube Premium",
    "Tubi": "Tubi",
    "Tubi TV": "Tubi",
    # NOW (Sky's streaming service) has been listed as "Now TV", "NOW TV" and "NOW".
    "NOW": "NOW",
    "Now TV": "NOW",
    "Now TV Cinema": "NOW",
    "NOW Cinema": "NOW",
    "MUBI": "MUBI",
    "BFI Player": "BFI Player",
}

CANONICAL_SERVICES = sorted(set(SERVICE_ALIASES.values()), key=str.lower)

_LOWER_ALIASES = {k.lower(): v for k, v in SERVICE_ALIASES.items()}

# Common non-ISO region codes people type.
REGION_ALIASES = {"UK": "GB", "EN": "GB", "USA": "US"}


def canonical_service(name):
    """Return the canonical service name, or None if it's not one we know."""
    return _LOWER_ALIASES.get((name or "").strip().lower())


def check_my_services(names):
    """Return a list of (name, suggestion) for entries of MY_SERVICES that
    aren't canonical names. `suggestion` is the canonical name the entry is an
    alias of (e.g. "Disney+" -> "Disney Plus"), or None if it's unknown."""
    problems = []
    for name in names:
        if name not in CANONICAL_SERVICES:
            problems.append((name, canonical_service(name)))
    return problems


def normalise_region(region):
    """'uk' -> 'GB', 'us' -> 'US'. Raises ValueError for anything that isn't
    a two-letter code."""
    code = (region or "").strip().upper()
    code = REGION_ALIASES.get(code, code)
    if not re.fullmatch(r"[A-Z]{2}", code):
        raise ValueError(f"'{region}' isn't a two-letter country code (e.g. GB, US, DE)")
    return code


def split_title(title):
    """'Rope (1948)' -> ('Rope', '1948'); 'Rope' -> ('Rope', None)."""
    match = re.match(r"^(.*?)\s*\((\d{4})\)\s*$", title)
    if match:
        return match.group(1), match.group(2)
    return title.strip(), None


class FilmInfo(NamedTuple):
    """A lookup result with extra film details. Backends that only know the
    services return a plain list instead; checker.py accepts either."""

    services: list
    tmdb_id: Optional[int] = None
    poster_path: Optional[str] = None  # e.g. "/abc.jpg"; see tmdb_backend.poster_url

    def details(self):
        """The extra fields that are known, as a dict (stored in the cache)."""
        extra = {"tmdb_id": self.tmdb_id, "poster_path": self.poster_path}
        return {k: v for k, v in extra.items() if v is not None}


class LookupFailed(Exception):
    """A single film couldn't be checked (network error, bad response...)."""


class BackendUnavailable(Exception):
    """The backend can't be used at all (bad key, quota used up). Stop the run."""
