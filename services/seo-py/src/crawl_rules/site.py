"""The records of one crawl made ready for the rules: which pages may be judged for what, and which text is their own."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from functools import cached_property
from typing import Any
from urllib.parse import unquote, urlsplit

from crawl_rules.types import (
    EXAMPLES_MAX, FINDINGS_MAX, PAGES_MAX, RULES, Client, Finding, Looked, NotJudged, Record, State,
)

GONE = (404, 410)
FEW_WORDS = 50
SHORT_NOTICE = 80  # words: a page that only says that something is gone is shorter than this
AROUND = ("navigation", "header", "footer", "sidebar")
QUOTE = 160
# Addresses and first words of pages that do a job for one visitor and are not content.
SERVICE_PATH = re.compile(r"(?:^|[/_-])(?:log-?in|sign-?in|log-?out|register|sign-?up|(?:my-?)?account|cart|basket|checkout|"
                          r"thank-?you|thanks|gracias|confirmation|order-received|search|wishlist|password)(?:[/_.-]|$)", re.I)
SERVICE_QUERY = re.compile(r"(?:^|&)(?:s|q|query|search)=", re.I)
SERVICE_WORDS = re.compile(r"^(?:thank you|thanks|log ?in|sign in|your cart|shopping cart|checkout|search results|gracias|"
                           r"iniciar sesi[oó]n)\b", re.I)
SAYS_GONE = re.compile(r"\bnot found\b|\b404\b|\bdoes(?:n.t| not) exist\b|\bno longer (?:exists?|available|here)\b|"
                       r"\bcan(?:.t|not) (?:be found|find (?:that|this|the) page)\b|\bno (?:se )?(?:encontrad[ao]|encuentra|"
                       r"existe)\b", re.I)


def quote(text: object) -> str:
    """Text of the site as proof: one line, no control signs, cut short."""
    clean = " ".join("".join(c if c.isprintable() else " " for c in str(text)).split())
    return clean if len(clean) <= QUOTE else clean[:QUOTE - 3] + "..."


def fold(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def words_of(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", fold(text))


class Desk:
    """What one rule looked at, could not judge, and found."""

    def __init__(self, rule: str, *, pages_max: int | None = PAGES_MAX) -> None:
        self.rule, self.pages_max = rule, pages_max
        self.judged: set[str] = set()
        self.left: dict[str, dict[str, None]] = defaultdict(dict)  # reason -> items, in order
        self.findings: list[Finding] = []

    def saw(self, item: str) -> None:
        self.judged.add(item)

    def skip(self, item: str, reason: str) -> None:
        self.left[reason][item] = None

    def find(self, url: str, wrong: str, proof: Iterable[object], pages: Iterable[str] = (), *, do: str = "") -> None:
        others = [p for p in dict.fromkeys(pages) if p != url]
        self.findings.append(Finding(self.rule, url, wrong, tuple(dict.fromkeys(quote(p) for p in proof if p)),
                                     do or RULES[self.rule][1],
                                     tuple(others[:self.pages_max]), len(others) - len(others[:self.pages_max])))

    def close(self, *, complete: bool, findings_max: int | None = FINDINGS_MAX) -> tuple[list[Finding], list[NotJudged], Looked]:
        if not complete:
            self.skip("", "the crawl was stopped before the end")
        rows = [NotJudged(self.rule, why, len(items), tuple(i for i in items if i)[:EXAMPLES_MAX])
                for why, items in self.left.items()]
        left = {i for items in self.left.values() for i in items if i} - self.judged
        if self.findings:
            state = State.FOUND
        elif not rows:
            state = State.NONE_FOUND
        else:
            state = State.PARTLY if self.judged else State.NOT_JUDGED
        listed = self.findings[:findings_max]
        return listed, rows, Looked(self.rule, state, len(self.judged), len(left), len(self.findings),
                                    len(self.findings) - len(listed))


class Page:
    """One page that answered with HTML."""

    def __init__(self, record: Record) -> None:
        self.r = record
        self.url: str = record["url"]
        self.source: Record = record["extract"]
        rendered = record["rendered_extract"] if record["render"] == "NEEDED_OK" else None
        self.x: Record = rendered or self.source  # what a visitor sees, as far as the crawl knows

    @cached_property
    def heads(self) -> list[str]:
        """The first title and the main headings."""
        return [*self.x["titles"][:1], *(h["text"] for h in self.x["headings"] if h["level"] == 1)]

    @cached_property
    def noindex(self) -> bool:
        return any(b.startswith("NOINDEX") for b in self.x["index_blockers"])

    @cached_property
    def service(self) -> bool:
        """Log-in, cart, search or thank-you page."""
        parts = urlsplit(self.url)
        return bool(any(f["password"] for f in self.x["forms"]) or SERVICE_PATH.search(unquote(parts.path))
                    or SERVICE_QUERY.search(parts.query) or any(SERVICE_WORDS.match(h.strip()) for h in self.heads))

    @cached_property
    def scripts_unread(self) -> bool:
        """The page has scripts and nobody knows what they add."""
        return self.r["render"] in ("FAILED", "NOT_RUN") and self.source["scripts"] > 0

    @cached_property
    def main(self) -> list[str]:
        """The texts of the page itself, without headings, menus and footer."""
        return main_texts(self.x)


def main_texts(x: Record) -> list[str]:
    return [b["text"] for b in x["blocks"] if b["place"] not in AROUND and b["kind"] not in ("heading", "button")]


class Site:
    """Everything here is read when a rule asks for it, so that a rule needs only its own fields."""

    def __init__(self, pages: Sequence[Record], links: Sequence[Record], summary: Record, client: Client) -> None:
        self.records, self.links, self.summary, self.client = pages, links, summary, client

    @cached_property
    def at(self) -> dict[str, Record]:
        """Address, as written or by its identity, to record."""
        out = {r["key"]: r for r in self.records}
        return out | {r["url"]: r for r in self.records}

    @cached_property
    def pages(self) -> list[Page]:
        """Pages that answered well, whatever they say."""
        return [Page(r) for r in self.records if r["kind"] == "PAGE" and r["state"] == "DONE" and r["extract"]
                and (r["status"] == 200 or r["outcome"] in ("NOT_MODIFIED", "CARRIED") and r["status"] == 304)]

    def unread(self, desk: Desk) -> None:
        """Pages that every page rule would have looked at. A page that robots.txt forbids is none of them."""
        for r in self.records:
            if r["kind"] != "PAGE":
                continue
            if r["state"] == "FAILED":
                desk.skip(r["url"], "the page did not answer")
            elif r["state"] == "QUEUED":
                desk.skip(r["url"], "the crawl did not reach the page")
            elif r["state"] == "DONE" and (r["status"] or 0) >= 500:
                desk.skip(r["url"], "the server answered with an error")

    def end_of(self, url: str) -> Record | None:
        """The record at the end of the redirects from an address; None when that is not known."""
        seen: set[str] = set()
        record = self.at.get(url)
        while record is not None and record["redirect_to"]:
            if record["key"] in seen:
                return None
            seen.add(record["key"])
            record = self.at.get(record["redirect_to"])
        return record if record is not None and record["state"] == "DONE" else None

    @cached_property
    def linking(self) -> dict[str, list[str]]:
        """Identity of an address -> the pages that link to it."""
        out: dict[str, list[str]] = defaultdict(list)
        for link in self.links:
            out[link["to_key"]].append(link["from"])
        return out

    # --- content --------------------------------------------------------------------------------------------------

    @cached_property
    def notices(self) -> dict[str, str]:
        """Pages that answer well and say that they do not exist, with the words that say so."""
        out = {}
        for p in self.pages:
            if p.service or p.r["depth"] == 0:
                continue
            says = next((h for h in p.heads if SAYS_GONE.search(h)), None)
            short = sum(len(words_of(t)) for t in p.main) < SHORT_NOTICE
            if says and short and not p.x["offers"]:
                out[p.url] = says
            elif p.r["soft_404"] and not self.summary["soft_404_site"]:
                out[p.url] = p.heads[0] if p.heads else ""
        return out

    @cached_property
    def content(self) -> list[Page]:
        """Pages that are content for search engines: no error, no noindex, no canonical to elsewhere, no log-in page."""
        return [p for p in self.pages if not p.x["index_blockers"] and not p.service and p.url not in self.notices]

    @cached_property
    def own(self) -> dict[str, set[tuple[str, ...]]]:
        """Address -> the groups of four words of its main text that few other pages share."""
        groups = {}
        for p in self.content:
            out: set[tuple[str, ...]] = set()
            for text in p.main:
                words = words_of(text)
                out |= {tuple(words[i:i + 4]) for i in range(max(1, len(words) - 3))} if words else set()
            groups[p.url] = out
        held = Counter(g for own in groups.values() for g in own)
        usual = {g for g, n in held.items() if n > max(4, len(groups) / 10)}
        return {url: own - usual for url, own in groups.items()}

    @cached_property
    def alternates(self) -> dict[str, set[str]]:
        return {p.url: {h["href"] for h in p.x["hreflang"]} for p in self.pages}

    @cached_property
    def twins(self) -> list[list[Page]]:
        """Groups of content pages with the same main text."""
        parent = {p.url: p.url for p in self.content}

        def root(url: str) -> str:
            while parent[url] != url:
                parent[url] = parent[parent[url]]
                url = parent[url]
            return url

        def join(a: str, b: str) -> None:
            if b not in self.alternates[a] and a not in self.alternates[b]:
                parent[root(b)] = root(a)
        same: dict[frozenset[tuple[str, ...]], list[str]] = defaultdict(list)
        for url, own in self.own.items():
            if len(own) >= FEW_WORDS:
                same[frozenset(own)].append(url)
        firsts = []
        for urls in same.values():
            firsts.append(urls[0])
            for other in urls[1:]:
                join(urls[0], other)
        holders: dict[tuple[str, ...], list[str]] = defaultdict(list)
        for url in firsts:
            for group in self.own[url]:
                holders[group].append(url)
        shared: Counter[tuple[str, str]] = Counter()
        for urls in holders.values():
            if len(urls) <= 20:
                shared.update((a, b) for i, a in enumerate(urls) for b in urls[i + 1:])
        for (a, b), n in shared.items():
            if n >= 0.7 * len(self.own[a] | self.own[b]):
                join(a, b)
        groups: dict[str, list[Page]] = defaultdict(list)
        for p in self.content:
            groups[root(p.url)].append(p)
        return [g for g in groups.values() if len(g) > 1]


Rule = Callable[[Site, Desk], None]


def grouped(items: Iterable[tuple[Any, Any]]) -> dict[Any, list[Any]]:
    out: dict[Any, list[Any]] = defaultdict(list)
    for key, value in items:
        out[key].append(value)
    return out
