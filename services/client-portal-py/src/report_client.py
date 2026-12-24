"""The typed adapter to the audit service's one route for the portal: the report behind a link (``/report/{token}``).

Nothing in the answer is trusted by its shape: the bytes must hash to the SHA-256 the service names, stay under the
report's size limit, and be a page with exactly one ``<style>`` and nothing that could load, run or send anything.
Otherwise the page is not shown (``ReportUnavailable``). The browser gets the same rules again as headers."""

from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import dataclass
from typing import Optional, Union

import httpx

PATH = "/audit/v1/portal/reports/open"
MAX_REPORT = 5 * 1024 * 1024
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_STYLE = re.compile(rb"<style>([^<]*)</style>")
_META = re.compile(rb"<meta[^>]*>", re.IGNORECASE)
_TAG = re.compile(rb"</?([a-zA-Z][^\s/>]*)")
# Every element rr_report_html.py writes. A report with another one is not one of ours.
TAGS = frozenset(b"html head meta title style body main header section h1 h2 h3 h4 p ul li div span strong bdi small"
                 .split())


class ReportUnavailable(Exception):
    """The audit service could not be reached, or answered something that must not be shown (fail closed)."""


@dataclass(frozen=True)
class Report:
    html: bytes
    style_hash: str                             # for the Content-Security-Policy: this page's one stylesheet


@dataclass(frozen=True)
class NoReport:
    """No page for this link. ``final``: it has ended and will not come back."""
    final: bool = False


def check(html: bytes, sha256: str) -> Report:
    if not _SHA.match(sha256) or hashlib.sha256(html).hexdigest() != sha256:
        raise ReportUnavailable("the report does not match its SHA-256")
    styles = _STYLE.findall(html)
    if not html.startswith(b"<!doctype html>\n<html ") or len(styles) != 1 or html.lower().count(b"<style") != 1 \
            or not {t.lower() for t in _TAG.findall(html)} <= TAGS \
            or any(b"http-equiv" in m.lower() and b'http-equiv="Content-Security-Policy"' not in m
                   for m in _META.findall(html)):
        raise ReportUnavailable("the report is not a page this portal shows")
    return Report(html, "sha256-" + base64.b64encode(hashlib.sha256(styles[0]).digest()).decode("ascii"))


class ReportClient:
    def __init__(self, base_url: str, token: str, timeout: float = 10.0,
                 transport: Optional[httpx.BaseTransport] = None):
        self._url = base_url.rstrip("/") + PATH
        self._headers = {"Authorization": f"Bearer {token}"}
        self._client = httpx.Client(timeout=timeout, transport=transport, follow_redirects=False, trust_env=False)

    def close(self) -> None:
        self._client.close()

    def open(self, token: str, opened: bool) -> Union[Report, NoReport]:
        """The report behind ``token``. ``opened``: count this as the page being handed out."""
        try:
            with self._client.stream("POST", self._url, json={"token": token, "opened": opened},
                                     headers=self._headers) as r:
                limit = MAX_REPORT if r.status_code == 200 else 4096
                body = bytearray()
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > limit:
                        raise ReportUnavailable("the answer is too large")
        except httpx.HTTPError as exc:
            raise ReportUnavailable(f"the audit service is unreachable ({type(exc).__name__})") from None
        if r.status_code == 404:
            return NoReport(final=bytes(body) == b'{"final": true}')
        if r.status_code != 200 or r.headers.get("content-type") != "text/html; charset=utf-8":
            raise ReportUnavailable(f"the audit service answered {r.status_code}")
        return check(bytes(body), r.headers.get("x-report-sha256", ""))
