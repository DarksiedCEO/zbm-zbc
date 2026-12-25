"""The limits and permissions of one crawl. Stored with it, and named to the evidence ledger at its start."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, fields


PACE_MIN_MS = 100


def _agreement(name: str, given: object, more: set[str]) -> None:
    """Something the owner of a site agreed to: which site, where his word is recorded, and when."""
    if given is None:
        return
    if not isinstance(given, dict) or set(given) != {"site", "reference", "recorded_at"} | more:
        raise ValueError(f"{name} needs {', '.join(sorted({'site', 'reference', 'recorded_at'} | more))}")
    ref, at, site = given["reference"], given["recorded_at"], given["site"]
    if not (isinstance(site, str) and isinstance(ref, str) and re.fullmatch(r"[A-Za-z0-9._:-]{3,128}", ref)
            and isinstance(at, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", at)):
        raise ValueError(f"{name}: site, reference or recorded_at (UTC) cannot be read")


@dataclass(frozen=True)
class Config:
    max_requests: int = 20_000             # everything that is sent: pages, robots.txt, sitemaps, checks, sub-requests
    max_pages: int = 5_000                 # the ceiling no trap can pass, whatever the rules below make of it
    max_wire_bytes: int = 5 * 1024 ** 3
    max_urls: int = 200_000                # known addresses; more are counted as dropped
    max_seconds: int = 6 * 3600
    max_renders: int = 500
    page_bytes: int = 5 * 1024 ** 2
    sitemap_bytes: int = 52 * 1024 ** 2    # the protocol allows 50 MB
    max_sitemaps: int = 1_000
    max_depth: int = 100
    max_hops: int = 10
    chain_max: int = 50                    # near copies of the page before, in a row
    same_max: int = 200                    # pages with the same words, before links found only there are left alone
    pattern_samples: int = 100             # pages of one address pattern that lead only to more of the same
    tries: int = 3
    render: bool = False
    render_seconds: int = 45               # for one page, waiting for the host's turn included
    check_external: bool = False
    check_assets: bool = False
    second_look_pages: int = 200
    agreed_pace: dict | None = None        # {"site", "reference", "recorded_at", "delay_ms"}: his own site, his word
    own_site_consent: dict | None = None   # {"site", "reference", "recorded_at"}: the client's own site, his consent

    def __post_init__(self):
        for f in fields(self):
            value = getattr(self, f.name)
            if f.type == "int" and (type(value) is not int or value < 1):
                raise ValueError(f"{f.name} must be a whole number above 0")
            if f.type == "bool" and type(value) is not bool:
                raise ValueError(f"{f.name} must be true or false")
        _agreement("own_site_consent", self.own_site_consent, set())
        _agreement("agreed_pace", self.agreed_pace, {"delay_ms"})
        delay = (self.agreed_pace or {"delay_ms": PACE_MIN_MS})["delay_ms"]
        if type(delay) is not int or not PACE_MIN_MS <= delay <= 60_000:
            raise ValueError(f"agreed_pace: delay_ms must be from {PACE_MIN_MS} to 60000")

    def as_dict(self) -> dict:
        return asdict(self)
