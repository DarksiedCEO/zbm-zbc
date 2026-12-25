"""
The playbook: when and how a competitor earned its links, so that the client can copy the play and not only the address.

When. A link carries one of three datings, and says which:
- ``between``: one source read the page without the link and later read it with it. The link came between those days.
- ``page_says``: the page carries a date of its own that fits what was seen (not after the link was first seen there,
  not before a day on which the page was read without it). A date that does not fit is set aside and said so.
- ``before``: neither; the link was there at our first look, and that is all we know. The day of our first look is never
  given as the day a link was earned.

How. Links of one kind (kinds.py) whose dates fall in the same month are one group, a site counted once. Three or more
sites make it a campaign. Sites with seller signs go to ``not_to_copy`` with why, and never into a group.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date

from marcus import text
from marcus.kinds import kind
from marcus.sites import Client, Sites, generic
from marcus.store import Count, Link, Proof

CAMPAIGN = 3
THEMES = 3
UNDATED = "undated"
COPY = {
    "news": "Give local reporters a true story of your own: a fact, a figure or an event they can check.",
    "directory": "Ask for your own entry, with the same name, address and phone as everywhere else.",
    "sponsorship": "Support a local cause you would support anyway; the page says so and marks the link as sponsored.",
    "guest": "Offer one site a text only you can write, under your name; never the same text to many sites.",
    "resource": "Offer the page's keeper the one page of yours that helps his readers.",
}


@dataclass(frozen=True)
class Dating:
    basis: str                         # between | page_says | before
    earliest: date | None
    latest: date
    note: str

    @property
    def month(self) -> str:
        """The month the link came, only when both ends lie in it."""
        if self.earliest is None or (self.earliest.year, self.earliest.month) != (self.latest.year, self.latest.month):
            return UNDATED
        return f"{self.latest:%Y-%m}"


@dataclass(frozen=True)
class Play:
    competitor: str
    kind: str
    month: str                         # "2026-03" or "undated"
    sites: tuple[str, ...]
    campaign: bool
    themes: tuple[str, ...]            # words that several of the pages share
    how_to_copy: str | None            # None when we do not know what kind of link it is
    links: tuple[tuple[str, Dating, Proof], ...]


@dataclass(frozen=True)
class Playbook:
    competitor: str
    seen: Count
    plays: tuple[Play, ...]
    not_to_copy: tuple[tuple[str, tuple[str, ...]], ...]
    without_page: tuple[str, ...]      # sites known only from records that name no target page


def dating(sites: Sites, link: Link) -> Dating:
    without = None
    for b in sites.store.batches:
        read = b.pages_read.get(link.page.key)
        if read is not None and read < link.first_seen and any(
                s.proof.source == b.source and s.proof.seen_on == link.first_seen for s in link.sightings):
            without = max(read, without or read)
    says = {s.page_says for s in link.sightings if s.page_says is not None}
    note = ""
    if len(says) == 1:
        d = next(iter(says))
        if text.OLDEST_DAY <= d <= link.first_seen and (without is None or d > without):
            return Dating("page_says", d, d, f"the page dates itself {d.isoformat()}")
        note = f"; the page dates itself {d.isoformat()}, which does not fit what we saw, so it is not used"
    elif says:
        note = "; the page has given itself different dates, so none is used"
    if without is not None:
        return Dating("between", without, link.first_seen,
                      f"not there on {without.isoformat()}, there on {link.first_seen.isoformat()}{note}")
    return Dating("before", None, link.first_seen,
                  f"already there at our first look on {link.first_seen.isoformat()}{note}")


def read(sites: Sites, client: Client, competitor: str) -> Playbook:
    name = text.domain_of(competitor)
    if name is None or name == client.domain:
        raise ValueError("a playbook is about one competitor's domain")
    groups: dict[tuple[str, str], list[tuple[Link, Dating]]] = {}
    refused, without_page = [], []
    for domain, r in sites.store.referrers(name).items():
        if signs := sites.seller_signs(domain):
            refused.append((domain, signs))
        elif not r.links:
            without_page.append(domain)
        else:
            for x in r.links:
                d = dating(sites, x)
                groups.setdefault((d.month, kind(x).name), []).append((x, d))
    plays = [_play(name, k, m, got) for (m, k), got in groups.items()]
    plays.sort(key=lambda p: (p.month == UNDATED, not p.campaign, -len(p.sites), p.month, p.kind))
    return Playbook(name, sites.store.count_referrers(name), tuple(plays), tuple(refused), tuple(without_page))


def _play(competitor: str, kind_name: str, month: str, got: list[tuple[Link, Dating]]) -> Play:
    domains = tuple(sorted({x.page.domain for x, _ in got}))
    # a campaign needs a common month: links already there at our first look may lie years apart
    campaign = month != UNDATED and len(domains) >= CAMPAIGN
    return Play(competitor, kind_name, month, domains, campaign, _themes(competitor, got), COPY.get(kind_name),
                tuple((x.page.url, d, x.proof) for x, d in sorted(got, key=lambda g: (g[1].latest, g[0].page.key))))


def _themes(competitor: str, got: list[tuple[Link, Dating]]) -> tuple[str, ...]:
    """Title words that pages of at least two sites share; the competitor's own name and filler words set aside."""
    by_site: dict[str, set[str]] = {}
    own = set(text.words(competitor))
    for x, _ in got:
        for s in x.sightings:
            if s.title is not None and "reads_as_instruction" not in s.title.flags:
                by_site.setdefault(x.page.domain, set()).update(
                    w for w in text.words(s.title.text) if len(w) > 3 and w not in own and not generic((w,)))
    count = Counter(w for words in by_site.values() for w in words)
    return tuple(w for w, n in sorted(count.items(), key=lambda i: (-i[1], i[0])) if n >= 2)[:THEMES]
