"""
RR-S4 — Business Profile completeness scorer, revenue view (MVP spec v0.1, Revenue Recovery). One job: read one
business's Business-Profile-like listing and say, field by field, what a caller or Google would find missing, empty
or wrong, against the record the owner confirmed. Deterministic, standard library only, no network, no clock, no
randomness; nothing is edited or posted from here. It never contacts the business, so it needs no test consent.

Inputs (a fixed form; anything outside it raises ValueError and no other Exception except MemoryError; see ``score``):
- ``listing``: a dict with exactly the keys of ``LISTING_KEYS``, plus ``services`` optionally. ``None`` is how the
  reader says a field is absent from the profile.
- ``client_record``: a dict with exactly ``main_phone`` and ``hours``, plus ``also_answered_phones`` optionally (other
  numbers the owner confirmed ring the business, such as a call-tracking number).
- ``business_id``: a system id (ASCII letters, digits, ".", "_", "-"; at most 128 characters).

Rules:
- **A field is "missing" only when its value is None, and "empty" only when it is exactly "", [] or 0 (photos)**, or
  an hours object with no keys. Any other value is present. A string that holds only spaces, format characters
  (zero-width, bidi controls ...) or blank fillers is neither present nor missing: it is ``needs_review`` (a person
  checks), never a missing flag. This is the spec's kill bar: no present field is ever flagged missing or empty.
- **The address of a service-area business is not applicable**: ``service_area_only`` true with no address (None,
  "" or blank) is reported under ``not_a_fault`` as ``service_area_no_address``, never as missing.
- **Seasonal hours are not wrong hours**: ``seasonal_hours`` true is reported under ``not_a_fault``; the regular hours
  are still compared with the owner's.
- **Phone**: compared by the shared NAP phone key (``_nap_phone``, copied verbatim from seo-py's ``nap.py``), so
  punctuation, spaces and a leading 1 never make it wrong. A listing phone whose key differs from the main phone and
  from every ``also_answered_phones`` key is ``wrong``. A phone holding any character that is not an ASCII digit,
  ASCII punctuation or the ASCII space after NFKC (a letter, an invisible or format character, a non-ASCII digit,
  any other space) is ``needs_review``, and so is a phone the key cannot read (the inverted default).
- **Hours** are a fixed form: exactly the keys ``mon_fri``, ``sat``, ``sun``, each None (closed) or a list of two
  "HH:MM" strings (00:00-23:59, a close of "24:00" allowed). Listing hours that differ from the owner's in any day
  are ``wrong``.
- Name, category, website, booking link, description, photos, attributes and services are scored for presence only;
  their content is not compared with anything.
- ``findings`` uses the pool's classes: ``gbp_missing_field``, ``gbp_empty_field``, ``gbp_wrong_phone``,
  ``gbp_wrong_hours``, each with ``action`` "report" and ``fields`` = every faulty field (missing, then empty, then
  wrong, each in ``FIELD_ORDER``). A ``needs_review`` field is listed under ``needs_review`` and never in a finding.
- Strings are bounded (``MAX_TEXT``), lists are bounded (``MAX_ITEMS``), lone surrogates are refused, types are
  checked exactly (``type(x) is``: bool is not int; str, dict and list subclasses are refused), and every dict's keys
  are checked to be exact str before any key comparison. The caller's input is
  never mutated: the output is built from new objects only.
"""

from __future__ import annotations

import re
import string
import unicodedata

from agents import _nap_phone

AGENT = "RR-S4"
LISTING_KEYS = frozenset({"name", "primary_category", "phone", "website", "hours", "address", "service_area_only",
                          "photos_count", "booking_link", "description", "attributes", "seasonal_hours"})
OPTIONAL_LISTING_KEYS = frozenset({"services"})
RECORD_KEYS = frozenset({"main_phone", "hours"})
OPTIONAL_RECORD_KEYS = frozenset({"also_answered_phones"})
# The order faulty fields are listed in, inside each group (missing, empty, wrong).
FIELD_ORDER = ("name", "primary_category", "website", "photos_count", "booking_link", "description", "attributes",
               "services", "address", "phone", "hours")
TEXT_FIELDS = ("name", "primary_category", "website", "booking_link", "description")
LIST_FIELDS = ("attributes", "services")
DAYS = ("mon_fri", "sat", "sun")
STATUSES = ("ok", "missing", "empty", "wrong", "needs_review", "not_applicable", "not_read")
CLASSES = ("gbp_empty_field", "gbp_missing_field", "gbp_wrong_hours", "gbp_wrong_phone")

MAX_TEXT = 4096
MAX_ITEMS = 200
MAX_OTHER_PHONES = 10
MAX_PHOTOS = 10 ** 7

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\-]{0,127}", re.ASCII)
_HHMM = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", re.ASCII)
# Letters that render as nothing: Hangul fillers and the braille blank (category Lo / So, so not caught by category).
_BLANK_LETTERS = frozenset({"\u115f", "\u1160", "\u3164", "\uffa0", "\u2800"})
_BLANK_CATEGORIES = frozenset({"Zs", "Zl", "Zp", "Cc", "Cf", "Mn", "Me"})
# The only characters a phone may hold, after NFKC, to be judged at all; anything else goes to a person.
_PHONE_CHARS = frozenset(string.digits + string.punctuation + " ")


