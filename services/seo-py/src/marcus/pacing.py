"""
The pacing rule: how many new referring domains a week are natural for this client, which anchors, and what is refused.

VELOCITY. A domain is new when one source finds it linking at a look and had already looked at the same place without
finding it: the same page read before, the same domain in an earlier web graph, or an earlier full export about the
site. Anything else a later look turns up (a wider crawl, another source, an export cut short) may only be newly read:
it is counted apart and never as growth. The weekly rate is the median over the looks, weighted by their length, so one
old spike does not become the norm. Under four weeks of looks the rate is not known.

RAMP. The first week allows the client's own rate, at least one. Each week may grow by a quarter, up to the higher of
his own rate and the median of his competitors' (two at least must be known), and never above ten a week. When nothing is
known it stays at one a week. The allowance is for ALL new domains of the week, those that came by themselves included.

ANCHORS. The client's name, his address and plain words ("their website") are always natural. A phrase about his trade
is allowed only while such anchors stay under a tenth of the domains we know the anchor of (ten at least), and under
the competitors' median. An anchor that is a service or a trade word with nothing but places and selling words around it
is exact-match, and refused. A trade word the client's record does not hold is not recognised: his topics must name them.

REFUSALS are constants of this file. No parameter, setting, environment variable or client option reaches them: what
is refused is refused for everybody, and a question nobody has answered counts as a no.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, fields
from datetime import date
from types import MappingProxyType

import nap
from marcus import text
from marcus.sites import Client, generic
from marcus.store import Batch, Count, LinkStore

MIN_WEEKS = 4
MIN_RIVALS = 2
GROWTH = 1.25
MOST_A_WEEK = 10
WEEKS = 12
TOPIC_SHARE = 0.10
MIN_KNOWN_ANCHORS = 10
ANCHOR_CLASSES = ("brand", "address", "plain", "topic", "exact", "other", "not known")
_SELLING = frozenset("""
best top cheap cheapest affordable expert experts local professional near me my service services company companies
contractor contractors emergency licensed trusted leading quality hire number one 1 24 7 rated
""".split())

REFUSED = MappingProxyType({
    "bought": "a link given for money or goods, unless it is an open sponsorship marked as one",
    "network": "a link from a network of sites run to give links, or from a site with seller signs",
    "exchange": "a link given in return for a link",
    "spam": "links placed in bulk, by a program, or in comments, forums and profiles",
    "exact_match": "an anchor made of a service or trade word for the search engine's sake",
    "hidden_sponsorship": "a sponsorship the page does not disclose, or whose link is not marked as sponsored",
    "not_answered": "a question about how the link comes about that nobody has answered",
})


@dataclass(frozen=True)
class Velocity:
    domain: str
    per_week: float | None
    why: str
    new: int = 0
    newly_read: int = 0                # turned up at a later look, but the place had not been read before
    source: str | None = None
    since: date | None = None
    until: date | None = None


def _seen_by(batch: Batch, domain: str) -> dict[str, set[str]]:
    """Linking domain -> the pages a look saw link to ``domain`` (empty for a record without a page)."""
    out: dict[str, set[str]] = {}
    for s in batch.sightings:
        if s.target.domain == domain and s.page.domain != domain:
            out.setdefault(s.page.domain, set()).add(s.page.key)
    for e in batch.edges:
        if e.to_domain == domain and e.from_domain != domain:
            out.setdefault(e.from_domain, set())
    return out


def velocity(store: LinkStore, domain: str) -> Velocity:
    by_source: dict[str, list[Batch]] = {}
    for b in store.batches:
        if b.profile_of in (None, domain) and (b.profile_of or b.pages_read or b.domains_read):
            by_source.setdefault(b.source, []).append(b)
    found = [_velocity(domain, name, looks) for name, looks in by_source.items()]
    known = [v for v in found if v.per_week is not None]
    if known:
        return max(known, key=lambda v: ((v.until - v.since).days, v.source))
    return Velocity(domain, None, f"New domains a week for {domain}: not known (no source has looked at it twice, at "
                                  f"least {MIN_WEEKS} weeks apart).")


def _velocity(domain: str, source: str, looks: list[Batch]) -> Velocity:
    known, read, listed = set(_seen_by(looks[0], domain)), set(looks[0].pages_read), set(looks[0].domains_read)
    whole = looks[0].profile_of == domain and not looks[0].cut_short
    rates, new_all, newly_read, last = [], 0, 0, looks[0].day
    waiting = 0                                              # new at looks less than a week after the last one counted
    for b in looks[1:]:
        for d, pages in _seen_by(b, domain).items():
            if d in known:
                continue
            known.add(d)
            if pages & read if pages else (d in listed or whole):
                waiting += 1
            else:
                newly_read += 1
        read |= set(b.pages_read)
        listed |= b.domains_read
        whole = b.profile_of == domain and not b.cut_short
        days = (b.day - last).days
        if days >= 7:
            rates.append((waiting * 7 / days, days))
            new_all, waiting, last = new_all + waiting, 0, b.day
    first = looks[0].day
    if sum(days for _, days in rates) < MIN_WEEKS * 7:
        return Velocity(domain, None, "", new_all, newly_read, source, first, last)
    rate = _median(rates)
    return Velocity(domain, rate, f"New domains a week for {domain}: {rate:.1f} (median), {new_all} new ones seen by "
                                  f"{source} between {first.isoformat()} and {last.isoformat()}; {newly_read} more were "
                                  "read for the first time and are not counted as new.",
                    new_all, newly_read, source, first, last)


def _median(rates: list[tuple[float, int]]) -> float:
    half, run = sum(w for _, w in rates) / 2, 0
    for rate, weight in sorted(rates):
        run += weight
        if run >= half:
            return rate
    raise ValueError("no rates")


def _middle(values: list[float]) -> float:
    return _median([(v, 1) for v in values])                 # of an even number, the lower one


@dataclass(frozen=True)
class Plan:
    weeks: tuple[int, ...]             # new referring domains allowed in week 1, 2, ...
    most: int
    client: Velocity
    rivals: tuple[Velocity, ...]
    why: str


def _rivals(client: Client, competitors: Iterable[str]) -> tuple[str, ...]:
    domains = (text.domain_of(c) for c in competitors)
    return tuple(dict.fromkeys(d for d in domains if d is not None and d != client.domain))


def plan(store: LinkStore, client: Client, competitors: Iterable[str]) -> Plan:
    own = velocity(store, client.domain)
    rivals = tuple(velocity(store, d) for d in _rivals(client, competitors))
    rates = [v.per_week for v in rivals if v.per_week is not None]
    theirs = _middle(rates) if len(rates) >= MIN_RIVALS else None
    if own.per_week is None and theirs is None:
        most, why = 1, "Neither your own pace nor your competitors' is known, so one a week until it is."
    else:
        most = min(MOST_A_WEEK, max(1, math.floor(max(own.per_week or 0, theirs or 0))))
        why = f"At most {most} a week: the higher of your own pace and your competitors' median, never over " \
              f"{MOST_A_WEEK}."
    allowed = float(min(most, max(1, math.floor(own.per_week or 0))))
    weeks = []
    for _ in range(WEEKS):
        weeks.append(min(most, math.floor(allowed)))
        allowed = min(float(most), allowed * GROWTH)
    return Plan(tuple(weeks), most, own, rivals, why)


def left_this_week(p: Plan, week: int, new_already: int) -> int:
    """How many more new domains week ``week`` (from 1) can take; after the plan's last week, its last allowance."""
    if type(week) is not int or week < 1 or type(new_already) is not int or new_already < 0:
        raise ValueError("a week from 1 and a count of new domains from 0")
    return max(0, p.weeks[min(week, len(p.weeks)) - 1] - new_already)


