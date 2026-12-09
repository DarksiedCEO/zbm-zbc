"""Independent privacy scanner for Lane D generated sandbox data (test-only helper).

Flags anything in generated output that looks like real personal data:
  - an email address whose domain is not reserved for documentation (RFC 2606 / RFC 6761: example.com,
    example.net, example.org and their subdomains, or the .example / .test / .invalid / .localhost TLDs);
  - a North American phone number that is not in the fictional 555-0100..555-0199 block;
  - a Luhn-valid 13-19 digit number with a real card-network prefix (Visa, Mastercard, Amex, Discover, JCB);
  - a street address ("<number> <Name> <street suffix>") or a US ZIP code in an address-like field, and any
    non-empty value under an address/name-of-person key.
The scan walks every JSON string, every JSON key and, for non-JSON files, every line of text.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@((?:[A-Za-z0-9\-]+\.)+[A-Za-z0-9\-]{2,})")
_RESERVED_EMAIL_DOMAINS = ("example.com", "example.net", "example.org")
_RESERVED_TLDS = ("example", "test", "invalid", "localhost")
# NANP shapes with separators, or +1 followed by 10 digits; bare digit runs are left to the card check (ids).
_PHONE = re.compile(
    r"(?<![\w])(?:\+?1[\s.\-]?)?\(?([2-9][0-9]{2})\)?[\s.\-]([0-9]{3})[\s.\-]([0-9]{4})(?![\w])"
    r"|(?<![\w])\+1([2-9][0-9]{2})([0-9]{3})([0-9]{4})(?![\w])"
)
_DIGIT_RUN = re.compile(r"(?<![0-9])(?:[0-9][ \-]?){12,18}[0-9](?![0-9])")
_STREET = re.compile(
    r"\b[0-9]{1,6}\s+(?:[NSEW]\.?\s+)?[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){0,3}\s+"
    r"(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Boulevard|Dr|Drive|Ln|Lane|Way|Ct|Court|Pl|Place|Hwy|Highway|Pkwy|"
    r"Parkway|Ter|Terrace|Cir|Circle)\b\.?"
)
_ZIP = re.compile(r"^[0-9]{5}(?:-[0-9]{4})?$")
_ADDRESS_KEYS = re.compile(r"^(address[0-9]?|street|billing_?address|shipping_?address|zip|postal_?code|"
                           r"first_?name|last_?name|full_?name|card_?number|cc_?number|ssn)$", re.I)


@dataclass(frozen=True)
class Hit:
    """One suspicious value: which file, where in it, which rule, and the offending text."""

    file: str
    where: str
    rule: str
    text: str


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _card_prefix(d: str) -> bool:
    if d[0] == "4" and len(d) in (13, 16, 19):
        return True
    if len(d) == 16 and (51 <= int(d[:2]) <= 55 or 2221 <= int(d[:4]) <= 2720):
        return True
    if len(d) == 15 and d[:2] in ("34", "37"):
        return True
    if len(d) in (16, 19) and (d.startswith("6011") or d.startswith("65") or 644 <= int(d[:3]) <= 649):
        return True
    return len(d) in (16, 19) and 3528 <= int(d[:4]) <= 3589


def _email_ok(domain: str) -> bool:
    dom = domain.lower().rstrip(".")
    if any(dom == r or dom.endswith("." + r) for r in _RESERVED_EMAIL_DOMAINS):
        return True
    return dom.rsplit(".", 1)[-1] in _RESERVED_TLDS


def scan_text(text: str, *, file: str = "", where: str = "") -> list[Hit]:
    """Every privacy rule applied to one string."""
    hits: list[Hit] = []
    for m in _EMAIL.finditer(text):
        if not _email_ok(m.group(1)):
            hits.append(Hit(file, where, "email_domain", m.group(0)))
    for m in _PHONE.finditer(text):
        exch, line = (m.group(2), m.group(3)) if m.group(1) else (m.group(5), m.group(6))
        if not (exch == "555" and 100 <= int(line) <= 199):
            hits.append(Hit(file, where, "phone", m.group(0)))
    for m in _DIGIT_RUN.finditer(text):
        d = re.sub(r"[ \-]", "", m.group(0))
        if 13 <= len(d) <= 19 and _card_prefix(d) and _luhn(d):
            hits.append(Hit(file, where, "card", m.group(0)))
    for m in _STREET.finditer(text):
        hits.append(Hit(file, where, "street_address", m.group(0)))
    return hits


def _walk(obj: object, path: str, file: str, hits: list[Hit]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            sub = f"{path}.{k}"
            hits.extend(scan_text(str(k), file=file, where=sub + " (key)"))
            if _ADDRESS_KEYS.match(str(k)) and v not in (None, "", [], {}):
                hits.append(Hit(file, sub, "personal_field_present", repr(v)[:80]))
            _walk(v, sub, file, hits)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _walk(v, f"{path}[{i}]", file, hits)
    elif isinstance(obj, str):
        hits.extend(scan_text(obj, file=file, where=path))
        if re.search(r"(zip|postal)", path.rsplit(".", 1)[-1], re.I) and _ZIP.match(obj):
            hits.append(Hit(file, path, "zip_code", obj))


def scan_tree(root: Path) -> list[Hit]:
    """Scan every file under ``root``: JSON files structurally, anything else line by line."""
    hits: list[Hit] = []
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = str(p.relative_to(root))
        raw = p.read_text(encoding="utf-8")
        try:
            obj = json.loads(raw)
        except ValueError:
            for n, line in enumerate(raw.splitlines(), 1):
                hits.extend(scan_text(line, file=rel, where=f"line {n}"))
            continue
        _walk(obj, "$", rel, hits)
    return hits
