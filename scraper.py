"""Scrapes a public Letterboxd watchlist (HTML pages, not RSS)."""

import html
import time

import requests
from bs4 import BeautifulSoup

import net
from config import HEADERS, LETTERBOXD_PAGE_DELAY

BASE_URL = "https://letterboxd.com"


class WatchlistError(Exception):
    """The watchlist couldn't be fetched."""


class UserNotFound(WatchlistError):
    """Letterboxd has no user with that name."""


class Watchlist(dict):
    """{title: film_url} in watchlist order. `truncated` is True if the
    `max_pages` limit stopped the fetch before the last page."""

    truncated = False


def parse_page(page_html):
    """Return ({title: film_url}, has_next) for one watchlist page.

    Titles look like 'Rope (1948)'; film_url is the Letterboxd film page, or
    None if the page didn't include a link.
    """
    soup = BeautifulSoup(page_html, "html.parser")
    films = {}
    for component in soup.find_all("div", class_="react-component"):
        name = component.get("data-item-name")
        if name and component.get("data-component-class") in ("LazyPoster", None):
            link = component.get("data-item-link")
            films.setdefault(html.unescape(name), BASE_URL + link if link else None)
    has_next = bool(soup.select_one("div.pagination a.next"))
    return films, has_next


def fetch_watchlist(username, verbose=False, page_delay=LETTERBOXD_PAGE_DELAY, max_pages=None):
    """Fetch every page of `username`'s watchlist (or the first `max_pages`).

    Returns a Watchlist ({title: film_url}, in watchlist order). Raises
    UserNotFound (a WatchlistError) for an unknown user, and WatchlistError for
    anything else that goes wrong.
    """
    films = Watchlist()
    page = 1
    while True:
        url = f"{BASE_URL}/{username}/watchlist/page/{page}/"
        if verbose:
            print(f"Fetching: {url}")
        try:
            response = net.get(url, headers=HEADERS)
        except requests.RequestException as e:
            raise WatchlistError(f"network error fetching {url}: {e}") from e

        if response.status_code == 404 and page == 1:
            raise UserNotFound(f"Letterboxd user '{username}' not found")
        if response.status_code != 200:
            raise WatchlistError(f"Letterboxd returned HTTP {response.status_code} for {url}")

        page_films, has_next = parse_page(response.text)
        if verbose:
            print(f"Found {len(page_films)} films on page {page}")
        for title, link in page_films.items():
            films.setdefault(title, link)

        if not page_films or not has_next:
            break
        if max_pages is not None and page >= max_pages:
            films.truncated = True
            break
        page += 1
        time.sleep(page_delay)

    if verbose:
        print(f"Total films found: {len(films)}")
    return films


if __name__ == "__main__":
    import sys

    from config import USERNAME
    fetch_watchlist(sys.argv[1] if len(sys.argv) > 1 else USERNAME, verbose=True)
