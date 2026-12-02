from pathlib import Path

import pytest

import scraper

FIXTURE = (Path(__file__).parent / "fixtures" / "watchlist_page.html").read_text(encoding="utf-8")


def test_parse_page_reads_titles_links_and_pagination():
    films, has_next = scraper.parse_page(FIXTURE)
    assert films == {
        "Rope (1948)": "https://letterboxd.com/film/rope/",
        "Pride & Prejudice (2005)": "https://letterboxd.com/film/pride-prejudice/",
        "Your Mother Your Mother Your Mother (2026)": "https://letterboxd.com/film/your-mother-your-mother-your-mother/",
    }
    assert has_next


def test_parse_page_last_page_has_no_next():
    last = FIXTURE.replace('<a class="next"', '<a class="nope"')
    assert scraper.parse_page(last)[1] is False


class FakeResponse:
    def __init__(self, status, text=""):
        self.status_code = status
        self.text = text
        self.headers = {}


def test_fetch_watchlist_follows_pages(monkeypatch):
    last = FIXTURE.replace('data-item-name="Rope (1948)"', 'data-item-name="Vertigo (1958)"', 1) \
                  .replace('<a class="next"', '<a class="nope"')
    pages = iter([FakeResponse(200, FIXTURE), FakeResponse(200, last)])
    monkeypatch.setattr(scraper.net, "get", lambda url, **kw: next(pages))
    films = scraper.fetch_watchlist("someone", page_delay=0)
    assert list(films) == ["Rope (1948)", "Pride & Prejudice (2005)",
                           "Your Mother Your Mother Your Mother (2026)", "Vertigo (1958)"]


def test_fetch_watchlist_unknown_user(monkeypatch):
    monkeypatch.setattr(scraper.net, "get", lambda url, **kw: FakeResponse(404))
    with pytest.raises(scraper.WatchlistError, match="not found"):
        scraper.fetch_watchlist("nobody", page_delay=0)


def test_fetch_watchlist_max_pages(monkeypatch):
    calls = []

    def every_page_has_next(url, **kw):
        calls.append(url)
        return FakeResponse(200, FIXTURE)

    monkeypatch.setattr(scraper.net, "get", every_page_has_next)
    films = scraper.fetch_watchlist("someone", page_delay=0, max_pages=2)
    assert len(calls) == 2
    assert films.truncated
