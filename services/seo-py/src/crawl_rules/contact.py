"""Rules on how a customer reaches the business: tap-to-call, forms, name, address and phone."""

from __future__ import annotations

import re
from collections import Counter
from urllib.parse import urlsplit

import nap
from crawl_rules.site import AROUND, GONE, Desk, Page, Site, fold, grouped, words_of
from crawl_rules.types import Record

SHOWN = re.compile(r"(?<![\d+])(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}(?!\d)")
VANITY = re.compile(r"(?<!\w)(?:1[ .-]?)?\(?\d{3}\)?[ .-]?[A-Za-z0-9][A-Za-z0-9 -]{5,14}")
KEYS = str.maketrans("abcdefghijklmnopqrstuvwxyz", "22233344455566677778889999")
SHORT_CODES = re.compile(r"[2-9]11|988|\d{5,6}")
# Hosts that can never exist (RFC 2606, RFC 6761), and what form templates leave behind.
NO_HOST = re.compile(r"(?:^|\.)(?:invalid|example|localhost|example\.(?:com|net|org))$|^(?:your-?(?:domain|site|website)\.)", re.I)
FAX = re.compile(r"\b(?:fax|facsimile|telefax|telefacsimile)\b[^\w]*(?:(?:number|no|us|is|at)\b[^\w]*)*$", re.I)
REACH = re.compile(r"\b(?:call|phone|tel|telephone|contact|visit|reach|text|ring|dial) ?(?:us)?\b|\bour (?:office|shop|store|address)\b", re.I)
ONE_LINE = frozenset("text search url tel email password date month week time datetime-local number".split())
CARD = 2  # blocks before and after that belong to one address card, if they stand in the same place
SENTENCE = 5  # words beside the detail: a sentence says itself whose detail it is
GENERIC = frozenset("a address all and business call contact directions find headquarters here home hours in info is located "
                    "location locations main map now of office offices open our phone reach reserved rights shop showroom store "
                    "the to today us visit we where you".split())


def _digits(text: str) -> str:
    out = re.sub(r"\D", "", text)
    return out[1:] if len(out) == 11 and out[0] == "1" else out


def _numbers_shown(text: str) -> set[str]:
    out = {_digits(m) for m in SHOWN.findall(text)}
    if not out:
        for m in VANITY.findall(text):
            if re.search(r"[A-Za-z]{3}", m):
                full = _digits(m.lower().translate(KEYS))
                out |= {full[:10]} if len(full) >= 10 else set()
    return out


def called_number(href: str) -> str:
    """What a phone dials: without extension or pause, letters as their keys. A leading + stays."""
    text = href.strip().removeprefix("tel:").removeprefix("TEL:").replace("%20", " ")
    text = re.split(r"[;,]|\s*(?:ext|x|p|w)\.?\s*\d", text, maxsplit=1, flags=re.I)[0]
    if re.search(r"\d{3}", text):
        text = text.lower().translate(KEYS)
    return ("+" if text.strip().startswith("+") else "") + re.sub(r"\D", "", text)


def tel_fault(href: str, label: str, own: set[str]) -> str:
    """Why a tap-to-call link cannot do what it shows, or nothing."""
    called = called_number(href)
    bare = called.lstrip("+")
    if not bare:
        return "The link holds no number, so a tap does nothing."
    if SHORT_CODES.fullmatch(bare):
        return ""
    shown = _numbers_shown(label)
    abroad = called.startswith("+") and not called.startswith("+1") or bare.startswith("011")
    if abroad:
        return "The number is too short to call." if len(bare) < 8 else ""
    if len(_digits(bare)) != 10:
        return f"The number has {len(_digits(bare))} digits; a full one has 10."
    if shown and _digits(bare) not in shown and not ({_digits(bare)} | shown <= own):
        return "The link calls another number than the one it shows."
    return ""


