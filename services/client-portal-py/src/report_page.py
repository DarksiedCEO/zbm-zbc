"""Is this page one that the portal shows? The audit service asks when the report is made and again before its link is
sent; the client portal asks before it answers a browser. Both services hold this file with the same bytes (a test in
each compares it with a pinned SHA-256 and with the other), so a page that was sold is a page that opens."""

from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import dataclass

MAX_REPORT = 5 * 1024 * 1024
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_STYLE = re.compile(rb"<style>([^<]*)</style>")
_META = re.compile(rb"<meta[^>]*>", re.IGNORECASE)
_TAG = re.compile(rb"</?([a-zA-Z][^\s/>]*)")
# Every element rr_report_html.py writes. A report with another one is not one of ours.
TAGS = frozenset(b"html head meta title style body main header section h1 h2 h3 h4 p ul li div span strong bdi small"
                 .split())


class PageRefused(Exception):
    """The text is one of our own fixed words."""


@dataclass(frozen=True)
class Report:
    html: bytes
    style_hash: str                             # for the Content-Security-Policy: this page's one stylesheet


def check(html: bytes, sha256: str) -> Report:
    if len(html) > MAX_REPORT:
        raise PageRefused("the report is too large")
    if not _SHA.match(sha256) or hashlib.sha256(html).hexdigest() != sha256:
        raise PageRefused("the report does not match its SHA-256")
    styles = _STYLE.findall(html)
    if not html.startswith(b"<!doctype html>\n<html ") or len(styles) != 1 or html.lower().count(b"<style") != 1 \
            or not {t.lower() for t in _TAG.findall(html)} <= TAGS \
            or any(b"http-equiv" in m.lower() and b'http-equiv="Content-Security-Policy"' not in m
                   for m in _META.findall(html)):
        raise PageRefused("the report is not a page this portal shows")
    return Report(html, "sha256-" + base64.b64encode(hashlib.sha256(styles[0]).digest()).decode("ascii"))
