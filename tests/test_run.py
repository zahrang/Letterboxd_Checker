import csv
import json

import pytest

import checker
import config
import main
from services import BackendUnavailable, LookupFailed
from storage import Cache


def _args(*extra):
    args = main.parse_args(["--backend", "serpapi", "--region", "GB", *extra])
    args.backend = "fake"
    return args


def test_check_films_uses_cache_and_stops_on_quota(tmp_path, monkeypatch):
    calls = []

    def fake_lookup(title, region, api_key):
        calls.append(title)
        if title == "Flaky (2001)":
            raise LookupFailed("timeout")
        if title == "Quota (2002)":
            raise BackendUnavailable("out of searches")
        return ["Netflix"]

    monkeypatch.setitem(main.BACKENDS, "fake", (fake_lookup, lambda: "key", "Fake", 0))
    cache = Cache(str(tmp_path / "cache.json"), max_age_days=14)
    cache.put("fake", "GB", "Cached (2000)", ["BBC iPlayer"])

    films = ["Cached (2000)", "New (2003)", "Flaky (2001)", "Quota (2002)", "After (2004)"]
    out = main.check_films(films, _args(), cache)

    assert calls == ["New (2003)", "Flaky (2001)", "Quota (2002)"]  # no call for cached or after the stop
    assert out.results == {"Cached (2000)": ["BBC iPlayer"], "New (2003)": ["Netflix"]}
    assert out.failed == ["Flaky (2001)", "Quota (2002)", "After (2004)"]
    assert out.stop_reason == "out of searches"
    assert cache.get("fake", "GB", "New (2003)") == ["Netflix"]
    assert cache.get("fake", "GB", "Flaky (2001)") is None  # failures aren't cached


def test_check_films_records_availability_changes(tmp_path, monkeypatch):
    monkeypatch.setitem(main.BACKENDS, "fake", (lambda t, r, k: ["Netflix", "ITVX"], lambda: "key", "Fake", 0))
    cache = Cache(str(tmp_path / "cache.json"), max_age_days=14)
    cache.put("fake", "GB", "Moved (2000)", ["Amazon Prime Video", "ITVX"])
    cache.put("fake", "GB", "Same (2000)", ["ITVX", "Netflix"])

    out = main.check_films(["Moved (2000)", "Same (2000)", "Brand New (2000)"], _args("--refresh"), cache)
    assert out.changes == {"Moved (2000)": (["Netflix"], ["Amazon Prime Video"])}


def test_availability_changes_only_counts_my_services():
    changes = {"A": (["Netflix", "ITVX"], []), "B": (["ITVX"], ["Channel 4"])}
    assert main.availability_changes(changes, ["Netflix"]) == {"A": (["Netflix"], [])}


def test_suggest_services_counts_only_films_you_cant_already_watch():
    results = {
        "A": ["Netflix", "ITVX"],      # already on Netflix: doesn't count for ITVX
        "B": ["ITVX"],
        "C": ["ITVX", "Channel 4"],
        "D": [],
    }
    assert main.suggest_services(results, ["Netflix"]) == [("ITVX", 2), ("Channel 4", 1)]


@pytest.mark.parametrize("given,expected", [("gb", "GB"), ("UK", "GB"), (" us ", "US")])
def test_region_is_normalised(given, expected):
    assert main.parse_args(["--region", given]).region == expected


def test_bad_region_is_rejected():
    with pytest.raises(SystemExit):
        main.parse_args(["--region", "Britain"])


def test_placeholder_username_stops_early(monkeypatch):
    monkeypatch.setattr(main, "fetch_watchlist", lambda u: pytest.fail("should not fetch"))
    assert main.main(["--username", config.PLACEHOLDER_USERNAME]) == 1


@pytest.mark.parametrize("ext", ["json", "csv"])
def test_export(tmp_path, monkeypatch, ext):
    monkeypatch.setattr(config, "MY_SERVICES", ["Netflix"])
    watchlist = {"A (2000)": "https://letterboxd.com/film/a/", "B (2001)": None}
    check = checker.CheckResult(results={"A (2000)": ["Netflix", "ITVX"]}, failed=["B (2001)"])
    path = tmp_path / f"out.{ext}"
    main.export_results(str(path), watchlist, check)

    if ext == "json":
        rows = json.loads(path.read_text(encoding="utf-8"))
        assert rows[0] == {"title": "A (2000)", "url": "https://letterboxd.com/film/a/", "checked": True,
                           "my_services": ["Netflix"], "all_services": ["Netflix", "ITVX"]}
        assert rows[1]["checked"] is False
    else:
        with open(path, encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        assert rows[0]["all_services"] == "Netflix; ITVX"
        assert rows[1]["checked"] == "False"
