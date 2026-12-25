"""What two judges found in one crawl, as the record that is kept, the lines of the client document and the rows of the
annex. Pure.

Nothing is cut silently: a rule gives its exact count, the document shows the first addresses and says how many more the
annex holds. PARTLY and NOT_JUDGED are always said, with the reason. Everything quoted comes from the site: it is
checked for personal data as it came and again as it would be shown, and withheld (and counted) if either looks like
it. Names of people cannot be recognised."""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterable, Iterator
from urllib.parse import unquote

import crawl_rules
import crawl_today
from agents.prompt_guard import personal_data
from crawl_rules import Finding, Result, State

KIND, TITLE = "site-crawl", "The whole website"
WHAT = "Every page our crawler reached, read for faults that keep visitors, buyers or search engines away."
SHOWN = 20                                  # addresses of one rule in the document; the annex has all
FILE_ROWS = 20_000
ADDRESS_MAX, QUOTE_MAX = 2048, 300
WITHHELD = "withheld: looks like personal data"
TOO_LONG = "address longer than 2,048 characters"
COLUMNS = ("rule", "fault", "address", "what is wrong", "seen", "page where it shows")
_FIRST = ("server_error", "robots_unreachable", "robots_blocks_search")
RULES = {name: crawl_today.RULES[name] for name in _FIRST} | crawl_rules.RULES | crawl_today.RULES
# a long number in an address is a shop's own (variant=41234567890, /products/1234567-lamp), not a phone number
_SHOP_NUMBER = re.compile(r"\b(?:variant|products?|items?|id|pid|sku|v|ver)[=/_-]\d{5,20}\b|"
                          r"(?<!\d)(?:19|20)\d\d([/-])[01]?\d\1[0-3]?\d(?!\d)", re.I)      # and a date is a date
_NUMBER_PART = re.compile(r"[\d().+/-]+")
_FORMULA = tuple("=+-@\t\r\n") + ("\uff1d", "\uff0b", "\uff0d", "\uff20")


class Shown:
    """Text of the site made fit to show; it counts what it withheld."""

    def __init__(self) -> None:
        self.withheld = 0

    def _hold(self) -> str:
        self.withheld += 1
        return WITHHELD

    def address(self, url: str) -> str:
        plain = _SHOP_NUMBER.sub(" ", unquote(url))
        if personal_data(plain):
            return self._hold()
        return url if len(url) <= ADDRESS_MAX else TOO_LONG

    def quote(self, text: str) -> str:
        """A quote that arrived cut may end in half an address or number that no longer looks like one: its last
        words are dropped before it is judged, and so is anything around an ``@``."""
        text = " ".join(text.split())
        whole = _drop_cut(text.removesuffix("...")) if text.endswith("...") else text
        short = whole if len(whole) <= QUOTE_MAX else _drop_cut(whole[:QUOTE_MAX])
        if any("@" in x or personal_data(_SHOP_NUMBER.sub(" ", unquote(x))) for x in (text, whole, short)):
            return self._hold()
        return short


def _drop_cut(text: str) -> str:
    """Without the word that was cut, and without the number it may have belonged to."""
    words = text.split(" ")[:-1]
    while words and _NUMBER_PART.fullmatch(words[-1]):
        words.pop()
    return " ".join([*words, "..."])


def _by_rule(results: Iterable[Result]) -> dict[str, list[Finding]]:
    out: dict[str, list[Finding]] = {name: [] for name in RULES}
    for r in results:
        for f in r.findings:
            out[f.rule].append(f)
    return out


def annex(results: Iterable[Result], shown: Shown) -> Iterator[tuple[str, ...]]:
    """One row for every address and, where a fault shows on several pages, for every page."""
    results = list(results)
    for rule, findings in _by_rule(results).items():
        for f in findings:
            head = (rule, RULES[rule][0], shown.address(f.url), shown.quote(f.wrong),
                    " | ".join(shown.quote(p) for p in f.proof))
            for page in f.pages or ("",):
                yield (*head, shown.address(page) if page else "")
            if f.more:
                yield (*head, f"and {f.more} more pages")
    for r in results:
        for n in r.not_judged:
            for url in n.examples or ("",):
                yield (n.rule, "NOT JUDGED", shown.address(url) if url else "", n.reason, f"{n.count} in all", "")


def files(rows: Iterable[tuple[str, ...]]) -> Iterator[tuple[bytes, int]]:
    """The annex as numbered CSV files, one at a time: (content, rows). A cell a spreadsheet would run is defused."""
    text, out, n = io.StringIO(), None, 0
    for row in rows:
        if n == 0:
            text = io.StringIO()
            out = csv.writer(text, lineterminator="\r\n")
            out.writerow(COLUMNS)
        out.writerow(["'" + c if c.startswith(_FORMULA) else c for c in row])
        n += 1
        if n == FILE_ROWS:
            yield text.getvalue().encode("utf-8-sig"), n
            n = 0
    if n:
        yield text.getvalue().encode("utf-8-sig"), n


