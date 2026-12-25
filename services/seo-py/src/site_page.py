"""The report of a paid site audit as a page that the client portal shows (its ``report_page.py``): these tags and no
others, no link, no script, one stylesheet named by its hash. The words are those of ``crawl_report.py``."""

from __future__ import annotations

import base64
import hashlib
from html import escape

import checks_report
from checks.registry import CHECKS

VERSION = "seo-site-page/1"
CSS = ("body{font:16px/1.5 system-ui,sans-serif;margin:0;color:#1b1f24;background:#fff}"
       "main{max-width:46rem;margin:0 auto;padding:1.5rem}h1{font-size:1.6rem}h2{font-size:1.2rem;margin-top:2rem}"
       "li{margin:.3rem 0;overflow-wrap:anywhere}p{overflow-wrap:anywhere}")
FILES = ("The numbered files named above hold every address. Answer the mail that brought you here, and we send them "
         "to you.")


def render(check: dict, site: str, day: str, brand: str) -> bytes:
    style = base64.b64encode(hashlib.sha256(CSS.encode()).digest()).decode()
    csp = f"default-src 'none'; style-src 'sha256-{style}'; base-uri 'none'; form-action 'none'"
    out = ["<!doctype html>", '<html lang="en">', "<head>", '<meta charset="utf-8">',
           f'<meta http-equiv="Content-Security-Policy" content="{csp}">',
           '<meta name="viewport" content="width=device-width, initial-scale=1">',
           '<meta name="robots" content="noindex, nofollow">', '<meta name="referrer" content="no-referrer">',
           '<meta name="format-detection" content="telephone=no, date=no, address=no, email=no">',
           "<title>Your site audit</title>", f"<style>{CSS}</style>", "</head>", "<body>", "<main>", "<header>",
           "<h1>Your site audit</h1>", f"<p>{_t(site)}</p>", f"<p>{_t(f'Prepared by {brand}, {day}')}</p>", "</header>"]
    for heading, lines in checks_report.sections_of([check], CHECKS):
        out += ["<section>", f"<h2>{_t(heading)}</h2>"]
        listed = False
        for style_, text in lines:
            if (style_ == "li") != listed:
                out.append("</ul>" if listed else "<ul>")
                listed = not listed
            out.append(f"<li>{_t(text)}</li>" if listed else f"<p>{_t(text)}</p>")
        if listed:
            out.append("</ul>")
        out.append("</section>")
    if check["result"]["annex"]:
        out += ["<section>", "<h2>The full list</h2>", f"<p>{FILES}</p>", "</section>"]
    return ("\n".join([*out, "</main>", "</body>", "</html>"]) + "\n").encode()


def _t(text: str) -> str:
    return escape(text, quote=True)
