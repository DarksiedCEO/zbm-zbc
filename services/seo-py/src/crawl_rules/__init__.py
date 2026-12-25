"""Audit rules over the records of one finished crawl. Pure: no network, clock, file or ledger.

    result = judge(pages, links, summary, Client(names=("...",), phones=("...",), places=(...)))

``pages``, ``links`` and ``summary`` are what ``arachne.reader.Reader`` gives for one crawl, or only the fields in ``READS``.
Records of another contract raise ``RecordError``. The same records always give the same result. A finding states what was
seen, never what it will do for ranking or sales, and there is no score. ``OVERLAPS`` names the findings of present agents
to switch off for a crawl that is judged here.
"""

from __future__ import annotations

from crawl_rules import contact, content, index, links as link_rules, listed, reads, structured
from crawl_rules.reads import READS
from crawl_rules.site import Desk, Rule, Site
from crawl_rules.types import (
    CONTRACT, FINDINGS_MAX, OVERLAPS, PAGES_MAX, RULES, VERSION, Client, Finding, Looked, NotJudged, Place, Record,
    RecordError, Records, Result, State,
)

__all__ = ["FINDINGS_MAX", "OVERLAPS", "PAGES_MAX", "READS", "RULES", "Client", "Finding", "Looked", "NotJudged", "Place",
           "RecordError", "Result", "State", "judge"]
JUDGES: dict[str, Rule] = {rule: next(getattr(m, rule) for m in (contact, content, index, link_rules, listed, structured)
                                      if hasattr(m, rule)) for rule in RULES}


def judge(pages: Records, links: Records, summary: Record, client: Client, *, robots: Records = (),
          findings_max: int | None = FINDINGS_MAX, pages_max: int | None = PAGES_MAX) -> Result:
    """Judge one crawl by every rule in ``RULES``. ``findings_max`` limits the findings listed per rule and ``pages_max`` the
    pages listed per finding; None lists all. The counts are exact whatever the limits. ``robots`` is ``Reader.robots`` of the same
    crawl; without it robots.txt is judged by what our own crawler was told, and its sitemap lines are not judged."""
    if any(limit is not None and limit < 0 for limit in (findings_max, pages_max)):
        raise ValueError("a limit is 0 or more, or None for all")
    held, joined = list(pages), list(links)
    if summary.get("v", CONTRACT) != CONTRACT or any(r.get("v", CONTRACT) != CONTRACT for r in held):
        raise RecordError(f"the records do not follow {CONTRACT}")
    held = [r for r in held if r.get("kind") in ("PAGE", "CHECK", "SITEMAP", None)]
    absent = reads.missing(held, joined, summary)
    site = Site(held, joined, summary, client, list(robots))
    findings: list[Finding] = []
    not_judged: list[NotJudged] = []
    looked: list[Looked] = []
    for rule, run in JUDGES.items():
        desk = Desk(rule, pages_max=pages_max)
        if lacks := sorted(absent & set(READS[rule])):
            for field in lacks:
                desk.skip(field, "the records lack a field that the rule needs")
            complete = True
        else:
            run(site, desk)
            if not site.pages and not desk.judged and not desk.left:
                desk.skip("", "no page could be read")
            complete = summary["complete"]
        found, rows, row = desk.close(complete=complete, findings_max=findings_max)
        findings += found
        not_judged += rows
        looked.append(row)
    return Result(VERSION, tuple(findings), tuple(not_judged), tuple(looked))
