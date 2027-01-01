from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

import pytest

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Page, Route

ROOT = Path(__file__).resolve().parents[2]
BASE_URL = os.environ.get("E2E_BASE_URL", "http://127.0.0.1:8765")
FIXTURES = ROOT / "frontend" / "tests" / "fixtures"
STOCK_600519_LATEST_FIXTURE = FIXTURES / "stock_600519_latest.json"
MARKET_FIXTURES = {
    "600519": FIXTURES / "stock_600519_market.json",
    "601838": FIXTURES / "stock_601838_market.json",
}
KLINE_FIXTURES = {
    ("600519", "30"): FIXTURES / "stock_600519_kline_30.json",
}
# This asset has no published bottom-score archive in the smoke dataset.
# A symbol-correct empty response tests that boundary without masking real 404s.
EMPTY_HISTORY_FIXTURES = {
    "/lab/mock/data/stock/601838_history.json": {
        "symbol": "sh601838",
        "frames": [],
        "status": "not_covered",
        "source": "e2e_empty_history_fixture",
    },
}
WORKER_HOST = "lppl-stock-query.careypang.workers.dev"
CONSOLE_ERROR_ALLOWLIST = {
    404: re.compile(r"server responded with a status of 404"),
    503: re.compile(r"server responded with a status of 503"),
}
EXPECTED_OPTIONAL_404_PATHS = {
    "/lab/mock/data/market/leaders_latest.json",
    "/lab/mock/data/market/style_picks_latest.json",
    "/lab/mock/data/market/daily_review_latest.json",
    "/lab/mock/data/market/event_forecast_latest.json",
    "/lab/mock/data/market/breadth_latest.json",
    "/lab/mock/data/market/top_risk_latest.json",
    "/lab/mock/data/market/digits_latest.json",
    "/lab/mock/data/market/smallcap_latest.json",
    "/lab/mock/data/stock/us_index.json",
    "/lab/mock/data/stock/600519.json",
    "/lab/mock/data/stock/000001_history.json",
    "/lab/mock/data/strategy/sh000001.json",
    "/lab/mock/data/growth/growth_latest.json",
    "/lab/mock/data/market/lhb_seats_latest.json",
    "/lab/mock/data/market/boll_wr_scan_latest.json",
    "/lab/mock/data/market/margin_ratio_latest.json",
    "/lab/mock/data/market/auction_gate_latest.json",
    "/lab/mock/data/market/intraday_5m_latest.json",
    "/lab/mock/data/market/paper_account_latest.json",
}
BASE_ORIGIN = urlsplit(BASE_URL)
LOCAL_HOST = BASE_ORIGIN.hostname
LOCAL_PORT = BASE_ORIGIN.port
TRANSPARENT_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aWz8AAAAASUVORK5CYII="
)
CORS_HEADERS = {
    "access-control-allow-origin": "*",
    "access-control-allow-methods": "GET, POST, OPTIONS",
    "access-control-allow-headers": "*",
}


def is_local_url(url: str) -> bool:
    parsed = urlsplit(url)
    try:
        return parsed.hostname == LOCAL_HOST and parsed.port == LOCAL_PORT
    except ValueError:
        return False


def is_allowed_stock_query(method: str, url: str, page_path: str) -> bool:
    parsed = urlsplit(url)
    return (
        method in {"POST", "OPTIONS"}
        and page_path == "/stock.html"
        and (parsed.hostname or "").lower() == WORKER_HOST
        and parsed.path == "/query"
    )


def is_allowed_ai_request(method: str, url: str, page_path: str) -> bool:
    parsed = urlsplit(url)
    return (
        method == "POST"
        and page_path == "/backtest.html"
        and (parsed.hostname or "").lower() == WORKER_HOST
        and parsed.path == "/ai"
    )


