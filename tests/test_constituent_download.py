from unittest.mock import Mock, call

import pytest
import requests

from research.data import constituent_download as csi


def response(status, retry_after=""):
    r = requests.Response()
    r.status_code = status
    r.headers["Retry-After"] = retry_after
    r._content = b"xls"
    return r


def test_transient_errors_recover_without_disabling_tls(monkeypatch):
    get = Mock(side_effect=[requests.ReadTimeout(), response(503, "9"), response(200)])
    pause = Mock()
    monkeypatch.setattr(csi.requests, "get", get)
    monkeypatch.setattr(csi.time, "sleep", pause)
    assert csi.download("https://example.test/file.xls", "ua") == b"xls"
    assert pause.call_args_list == [call(2), call(9)]
    assert get.call_args_list == [
        call("https://example.test/file.xls", headers={"User-Agent": "ua"}, timeout=(10, 45))
    ] * 3


@pytest.mark.parametrize(
    ("failure", "attempts"),
    [
        (requests.ReadTimeout(), 3),
        (requests.exceptions.SSLError("UNEXPECTED_EOF_WHILE_READING"), 3),
        (requests.exceptions.SSLError("CERTIFICATE_VERIFY_FAILED"), 1),
        (requests.ConnectionError(), 3),
        (response(404), 1),
        (response(403), 1),
        (response(429, "600"), 1),
        (response(502), 3),
    ],
)
def test_bounded_retries_never_substitute_cached_content(monkeypatch, failure, attempts):
    get = Mock(side_effect=[failure] * 3)
    monkeypatch.setattr(csi.requests, "get", get)
    monkeypatch.setattr(csi.time, "sleep", Mock())
    with pytest.raises(requests.RequestException):
        csi.download("https://example.test/file.xls", "ua")
    assert get.call_count == attempts
