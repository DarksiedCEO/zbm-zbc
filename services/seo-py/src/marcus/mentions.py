"""
The client named without a link, and his entries in directories.

Mentions. A page holds one of the client's names and no link to his site. A name alone does not say it is him: the
page is ``sure`` only with his phone number or his web address, ``likely`` with a name of two or more words and his
city (not that city in another state), and ``name_only`` otherwise: another business may carry the name.

Listings. A block of name, address and phone on somebody's page is his when the phone or the website is his, or the name
is. It is judged by the service's own citation audit (formatting is never a fault), against the record the owner
confirmed. A block that shares only the name, with another address and another phone, is taken for another business.
A site that lists two or more competitors, and on whose pages we read neither an entry nor the name of the client, is a
missing citation: to be checked by a person, since a page can hold entries we cannot read.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

import citation_audit
import nap
from marcus import text
from marcus.gap import MIN_COMPETITORS, states_named
from marcus.sites import Client, Sites
from marcus.store import PageText, Proof

_PHONE = re.compile(r"(?<!\d)(?:\+?1[\s.\-]{0,3})?\(?\d{3}\)?[\s.\-]{0,3}\d{3}[\s.\-]{0,3}\d{4}(?!\d)")


@dataclass(frozen=True)
class Mention:
    page: text.Address
    name: str
    certainty: str                     # sure | likely | name_only
    why: str
    proof: Proof


@dataclass(frozen=True)
class Citation:
    page: text.Address
    verdict: str                       # citation_audit.VERDICTS
    differences: tuple[str, ...]
    proposed: dict[str, object]        # the owner's own values, for him to approve
    status_said: str | None            # open or closed as the entry itself says it; None: nobody read it
    proof: Proof


@dataclass(frozen=True)
class Citations:
    found: tuple[Citation, ...]
    several: tuple[str, ...]           # sites with more than one entry of his
    missing: tuple[tuple[str, tuple[str, ...], Proof], ...]      # site, competitors listed there, proof
    other_business: int                # entries that share only the name


def _name_line(value: str) -> str:
    return f" {nap.name_key(value)} "


def unlinked(sites: Sites, client: Client, record: dict, competitors: Iterable[str]) -> tuple[Mention, ...]:
    phones = {nap.phone_key(record.get(k)) for k in ("phone", "toll_free")} - {None}
    skip = {client.domain, *(text.domain_of(c) for c in competitors)}
    out = []
    for t in sites.store.texts():
        if t.page.domain in skip or client.domain in t.links_to or sites.seller_signs(t.page.domain):
            continue
        said = f"{t.title.text} | {t.body.text}"
        line = _name_line(said)
        name = next((n for n in client.names if _name_line(n) in line), None)
        if name is not None:
            certainty, why = _certainty(client, t, said, name, phones)
            out.append(Mention(t.page, name, certainty, why, t.proof))
    order = ("sure", "likely", "name_only")
    return tuple(sorted(out, key=lambda m: (order.index(m.certainty), m.page.key)))


def _certainty(client: Client, t: PageText, said: str, name: str, phones: set[str]) -> tuple[str, str]:
    if any(nap.phone_key(m.group(0)) in phones for m in _PHONE.finditer(said)):
        return "sure", "your name and your phone number stand on the page"
    if re.search(rf"(?<![\w.-]){re.escape(client.domain)}(?![\w-]|\.\w)", text.fold(said)):
        return "sure", "your name and your web address stand on the page, without a link"
    words = text.words(said)
    states = states_named(words)
    if len(nap.name_key(name).split()) >= 2 and text.holds_phrase(words, text.words(client.city)) and \
            (not states or client.state_name in states):
        return "likely", f"your name and {client.city} stand on the page"
    return "name_only", "only the name stands on the page; it may be another business"


def _is_his(client: Client, phones: set[str], names: set[str], x: dict) -> str | None:
    site = text.address(x.get("website"))
    if nap.phone_key(x.get("phone")) in phones or (site is not None and site.domain == client.domain):
        return "sure"
    return "name" if nap.name_key(x.get("name")) in names else None


def citations(sites: Sites, client: Client, record: dict, competitors: Iterable[str]) -> Citations:
    """``record`` is the owner's confirmed record in the form ``citation_audit`` reads; one it cannot read refuses."""
    citation_audit.audit({"canonical": record, "listings": []})
    rivals = {d for c in competitors if (d := text.domain_of(c)) is not None}
    phones = {nap.phone_key(record.get(k)) for k in ("phone", "toll_free")} - {None}
    names = {nap.name_key(n) for n in (*client.names, record.get("name"))}
    found, other, listed, his = [], 0, {}, {}
    for t in sites.store.texts():
        if t.page.domain == client.domain or t.page.domain in rivals or sites.seller_signs(t.page.domain):
            continue
        for x in t.listings:
            site = text.address(x.get("website"))
            if site is not None and site.domain in rivals:
                by, _ = listed.setdefault(t.page.domain, (set(), t.proof))
                by.add(site.domain)
            sign = _is_his(client, phones, names, x)
            if sign is None:
                continue
            (v,) = citation_audit.audit({"canonical": record, "listings": [{**x, "citation_id": t.page.url}]})
            if sign == "name" and {"address", "phone"} <= set(v.differences):
                other += 1
                continue
            his[t.page.domain] = his.get(t.page.domain, 0) + 1
            found.append(Citation(t.page, v.verdict, tuple(v.differences), dict(v.proposed),
                                  text.clean(x.get("status")).text or None, t.proof))
    named = {t.page.domain for t in sites.store.texts() if any(
        _name_line(n) in _name_line(f"{t.title.text} | {t.body.text}") for n in client.names)}
    missing = tuple((d, tuple(sorted(by)), proof) for d, (by, proof) in sorted(listed.items())
                    if len(by) >= MIN_COMPETITORS and d not in his and d not in named)
    return Citations(tuple(found), tuple(sorted(d for d, n in his.items() if n > 1)), missing, other)
