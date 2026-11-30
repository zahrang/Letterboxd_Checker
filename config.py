"""User settings. Command-line flags (see `python main.py --help`) override these.

Don't edit this file with your personal details: create `config_local.py`
(gitignored) and put only the settings you want to change in it, e.g.

    USERNAME = "my_letterboxd_name"
    MY_SERVICES = ["Netflix", "BBC iPlayer"]
"""

import os

# Load API keys from a .env file (gitignored) if python-dotenv is installed.
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

PLACEHOLDER_USERNAME = "your_letterboxd_username"

# Your Letterboxd username (watchlist must be public). Override with --username.
USERNAME = PLACEHOLDER_USERNAME

# Two-letter country code used for streaming availability. Override with --region.
REGION = "GB"

# Where availability data comes from: "serpapi" (Google "Available on" panel,
# 100 free searches/month) or "tmdb" (TMDB / JustWatch data, free, no monthly cap).
BACKEND = "serpapi"

# API keys are read from environment variables (or .env) so they never end up in git.
SERPAPI_KEY = os.environ.get("SERPAPI_KEY")
TMDB_API_KEY = os.environ.get("TMDB_API_KEY")

# The streaming services you subscribe to. Names must match the right-hand
# side of SERVICE_ALIASES in services.py (you'll get a warning if one doesn't).
MY_SERVICES = [
    "Netflix",
    "Amazon Prime Video",
    "Disney Plus",
    "HBO Max",
    "Apple TV Plus",
    "BBC iPlayer",
]

# A cached result is trusted for this many days before the film is looked up
# again. Higher = fewer API calls; lower = fresher results.
CACHE_DAYS = 14

# Cache entries not refreshed for this many days (e.g. films you've removed
# from your watchlist) are deleted when the cache is saved.
CACHE_PRUNE_DAYS = 90

DATA_DIR = "data"

REQUEST_TIMEOUT = 10  # seconds, for every HTTP request
LETTERBOXD_PAGE_DELAY = 0.3  # seconds between watchlist pages, to be polite

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
    "Referer": "https://letterboxd.com/",
}

# Personal overrides. Imported last so they win over everything above.
try:
    from config_local import *  # noqa: E402,F401,F403
except ImportError:
    pass

# Derived paths (after overrides, so a custom DATA_DIR is respected).
CACHE_FILE = os.path.join(DATA_DIR, "cache.json")             # per-film results
LEGACY_WATCHLIST_FILE = os.path.join(DATA_DIR, "watchlist.json")  # pre-per-user snapshot


def watchlist_file(username):
    """Path of the saved watchlist snapshot for `username`."""
    safe = "".join(c for c in username.lower() if c.isalnum() or c in "-_")
    return os.path.join(DATA_DIR, f"watchlist_{safe}.json")
