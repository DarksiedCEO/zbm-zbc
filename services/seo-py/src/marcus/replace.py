"""
Dead links and closed businesses on other people's pages for which the client has a fitting page.

Dead: the target answered 404 or 410, or its name did not resolve, on two different days, and never answered well since.
One failed look, a timeout, a refusal or a server error is not dead. Closed: two sites that are not the client's, a
competitor's or a seller's list the business, by the same name and website, as permanently closed, and none of them has
listed it open since; "temporarily closed" is not closed, and an entry whose status nobody read says neither.

Fit: the words of the link itself (its anchor and the address it points to) must hold a service the client confirmed,
and a page of his that we read must speak of that service. What the page around the link is about is not enough: a page
of plumbing links with a dead link on water softeners says nothing for a client who does not sell them. Words that
neither the service nor the client's area explains are listed: a person looks at them before anything is offered.
A sponsored link is left out: to take its place would be to buy one. A dead link to the client's own site is his to
repair at home; nobody has to be asked, and a directory that calls him closed does not make his pages gone.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

import nap
from marcus import text
from marcus.kinds import kind
from marcus.sites import Client, Sites, generic
from marcus.store import Link, PageText, Proof, TargetCheck

DEAD = frozenset({"not_found", "no_such_host"})
DEAD_DAYS = 2
CLOSED_SITES = 2
_FILE_WORDS = frozenset({"html", "htm", "php", "aspx", "asp", "index", "pages", "category", "post", "blog"})


@dataclass(frozen=True)
class Broken:
    """Why a target counts as gone, with each look or listing that says so."""
    why: str
    proofs: tuple[tuple[str, Proof], ...]


@dataclass(frozen=True)
class Replacement:
    link: Link
    broken: Broken
    service: str
    client_page: text.Address
    unexplained: tuple[str, ...]       # words of the link that neither the service nor the client's area explains


@dataclass(frozen=True)
class NoFit:
    link: Link
    broken: Broken
    why: str


@dataclass(frozen=True)
class Replacements:
    fits: tuple[Replacement, ...]
    no_fit: tuple[NoFit, ...]
    own: tuple[tuple[Link, Broken], ...]


def dead_targets(checks: Iterable[TargetCheck]) -> dict[str, Broken]:
    by: dict[str, list[TargetCheck]] = {}
    for c in checks:
        by.setdefault(c.target.key, []).append(c)
    out = {}
    for key, got in by.items():
        ok = max((c.proof.seen_on for c in got if c.state == "ok"), default=date.min)
        dead = sorted((c for c in got if c.state in DEAD and c.proof.seen_on > ok), key=lambda c: c.proof.seen_on)
        days = sorted({c.proof.seen_on for c in dead})
        if len(days) >= DEAD_DAYS:
            out[key] = Broken(f"leads nowhere: no page there on {days[0].isoformat()} and {days[-1].isoformat()}",
                              tuple((c.target.url, c.proof) for c in dead))
    return out


def _closed_word(status: object) -> bool:
    return isinstance(status, str) and re.fullmatch(r"(?:permanently[ _-]closed|closed[ _-]permanently)",
                                                    status.strip().casefold()) is not None


def _said(listing: dict) -> bool:
    status = listing.get("status")
    return isinstance(status, str) and bool(status.strip())


def closed_businesses(sites: Sites, not_from: frozenset[str]) -> dict[str, Broken]:
    """Website domain -> why it counts as closed. A listing that gives a page on a larger site (a social profile) as
    its website says nothing about that site."""
    said: dict[tuple[str, str], dict[str, tuple[date, bool, PageText]]] = {}
    for t in sites.store.texts():
        if t.page.domain in not_from or sites.seller_signs(t.page.domain):
            continue
        for x in t.listings:
            site = text.address(x.get("website"))
            name = nap.name_key(x.get("name"))
            if site is None or site.path != "/" or not name or site.domain == t.page.domain or not _said(x):
                continue
            by = said.setdefault((site.domain, name), {})
            now = (t.proof.seen_on, _closed_word(x.get("status")), t)
            old = by.get(t.page.domain)
            if old is None or now[0] > old[0] or (now[0] == old[0] and not now[1]):
                by[t.page.domain] = now                      # on one day, "not closed" wins
    out = {}
    for (domain, _), by in said.items():
        closed = [v for v in by.values() if v[1]]
        open_ = max((v[0] for v in by.values() if not v[1]), default=date.min)
        if len(closed) >= CLOSED_SITES and open_ < min(v[0] for v in closed):
            names = " and ".join(sorted(v[2].page.domain for v in closed))
            out[domain] = Broken(f"leads to a business listed as permanently closed by {names}",
                                 tuple((v[2].page.url, v[2].proof) for v in closed))
    return out


def _subject(link: Link) -> list[tuple[str, ...]]:
    path = tuple(w for w in text.words(link.target.path) if w not in _FILE_WORDS)
    return [w for w in (*(text.words(a) for a in link.anchors), path) if w and not generic(w)]


def _own_pages(sites: Sites, client: Client) -> dict[str, text.Address]:
    """Confirmed service -> the client's page that speaks of it, the title counting before the text; a page that was
    not there at a later look is left out."""
    last: dict[str, date] = {}
    for b in sites.store.batches:
        for key, d in b.pages_read.items():
            last[key] = max(d, last.get(key, d))
    pages = [t for t in sites.store.texts() if t.page.domain == client.domain and
             last.get(t.page.key, t.proof.seen_on) <= t.proof.seen_on]
    out = {}
    for service in client.services:
        phrase = text.words(service)
        out[service] = next((t.page for t in pages if text.holds_phrase(text.words(t.title.text), phrase)), None) or \
            next((t.page for t in pages if text.holds_phrase(text.words(t.body.text), phrase)), None)
    return {s: p for s, p in out.items() if p is not None}


def find(sites: Sites, client: Client, competitors: Iterable[str]) -> Replacements:
    rivals = frozenset(text.domain_of(c) or "" for c in competitors)
    dead = dead_targets(sites.store.checks())
    closed = closed_businesses(sites, rivals | {client.domain})
    pages = _own_pages(sites, client)
    fits, no_fit, own = [], [], []
    for x in sorted(sites.store.all_links(), key=lambda x: (x.page.key, x.target.key)):
        broken = dead.get(x.target.key) or (closed.get(x.target.domain) if x.target.domain != client.domain else None)
        if broken is None or x.gone_on is not None or x.page.domain in (x.target.domain, client.domain) or \
                x.page.domain in rivals or all(s.place == "comment" for s in x.latest) or \
                kind(x).name == "sponsorship" or sites.seller_signs(x.page.domain):
            continue
        if x.target.domain == client.domain:
            own.append((x, broken))
            continue
        subject = _subject(x)
        service = next((s for s in sorted(client.services, key=lambda s: -len(text.words(s)))
                        if any(text.holds_phrase(w, text.words(s)) for w in subject)), None)
        if service is None:
            no_fit.append(NoFit(x, broken, "nothing in the link says what the lost page was about" if not subject else
                                "the link's own words name none of your confirmed services"))
        elif service not in pages:
            no_fit.append(NoFit(x, broken, f"you offer {service}, but we have read no page of yours that says so"))
        else:
            fits.append(Replacement(x, broken, service, pages[service], _unexplained(client, service, subject)))
    return Replacements(tuple(fits), tuple(no_fit), tuple(own))


def _unexplained(client: Client, service: str, subject: list[tuple[str, ...]]) -> tuple[str, ...]:
    known = {w for p in (service, client.city, client.state_name, *client.nearby, *client.topics)
             for w in text.words(p)}
    return tuple(sorted({w for words in subject for w in words if w not in known and not generic((w,))}))
