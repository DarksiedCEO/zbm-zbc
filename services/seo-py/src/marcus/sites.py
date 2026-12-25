"""
What we know about the client and about a linking site.

``Client`` holds only what the owner confirmed (domain, names, services, places). ``Sites`` reads the store once and
answers three questions about a site: who links to it, whom it links to, and whether it looks like a link seller.

OUR STANDING MEASURE (0 to 100, or not known). Every other domain we have seen linking to the site adds 1 divided by
the square root of the number of domains that one links to, so a page that links to everybody adds almost nothing.
Links given in return (both sites link to each other) and links from sites with seller signs add nothing. The sum goes
on a logarithmic scale on which a sum of 1,000 is 100. It counts what we have seen, it is no search engine's figure, and
a site nobody has looked at is "not known", never 0.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

import nap
from marcus import text
from marcus.store import Link, LinkStore, Proof

FULL_STANDING = 1_000.0
MANY_TARGETS = 50                      # a site linking to this many domains ...
FEW_REFERRERS = 2                      # ... that at most this many link to
SAME_WORDS_TARGETS = 3                 # the same selling words as anchor for this many different sites
_SELLS = re.compile(
    r"\b(?:buy|purchase|sell|selling|order|cheap)\s+(?:\w+\s+){0,2}(?:back\s?links?|guest posts?)\b"
    r"|\b(?:buy|purchase|sell|selling) links\b"
    r"|\b(?:paid|sponsored) (?:guest )?(?:posts?|articles?|links?) (?:price|prices|pricing|rates?|fees?|cost)\b"
    r"|\bguest posts? (?:price|prices|pricing|rates?|fees?|cost|for sale)\b|\blink insertions?\b|\bdofollow links?\b")
_GENERIC = frozenset("""
click here read more learn this website site web page link visit our the their a an to of for in on at and home homepage
official see go source via www com http https full article story info information details view online
""".split())


@dataclass(frozen=True)
class Client:
    domain: str
    names: tuple[str, ...]             # the business name, and other names the owner uses
    services: tuple[str, ...]          # what the owner confirmed he offers, e.g. "drain cleaning"
    topics: tuple[str, ...]            # wider subject words, e.g. "plumbing"
    city: str
    state: str                         # name or code
    nearby: tuple[str, ...] = ()       # other towns and ZIP codes served

    def __post_init__(self):
        if text.domain_of(self.domain) != self.domain:
            raise ValueError("the client needs a registrable domain in lower case")
        for what in ("names", "services", "topics", "nearby"):
            got = getattr(self, what)
            if not isinstance(got, tuple) or not all(isinstance(x, str) and text.words(x) for x in got):
                raise ValueError(f"{what} must be a tuple of texts with at least one word each")
        if not self.names or not self.services or not text.words(self.city) or not self.state_name:
            raise ValueError("the client needs a name, a confirmed service, a city and a US state")

    @property
    def state_name(self) -> str | None:
        """The state written out. Its code is never searched for: "in", "or" and "me" are words."""
        code = nap.state_key(self.state)
        return next((name for name, c in nap.STATES.items() if c == code), None)


def generic(words: tuple[str, ...]) -> bool:
    return all(w in _GENERIC for w in words)


@dataclass(frozen=True)
class Standing:
    value: int | None
    why: str


class Sites:
    def __init__(self, store: LinkStore):
        self.store = store
        self._out: dict[str, set[str]] = {}
        self._in: dict[str, set[str]] = {}
        self._links: dict[str, list[Link]] = {}
        for x in store.all_links():
            if x.page.domain != x.target.domain and x.gone_on is None:
                self._links.setdefault(x.page.domain, []).append(x)
                self._pair(x.page.domain, x.target.domain)
        for e in store.edges():
            self._pair(e.from_domain, e.to_domain)
        self._titles: dict[str, list[str]] = {}
        for t in store.texts():
            self._titles.setdefault(t.page.domain, []).append(f"{t.title.text} {t.body.text}")
        self._graph = any(b.domains_read and b.edges for b in store.batches)
        self._signs: dict[str, tuple[str, ...]] = {}

    def _pair(self, a: str, b: str) -> None:
        self._out.setdefault(a, set()).add(b)
        self._in.setdefault(b, set()).add(a)

    def links_from(self, domain: str) -> tuple[Link, ...]:
        return tuple(self._links.get(domain, ()))

    def seller_signs(self, domain: str) -> tuple[str, ...]:
        """Why a site looks like a link seller or a link farm, whatever it calls itself; empty when nothing says so."""
        if domain not in self._signs:
            self._signs[domain] = tuple(self._read_signs(domain))
        return self._signs[domain]

    def _read_signs(self, domain: str) -> list[str]:
        links, signs = self.links_from(domain), []
        titles = {s.title.text for x in links for s in x.sightings if s.title is not None}
        spoken = [*titles, *(a for x in links for a in x.anchors), *self._titles.get(domain, ())]
        if any(_SELLS.search(text.fold(t)) for t in spoken):
            signs.append("its own pages offer links or guest texts for money")
        targets, referrers = self._out.get(domain, set()), self._in.get(domain, set())
        if self._graph and len(targets) >= MANY_TARGETS and len(referrers) <= FEW_REFERRERS:
            signs.append(f"it links to {len(targets)} sites, and we have seen {len(referrers)} linking to it")
        same: dict[tuple[str, ...], set[str]] = {}
        for x in links:
            for a in x.anchors:
                w = text.words(a)
                if len(w) >= 2 and not generic(w):
                    same.setdefault(w, set()).add(x.target.domain)
        most = max(same.values(), key=len, default=set())
        if len(most) >= SAME_WORDS_TARGETS:
            signs.append(f"the same anchor words point to {len(most)} different sites")
        return signs

    def standing(self, domain: str) -> Standing:
        looks = self.store.looked_for(domain)
        if not looks or not self._in.get(domain):
            return Standing(None, "Our standing measure: not known (we have seen no site linking to it).")
        given, dropped = 0.0, 0
        for r in self._in[domain]:
            if domain in self._in.get(r, set()) or self.seller_signs(r):
                dropped += 1
            else:
                given += 1 / math.sqrt(len(self._out[r]))
        value = min(100, round(100 * math.log1p(given) / math.log1p(FULL_STANDING)))
        return Standing(value, f"Our standing measure: {value} of 100, from {len(self._in[domain])} sites seen linking "
                               f"to it ({dropped} not counted: link in return or seller signs).")


def newest(proofs: tuple[Proof, ...]) -> Proof:
    return max(proofs, key=lambda p: (p.seen_on, p.snapshot_sha256 is not None, p.source, p.dataset))
