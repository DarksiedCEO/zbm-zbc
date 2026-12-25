"""What the crawl could not see takes the word "clean" away from every rule that would have needed it. Pure.

It stands behind the judges, whatever they say themselves: a page that refused us, or a site without one page read, must
not end as "judged in full, and none found"."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

import crawl_rules
from crawl_rules import NotJudged, Result, State
from crawl_rules.site import GONE
from crawl_rules.types import EXAMPLES_MAX, Record

REFUSED = "the site refused our crawler"
NOTHING = "not one page of the site could be read"
# The judge of today's audit counts refusals itself. A circle of redirects is seen without reading a page.
READ_PAGES = crawl_rules.RULES.keys() - {"redirect_loop"}


@dataclass(frozen=True)
class Unseen:
    refused: tuple[str, ...]        # pages that answered, but not with their content
    closed: int                     # pages that robots.txt keeps us out of
    read: int                       # pages whose content we have


def unseen(pages: Iterable[Record]) -> Unseen:
    held = [r for r in pages if r["kind"] == "PAGE"]
    return Unseen(
        tuple(r["url"] for r in held if r["state"] == "DONE" and 400 <= (r["status"] or 0) < 500
              and r["status"] not in GONE),
        sum(r["state"] == "SKIPPED" and r["reason"] == "ROBOTS" for r in held),
        sum(r["state"] == "DONE" and bool(r["extract"]) and (r["status"] or 0) < 400 for r in held))


def told(results: Sequence[Result], gap: Unseen) -> list[Result]:
    """The same results, with what was not seen named in every rule that it touches."""
    return [_told(r, gap) for r in results]


def _told(result: Result, gap: Unseen) -> Result:
    known = {(n.rule, n.reason) for n in result.not_judged}
    more, looked = [], []
    for row in result.looked:
        why = []
        if gap.refused and row.rule in READ_PAGES and (row.rule, REFUSED) not in known:
            why.append(NotJudged(row.rule, REFUSED, len(gap.refused), gap.refused[:EXAMPLES_MAX]))
        if not gap.read and not why and row.state is State.NONE_FOUND and not row.judged:
            why.append(NotJudged(row.rule, NOTHING, 1, ()))
        state = row.state
        if why and state is State.NONE_FOUND:
            state = State.PARTLY if row.judged else State.NOT_JUDGED
        looked.append(replace(row, state=state, not_judged=row.not_judged + sum(n.count for n in why)))
        more += why
    return replace(result, not_judged=(*result.not_judged, *more), looked=tuple(looked))
