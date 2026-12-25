"""
The competitor link gap: domains with a live link to at least two of the client's competitors and none to the client by
any source. Ranked by four parts, each 0 to 1 with its reason:

  relevance  a confirmed service or a topic of the client in the page's title, address or anchor, or only in its text
  standing   our own measure of the linking site (sites.py)
  local      the client's city, a town or ZIP he serves, or his state on the page; the city of the same name in another
             state is not local
  winning    how open this kind of page is to a new entry, more competitors, and how fresh the sighting is

The order is ours: it sorts work, it predicts no ranking and no answer. A part that is not known counts as 0 in the
order and is shown as not known. Sites with seller signs, and sites whose known links to the competitors are all
sponsorships, are not opportunities: they are listed as refused, with why.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import nap
from marcus import text
from marcus.kinds import Kind, kind
from marcus.sites import Client, Sites, newest
from marcus.store import Count, Link, Proof, Referrer

MIN_COMPETITORS = 2
WEIGHTS = {"relevance": 0.4, "standing": 0.2, "local": 0.2, "winning": 0.2}
OPEN = {"directory": 0.8, "resource": 0.6, "sponsorship": 0.0, "news": 0.3, "guest": 0.3, "unclear": 0.3,
        "not known": 0.2}
STALE_DAYS = 180
SPONSORED = "its links to your competitors read as sponsorships, and we buy no links"


@dataclass(frozen=True)
class Part:
    value: float | None
    why: str


@dataclass(frozen=True)
class Opportunity:
    domain: str
    competitors: tuple[str, ...]       # which of them it links to
    kind: Kind
    parts: dict[str, Part]
    score: float
    proofs: tuple[tuple[str, str | None, Proof], ...]        # competitor, linking page (None: not known), proof


@dataclass(frozen=True)
class RefusedSite:
    domain: str
    why: tuple[str, ...]


@dataclass(frozen=True)
class Gap:
    opportunities: tuple[Opportunity, ...]
    refused: tuple[RefusedSite, ...]
    competitors: tuple[Count, ...]
    client: Count                      # when its value is None we cannot say who does not link to the client


def _check_competitors(client: Client, competitors: Iterable[str]) -> tuple[str, ...]:
    names = tuple(dict.fromkeys(text.domain_of(c) or "" for c in competitors))
    if "" in names or client.domain in names or len(names) < MIN_COMPETITORS:
        raise ValueError("a gap needs at least two different competitor domains, none of them the client's")
    return names


def find(sites: Sites, client: Client, competitors: Iterable[str]) -> Gap:
    store, names = sites.store, _check_competitors(client, competitors)
    counts, own = tuple(store.count_referrers(c) for c in names), store.count_referrers(client.domain)
    if own.value is None:
        return Gap((), (), counts, own)
    # every referrer ever seen, a link that has gone since too: such a site knows the client, it is no gap
    linked = store.referrers(client.domain).keys() | {x.page.domain
                                                      for x in store.links_to(client.domain, live=False)}
    found: dict[str, dict[str, Referrer]] = {}
    for c in names:
        for d, r in store.referrers(c).items():
            if d not in linked and d not in names and d != client.domain:
                found.setdefault(d, {})[c] = r
    good, refused = [], []
    for d, by in sorted(found.items()):
        if len(by) < MIN_COMPETITORS:
            continue
        if signs := sites.seller_signs(d):
            refused.append(RefusedSite(d, signs))
        elif {kind(x).name for r in by.values() for x in r.links} == {"sponsorship"}:
            refused.append(RefusedSite(d, (SPONSORED,)))
        else:
            good.append(_judge(sites, client, d, by))
    return Gap(tuple(sorted(good, key=lambda o: (-o.score, o.domain))), tuple(refused), counts, own)


def _judge(sites: Sites, client: Client, domain: str, by: dict[str, Referrer]) -> Opportunity:
    links = tuple(x for r in by.values() for x in r.links)
    kinds = [kind(x) for x in links]
    best = max(kinds, key=lambda k: (OPEN[k.name], k.signs), default=Kind("not known", ()))
    standing = sites.standing(domain)
    parts = {"relevance": relevance(sites, client, links),
             "standing": Part(None if standing.value is None else standing.value / 100, standing.why),
             "local": local(sites, client, links),
             "winning": _winning(sites, best, by)}
    score = round(sum(WEIGHTS[k] * (p.value or 0.0) for k, p in parts.items()), 4)
    proofs = []
    for c, r in sorted(by.items()):
        proof = newest(r.proofs)
        page = next((x.page.url for x in r.links if x.proof == proof), None) or \
            next((e.page.url for e in r.edges if e.page and e.proof == proof), None)
        proofs.append((c, page, proof))
    return Opportunity(domain, tuple(sorted(by)), best, parts, score, tuple(proofs))


def _near(link: Link) -> list[tuple[str, ...]]:
    """What stands closest to the link: titles, the page's address, anchors; each kept apart."""
    return [text.words(s.title.text) for s in link.sightings if s.title is not None] + \
        [text.words(link.page.path)] + [text.words(a) for a in link.anchors]


