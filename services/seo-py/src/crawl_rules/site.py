"""The records of one crawl made ready for the rules: which pages may be judged for what, and which text is their own."""

from __future__ import annotations

import re
import unicodedata
import zlib
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from functools import cached_property
from typing import Any
from urllib.parse import unquote, urlsplit

from crawl_rules.types import (
    EXAMPLES_MAX, FINDINGS_MAX, PAGES_MAX, RULES, Client, Finding, Looked, NotJudged, Record, State,
)
from primitives.robots import Robots, parse

GONE = (404, 410)
FEW_WORDS = 50
SHORT_NOTICE = 80  # words: a page that only says that something is gone is shorter than this
AROUND = ("navigation", "header", "footer", "sidebar")
QUOTE = 160
MENU_WORDS = 15  # a line that many pages share is a menu or a slogan up to this length, and text beyond it
SAME_TEXT = 0.8  # share of all groups of four words that two pages have in common when one is a copy of the other
SHELF_MAX = 50
STOPPED = "the crawl was stopped before the end"
NOT_WHOLE = "the crawl did not see the whole site"
LACKS = {"NOT_ENDED": STOPPED, "START_PAGE_NOT_READ": "the start page could not be read",
         "PAGES_WITHOUT_ANSWER": "some pages gave no proper answer", "PAGES_NOT_READ_TO_THE_END": "some pages were not read to their end",
         "SITEMAPS_WITHOUT_ANSWER": "a sitemap file gave no proper answer",
         "ADDRESSES_OVER_A_LIMIT": "the site has more addresses than the crawl may follow",
         "PAGES_OF_THE_LAST_CRAWL_NOT_ASKED": "pages known from the crawl before were not asked for"}
# Addresses and first words of pages that do a job for one visitor and are not content.
# A whole step of the address, or with a word that goes with it: /item/walnut-basket and /golf-cart-repair are goods and services.
SERVICE_PATH = re.compile(r"(?:^|/)(?:(?:my|your|shopping|customer|client|member|patient|user|view|order|booking|forgot|reset|lost)[-_]?)*"
                          r"(?:log[-_]?in|sign[-_]?in|log[-_]?out|register|sign[-_]?up|account|cart|basket|checkout|thank[-_]?you|thanks|"
                          r"gracias|confirmation|order[-_]received|search|wishlist|password)"
                          r"(?:[-_](?:page|results?|form|complete|success))?(?:\.\w+)?(?:/|$)", re.I)
SERVICE_QUERY = re.compile(r"(?:^|&)(?:s|q|query|search)=", re.I)
SERVICE_WORDS = re.compile(r"^(?:thank you|thanks|log ?in|sign in|your cart|shopping cart|checkout|search results|gracias|"
                           r"iniciar sesi[oó]n)\b", re.I)
SAYS_GONE = re.compile(r"\bno such page\b|\bnothing (?:is )?here\b|\bpage (?:is |has )?(?:been )?(?:missing|gone|removed|deleted)\b|"
                       r"\btaken down\b|\bno longer (?:sold|offered|made|online)\b|\b(?:isn.t|is not) here\b|"
                       r"\bcould(?:n.t| not) find\b|\bnot found\b|\b404\b|\bdoes(?:n.t| not) exist\b|\bno longer (?:exists?|available|here)\b|"
                       r"\bcan(?:.t|not) (?:be found|find (?:that|this|the) page)\b|\bno (?:se )?(?:encontrad[ao]|encuentra|"
                       r"existe)\b", re.I)


# The same said in the text of a short page: it must speak of a page or the like, not of a thing.
THING = r"(?:page|address|link|article|document|entry|post|url|p[aá]gina|direcci[oó]n)"
TEXT_SAYS_GONE = re.compile(
    rf"\b{THING}\b[^.!?]{{0,60}}\b(?:does(?:n.t| not) exist|not found|(?:could|can)(?:n.t|not| not) be found|"
    rf"no longer (?:exists?|available|here|online)|(?:has|have|was|were) (?:been )?(?:removed|deleted|taken down)|"
    rf"(?:is|has) gone|is missing|(?:isn.t|is not) here|no (?:se )?(?:existe|encuentra|encontr))|"
    rf"\b(?:couldn.t|could not|can.t|cannot) find (?:the|that|this|your|any such) {THING}\b", re.I)


def quote(text: object) -> str:
    """Text of the site as proof: one line, no control signs, cut short."""
    clean = " ".join("".join(c if c.isprintable() else " " for c in str(text)).split())
    return clean if len(clean) <= QUOTE else clean[:QUOTE - 3] + "..."


