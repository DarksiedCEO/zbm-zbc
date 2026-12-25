"""The client document of recorded checks: Markdown or one self-contained HTML page. Deterministic; it shows only what
the records hold, with the audit report's own escaping and personal-data rules (client_report.py). A kind that is not
in the document is named NOT CHECKED, an item that could not be judged is counted, and nothing here is a score."""

from __future__ import annotations

import crawl_report
from client_report import _CSS, Branding, h, md, safe_text, safe_token

RENDERER_VERSION = "seo-checks-report/2"        # 2: the whole website
SHOWN_MAX = 2100              # a cut address or reply is a wrong one; every input is bounded below this
SOURCES = {"owner_export": "an export the business supplied", "platform_export": "an export from the platform",
           "manual_lookup": "a person's lookup"}
STATUS = {"OK": "CHECKED", "PARTIAL": "PARTLY CHECKED", "INSUFFICIENT_EVIDENCE": "NOT CHECKED"}
NOT_READ = ("This document covers supplied information only. Pages, page speed, search performance and answer engines "
            "were not looked at.")
READ = "Search performance and answer engines were not looked at."
LIMITS = ("It promises no ranking, traffic or citation, and gives no score.",
          "Nothing was changed anywhere. Each correction needs your approval first.")


def _shown(value: object) -> str:
    if isinstance(value, dict):
        return "; ".join(f"{k.replace('_', ' ')}: {_shown(v)}" for k, v in value.items()) or "none"
    if isinstance(value, list):
        return ", ".join(_shown(v) for v in value) or "none"
    return safe_text(value, SHOWN_MAX)


def _section(rec: dict, check) -> list[tuple[str, str]]:
    """[(style, text)] for one recorded check; style is ``p`` or ``li``."""
    found = rec["result"]
    lines = [("p", check.what),
             ("p", f"{STATUS[found['outcome']]}. {found['judged']} of {found['items']} items judged. Source: "
                   f"{SOURCES[rec['source']]}, observed {rec['observed_on']}. This service did not look it up.")]
    for f in found["findings"]:
        title, action = check.texts[f["code"]]
        shown = [f"{k.replace('_', ' ')}: {_shown(v)}" for k, v in f["detail"].items() if v not in (None, [], {})]
        lines.append(("li", f"{title} ({safe_token(f['ref'])}). {action}"
                      + (" A person must check this." if f["needs_person"] else "")
                      + (" " + ". ".join(shown) + "." if shown else "")))
    if found["findings_dropped"]:
        lines.append(("p", f"{found['findings_dropped']} more findings were counted but not kept."))
    if not found["findings"]:
        lines.append(("p", "Nothing to correct was found in the items judged."))
    return lines + [("p", f"Limit: {x}") for x in found["limits"]]


def sections_of(chosen: list[dict], checks: dict) -> list[tuple[str, list[tuple[str, str]]]]:
    by_kind = {c["kind"]: c for c in chosen}
    crawl = by_kind.get(crawl_report.KIND)
    out = [(crawl_report.TITLE, crawl_report.lines(crawl["result"]))] if crawl else []
    out += [(check.title, _section(by_kind[kind], check)) for kind, check in checks.items() if kind in by_kind]
    missing = [] if crawl else [crawl_report.TITLE]
    missing += [check.title for kind, check in checks.items() if kind not in by_kind]
    if missing:
        out.append(("Not checked", [("p", "NOT CHECKED. This is not a clean result.")] + [("li", t) for t in missing]))
    return [*out, ("Limits", [("li", x) for x in (READ if crawl else NOT_READ, *LIMITS)])]


def render(chosen: list[dict], checks: dict, fmt: str, brand: Branding) -> bytes:
    title, by = "SEO checks", f"Prepared by {brand.name}"
    sections = sections_of(chosen, checks)
    if fmt == "markdown":
        out = [f"# {title}", "", md(by)]
        for heading, lines in sections:
            out += ["", f"## {md(heading)}"]
            for style, text in lines:
                out += [f"- {md(text)}"] if style == "li" else ["", md(text), ""]
        return ("\n".join(out) + "\n").encode()
    out = ["<!doctype html>", '<html lang="en">', "<head>", '<meta charset="utf-8">',
           '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; '
           "base-uri 'none'; form-action 'none'\">", '<meta name="robots" content="noindex, nofollow">',
           f"<title>{title}</title>", f"<style>{_CSS % {'accent': brand.accent}}</style>", "</head>", "<body>",
           "<main>", f'<header class="cover"><h1>{title}</h1><p class="brand">{h(by)}</p></header>']
    for heading, lines in sections:
        out += ["<section>", f"<h2>{h(heading)}</h2>"]
        out += [f"<ul><li>{h(text)}</li></ul>" if style == "li" else f"<p>{h(text)}</p>" for style, text in lines]
        out.append("</section>")
    return ("\n".join([*out, "</main>", "</body>", "</html>"]) + "\n").encode()
