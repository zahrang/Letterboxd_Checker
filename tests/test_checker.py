import json
import threading
import time

import tmdb_backend
from checker import check_films
from services import BackendUnavailable, FilmInfo, LookupFailed
from storage import Cache


def _cache(tmp_path):
    return Cache(str(tmp_path / "cache.json"), max_age_days=14)


def test_results_keep_watchlist_order_when_lookups_finish_out_of_order(tmp_path):
    films = [f"Film {i} (2000)" for i in range(10)]

    def slow_first(title, region, api_key):
        time.sleep(0.05 if title == films[0] else 0)
        return ["Netflix"]

    out = check_films(films, slow_first, "key", "fake", "GB", _cache(tmp_path), max_workers=4)
    assert list(out.results) == films
    assert out.api_calls == out.succeeded == 10


def test_lookups_run_concurrently_but_bounded(tmp_path):
    active, peak, lock = [0], [0], threading.Lock()

    def lookup(title, region, api_key):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.02)
        with lock:
            active[0] -= 1
        return []

    check_films([f"F{i}" for i in range(12)], lookup, "key", "fake", "GB", _cache(tmp_path), max_workers=3)
    assert 1 < peak[0] <= 3


def test_failures_are_not_cached_and_callbacks_fire(tmp_path):
    def lookup(title, region, api_key):
        if title == "Bad":
            raise LookupFailed("timeout")
        return ["ITVX"]

    cache = _cache(tmp_path)
    done, failed = [], []
    out = check_films(["Good", "Bad"], lookup, "key", "fake", "GB", cache,
                      on_done=done.append, on_failed=lambda t, e: failed.append((t, str(e))))
    assert out.failed == ["Bad"] and out.api_calls == 2 and out.succeeded == 1
    assert sorted(done) == ["Bad", "Good"]
    assert failed == [("Bad", "timeout")]
    assert cache.get("fake", "GB", "Good") == ["ITVX"]
    assert cache.get("fake", "GB", "Bad") is None


def test_backend_unavailable_stops_new_lookups(tmp_path):
    calls = []

    def lookup(title, region, api_key):
        calls.append(title)
        if title == "B":
            raise BackendUnavailable("quota")
        return []

    out = check_films(["A", "B", "C", "D"], lookup, "key", "fake", "GB", _cache(tmp_path), max_workers=1)
    assert calls == ["A", "B"]
    assert out.failed == ["B", "C", "D"]
    assert out.stop_reason == "quota"


def test_film_details_are_cached_alongside_services(tmp_path):
    cache = _cache(tmp_path)
    lookup = lambda title, region, api_key: FilmInfo(["Netflix"], 42, "/p.jpg")  # noqa: E731
    out = check_films(["Rope (1948)"], lookup, "key", "tmdb", "GB", cache)
    assert out.details == {"Rope (1948)": {"tmdb_id": 42, "poster_path": "/p.jpg"}}
    cache.save()

    # The file keeps the old shape (services + checked_at) with the extras added...
    entry = json.loads((tmp_path / "cache.json").read_text(encoding="utf-8"))["tmdb|GB|Rope (1948)"]
    assert entry["services"] == ["Netflix"] and "checked_at" in entry and entry["poster_path"] == "/p.jpg"

    # ...and a later run gets the details back from the cache without a lookup.
    reloaded = Cache(str(tmp_path / "cache.json"), max_age_days=14)
    again = check_films(["Rope (1948)"], lambda *a: 1 / 0, "key", "tmdb", "GB", reloaded)
    assert again.api_calls == 0
    assert again.details == out.details


def test_old_cache_entries_without_details_still_work(tmp_path):
    path = tmp_path / "cache.json"
    path.write_text(json.dumps({"tmdb|GB|Old (1990)": {"services": ["BBC iPlayer"],
                                                       "checked_at": "2099-01-01T00:00:00+00:00"}}))
    cache = Cache(str(path), max_age_days=14)
    out = check_films(["Old (1990)"], lambda *a: 1 / 0, "key", "tmdb", "GB", cache)
    assert out.results == {"Old (1990)": ["BBC iPlayer"]} and out.details == {}


def test_tmdb_lookup_details_and_plain_lookup(monkeypatch):
    def fake_get(url, params):
        if "search" in url:
            return {"results": [{"id": 7, "poster_path": "/rope.jpg", "release_date": "1948-08-26"}]}
        return {"results": {"GB": {"flatrate": [{"provider_name": "Netflix"}]}}}

    monkeypatch.setattr(tmdb_backend, "_get", fake_get)
    assert tmdb_backend.lookup_details("Rope (1948)", "GB", "key") == FilmInfo(["Netflix"], 7, "/rope.jpg")
    assert tmdb_backend.lookup("Rope (1948)", "GB", "key") == ["Netflix"]  # existing callers unchanged
    assert tmdb_backend.poster_url("/rope.jpg") == "https://image.tmdb.org/t/p/w342/rope.jpg"
    assert tmdb_backend.poster_url(None) is None


def test_time_limit_stops_new_lookups(tmp_path):
    cache = _cache(tmp_path)
    now = [0.0]
    looked_up = []

    def slow_lookup(title, region, api_key):
        looked_up.append(title)
        now[0] += 10  # each lookup "takes" 10 seconds
        return ["Netflix"]

    films = [f"Film {i} (2000)" for i in range(5)]
    result = check_films(films, slow_lookup, "key", "tmdb", "GB", cache,
                                 max_workers=1, time_limit=25, clock=lambda: now[0])
    assert looked_up == films[:3]  # started at t=0, 10, 20; t=30 is past the limit
    assert list(result.results) == films[:3]
    assert result.failed == films[3:]
    assert result.timed_out
    assert "2 films" in result.stop_reason
    # Answers found before the limit are cached, so a second run only does the rest.
    looked_up.clear()
    now[0] = 0
    again = check_films(films, slow_lookup, "key", "tmdb", "GB", cache,
                                max_workers=1, time_limit=25, clock=lambda: now[0])
    assert looked_up == films[3:] and not again.failed and not again.timed_out