def record(results: Iterable[Result], crawl: dict, compared: dict | None, annex_files: list[dict],
           withheld: int) -> dict:
    """The part that is kept in the log: bounded by the number of rules, whatever the size of the site."""
    results, shown = list(results), Shown()
    found, rows = _by_rule(results), {x.rule: x for r in results for x in r.looked}
    reasons: dict[str, list] = {name: [] for name in RULES}
    for r in results:
        for n in r.not_judged:
            reasons[n.rule].append([n.reason, n.count])
    rules = [{"rule": name, "state": str(rows[name].state), "judged": rows[name].judged,
              "not_judged": rows[name].not_judged, "found": rows[name].found, "not_listed": rows[name].not_listed,
              "reasons": reasons[name],
              "first": [{"address": shown.address(f.url), "wrong": shown.quote(f.wrong),
                         "seen": [shown.quote(p) for p in f.proof[:3]], "pages": len(f.pages) + f.more}
                        for f in found[name][:SHOWN]]} for name in RULES]
    states = {x["state"] for x in rules}
    open_points = any(x["reasons"] or x["not_judged"] or x["not_listed"] for x in rules)
    outcome = "INSUFFICIENT_EVIDENCE" if states == {State.NOT_JUDGED} else "PARTIAL" if open_points else "OK"
    return {"outcome": outcome, "versions": [r.version for r in results], "crawl": crawl, "compared": compared,
            "rules": rules, "annex": annex_files, "withheld": withheld}


def lines(kept: dict) -> list[tuple[str, str]]:
    """The section of the client document: [(style, text)], ``p`` or ``li``. The caller escapes."""
    crawl, by_state = kept["crawl"], {s: [x for x in kept["rules"] if x["state"] == s] for s in State}
    read = (f"Our crawler got an answer from {crawl['pages_read']} of the {crawl['pages']} pages it knew of, and ended "
            f"on {crawl['day']}.")
    if crawl["refused"]:
        read += f" It was refused at {crawl['refused']} of them. Nothing is known of what they say."
    if n := crawl["closed"]:
        of, them = ("address", "it") if n == 1 else ("addresses", "them")
        read += f" The site's robots.txt keeps our crawler out of {n} {of}. Nothing is known of {them}."
    if crawl["oldest_page"] and crawl["oldest_page"][:10] != crawl["day"]:
        read += f" The oldest page was last received on {crawl['oldest_page'][:10]}."
    if not crawl["complete"]:
        read += " It was stopped before the end, so the rest of the site is not known."
    out = [("p", WHAT), ("p", read)]
    if not crawl["read"]:
        out.append(("p", "Our crawler could not read a single page of the site. Nothing below says that the site is "
                         "sound."))
    out += [("p", _compared(kept["compared"])),
           ("p", "Pages that answer with an error are listed once, as errors. They are not blamed for a missing title "
                 "or description as well, and pages kept out of search need no description.")]
    for x in by_state[State.FOUND]:
        out += _found(x)
    if not by_state[State.FOUND] and crawl["read"]:
        out.append(("p", "No fault was found in what could be judged."))
    clean = by_state[State.NONE_FOUND]
    if clean:
        out.append(("p", "Judged in full, and none found:"))
        out += [("li", f"{RULES[x['rule']][0]}: " + (f"none in {x['judged']}." if x["judged"] else
                                                      "the site has nothing of this kind to check.")) for x in clean]
    if part := by_state[State.PARTLY]:
        out.append(("p", "PARTLY CHECKED. None was found in the part that was judged. This is not a clean result:"))
        out += [("li", f"{RULES[x['rule']][0]}: none in {x['judged']}. Not judged: {_why(x)}.") for x in part]
    if unknown := by_state[State.NOT_JUDGED]:
        out.append(("p", "NOT CHECKED. This is not a clean result:"))
        out += [("li", f"{RULES[x['rule']][0]}: {_why(x)}.") for x in unknown]
    if kept["withheld"]:
        out.append(("p", f"{kept['withheld']} addresses or quotes in the annex look like personal data and are "
                         "withheld."))
    if kept["annex"]:
        what = []
        if by_state[State.FOUND]:
            cut = any(x["not_listed"] for x in kept["rules"])
            what.append("the listed addresses" if cut else "every address with a fault")
        if any(x["reasons"] for x in kept["rules"]):
            what.append("examples of what was not judged")
        out.append(("p", f"Annex: {', and '.join(what)}, as CSV. Check a file by its SHA-256."))
        out += [("li", f"File {a['file']} of {len(kept['annex'])}: {a['rows']} rows, SHA-256 {a['sha256']}")
                for a in kept["annex"]]
    if not crawl["on_ledger"]:
        out.append(("p", "Limit: the evidence ledger does not hold the end of this crawl, so its origin is not "
                         "proved."))
    return out


def _compared(facts: dict | None) -> str:
    if facts is None:
        return ("Names, phone numbers and addresses on the site were not compared: nobody has confirmed that your "
                "business record is complete.")
    told = [f"{'this' if len(v) == 1 else 'these'} {what}: {'; '.join(v)}" for what, v in facts.items() if v]
    return ("Compared with " + ", ".join(told) + ". If a branch, a trading name or a number is missing here, tell us: "
            "it would be reported as wrong.")


def _why(x: dict) -> str:
    return "; ".join(f"{reason} ({count})" for reason, count in x["reasons"]) or "no reason was given"


def _found(x: dict) -> list[tuple[str, str]]:
    title, do = RULES[x["rule"]]
    out = [("p", f"{title}: {x['found']} found. {do}")]
    for f in x["first"]:
        seen = f" Seen: {' | '.join(f['seen'])}." if f["seen"] else ""
        pages = f" It shows on {f['pages']} more {'page' if f['pages'] == 1 else 'pages'}." if f["pages"] else ""
        out.append(("li", f"{f['address']} : {f['wrong']}{seen}{pages}"))
    if (more := x["found"] - len(x["first"]) - x["not_listed"]) > 0:
        out.append(("p", f"And {more} more, all in the annex."))
    if x["not_listed"]:
        out.append(("p", f"{x['not_listed']} more were counted and are not listed anywhere."))
    if x["reasons"]:
        out.append(("p", f"Not judged for this fault: {_why(x)}."))
    return out