def fulfill_503(route: Route, expected_console_errors: dict[int, int]) -> None:
    expected_console_errors[503] += 1
    try:
        route.fulfill(
            status=503,
            content_type="application/json",
            headers=CORS_HEADERS,
            body=json.dumps({"error": "offline smoke fixture"}),
        )
    except Exception:
        expected_console_errors[503] -= 1
        raise


def fulfill_external(
    route: Route,
    routed: set[tuple[str, str]],
    expected_console_errors: dict[int, int],
    allow_stock_query: bool,
) -> None:
    request = route.request
    parsed = urlsplit(request.url)
    key = (request.method, request.url)
    host = (parsed.hostname or "").lower()
    resource_type = request.resource_type

    if request.method == "OPTIONS":
        route.fulfill(status=204, headers=CORS_HEADERS)
    elif host.endswith(".workers.dev") and parsed.path == "/market":
        code = parse_qs(parsed.query).get("code", [""])[0]
        fixture = MARKET_FIXTURES.get(code)
        if fixture and fixture.is_file():
            route.fulfill(path=str(fixture), headers=CORS_HEADERS)
        else:
            fulfill_503(route, expected_console_errors)
    elif host.endswith(".workers.dev") and parsed.path == "/kline":
        params = parse_qs(parsed.query)
        fixture_key = (
            params.get("code", [""])[0],
            params.get("period", [""])[0],
        )
        fixture = KLINE_FIXTURES.get(fixture_key)
        if fixture and fixture.is_file():
            route.fulfill(path=str(fixture), headers=CORS_HEADERS)
        else:
            fulfill_503(route, expected_console_errors)
    elif allow_stock_query:
        fulfill_503(route, expected_console_errors)
    elif resource_type == "stylesheet":
        route.fulfill(status=200, content_type="text/css", body="")
    elif resource_type == "script":
        route.fulfill(status=200, content_type="application/javascript", body="")
    elif resource_type == "image":
        route.fulfill(status=200, content_type="image/png", body=TRANSPARENT_PNG)
    elif resource_type == "font":
        route.fulfill(status=204, headers=CORS_HEADERS)
    else:
        fulfill_503(route, expected_console_errors)
    routed.add(key)


@pytest.fixture(scope="session")
def browser() -> Browser:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        instance = playwright.chromium.launch(
            headless=True, executable_path=os.environ.get("E2E_BROWSER_EXECUTABLE") or None
        )
        yield instance
        instance.close()