# ---------------------------------------------------------------- anchors
def _stem(word: str) -> str:
    """"plumber", "plumbers" and "plumbing" are one word here; reading two words as one only refuses more."""
    return next((word.removesuffix(end) for end in ("ings", "ing", "ers", "er", "es", "s")
                 if word.endswith(end) and len(word) - len(end) >= 4), word)


def _without(words: tuple[str, ...], phrases: Iterable[str], *, stems: bool = False) -> tuple[tuple[str, ...], bool]:
    """``words`` with every whole phrase of ``phrases`` taken out, and whether one was there."""
    hit, same = False, _stem if stems else str
    for p in sorted((tuple(map(same, text.words(p))) for p in phrases), key=len, reverse=True):
        i = 0
        while p and i <= len(words) - len(p):
            if tuple(map(same, words[i:i + len(p)])) == p:
                words, hit = words[:i] + words[i + len(p):], True
            else:
                i += 1
    return words, hit


def anchor_class(anchor: str | None, client: Client) -> str:
    if anchor is None or "not_text" in (c := text.clean(anchor)).flags or not text.words(c.text):
        return "not known"
    if "reads_as_instruction" in c.flags:
        return "other"
    bare = text.address(c.text) or text.address(f"https://{c.text}")
    if bare is not None and " " not in c.text:
        return "address" if bare.domain == client.domain else "other"
    rest, named = _without(text.words(c.text), client.names)
    rest, sold = _without(rest, client.services, stems=True)
    rest, trade = _without(rest, client.topics, stems=True)
    rest, _ = _without(rest, (client.city, client.state_name, *client.nearby))
    plain = _SELLING | {nap.state_key(client.state)}
    left = tuple(w for w in rest if w not in plain and not generic((w,)))
    if sold or trade:
        return "exact" if not left else "topic"
    if named:
        return "brand" if not left else "other"
    return "plain" if generic(rest) else "other"


