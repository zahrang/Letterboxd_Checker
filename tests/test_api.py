"""Tests for the FastAPI app. The scraper and backends are mocked: no network calls."""

import pytest
from fastapi.testclient import TestClient

import app as web
from scraper import UserNotFound, WatchlistError
from services import CANONICAL_SERVICES, BackendUnavailable, FilmInfo, LookupFailed
from storage import Cache

WATCHLIST = {
    "Whiplash (2014)": "https://letterboxd.com/film/whiplash-2014/",
    "Rope (1948)": "https://letterboxd.com/film/rope/",
    "Obscure (1999)": "https://letterboxd.com/film/obscure/",
}

ANSWERS = {
    "Whiplash (2014)": FilmInfo(["Netflix", "ITVX"], 244786, "/whiplash.jpg"),
    "Rope (1948)": FilmInfo(["BBC iPlayer"], 1580, None),
    "Obscure (1999)": LookupFailed("TMDB HTTP 500"),
}


@pytest.fixture
def calls():
    return []


@pytest.fixture
def client(tmp_path, monkeypatch, calls):
    """A TestClient with a temporary cache, a fake watchlist and a fake TMDB."""

    def fake_lookup(title, region, api_key):
        calls.append(title)
        answer = ANSWERS[title]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setenv("TMDB_API_KEY", "test-key")
    monkeypatch.delenv("ENABLE_SERPAPI", raising=False)
    monkeypatch.setattr(web, "fetch_watchlist", lambda username, **kw: dict(WATCHLIST))
    monkeypatch.setattr(web, "check_limiter", web.RateLimiter(1000, 600))
    monkeypatch.setitem(web.BACKENDS, "tmdb", web.Backend(fake_lookup, "TMDB_API_KEY", 0.0, 4))
    cache = Cache(str(tmp_path / "cache.json"), max_age_days=14)
    web.app.dependency_overrides[web.get_cache] = lambda: cache
    yield TestClient(web.app)
    web.app.dependency_overrides.clear()


def test_check_returns_plan_shaped_json(client):
    r = client.get("/api/check", params={"username": "someone", "services": "Netflix,Disney Plus"})
    assert r.status_code == 200
    assert r.json() == {
        "username": "someone",
        "region": "GB",
        "total_films": 3,
        "checked": 2,
        "failed": ["Obscure (1999)"],
        "matches": [{
            "title": "Whiplash",
            "year": 2014,
            "services": ["Netflix"],  # only the services asked for
            "poster_url": "https://image.tmdb.org/t/p/w342/whiplash.jpg",
            "letterboxd_url": "https://letterboxd.com/film/whiplash-2014/",
        }],
        "api_calls": 3,
        "stopped_reason": None,
        "truncated": False,
    }


def test_no_services_means_every_service(client):
    matches = client.get("/api/check", params={"username": "someone"}).json()["matches"]
    assert [m["title"] for m in matches] == ["Whiplash", "Rope"]  # watchlist order
    assert matches[1]["poster_url"] is None


def test_second_request_uses_cache_and_refresh_bypasses_it(client, calls):
    client.get("/api/check", params={"username": "someone"})
    calls.clear()

    again = client.get("/api/check", params={"username": "someone"}).json()
    assert calls == ["Obscure (1999)"]  # only the failed film is retried
    assert again["api_calls"] == 1
    assert again["matches"][0]["poster_url"].endswith("/whiplash.jpg")  # details come from the cache

    calls.clear()
    client.get("/api/check", params={"username": "someone", "refresh": "true"})
    assert sorted(calls) == sorted(WATCHLIST)


def test_region_is_normalised(client):
    assert client.get("/api/check", params={"username": "someone", "region": "uk"}).json()["region"] == "GB"


@pytest.mark.parametrize("params", [
    {},                                                    # username missing
    {"username": "../../films"},                           # not a username
    {"username": "someone", "region": "Britain"},
    {"username": "someone", "services": "Netflix,Hulu"},
    {"username": "someone", "refresh": "maybe"},
    {"username": "someone", "backend": "imdb"},
])
def test_bad_parameters_are_422(client, params):
    assert client.get("/api/check", params=params).status_code == 422


def test_service_typo_gets_a_suggestion(client):
    r = client.get("/api/check", params={"username": "someone", "services": "Disney+"})
    assert r.status_code == 422
    assert "Disney Plus" in r.json()["detail"]


def test_unknown_user_is_404(client, monkeypatch):
    def not_found(username, **kw):
        raise UserNotFound("Letterboxd user 'nobody' not found")

    monkeypatch.setattr(web, "fetch_watchlist", not_found)
    assert client.get("/api/check", params={"username": "nobody"}).status_code == 404


def test_letterboxd_unreachable_is_502(client, monkeypatch):
    def down(username, **kw):
        raise WatchlistError("network error")

    monkeypatch.setattr(web, "fetch_watchlist", down)
    assert client.get("/api/check", params={"username": "someone"}).status_code == 502


def test_every_lookup_failing_is_502(client, monkeypatch):
    def broken(title, region, api_key):
        raise LookupFailed("timeout")

    monkeypatch.setitem(web.BACKENDS, "tmdb", web.Backend(broken, "TMDB_API_KEY", 0.0, 4))
    assert client.get("/api/check", params={"username": "someone"}).status_code == 502


def test_missing_key_is_503(client, monkeypatch):
    monkeypatch.delenv("TMDB_API_KEY")
    r = client.get("/api/check", params={"username": "someone"})
    assert r.status_code == 503
    assert "TMDB_API_KEY" in r.json()["detail"]