def _no_surrogates(text: str, what: str) -> None:
    if any(0xD800 <= ord(c) <= 0xDFFF for c in text):
        raise ValueError(f"{what}: lone surrogate")


def _text(value: object, what: str) -> str:
    """An exact str, bounded, with no lone surrogate."""
    if type(value) is not str:
        raise ValueError(f"{what}: must be a string")
    if len(value) > MAX_TEXT:
        raise ValueError(f"{what}: longer than {MAX_TEXT} characters")
    _no_surrogates(value, what)
    return value


def _blank(text: str) -> bool:
    """True when every character of the text, after NFKC, is whitespace, a format, control or separator character,
    a combining mark, or a blank filler. Visible spacing accents (NFKC turns the acute accent U+00B4 into a space and a combining mark)
    also count as blank: such a value goes to a person (``needs_review``), never to a missing flag."""
    folded = unicodedata.normalize("NFKC", text)
    return all(c.isspace() or c in _BLANK_LETTERS or unicodedata.category(c) in _BLANK_CATEGORIES for c in folded)


def _business_id(value: object) -> str:
    if type(value) is not str or not _ID.fullmatch(value):
        raise ValueError("business_id: must be a system id (ASCII letters, digits, '.', '_', '-'; 1-128 characters)")
    return value


def _hours(value: object, what: str) -> tuple:
    """The fixed hours form as a tuple of (day, None | (open, close)); ValueError otherwise."""
    # key types first: a non-str key could hash like a day and raise inside __eq__ during the set comparison
    if type(value) is not dict or not all(type(k) is str for k in value) or set(value) != set(DAYS):
        raise ValueError(f"{what}: must have exactly the keys {', '.join(DAYS)}")
    out = []
    for day in DAYS:
        span = value[day]
        if span is None:
            out.append((day, None))
            continue
        if type(span) is not list or len(span) != 2 or not all(type(t) is str for t in span):
            raise ValueError(f"{what}.{day}: must be None or a list of two 'HH:MM' strings")
        opens, closes = span
        if not _HHMM.fullmatch(opens) or not (_HHMM.fullmatch(closes) or closes == "24:00"):
            raise ValueError(f"{what}.{day}: times must be 'HH:MM' (00:00-23:59; a close of 24:00 allowed)")
        if opens == closes:
            raise ValueError(f"{what}.{day}: opening and closing times are the same")
        out.append((day, (opens, closes)))
    return tuple(out)


def _record_phone(value: object, what: str) -> str:
    key = _nap_phone.phone_key(_text(value, what))
    if key is None:
        raise ValueError(f"{what}: not a readable North American phone number")
    return key


def _record(record: object) -> tuple[frozenset, tuple]:
    """(phone keys that are right, owner's hours). An unreadable record refuses the whole run: nothing is judged
    against an unknown truth."""
    if type(record) is not dict or not all(type(k) is str for k in record):
        raise ValueError("client_record: must be an object with string keys")
    keys = set(record)
    if not RECORD_KEYS <= keys or keys - RECORD_KEYS - OPTIONAL_RECORD_KEYS:
        raise ValueError(f"client_record: must have exactly {sorted(RECORD_KEYS)} "
                         f"(optionally {sorted(OPTIONAL_RECORD_KEYS)})")
    phones = {_record_phone(record["main_phone"], "client_record.main_phone")}
    if "also_answered_phones" in record:
        others = record["also_answered_phones"]
        if type(others) is not list or len(others) > MAX_OTHER_PHONES:
            raise ValueError(f"client_record.also_answered_phones: must be a list of at most {MAX_OTHER_PHONES}")
        phones |= {_record_phone(p, "client_record.also_answered_phones[]") for p in others}
    return frozenset(phones), _hours(record["hours"], "client_record.hours")


def _status(status: str, reason: str) -> dict:
    return {"status": status, "reason": reason}


def _text_field(value: object, field: str) -> dict:
    if value is None:
        return _status("missing", "the profile has no value")
    text = _text(value, f"listing.{field}")
    if text == "":
        return _status("empty", "the value is an empty string")
    if _blank(text):
        return _status("needs_review", "the value holds only spaces or invisible characters")
    return _status("ok", "present")


def _list_field(value: object, field: str) -> dict:
    if value is None:
        return _status("missing", "the profile has no value")
    if type(value) is not list or len(value) > MAX_ITEMS:
        raise ValueError(f"listing.{field}: must be None or a list of at most {MAX_ITEMS} strings")
    items = [_text(v, f"listing.{field}[]") for v in value]
    if not items:
        return _status("empty", "the list is empty")
    if any(v == "" or _blank(v) for v in items):
        return _status("needs_review", "an entry is blank or holds only invisible characters")
    return _status("ok", "present")


def _photos(value: object) -> dict:
    if value is None:
        return _status("missing", "the profile has no photo count")
    if type(value) is not int or not 0 <= value <= MAX_PHOTOS:
        raise ValueError(f"listing.photos_count: must be None or an int from 0 to {MAX_PHOTOS}")
    return _status("empty", "the profile has no photos") if value == 0 else _status("ok", "present")


