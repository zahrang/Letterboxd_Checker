import pytest
import requests

import net


class FakeResponse:
    def __init__(self, status, headers=None):
        self.status_code = status
        self.headers = headers or {}


def _fake_session(monkeypatch, outcomes):
    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(net.session, "get", fake_get)
    return calls


def test_retries_transient_status_then_succeeds(monkeypatch):
    calls = _fake_session(monkeypatch, [FakeResponse(503), FakeResponse(429, {"Retry-After": "2"}), FakeResponse(200)])
    waits = []
    response = net.get("http://x", sleep=waits.append)
    assert response.status_code == 200
    assert len(calls) == 3
    assert waits == [1.0, 2]  # exponential backoff, then Retry-After


def test_does_not_retry_other_statuses(monkeypatch):
    calls = _fake_session(monkeypatch, [FakeResponse(404)])
    assert net.get("http://x", sleep=lambda s: None).status_code == 404
    assert len(calls) == 1


def test_respects_custom_retry_statuses(monkeypatch):
    calls = _fake_session(monkeypatch, [FakeResponse(429)])
    assert net.get("http://x", retry_statuses=(500,), sleep=lambda s: None).status_code == 429
    assert len(calls) == 1


def test_gives_up_after_retries(monkeypatch):
    err = requests.ConnectionError("down")
    calls = _fake_session(monkeypatch, [err, err, err])
    with pytest.raises(requests.ConnectionError):
        net.get("http://x", retries=2, sleep=lambda s: None)
    assert len(calls) == 3
