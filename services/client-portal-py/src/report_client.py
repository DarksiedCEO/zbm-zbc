"""The typed adapter to the audit service's one route for the portal: the report behind a link (``/report/{token}``).

Nothing in the answer is trusted by its shape: the bytes must hash to the SHA-256 the service names, stay under the
report's size limit, and be a page with exactly one ``<style>`` and nothing that could load, run or send anything.
Otherwise the page is not shown (``ReportUnavailable``). The browser gets the same rules again as headers."""

from __future__ import annotations

import time
from dataclasses import dataclass

import httpx

from report_page import MAX_REPORT, PageRefused, Report, check

PATH = "/audit/v1/portal/reports/open"


class ReportUnavailable(Exception):
    """The audit service could not be reached, or answered something that must not be shown (fail closed)."""


@dataclass(frozen=True)
class NoReport:
    """No page for this link. ``final``: it has ended and will not come back."""
    final: bool = False


class ReportClient:
    def __init__(self, base_url: str, token: str, timeout: float = 10.0,
                 transport: httpx.BaseTransport | None = None):
        self._limit = timeout                   # for the whole answer: httpx counts it for each read alone
        self._url = base_url.rstrip("/") + PATH
        self._headers = {"Authorization": f"Bearer {token}"}
        self._client = httpx.Client(timeout=timeout, transport=transport, follow_redirects=False, trust_env=False)

    def close(self) -> None:
        self._client.close()

    def open(self, token: str, opened: bool) -> Report | NoReport:
        """The report behind ``token``. ``opened``: count this as the page being handed out."""
        until = time.monotonic() + self._limit
        try:
            with self._client.stream("POST", self._url, json={"token": token, "opened": opened},
                                     headers=self._headers) as r:
                limit = MAX_REPORT if r.status_code == 200 else 4096
                body = bytearray()
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > limit:
                        raise ReportUnavailable("the answer is too large")
                    if time.monotonic() > until:
                        raise ReportUnavailable("the answer takes too long")
        except httpx.HTTPError as exc:
            raise ReportUnavailable(f"the audit service is unreachable ({type(exc).__name__})") from None
        if r.status_code == 404:
            return NoReport(final=bytes(body) == b'{"final": true}')
        if r.status_code != 200 or r.headers.get("content-type") != "text/html; charset=utf-8":
            raise ReportUnavailable(f"the audit service answered {r.status_code}")
        try:
            return check(bytes(body), r.headers.get("x-report-sha256", ""))
        except PageRefused as exc:
            raise ReportUnavailable(str(exc)) from None