def tel_dead(site: Site, desk: Desk) -> None:
    site.unread(desk)
    own = {k for n in site.client.phones if (k := nap.phone_key(n))}
    found = []
    for p in site.pages:
        for tel in p.x["tel"]:
            desk.saw(f"{p.url} {tel['href']}")
            if wrong := tel_fault(tel["href"], tel["text"], own):
                found.append(((tel["href"], fold(tel["text"]), wrong), (p.url, tel["text"])))
    for (href, _, wrong), hits in grouped(found).items():
        url, label = hits[0]
        desk.find(url, wrong, [f"shown: {label or '(no words)'}", f"link: {href}"], [u for u, _ in hits])


STOPS = re.compile(r"\s*return\s+false\s*;?\s*")


def _cannot_be_sent(form: Record) -> bool:
    """HTML Standard, implicit submission: without a working submit button the Enter key sends a form only when it has a
    single text field, and never out of a text area. A submit button that is switched off stops the Enter key as well."""
    buttons, off = form.get("submit_buttons"), form.get("submit_buttons_disabled") or 0
    if buttons is None or buttons > off or not form["fields"]:
        return False
    return off > 0 or sum(f["type"] in ONE_LINE for f in form["fields"]) != 1


def form_dead(site: Site, desk: Desk) -> None:
    site.unread(desk)
    found = []
    for p in site.pages:
        for f in p.x["forms"]:
            action, item, check = f["action"] or "", f"{p.url} {f['action']}", f["check"]
            host = urlsplit(action).hostname if f["action_kind"] == "http" else None
            r = site.at.get(action) if f["action_kind"] == "http" else None
            if host and NO_HOST.search(host):
                wrong = f"The form sends to {host}, an address that cannot exist."
            elif check.get("status") in GONE:
                wrong = f"The form sends to an address that is gone (it answers {check['status']})."
            elif f["action_kind"] == "javascript" and p.x["scripts"] == 0:
                wrong = "The form has no address, and the page has no script that could send it."
            elif p.x["scripts"] == 0 and STOPS.fullmatch(f.get("onsubmit") or ""):
                wrong = "The page itself stops the form when someone sends it, and has no script that could send it instead."
            elif p.x["scripts"] == 0 and _cannot_be_sent(f):
                wrong = "The form has no button that sends it, and the page has no script that could."
            elif check.get("state") == "CHECKED" and check.get("status", 999) < 400:
                desk.saw(item)
                continue
            else:
                seen = f" (a plain visit to its address answers {r['status']})" if r is not None and r["status"] in GONE else ""
                desk.skip(p.url, "a script may send the form" if f["action_kind"] == "javascript"
                          else f"only sending the form would tell{seen}")
                continue
            desk.saw(item)
            found.append(((action, wrong), p.url))
    for (action, wrong), urls in grouped(found).items():
        desk.find(urls[0], wrong, [f"form address: {action or '(none)'}"], urls)


# --- name, address, phone ---------------------------------------------------------------------------------------------

def _street(value: str) -> tuple[tuple[str, str | None], str]:
    """The street part of an address written in one line, and its postal code."""
    parts = [x.strip() for x in value.split(",")]
    street = parts[0]
    if len(parts) > 2 and re.match(r"(?:suite|ste|unit|apt|#|floor|fl|bldg)\b|#", parts[1], re.I):
        street = f"{parts[0]}, {parts[1]}"
    code = re.findall(r"\b(\d{5})(?:-\d{4})?\b", ", ".join(parts[1:]))
    return nap.street_key(street), code[-1] if code else ""


class _Own:
    def __init__(self, site: Site) -> None:
        c = site.client
        self.phones = {k for n in c.phones if (k := nap.phone_key(n))}
        self.names = {k for n in c.names if (k := nap.name_key(n))}
        self.places = [(nap.street_key(p.street), re.sub(r"\D", "", p.postcode)[:5]) for p in c.places if p.street.strip()]

    def has_name(self, text: str) -> bool:
        key = f" {nap.name_key(text)} "
        return any(f" {n} " in key for n in self.names)

    def place(self, value: str) -> str:
        """``own``, ``other``, or ``unsure`` when only the spelling may differ."""
        street, code = _street(value)
        if not re.match(r"\d", street[0]):
            return "unsure"
        best = "other"
        for own, own_code in self.places:
            if own[0] == street[0] and (own[1] == street[1] or None in (own[1], street[1])):
                if code and own_code and code != own_code:
                    return "other"
                return "own"
            if nap.same_number_other_words(own, street) or nap.loose(own[0]) == nap.loose(street[0]):
                best = "unsure"
        return best


