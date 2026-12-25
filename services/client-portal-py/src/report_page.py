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
    page = _PAGE.fullmatch(html)
    if page is None:
        raise PageRefused("the report is not a page this portal shows")
    style = page["style"]
    return Report(html, "sha256-" + base64.b64encode(hashlib.sha256(style).digest()).decode("ascii"))