def test_rejected_key_is_503(client, monkeypatch):
    def rejected(title, region, api_key):
        raise BackendUnavailable("TMDB rejected the API key")

    monkeypatch.setitem(web.BACKENDS, "tmdb", web.Backend(rejected, "TMDB_API_KEY", 0.0, 4))
    r = client.get("/api/check", params={"username": "someone"})
    assert r.status_code == 503
    assert r.json()["detail"] == "TMDB rejected the API key"


def test_backend_stopping_after_some_results_returns_them(client, monkeypatch):
    def quota_after_first(title, region, api_key):
        if title == "Whiplash (2014)":
            return ["Netflix"]
        raise BackendUnavailable("quota used up")

    monkeypatch.setitem(web.BACKENDS, "tmdb", web.Backend(quota_after_first, "TMDB_API_KEY", 0.0, 1))
    body = client.get("/api/check", params={"username": "someone"}).json()
    assert body["stopped_reason"] == "quota used up"
    assert body["failed"] == ["Rope (1948)", "Obscure (1999)"]
    assert [m["title"] for m in body["matches"]] == ["Whiplash"]


def test_serpapi_needs_enable_flag(client, monkeypatch):
    params = {"username": "someone", "backend": "serpapi"}
    assert client.get("/api/check", params=params).status_code == 422

    monkeypatch.setenv("ENABLE_SERPAPI", "1")
    monkeypatch.setenv("SERPAPI_KEY", "serp-key")
    monkeypatch.setitem(web.BACKENDS, "serpapi",
                        web.Backend(lambda t, r, k: ["Netflix"], "SERPAPI_KEY", 0.0, 2))
    r = client.get("/api/check", params=params)
    assert r.status_code == 200
    assert len(r.json()["matches"]) == 3


def test_empty_watchlist(client, monkeypatch):
    monkeypatch.setattr(web, "fetch_watchlist", lambda username, **kw: {})
    body = client.get("/api/check", params={"username": "someone"}).json()
    assert body["total_films"] == 0 and body["matches"] == []


def test_services_endpoint(client):
    assert client.get("/api/services").json() == {"services": CANONICAL_SERVICES}


def test_health(client):
    assert client.get("/api/health").json() == {"status": "ok"}


def test_frontend_is_served_at_root(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert 'src="app.js"' in response.text
    for asset in ("/app.js", "/styles.css"):
        assert client.get(asset).status_code == 200


def test_api_routes_take_precedence_over_static_files(client):
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get("/no-such-file.txt").status_code == 404


def test_pwa_files_are_served(client):
    manifest = client.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    data = manifest.json()
    assert data["display"] == "standalone"
    for icon in data["icons"]:
        assert client.get(icon["src"]).status_code == 200, icon["src"]

    worker = client.get("/service-worker.js")
    assert worker.status_code == 200
    assert "javascript" in worker.headers["content-type"]

    page = client.get("/").text
    assert 'rel="apple-touch-icon"' in page and 'rel="manifest"' in page
    assert client.get("/icons/apple-touch-icon.png").status_code == 200


# ---------- Stage 5: limits ----------

def test_rate_limit_returns_429_with_retry_after(client, monkeypatch):
    monkeypatch.setattr(web, "check_limiter", web.RateLimiter(2, 600))
    params = {"username": "someone"}
    assert client.get("/api/check", params=params).status_code == 200
    assert client.get("/api/check", params=params).status_code == 200
    r = client.get("/api/check", params=params)
    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) > 0
    # Another visitor (different forwarded IP) isn't affected.
    other = client.get("/api/check", params=params, headers={"X-Forwarded-For": "203.0.113.9"})
    assert other.status_code == 200


def test_invalid_requests_dont_count_towards_the_limit(client, monkeypatch):
    monkeypatch.setattr(web, "check_limiter", web.RateLimiter(1, 600))
    assert client.get("/api/check", params={"username": "bad name!"}).status_code == 422
    assert client.get("/api/check", params={"username": "someone"}).status_code == 200


def test_rate_limiter_window_slides():
    now = [0.0]
    limiter = web.RateLimiter(2, 60, clock=lambda: now[0])
    assert limiter.check("a") == 0 and limiter.check("a") == 0
    assert limiter.check("a") > 0
    now[0] = 61
    assert limiter.check("a") == 0


def test_busy_server_returns_503(client, monkeypatch):
    slots = web.threading.BoundedSemaphore(1)
    slots.acquire()  # another check is already running
    monkeypatch.setattr(web, "check_slots", slots)
    r = client.get("/api/check", params={"username": "someone"})
    assert r.status_code == 503 and "busy" in r.json()["detail"]


def test_truncated_watchlist_is_reported(client, monkeypatch):
    from scraper import Watchlist

    seen = {}

    def big(username, max_pages=None, **kw):
        seen["max_pages"] = max_pages
        films = Watchlist(WATCHLIST)
        films.truncated = True
        return films

    monkeypatch.setattr(web, "fetch_watchlist", big)
    body = client.get("/api/check", params={"username": "someone"}).json()
    assert body["truncated"] is True
    assert seen["max_pages"] == web.MAX_WATCHLIST_PAGES


def test_client_ip_prefers_proxy_headers():
    class FakeRequest:
        def __init__(self, headers):
            self.headers = headers
            self.client = None

    assert web.client_ip(FakeRequest({"x-forwarded-for": "1.2.3.4, 10.0.0.1"})) == "1.2.3.4"
    assert web.client_ip(FakeRequest({"cf-connecting-ip": "5.6.7.8", "x-forwarded-for": "1.2.3.4"})) == "5.6.7.8"
    assert web.client_ip(FakeRequest({})) == "unknown"
