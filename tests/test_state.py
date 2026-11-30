import json
from datetime import datetime, timedelta, timezone

from storage import Cache, load_watchlist, save_watchlist
from update import compare_watchlists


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