def _bodies(sites: Sites, links: tuple[Link, ...]) -> list[tuple[str, ...]]:
    pages = {x.page.key for x in links}
    return [text.words(t.body.text) for t in sites.store.texts() if t.page.key in pages]


def relevance(sites: Sites, client: Client, links: tuple[Link, ...]) -> Part:
    if not links:
        return Part(None, "Relevance: not known (we know the site, not the linking page).")
    near = [w for x in links for w in _near(x)]
    for value, phrases, what in ((1.0, client.services, "your service"), (0.7, client.topics, "your trade")):
        if hit := next((p for p in phrases if any(text.holds_phrase(w, text.words(p)) for w in near)), None):
            return Part(value, f"The linking page's title, address or link text names {what}: {hit}.")
    bodies = _bodies(sites, links)
    if hit := next((p for p in client.services + client.topics
                    if any(text.holds_phrase(w, text.words(p)) for w in bodies)), None):
        return Part(0.4, f"The linking page's text names {hit}.")
    return Part(0.0, "Nothing on the linking page that we read names your services or your trade.")


def local(sites: Sites, client: Client, links: tuple[Link, ...]) -> Part:
    if not links:
        return Part(None, "Local fit: not known (we know the site, not the linking page).")
    seen = [w for x in links for w in _near(x)] + _bodies(sites, links)
    states = {s for w in seen for s in states_named(w)}
    here = client.state_name in states
    elsewhere = min(states - {client.state_name}, default=None)
    for place in (client.city, *client.nearby):
        if any(text.holds_phrase(w, text.words(place)) for w in seen):
            if elsewhere and not here:
                return Part(0.0, f"The page names {place}, but in {elsewhere.title()}.")
            return Part(1.0, f"The page names {place}.")
    if here:
        return Part(0.5, f"The page names your state, {client.state_name.title()}.")
    return Part(0.0, "Nothing on the linking page that we read names your area.")


def states_named(words: tuple[str, ...]) -> set[str]:
    """The US states written out in these words; a longer name is read first ("West Virginia" is not "Virginia")."""
    line, found = f" {' '.join(words)} ", set()
    for name in sorted(nap.STATES, key=len, reverse=True):
        if f" {name} " in line:
            found.add(name)
            line = line.replace(f" {name} ", " | ")
    return found


def _winning(sites: Sites, best: Kind, by: dict[str, Referrer]) -> Part:
    last = max(p.seen_on for r in by.values() for p in r.proofs)
    age = (sites.store.as_of - last).days
    value = min(1.0, OPEN[best.name] + 0.1 * (len(by) - MIN_COMPETITORS))
    why = f"Kind of page: {best.name}; it links to {len(by)} of your competitors; last seen {last.isoformat()}"
    if age > STALE_DAYS:
        value /= 2
        why += f", {age} days ago, so it may have changed"
    return Part(round(value, 4), why + ".")
