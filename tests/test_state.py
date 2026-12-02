import json
from datetime import datetime, timedelta, timezone

from storage import Cache, compare_watchlists, load_watchlist, save_watchlist


def test_compare_watchlists_preserves_order():
    old = ["A (2000)", "B (2001)", "C (2002)"]
    new = ["D (2003)", "A (2000)", "C (2002)", "E (2004)"]
    assert compare_watchlists(old, new) == (["D (2003)", "E (2004)"], ["B (2001)"])


def test_cache_expires_and_persists(tmp_path):
    path = str(tmp_path / "cache.json")
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)

    cache = Cache(path, max_age_days=14)
    cache.put("serpapi", "gb", "Rope (1948)", ["Netflix"], now=t0)
    cache.save()

    reloaded = Cache(path, max_age_days=14)
    assert reloaded.get("serpapi", "GB", "Rope (1948)", now=t0 + timedelta(days=13)) == ["Netflix"]
    assert reloaded.get("serpapi", "GB", "Rope (1948)", now=t0 + timedelta(days=15)) is None
    # Different backend or region is a different entry.
    assert reloaded.get("tmdb", "GB", "Rope (1948)", now=t0) is None
    assert reloaded.get("serpapi", "US", "Rope (1948)", now=t0) is None


def test_cache_remembers_empty_results(tmp_path):
    cache = Cache(str(tmp_path / "c.json"), max_age_days=14)
    cache.put("serpapi", "GB", "Obscure (1999)", [])
    assert cache.get("serpapi", "GB", "Obscure (1999)") == []


def test_previous_ignores_expiry(tmp_path):
    cache = Cache(str(tmp_path / "c.json"), max_age_days=1)
    cache.put("tmdb", "GB", "Old (1990)", ["Netflix"], now=datetime(2020, 1, 1, tzinfo=timezone.utc))
    assert cache.get("tmdb", "GB", "Old (1990)") is None
    assert cache.previous("tmdb", "GB", "Old (1990)") == ["Netflix"]
    assert cache.previous("tmdb", "GB", "Never (1991)") is None


def test_prune_drops_old_entries_on_save(tmp_path):
    path = tmp_path / "c.json"
    now = datetime.now(timezone.utc)
    cache = Cache(str(path), max_age_days=14, prune_days=90)
    cache.put("tmdb", "GB", "Recent (2000)", [], now=now - timedelta(days=30))
    cache.put("tmdb", "GB", "Ancient (2000)", [], now=now - timedelta(days=200))
    cache.entries["tmdb|GB|Broken (2000)"] = {"services": []}  # no timestamp
    cache.save()
    assert list(json.loads(path.read_text(encoding="utf-8"))) == ["tmdb|GB|Recent (2000)"]


def test_legacy_watchlist_is_migrated(tmp_path):
    legacy = tmp_path / "watchlist.json"
    new = tmp_path / "watchlist_me.json"
    save_watchlist(str(legacy), ["A (2000)"])
    assert load_watchlist(str(new), legacy_path=str(legacy)) == ["A (2000)"]
    assert new.exists() and not legacy.exists()


def test_save_watchlist_accepts_dict(tmp_path):
    path = str(tmp_path / "w.json")
    save_watchlist(path, {"A (2000)": "https://letterboxd.com/film/a/"})
    assert load_watchlist(path) == ["A (2000)"]


# ---------- Upstash store (web app cache that survives restarts) ----------

class FakeUpstash:
    """Stands in for requests.post against the Upstash REST API."""

    def __init__(self, fail=False):
        self.data = {}
        self.fail = fail

    def post(self, url, json=None, headers=None, timeout=None):
        import requests

        if self.fail:
            raise requests.ConnectionError("down")
        assert headers["Authorization"] == "Bearer token"
        command, key, *rest = json
        if command == "SET":
            self.data[key] = rest[0]
            result = "OK"
        else:
            result = self.data.get(key)

        class Response:
            def raise_for_status(self):
                pass

            def json(self):
                return {"result": result}

        return Response()


def test_cache_round_trips_through_upstash(monkeypatch):
    import storage

    fake = FakeUpstash()
    monkeypatch.setattr(storage.requests, "post", fake.post)
    store = storage.UpstashStore("https://example.upstash.io/", "token")
    cache = Cache(None, max_age_days=14, store=store)
    cache.put("tmdb", "GB", "Rope (1948)", ["MUBI"], poster_path="/rope.jpg")
    cache.save()

    reloaded = Cache(None, max_age_days=14, store=storage.UpstashStore("https://example.upstash.io", "token"))
    assert reloaded.get("tmdb", "GB", "Rope (1948)") == ["MUBI"]
    assert reloaded.details("tmdb", "GB", "Rope (1948)") == {"poster_path": "/rope.jpg"}


def test_upstash_failures_never_raise(monkeypatch):
    import storage

    monkeypatch.setattr(storage.requests, "post", FakeUpstash(fail=True).post)
    cache = Cache(None, max_age_days=14, store=storage.UpstashStore("https://example.upstash.io", "token"))
    assert cache.entries == {}  # couldn't load: start empty
    cache.put("tmdb", "GB", "Rope (1948)", [])
    cache.save()  # couldn't save: logged, not raised
