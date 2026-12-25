"""
The link store: links as sources saw them. A ``Batch`` is one look of one source (what it read, on which day, what it
found there). The store merges looks and never says more than they do:

- every count is a ``Count``: a number, the sources behind it with their dates, and the fixed statement that it is what
  we have seen. When no source looked, the number is None ("not known"), never 0.
- a link is one source page and one target page (http / https / www. variants are one). ``first_seen`` and ``last_seen``
  are days a source saw it. A date written on a page is only ``page_says``.
- a link is gone only when a source that had seen it read the same page again later and did not find it there; a page
  that was not read again, or could not be read, says nothing.
- a record without a target page (Common Crawl's web graph, a Search Console links export) says that one domain links to
  another and nothing about the anchor or the day it began; it is kept apart as an ``Edge``.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

from marcus import text

PLACES = ("content", "navigation", "header", "footer", "sidebar", "comment", "unknown")
NOT_FOLLOWED = frozenset({"nofollow", "ugc", "sponsored"})
MAX_SIGHTINGS = 2_000_000
SEEN_ONLY = "This is what we have seen, not every link that exists."


@dataclass(frozen=True)
class Proof:
    source: str                        # which source saw it
    dataset: str                       # which crawl, release or export of that source
    seen_on: date
    snapshot_sha256: str | None = None      # the kept page, when the source keeps one
    snapshot_ref: str | None = None


@dataclass(frozen=True)
class Sighting:
    page: text.Address                 # the page the link stands on
    target: text.Address
    proof: Proof
    anchor: text.Clean | None = None         # None: the source does not say
    rel: frozenset[str] | None = None        # None: the source does not say
    place: str = "unknown"
    title: text.Clean | None = None
    page_says: date | None = None      # the date the page gives itself: a claim


@dataclass(frozen=True)
class Edge:
    from_domain: str
    to_domain: str
    proof: Proof
    page: text.Address | None = None        # the linking page, when the source names it but not the target page


@dataclass(frozen=True)
class TargetCheck:
    target: text.Address
    state: str                         # ok | not_found | no_such_host | unclear
    proof: Proof


@dataclass(frozen=True)
class PageText:
    page: text.Address
    title: text.Clean
    body: text.Clean
    proof: Proof
    links_to: frozenset[str]           # registrable domains the page links to
    listings: tuple[dict, ...] = ()    # name / address / phone blocks on the page, as read


@dataclass(frozen=True)
class Batch:
    source: str
    dataset: str
    day: date
    sightings: tuple[Sighting, ...] = ()
    edges: tuple[Edge, ...] = ()
    pages_read: Mapping[str, date] = field(default_factory=dict)      # page key -> the day it was read in full
    domains_read: frozenset[str] = frozenset()                       # linking domains this look covered
    profile_of: str | None = None      # an export about the links to this one domain
    cut_short: bool = False            # the source stopped at a limit of its own: an absence means nothing
    checks: tuple[TargetCheck, ...] = ()
    texts: tuple[PageText, ...] = ()
    refused: Mapping[str, int] = field(default_factory=dict)          # reason -> records not taken


class LinkSource(Protocol):
    """One link source. ``read`` answers one look as a Batch, or None when the source is not connected."""

    name: str

    def read(self, as_of: date) -> Batch | None: ...


@dataclass(frozen=True)
class Count:
    value: int | None
    what: str
    sources: tuple[tuple[str, str, date], ...]      # (source, dataset, day)

    def sentence(self) -> str:
        if self.value is None:
            return f"{self.what}: not known (no source has looked)."
        by = "; ".join(f"{s}, {ds}, {d.isoformat()}" for s, ds, d in self.sources)
        return f"{self.what}: {self.value} seen ({by}). {SEEN_ONLY}"


@dataclass(frozen=True)
class Link:
    page: text.Address
    target: text.Address
    first_seen: date
    last_seen: date
    sightings: tuple[Sighting, ...]    # oldest first
    gone_on: date | None = None

    @property
    def latest(self) -> tuple[Sighting, ...]:
        """The newest look that knows the anchor (a page can hold the same link twice), else the newest look."""
        known = [s for s in self.sightings if s.anchor is not None] or list(self.sightings)
        top = known[-1].proof
        return tuple(s for s in known if (s.proof.source, s.proof.seen_on) == (top.source, top.seen_on))

    @property
    def anchors(self) -> tuple[str, ...]:
        return tuple(sorted({s.anchor.text for s in self.latest if s.anchor is not None}))

    @property
    def followed(self) -> bool | None:
        """Whether any copy of the link on the page is a followed one; None when the source does not say."""
        rels = [s.rel for s in self.latest if s.rel is not None]
        return any(not r & NOT_FOLLOWED for r in rels) if rels else None

    @property
    def proof(self) -> Proof:
        """The newest sighting, one with a kept snapshot first."""
        return max((s.proof for s in self.sightings), key=lambda p: (p.snapshot_sha256 is not None, p.seen_on))


@dataclass(frozen=True)
class Referrer:
    """One domain that links to a target domain, by known links or only by records without a target page."""
    domain: str
    links: tuple[Link, ...]            # live ones
    edges: tuple[Edge, ...]

    @property
    def proofs(self) -> tuple[Proof, ...]:
        return tuple(x.proof for x in self.links) or tuple(e.proof for e in self.edges)


class LinkStore:
    def __init__(self, as_of: date):
        self.as_of = as_of
        self._batches: list[Batch] = []
        self._seen: dict[tuple[str, str], list[Sighting]] = {}
        self._edges: list[Edge] = []
        self._size = 0
        self._links: dict[str, list[Link]] | None = None      # target domain -> links, rebuilt after an add

    def add(self, batch: Batch) -> None:
        days = [batch.day, *batch.pages_read.values(), *(s.proof.seen_on for s in batch.sightings),
                *(e.proof.seen_on for e in batch.edges), *(c.proof.seen_on for c in batch.checks)]
        if max(days) > self.as_of or min(days) < text.OLDEST_DAY:
            raise ValueError("a look is dated after the day it is judged on, or before the web")
        if any((b.source, b.dataset) == (batch.source, batch.dataset) for b in self._batches):
            raise ValueError("this look was already added")
        self._size += len(batch.sightings) + len(batch.edges)
        if self._size > MAX_SIGHTINGS:
            raise ValueError("too many links for one store")
        self._batches.append(batch)
        self._batches.sort(key=lambda b: (b.day, b.source, b.dataset))
        for s in batch.sightings:
            self._seen.setdefault((s.page.key, s.target.key), []).append(s)
        self._edges.extend(batch.edges)
        self._links = None

    @property
    def batches(self) -> tuple[Batch, ...]:
        return tuple(self._batches)

    @property
    def refused(self) -> dict[str, int]:
        total: Counter[str] = Counter()
        for b in self._batches:
            total.update(b.refused)
        return dict(total)

    def _index(self) -> dict[str, list[Link]]:
        if self._links is None:
            read: dict[str, dict[str, date]] = {}             # source -> page -> the last day it was read
            for b in self._batches:
                pages = read.setdefault(b.source, {})
                for key, d in b.pages_read.items():
                    pages[key] = max(d, pages.get(key, d))
            self._links = {}
            for (page_key, _), got in self._seen.items():
                got = sorted(got, key=lambda s: (s.proof.seen_on, s.proof.source))
                last = got[-1].proof.seen_on
                again = [d for src in {s.proof.source for s in got}
                         if (d := read.get(src, {}).get(page_key)) is not None and d > last]
                link = Link(got[-1].page, got[-1].target, got[0].proof.seen_on, last, tuple(got),
                            min(again) if again else None)
                self._links.setdefault(link.target.domain, []).append(link)
        return self._links

    def all_links(self) -> Iterable[Link]:
        return (x for got in self._index().values() for x in got)

    def links_to(self, domain: str, *, live: bool = True) -> tuple[Link, ...]:
        """Links from other domains to ``domain``; its own pages linking to each other are not backlinks."""
        return tuple(x for x in self._index().get(domain, ())
                     if x.page.domain != domain and not (live and x.gone_on is not None))

    def edges(self) -> tuple[Edge, ...]:
        return tuple(self._edges)

    def referrers(self, domain: str) -> dict[str, Referrer]:
        links: dict[str, list[Link]] = {}
        for x in self.links_to(domain):
            links.setdefault(x.page.domain, []).append(x)
        edges: dict[str, list[Edge]] = {}
        for e in self._edges:
            if e.to_domain == domain and e.from_domain != domain:
                edges.setdefault(e.from_domain, []).append(e)
        gone: dict[str, date] = {}                            # the day the last known link of a domain was found gone
        for x in self.links_to(domain, live=False):
            if x.gone_on is not None and x.page.domain not in links:
                gone[x.page.domain] = max(x.gone_on, gone.get(x.page.domain, x.gone_on))
        edges = {d: kept for d, got in edges.items()
                 if (kept := [e for e in got if d not in gone or e.proof.seen_on > gone[d]])}
        return {d: Referrer(d, tuple(links.get(d, ())), tuple(edges.get(d, ()))) for d in sorted(links | edges)}

    def looked_for(self, domain: str) -> tuple[tuple[str, str, date], ...]:
        """The looks that could have seen a link to ``domain``: an export about another domain could not."""
        return tuple((b.source, b.dataset, b.day) for b in self._batches if b.profile_of in (None, domain)
                     and (b.profile_of or b.pages_read or b.domains_read))

    def count_referrers(self, domain: str) -> Count:
        looks = self.looked_for(domain)
        return Count(len(self.referrers(domain)) if looks else None, f"Domains linking to {domain}", looks)

    def count_links(self, domain: str) -> Count:
        """Links with a known page and target only, so only looks that read pages are named as its sources."""
        looks = tuple((b.source, b.dataset, b.day) for b in self._batches if b.pages_read)
        return Count(len(self.links_to(domain)) if looks else None, f"Links to {domain} with a known page", looks)

    def checks(self) -> tuple[TargetCheck, ...]:
        return tuple(c for b in self._batches for c in b.checks)

    def texts(self) -> tuple[PageText, ...]:
        """The newest text of each page."""
        newest: dict[str, PageText] = {}
        for t in sorted((t for b in self._batches for t in b.texts), key=lambda t: t.proof.seen_on):
            newest[t.page.key] = t
        return tuple(newest[k] for k in sorted(newest))
