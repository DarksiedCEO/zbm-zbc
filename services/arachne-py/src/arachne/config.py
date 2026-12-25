"""The limits and permissions of one crawl. Stored with it, and named to the evidence ledger at its start."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, fields


@dataclass(frozen=True)
class Config:
    max_requests: int = 20_000             # everything that is sent: pages, robots.txt, sitemaps, checks, sub-requests
    max_pages: int = 5_000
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
    tries: int = 3
    render: bool = False
    check_external: bool = False
    check_assets: bool = False
    second_look_pages: int = 200
    own_site_consent: dict | None = None   # {"site", "reference", "recorded_at"}: the client's own site, his consent

    def __post_init__(self):
        for f in fields(self):
            value = getattr(self, f.name)
            if f.type == "int" and (type(value) is not int or value < 1):
                raise ValueError(f"{f.name} must be a whole number above 0")
            if f.type == "bool" and type(value) is not bool:
                raise ValueError(f"{f.name} must be true or false")
        c = self.own_site_consent
        if c is not None and not (isinstance(c, dict) and set(c) == {"site", "reference", "recorded_at"}
                                  and all(isinstance(v, str) for v in c.values())
                                  and re.fullmatch(r"[A-Za-z0-9._:-]{3,128}", c["reference"])
                                  and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", c["recorded_at"])):
            raise ValueError("own_site_consent needs site, reference and recorded_at (UTC)")

    def as_dict(self) -> dict:
        return asdict(self)
