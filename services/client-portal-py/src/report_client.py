"""The typed adapter to the audit service's one route for the portal: the report behind a link (``/report/{token}``).

Nothing in the answer is trusted by its shape: the bytes must hash to the SHA-256 the service names, stay under the
report's size limit, and be a page with exactly one ``<style>`` and nothing that could load, run or send anything.
Otherwise the page is not shown (``ReportUnavailable``). The browser gets the same rules again as headers."""

from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import dataclass

import httpx

PATH = "/audit/v1/portal/reports/open"
MAX_REPORT = 5 * 1024 * 1024
_SHA = re.compile(r"[0-9a-f]{64}\Z")
# The page is ours only if ALL of it is made of what rr_report_html.py writes: these tags, spelled exactly so, a few of
# them with exactly these attributes, and text without "<". Nothing is searched for, so nothing can be hidden from the
# search (L17: a refresh passed, because the words that were looked for stood in another attribute of the same tag).
_PLAIN = b"head title body main header section h1 h2 h3 h4 p ul li div span strong bdi small".split()
_CLASSES = {b"p": b"by do lead sample small soft weight", b"div": b"amt name weight", b"li": b"check",
            b"span": b"amt", b"bdi": b"id store", b"ul": b"list rows sum"}
_CSP = rb"""default-src 'none'; style-src 'sha256-[A-Za-z0-9+/]{43}='; base-uri 'none'; form-action 'none'"""
_METAS = (rb'charset="utf-8"', rb'http-equiv="Content-Security-Policy" content="' + _CSP + rb'"',
          rb'name="viewport" content="width=device-width, initial-scale=1"',
          rb'name="robots" content="noindex, nofollow"',
          rb'name="referrer" content="no-referrer"', rb'name="generator" content="rr-html-[0-9]{1,4}"',
          rb'name="format-detection" content="telephone=no, date=no, address=no, email=no"')
_TOKENS = rb"|".join([
    rb"[^<]+", rb"</?(?:" + rb"|".join(_PLAIN) + rb")>",
    *(rb"<" + tag + rb' class="(?:' + rb"|".join(names.split()) + rb')">' for tag, names in _CLASSES.items()),
    rb'<ul class="list small">', rb'<span aria-hidden="true">', rb'<span class="what" dir="ltr">', rb"</html>",
    *(rb"<meta " + meta + rb">" for meta in _METAS)])
_PAGE = re.compile(rb'<!doctype html>\n<html lang="en">(?:' + _TOKENS + rb")*+"
                   rb"<style>(?P<style>[^<]*)</style>(?:" + _TOKENS + rb")*+")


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
    page = _PAGE.fullmatch(html)
    if page is None:
        raise ReportUnavailable("the report is not a page this portal shows")
    style = page["style"]
    return Report(html, "sha256-" + base64.b64encode(hashlib.sha256(style).digest()).decode("ascii"))


class ReportClient:
    def __init__(self, base_url: str, token: str, timeout: float = 10.0,
                 transport: httpx.BaseTransport | None = None):
        self._url = base_url.rstrip("/") + PATH
        self._headers = {"Authorization": f"Bearer {token}"}
        self._client = httpx.Client(timeout=timeout, transport=transport, follow_redirects=False, trust_env=False)

    def close(self) -> None:
        self._client.close()

    def open(self, token: str, opened: bool) -> Report | NoReport:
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
