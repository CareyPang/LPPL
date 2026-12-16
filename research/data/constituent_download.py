"""Retry only transient failures while downloading a read-only CSI constituent file."""
from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import requests

_TRANSIENT = {408, 429, 500, 502, 503, 504}
_LOG = logging.getLogger(__name__)


def _delay(header: str | None, attempt: int) -> float:
    fallback = 2 ** attempt
    if not header:
        return fallback
    try:
        if header.isdecimal():
            return max(fallback, int(header))
        when = parsedate_to_datetime(header)
        return max(fallback, (when - datetime.now(UTC)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return fallback


def download(url: str, ua: str) -> bytes:
    """Three attempts at most. Never turn an invalid spreadsheet into a successful refresh."""
    for attempt in (1, 2, 3):
        try:
            response = requests.get(url, headers={"User-Agent": ua}, timeout=(10, 45))
            response.raise_for_status()
            return response.content
        except (requests.Timeout, requests.ConnectionError, requests.HTTPError,
                requests.exceptions.ChunkedEncodingError) as exc:
            if isinstance(exc, requests.exceptions.SSLError) and "UNEXPECTED_EOF" not in str(exc):
                raise  # In particular never retry certificate validation failures.
            status = exc.response.status_code if exc.response is not None else None
            if attempt == 3 or (isinstance(exc, requests.HTTPError) and status not in _TRANSIENT):
                raise
            after = exc.response.headers.get("Retry-After") if exc.response is not None else None
            wait = _delay(after, attempt)
            if wait > 60:  # Do not retry earlier than the server allows.
                raise
            _LOG.warning("CSI %s attempt %d/3: %s, retry in %.1f s",
                         url.rsplit("/", 1)[-1], attempt, status or type(exc).__name__, wait)
            time.sleep(wait)
    raise AssertionError("unreachable")
