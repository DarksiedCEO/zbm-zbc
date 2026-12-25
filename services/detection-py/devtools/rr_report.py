#!/usr/bin/env python3
"""Render a Revenue Recovery report from one orchestrator-go scan result (ADR 0020 section 8).

usage: python3 devtools/rr_report.py SCAN.json --md OUT.md [--json OUT.json] [--rechecks RECHECKS.json | --first]
       python3 devtools/rr_report.py SCAN.json --html OUT.html [--sample]

SCAN.json is the body of ``POST /revenue-recovery/scan?client_id=<client>`` for a connected store. A fixture scan,
or any scan that is not of a connected store, is refused (exit 2): fixture data is never reported to a client.
RECHECKS.json (optional) is a JSON list of ``POST /revenue-recovery/recheck`` results for the same client; the report
then has a re-check section (status and recovered dollars per evidence class, never summed).
--md is for us only: it says so in its first line (DRAFT), because it does not say what the checks could not judge.
--first refuses a scan without its checks' accounts, and any scan whose accounts do not fit it (exit 2).
--html writes the client's self-contained HTML report (src/rr_report_html.py), always the first audit's scope;
--sample marks it as made-up data.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from rr_report import ReportInputError, report_from_file  # noqa: E402
from rr_report_html import html_from_bytes  # noqa: E402

DRAFT = "Internal draft. Do not send to a client: the client's report is the page."


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("scan")
    ap.add_argument("--md")
    ap.add_argument("--html")
    ap.add_argument("--sample", action="store_true")
    ap.add_argument("--json")
    ap.add_argument("--rechecks")
    ap.add_argument("--first", action="store_true", help="the first client audit: its three checks, no re-checks")
    a = ap.parse_args(argv)
    if not (a.md or a.html) or (a.json and not a.md) or (a.sample and not a.html) or (a.html and a.rechecks):
        ap.error("give --md or --html (--json needs --md, --sample needs --html, --rechecks is for --md only)")
    try:
        rep, md = report_from_file(a.scan, a.rechecks, a.first) if a.md else ({}, "")
        page = html_from_bytes(Path(a.scan).read_bytes(), sample=a.sample) if a.html else b""
    except (ReportInputError, KeyError, ValueError, TypeError, AttributeError) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    if a.md:
        Path(a.md).write_text(f"{DRAFT}\n\n{md}", encoding="utf-8")
    if a.html:
        Path(a.html).write_bytes(page)
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=2, sort_keys=True), encoding="utf-8")
    print(f"report written: {' '.join(p for p in (a.md, a.html) if p)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