def fold(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def words_of(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", fold(text))


def _word_groups(texts: list[str]) -> frozenset[int]:
    """Every four words in a row, each as a number: 32 bits are plenty to compare two pages by."""
    out: set[int] = set()
    for text in texts:
        words = words_of(text)
        out.update(zlib.crc32(" ".join(words[i:i + 4]).encode()) for i in range(max(1, len(words) - 3)) if words)
    return frozenset(out)


def _shelves(groups: Iterable[int]) -> list[tuple[int, int, int]]:
    """Places to look for texts that are nearly the same: of 32 bins of hashes each keeps its smallest, two bins make a
    shelf, and texts with four fifths in common meet on some shelf almost surely (Broder's minhash, in one pass)."""
    bins = [2 ** 32] * 32
    for g in groups:
        at = g & 31
        if g >> 5 < bins[at]:
            bins[at] = g >> 5
    return [(i, bins[i], bins[i + 1]) for i in range(0, 32, 2)]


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

    def close(self, gaps: Iterable[str] = (), *, findings_max: int | None = FINDINGS_MAX) -> tuple[list[Finding], list[NotJudged], Looked]:
        for gap in gaps:
            self.skip("", gap)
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
        """Something may be on the page that nobody saw: what its scripts add, or what the crawler did not read."""
        return self.r.get("absence_judgeable") is False or (
            self.r["render"] in ("FAILED", "NOT_RUN") and self.source["scripts"] > 0)

    @property
    def cut(self) -> bool:
        """The page itself was not read whole, scripts or not."""
        return bool(self.source.get("unread") or self.x.get("unread"))

    @property
    def doubt(self) -> str:
        """Why nothing can be called missing here, for a page that is ``scripts_unread``."""
        return "the page could not be read whole" if self.cut else "scripts were not run, and they may fill the page"

    @cached_property
    def main(self) -> list[str]:
        """The texts of the page itself, without headings, menus and footer."""
        return main_texts(self.x)


def main_texts(x: Record) -> list[str]:
    return [b["text"] for b in x["blocks"] if b["place"] not in AROUND and b["kind"] not in ("heading", "button")]


class Site:
    """Everything here is read when a rule asks for it, so that a rule needs only its own fields."""

    def __init__(self, pages: Sequence[Record], links: Sequence[Record], summary: Record, client: Client,
                 robots: Sequence[Record] = ()) -> None:
        self.records, self.links, self.summary, self.client, self.robots = pages, links, summary, client, robots

    @cached_property
    def at(self) -> dict[str, Record]:
        """Address, as written or by its identity, to record."""
        out = {r["key"]: r for r in self.records}
        return out | {r["url"]: r for r in self.records}

    @cached_property
    def gaps(self) -> list[str]:
        """What the crawl did not see, in words; nothing for a complete one. Older records do not say what is missing."""
        if self.summary["complete"]:
            return []
        return list(dict.fromkeys(LACKS.get(m, NOT_WHOLE) for m in self.summary.get("missing") or ["NOT_ENDED"]))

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
            elif r["state"] == "DONE" and 400 <= (r["status"] or 0) < 500 and r["status"] not in GONE:
                desk.skip(r["url"], "the site refused our crawler")
            elif r["state"] == "DONE" and (r["status"] or 0) >= 500:
                desk.skip(r["url"], "the server answered with an error")

    @cached_property
    def rules(self) -> Robots | None:
        """The site's own robots.txt as read; None when the crawl's reading of it was not handed over or not whole."""
        host = urlsplit(self.summary["seed"]).netloc
        mine = [r for r in self.robots if urlsplit(r["url"]).netloc == host]
        if not mine:
            return None
        last = mine[-1]
        if last["state"] == "READ" and not last["text_truncated"]:
            return parse(last["text"])
        return Robots() if last["state"] == "ABSENT" else None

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
            says = next((h for h in p.heads if SAYS_GONE.search(h)), None) or next(
                (t for t in p.main if TEXT_SAYS_GONE.search(t)), None)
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
    def body(self) -> dict[str, list[str]]:
        """Address -> the texts of the page itself. What is left out are menus that carry no landmark: short lines that stand
        on at least half of the pages. A paragraph always counts, however many pages share it."""
        texts = {p.url: [(t, fold(t)) for t in p.main] for p in self.content}
        held = Counter(line for own in texts.values() for line in {f for _, f in own})
        usual = {line for line, n in held.items() if n > 4 and 2 * n >= len(texts) and len(words_of(line)) <= MENU_WORDS}
        return {url: [t for t, f in own if f not in usual] for url, own in texts.items()}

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
        same: dict[frozenset[int], list[str]] = defaultdict(list)
        for url, texts in self.body.items():
            if len(own := _word_groups(texts)) >= FEW_WORDS:
                same[own].append(url)
        for urls in same.values():
            for other in urls[1:]:
                join(urls[0], other)
        shelves: dict[tuple[int, int, int], list[tuple[frozenset[int], str]]] = defaultdict(list)
        for own, urls in same.items():
            met: set[str] = set()
            places = _shelves(own)
            for other, url in (x for shelf in places for x in shelves[shelf]):
                if url not in met and len(own & other) >= SAME_TEXT * len(own | other):
                    join(url, urls[0])
                    break
                met.add(url)
            else:  # the first of its kind; later copies are compared with it alone
                for shelf in places:
                    if len(shelves[shelf]) < SHELF_MAX:
                        shelves[shelf].append((own, urls[0]))
        groups: dict[str, list[Page]] = defaultdict(list)
        for p in self.content:
            groups[root(p.url)].append(p)
        return [g for g in groups.values() if len(g) > 1]


Rule = Callable[[Site, Desk], None]


def by_template(hits: Sequence[Any], total: int) -> list[Sequence[Any]]:
    """The same fault on half of all pages, and on five at least, has one cause: their template."""
    return [hits] if len(hits) >= 5 and 2 * len(hits) >= total else [[h] for h in hits]


def grouped(items: Iterable[tuple[Any, Any]]) -> dict[Any, list[Any]]:
    out: dict[Any, list[Any]] = defaultdict(list)
    for key, value in items:
        out[key].append(value)
    return out