def _is_fax(p: Page, value: str) -> bool:
    """Whether every place that shows the number calls it a fax. The client gives no fax number to compare it with."""
    blocks, told = p.x["blocks"], []
    for i, b in enumerate(blocks):
        at = b["text"].find(value)
        if at >= 0:
            told.append(bool(FAX.search(b["text"][:at] or (blocks[i - 1]["text"] if i else ""))))
    return bool(told) and all(told)


def _is_about_us(p: Page, value: str, own: _Own) -> bool:
    """Whether the page gives a detail as the business's own: in header or footer, or in one card with its name, its number
    or an invitation. A supplier's number in an article is not that."""
    blocks = p.x["blocks"]
    needle = fold(value)
    for i, b in enumerate(blocks):
        if needle not in fold(b["text"]):
            continue
        if b["place"] in AROUND:
            return True
        around = [b] if len(words_of(b["text"])) - len(words_of(value)) >= SENTENCE else blocks[max(0, i - CARD):i + CARD + 1]
        card = " | ".join(x["text"] for x in around if x["place"] == b["place"])
        if own.has_name(card) or REACH.search(card) or {_digits(m) for m in SHOWN.findall(card)} & own.phones:
            return True
    return False


def _own_name_at(p: Page, own: _Own) -> set[str]:
    """The parts of the page where the own name stands beside an address."""
    return {n["place"] for n in p.x["nap"]["names"] if n["source"] == "beside_address" and own.has_name(n["value"])}


def nap_mismatch(site: Site, desk: Desk) -> None:
    own = _Own(site)
    if not (own.phones or own.places or own.names):
        for p in site.pages:
            desk.skip(p.url, "the business's own name, address and phone were not given")
        return
    site.unread(desk)
    named = Counter(place for p in site.pages for place in _own_name_at(p, own))
    template = {place for place, n in named.items() if n > 4 and 2 * n >= len(site.pages)}
    towns = {w for c in site.client.places for w in words_of(f"{c.city} {c.street}")}
    found = []
    for p in site.pages:
        desk.saw(p.url)
        details = p.x["nap"]
        wrong = []
        if own.phones:
            for n in details["phones"]:
                key = nap.phone_key(n["value"])
                if n["source"] == "text" and key and key not in own.phones and not _is_fax(p, n["value"]):
                    wrong.append(("phone", key, n["value"]))
        else:
            desk.skip(p.url, "the business's own phone was not given")
        at_home = not own.places
        if own.places:
            for a in details["addresses"]:
                match own.place(a["value"]):
                    case "own":
                        at_home = True
                    case "other":
                        wrong.append(("address", " ".join(_street(a["value"])[0][0].split()), a["value"]))
                    case _:
                        desk.skip(p.url, "an address may be the business's own, written another way")
        else:
            desk.skip(p.url, "the business's own address was not given")
        if own.names and own.places and at_home:
            for n in details["names"]:
                words = set(nap.name_key(n["value"]).split())
                if n["source"] != "beside_address" or own.has_name(n["value"]) or not words - GENERIC - towns:
                    continue
                # like the own name, or where nearly every other page has the own name and this one has not
                if any(words & set(name.split()) - GENERIC for name in own.names) \
                        or n["place"] in template and n["place"] not in _own_name_at(p, own):
                    wrong.append(("name", nap.name_key(n["value"]), n["value"]))
        for what, key, value in wrong:
            if what == "name" or _is_about_us(p, value.split(",")[0] if what == "address" else value, own):
                found.append(((what, key), (p.url, value)))
            else:
                desk.skip(p.url, f"another {what} stands in the text, perhaps of another business")
    given = {"phone": site.client.phones, "name": site.client.names, "address": [p.street for p in site.client.places]}
    for (what, _), hits in grouped(found).items():
        url, value = hits[0]
        desk.find(url, f"The page gives {'an' if what == 'address' else 'a'} {what} that is not among the business's own.",
                  [f"on the page: {value}", f"the business's own: {', '.join(given[what][:3])}"], [u for u, _ in hits])
