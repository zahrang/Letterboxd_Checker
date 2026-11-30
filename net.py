"""Shared HTTP session with retry and backoff for transient failures."""

import time

import requests

from config import REQUEST_TIMEOUT

# One session for the whole run, so connections are reused.
session = requests.Session()

TRANSIENT_STATUSES = (429, 500, 502, 503, 504)
MAX_RETRY_WAIT = 30  # seconds; never honour a longer Retry-After than this


def _wait_time(response, attempt, backoff):
    """Seconds to wait before the next attempt: Retry-After if given, else exponential."""
    retry_after = response.headers.get("Retry-After") if response is not None else None
    if retry_after and retry_after.isdigit():
        return min(int(retry_after), MAX_RETRY_WAIT)
    return min(backoff * (2 ** attempt), MAX_RETRY_WAIT)


def get(url, params=None, headers=None, retries=3, backoff=1.0,
        retry_statuses=TRANSIENT_STATUSES, sleep=time.sleep):
    """GET `url`, retrying network errors and `retry_statuses` up to `retries` times.

    Returns the final response (which may still be an error status). Raises
    requests.RequestException if every attempt failed at the network level.
    """
    for attempt in range(retries + 1):
        try:
            response = session.get(url, params=params, headers=headers, timeout=REQUEST_TIMEOUT)
        except requests.RequestException:
            if attempt == retries:
                raise
            sleep(_wait_time(None, attempt, backoff))
            continue
        if response.status_code not in retry_statuses or attempt == retries:
            return response
        sleep(_wait_time(response, attempt, backoff))
    raise AssertionError("unreachable")
