"""The limits and permissions of one crawl. Stored with it, and named to the evidence ledger at its start."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, fields

from arachne.urls import Url, gate_key


PACE_MIN_MS = 100
_WHEN = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"


def _agreement(name: str, given: object, more: set[str]) -> None:
    """Something the owner of a site agreed to: which site, where his word is recorded, and when."""
    if given is None:
        return
    if not isinstance(given, dict) or set(given) != {"site", "reference", "recorded_at"} | more:
        raise ValueError(f"{name} needs {', '.join(sorted({'site', 'reference', 'recorded_at'} | more))}")
    ref, at, site = given["reference"], given["recorded_at"], given["site"]
    if not (isinstance(site, str) and isinstance(ref, str) and re.fullmatch(r"[A-Za-z0-9._:-]{3,128}", ref)
            and isinstance(at, str) and re.fullmatch(_WHEN, at)
            and all(isinstance(given[k], str) and given[k].strip() for k in more - {"delay_ms"})):
        raise ValueError(f"{name}: its particulars or recorded_at (UTC) cannot be read")


def permission(config: Config, seed: Url, hosts: list[str]) -> str | None:
    """Why this site may be crawled at all, or None: then it is not. A site is the client's own, with his consent on
    record, or somebody else's, with a recorded basis: who listed it, and that its terms were read. Every host of the
    crawl has to be that site or part of it. Names in .test are never on the internet (RFC 6761): local test sites."""
    def covers(given: dict | None) -> bool:
        if given is None or gate_key(given["site"]) != seed.gate:
            return False
        return all(h == given["site"] or gate_key(h) == seed.gate or h.endswith("." + seed.gate) for h in hosts)
    if covers(config.own_site_consent):
        return "OWN_SITE"
    if covers(config.site_basis):
        return "RECORDED_BASIS"
    return "LOCAL_TEST" if all(h.endswith(".test") for h in (seed.host, *hosts)) else None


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
    render_isolation: str = "crawl"        # "page": a new Chrome process for every page
    render_seconds: int = 45               # for one page, waiting for the host's turn included
    render_data_hosts: tuple[str, ...] = ()    # hosts beside the site that a page's scripts may read data from
    render_script_hosts: tuple[str, ...] = ()  # hosts that scripts may come from without being named, trackers too
    max_foreign_scripts: int = 300         # requests that rendering makes to other hosts, in the whole crawl
    check_external: bool = False
    check_assets: bool = False
    second_look_pages: int = 200
    agreed_pace: dict | None = None        # {"site", "reference", "recorded_at", "delay_ms"}: his own site, his word
    site_basis: dict | None = None         # {"site", "reference", "recorded_at", "listed_by", "terms_read_at"}
    own_site_consent: dict | None = None   # {"site", "reference", "recorded_at"}: the client's own site, his consent

    def __post_init__(self):
        for f in fields(self):
            value = getattr(self, f.name)
            if f.type == "int" and (type(value) is not int or value < 1):
                raise ValueError(f"{f.name} must be a whole number above 0")
            if f.type == "bool" and type(value) is not bool:
                raise ValueError(f"{f.name} must be true or false")
        if self.render_isolation not in ("crawl", "page"):
            raise ValueError("render_isolation is \"crawl\" or \"page\"")
        for key in ("render_data_hosts", "render_script_hosts"):
            names = getattr(self, key)
            if not isinstance(names, (list, tuple)) or len(names) > 50 or not all(
                    isinstance(n, str) and re.fullmatch(r"(?=.{4,253}$)[a-z0-9-]+(\.[a-z0-9-]+)+", n) for n in names):
                raise ValueError(f"{key} must be plain host names in small letters, at most 50")
            object.__setattr__(self, key, tuple(names))
        _agreement("site_basis", self.site_basis, {"listed_by", "terms_read_at"})
        if self.site_basis and not re.fullmatch(_WHEN, self.site_basis["terms_read_at"]):
            raise ValueError("site_basis: terms_read_at must be a UTC time")
        _agreement("own_site_consent", self.own_site_consent, set())
        _agreement("agreed_pace", self.agreed_pace, {"delay_ms"})
        delay = (self.agreed_pace or {"delay_ms": PACE_MIN_MS})["delay_ms"]
        if type(delay) is not int or not PACE_MIN_MS <= delay <= 60_000:
            raise ValueError(f"agreed_pace: delay_ms must be from {PACE_MIN_MS} to 60000")

    def as_dict(self) -> dict:
        return asdict(self)