@dataclass(frozen=True)
class Mix:
    domains: dict[str, int]            # class -> linking domains, one class for each domain
    seen: Count

    @property
    def known(self) -> int:
        return sum(n for k, n in self.domains.items() if k != "not known")

    def share(self, *classes: str) -> float | None:
        return sum(self.domains.get(k, 0) for k in classes) / self.known if self.known else None


def mix(store: LinkStore, client: Client, domain: str) -> Mix:
    """The anchor mix of ``domain``, read with the client's names and trade words. A site with several links counts
    once, by its most selling anchor. A competitor's own name reads as "other", or as his trade when it holds a trade
    word: his mix can only tighten the client's limit, never raise it."""
    rank = ("exact", "topic", "other", "plain", "address", "brand", "not known")
    count: Counter[str] = Counter()
    for r in store.referrers(domain).values():
        anchors = [a for x in r.links for a in x.anchors]
        got = {anchor_class(a, client) for a in anchors} or {"not known"}
        count[min(got, key=rank.index)] += 1
    return Mix(dict(count), store.count_referrers(domain))


@dataclass(frozen=True)
class AnchorRule:
    allowed: tuple[str, ...]
    topic_left: int                    # how many more anchors about the trade the mix can take now
    why: str


def anchor_rule(store: LinkStore, client: Client, competitors: Iterable[str]) -> AnchorRule:
    own, base = mix(store, client, client.domain), ("brand", "address", "plain")
    if own.known < MIN_KNOWN_ANCHORS:
        return AnchorRule(base, 0, f"We know the anchors of {own.known} linking sites, too few to judge a mix: only your "
                                   "name, your address or plain words.")
    theirs = [m.share("topic", "exact") for d in _rivals(client, competitors)
              if (m := mix(store, client, d)).known >= MIN_KNOWN_ANCHORS]
    most = min([TOPIC_SHARE, *([_middle(theirs)] if len(theirs) >= MIN_RIVALS else [])])
    have = own.domains.get("topic", 0) + own.domains.get("exact", 0)
    left = 0
    while (have + left + 1) / (own.known + left + 1) <= most:
        left += 1
    return AnchorRule(base + (("topic",) if left else ()), left,
                      f"{have} of the {own.known} linking sites whose anchor we know name your trade; at most "
                      f"{most:.0%} should, so {left} more can.")


# ---------------------------------------------------------------- what is always refused
@dataclass(frozen=True)
class Proposal:
    """How a link would come about, as a person answered it. None: nobody has answered."""
    anchor: str
    money_or_goods: bool | None = None
    in_return: bool | None = None               # a link, or anything else, is given back
    site_in_a_network: bool | None = None
    in_bulk_or_by_program: bool | None = None
    comment_forum_or_profile: bool | None = None
    disclosed_on_the_page: bool | None = None         # asked only when money or goods are given
    marked_sponsored: bool | None = None              # rel="sponsored"; asked only when money or goods are given


def refusals(proposal: Proposal, client: Client, seller_signs: tuple[str, ...]) -> tuple[str, ...]:
    """The names in ``REFUSED`` that this proposal meets, in that order; empty when none does. A person still decides
    on every link: an empty answer is no approval."""
    p, hit = proposal, set()
    asked = [f.name for f in fields(p) if f.name not in ("anchor", "disclosed_on_the_page", "marked_sponsored")]
    if p.money_or_goods is True and not (p.disclosed_on_the_page is True and p.marked_sponsored is True):
        hit |= {"bought", "hidden_sponsorship"}
    if any(type(getattr(p, name)) is not bool for name in asked):
        hit.add("not_answered")
    if p.in_return is True:
        hit.add("exchange")
    if p.site_in_a_network is True or seller_signs:
        hit.add("network")
    if p.in_bulk_or_by_program is True or p.comment_forum_or_profile is True:
        hit.add("spam")
    if anchor_class(p.anchor, client) == "exact":
        hit.add("exact_match")
    return tuple(k for k in REFUSED if k in hit)