def _address(value: object, service_area_only: bool) -> dict:
    if value is None:
        if service_area_only:
            return _status("not_applicable", "a service-area business shows no public address")
        return _status("missing", "the profile has no address and is not a service-area business")
    text = _text(value, "listing.address")
    if service_area_only and (text == "" or _blank(text)):
        return _status("not_applicable", "a service-area business shows no public address")
    if text == "":
        return _status("empty", "the value is an empty string")
    if _blank(text):
        return _status("needs_review", "the value holds only spaces or invisible characters")
    return _status("ok", "present")


def _phone(value: object, right: frozenset) -> dict:
    if value is None:
        return _status("missing", "the profile has no phone")
    text = _text(value, "listing.phone")
    if text == "":
        return _status("empty", "the value is an empty string")
    folded = unicodedata.normalize("NFKC", text)
    if any(c not in _PHONE_CHARS for c in folded):
        return _status("needs_review", "the phone holds a character that is not an ASCII digit, punctuation or space")
    key = _nap_phone.phone_key(text)
    if key is None:
        return _status("needs_review", "the phone cannot be read as a North American number")
    if key not in right:
        return _status("wrong", "the phone is not a number the owner confirmed")
    return _status("ok", "matches the owner's number")


def _listing_hours(value: object, right: tuple) -> dict:
    if value is None:
        return _status("missing", "the profile has no hours")
    if type(value) is dict and not value:
        return _status("empty", "the hours object is empty")
    if _hours(value, "listing.hours") != right:
        return _status("wrong", "the hours differ from the owner's")
    return _status("ok", "match the owner's hours")


def score(listing: object, client_record: object, *, business_id: object) -> dict:
    """Score one Business-Profile-like listing. Returns a new dict (see the module docstring); ValueError on any
    input outside the fixed form. Any other Exception raised while reading the input (a hostile object's __hash__,
    __eq__ or __len__, a RecursionError) is re-raised as ValueError; MemoryError and the BaseExceptions that are not
    Exceptions (KeyboardInterrupt, SystemExit, GeneratorExit) are never caught."""
    try:
        return _score(listing, client_record, business_id)
    except (ValueError, MemoryError):
        raise
    except Exception as exc:
        raise ValueError(f"unreadable input ({type(exc).__name__})") from exc


def _score(listing: object, client_record: object, business_id: object) -> dict:
    bid = _business_id(business_id)
    right_phones, right_hours = _record(client_record)
    if type(listing) is not dict or not all(type(k) is str for k in listing):
        raise ValueError("listing: must be an object with string keys")
    keys = set(listing)
    if not LISTING_KEYS <= keys or keys - LISTING_KEYS - OPTIONAL_LISTING_KEYS:
        raise ValueError(f"listing: must have exactly {sorted(LISTING_KEYS)} (optionally {sorted(OPTIONAL_LISTING_KEYS)})")
    sab, seasonal = listing["service_area_only"], listing["seasonal_hours"]
    if type(sab) is not bool or type(seasonal) is not bool:
        raise ValueError("listing.service_area_only and listing.seasonal_hours must be true or false")

    fields: dict[str, dict] = {}
    for f in FIELD_ORDER:
        if f in TEXT_FIELDS:
            fields[f] = _text_field(listing[f], f)
        elif f in LIST_FIELDS:
            fields[f] = (_list_field(listing[f], f) if f in listing
                         else _status("not_read", "the reader did not capture this field"))
        elif f == "photos_count":
            fields[f] = _photos(listing[f])
        elif f == "address":
            fields[f] = _address(listing[f], sab)
        elif f == "phone":
            fields[f] = _phone(listing[f], right_phones)
        else:
            fields[f] = _listing_hours(listing[f], right_hours)

    def having(status: str) -> list[str]:
        return [f for f in FIELD_ORDER if fields[f]["status"] == status]

    missing, empty, wrong = having("missing"), having("empty"), having("wrong")
    faulty = missing + empty + wrong
    classes = set()
    if missing:
        classes.add("gbp_missing_field")
    if empty:
        classes.add("gbp_empty_field")
    if "phone" in wrong:
        classes.add("gbp_wrong_phone")
    if "hours" in wrong:
        classes.add("gbp_wrong_hours")
    findings = [{"agent": AGENT, "class": c, "action": "report", "fields": list(faulty)} for c in sorted(classes)]
    not_a_fault = []
    if sab and fields["address"]["status"] == "not_applicable":
        not_a_fault.append("service_area_no_address")
    if seasonal:
        not_a_fault.append("seasonal_hours")
    scored = [f for f in FIELD_ORDER if fields[f]["status"] not in ("not_applicable", "not_read")]
    return {
        "agent": AGENT,
        "business_id": bid,
        "fields": fields,
        "findings": findings,
        "needs_review": [{"field": f, "reason": fields[f]["reason"]} for f in having("needs_review")],
        "not_a_fault": not_a_fault,
        "completeness": {"complete": len(having("ok")), "scored": len(scored)},
    }