@pytest.fixture
def page(browser: Browser, request: pytest.FixtureRequest) -> Page:
    context = browser.new_context(
        viewport={"width": 1440, "height": 900},
        service_workers="block",
    )
    page = context.new_page()
    page.set_default_timeout(10_000)
    page.set_default_navigation_timeout(15_000)
    requests: list[tuple[str, str, str]] = []
    routed_external: set[tuple[str, str]] = set()
    route_failures: list[str] = []
    page_errors: list[str] = []
    console_errors: list[str] = []
    expected_console_errors = {404: 0, 503: 0}
    allowed_console_errors = {404: 0, 503: 0}
    page._e2e_requests = requests

    def record_request(browser_request) -> None:
        requests.append(
            (
                browser_request.method,
                browser_request.url,
                urlsplit(page.url).path,
            )
        )

    def record_response(response) -> None:
        parsed = urlsplit(response.url)
        if (
            response.status == 404
            and is_local_url(response.url)
            and parsed.path in EXPECTED_OPTIONAL_404_PATHS
        ):
            expected_console_errors[404] += 1

    def record_console(message) -> None:
        if message.type != "error":
            return
        for status, pattern in CONSOLE_ERROR_ALLOWLIST.items():
            if (
                pattern.search(message.text)
                and allowed_console_errors[status] < expected_console_errors[status]
            ):
                allowed_console_errors[status] += 1
                return
        console_errors.append(message.text + " @ " + str(message.location.get("url", "")))

    def route_request(route: Route) -> None:
        if is_local_url(route.request.url):
            local_path = urlsplit(route.request.url).path
            if local_path in EMPTY_HISTORY_FIXTURES:
                route.fulfill(json=EMPTY_HISTORY_FIXTURES[local_path])
                return
            if local_path == "/lab/mock/data/stock/600519.json":
                route.fulfill(
                    path=str(STOCK_600519_LATEST_FIXTURE),
                    content_type="application/json",
                )
                return
            route.continue_()
            return
        parsed = urlsplit(route.request.url)
        if parsed.scheme not in {"http", "https"}:
            route.continue_()
            return
        try:
            allow_stock_query = is_allowed_stock_query(
                route.request.method,
                route.request.url,
                urlsplit(page.url).path,
            )
            if (
                getattr(page, "_e2e_mock_quote_news", False)
                and route.request.method == "GET"
                and (parsed.hostname or "").lower() == WORKER_HOST
                and parsed.path in {"/quote", "/news"}
            ):
                body = (
                    {"quotes": {}, "missing": []}
                    if parsed.path == "/quote"
                    else {"cls": [], "eastmoney": []}
                )
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    headers=CORS_HEADERS,
                    body=json.dumps(body),
                )
                routed_external.add((route.request.method, route.request.url))
                return
            fulfill_external(
                route,
                routed_external,
                expected_console_errors,
                allow_stock_query,
            )
        except Exception as error:
            route_failures.append(f"{route.request.method} {route.request.url}: {error}")
            try:
                fulfill_503(route, expected_console_errors)
                routed_external.add((route.request.method, route.request.url))
            except Exception as fallback_error:
                route_failures.append(
                    f"{route.request.method} {route.request.url}: {fallback_error}"
                )

    page.on("request", record_request)
    page.on("response", record_response)
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.on("console", record_console)
    page.route("**/*", route_request)

    yield page

    violations: list[str] = []
    unexpected_console = console_errors
    external_requests = [
        (method, url)
        for method, url, _ in requests
        if not is_local_url(url)
    ]
    unrouted_external = [
        f"{method} {url}"
        for method, url in external_requests
        if (method, url) not in routed_external
    ]
    post_requests = [
        f"{method} {url} from {page_path}"
        for method, url, page_path in requests
        if method == "POST"
        and not (
            is_allowed_stock_query(method, url, page_path)
            or is_allowed_ai_request(method, url, page_path)
        )
    ]
    forbidden_requests = [
        f"{method} {url} from {page_path}"
        for method, url, page_path in requests
        if re.search(
            r"/(?:replay|request)(?:/|$)", urlsplit(url).path, re.I
        )
        or (
            re.search(r"/query(?:/|$)", urlsplit(url).path, re.I)
            and not is_allowed_stock_query(method, url, page_path)
        )
    ]
    test_result = getattr(request.node, "rep_call", None)
    if page_errors:
        violations.append(f"page errors: {page_errors}")
    if unexpected_console:
        violations.append(f"console errors: {unexpected_console}")
    if post_requests:
        violations.append(f"POST requests: {post_requests}")
    if forbidden_requests:
        violations.append(f"forbidden requests: {forbidden_requests}")
    if unrouted_external:
        violations.append(f"unrouted external requests: {unrouted_external}")
    if route_failures:
        violations.append(f"external route failures: {route_failures}")

    should_capture = bool(violations) or bool(test_result and test_result.failed)
    if should_capture and not page.is_closed():
        screenshot_dir = Path(
            os.environ.get("E2E_SCREENSHOT_DIR", ROOT / "test-results" / "e2e")
        )
        screenshot_dir.mkdir(parents=True, exist_ok=True)
        safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", request.node.name)
        try:
            page.screenshot(path=str(screenshot_dir / f"{safe_name}.png"), full_page=True)
        except Exception:
            pass

    context.close()
    if violations:
        pytest.fail("; ".join(violations), pytrace=False)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[object]):
    outcome = yield
    setattr(item, f"rep_{call.when}", outcome.get_result())
