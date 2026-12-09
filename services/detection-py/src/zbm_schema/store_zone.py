"""A store's IANA time zone, for drawing store days (Lane Q tracking check, docs/rr/tracking-leaks.md).

The same rules as Lane M's ``zbm_schema.revenue`` time-zone helpers (branch ``claude/rr-leak-7-20261208``, gremlin
rounds 1 and 2), copied so this lane does not depend on an unmerged branch; on merge the two copies become one
(merge note in docs/rr/tracking-leaks.md). A store's days are drawn in the zone registered for the store
(``Connection.store_timezone``), else UTC (and the coverage note says so); never in the server's local time. A
registered name that is malformed or that this service's tz database cannot resolve turns the check off for that
client (NOT COVERED, with the reason); it never falls back to UTC silently.
"""

from __future__ import annotations

import re
from datetime import timezone, tzinfo
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

# An IANA time zone name ("America/Los_Angeles", "UTC", "Etc/GMT+5"): letters first, then at most two more path
# parts. No ".", so no relative path can reach the tz database loader.
TIMEZONE_PATTERN = r"^[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+){0,2}$"
TIMEZONE_MAX_CHARS = 64
_TIMEZONE_RE = re.compile(TIMEZONE_PATTERN)
DEFAULT_TIMEZONE = "UTC"
# What a connection registration holds in place of a store_timezone that is not a well-formed name (any type, any
# text). It is not well-formed itself, so it never resolves; the name as written is never kept or echoed.
MALFORMED_TIMEZONE = "(malformed)"
# tz-database files that are not IANA zones: "localtime" is the host's /etc/localtime and "posixrules" a host-chosen
# rules file (a store's days would depend on the server); "Factory" is a placeholder; right/ and posix/ are copies.
NOT_STORE_ZONES = frozenset({"localtime", "posixrules", "Factory"})
NOT_STORE_ZONE_PREFIXES = ("right/", "posix/")


def timezone_well_formed(name: object) -> bool:
    """Whether ``name`` has the form of an IANA time zone name (TIMEZONE_PATTERN, at most TIMEZONE_MAX_CHARS)."""
    return isinstance(name, str) and len(name) <= TIMEZONE_MAX_CHARS and _TIMEZONE_RE.fullmatch(name) is not None


@lru_cache(maxsize=1)
def iana_zone_names() -> frozenset[str]:
    """The IANA zone names this service accepts: zoneinfo.available_timezones() less the host files and copies."""
    return frozenset(n for n in available_timezones()
                     if n not in NOT_STORE_ZONES and not n.startswith(NOT_STORE_ZONE_PREFIXES))


@lru_cache(maxsize=256)
def resolve_timezone(name: str) -> tzinfo | None:
    """The tzinfo for an IANA name, or None when it is malformed, not an IANA zone of this service's tz database or
    cannot be loaded (callers refuse it). "UTC" never needs the tz database."""
    if not timezone_well_formed(name):
        return None
    if name == DEFAULT_TIMEZONE:
        return timezone.utc
    if name not in iana_zone_names():
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


def timezone_facts(registered: str | None) -> dict[str, object]:
    """The store's zone for day boundaries: the registered ``store_timezone``, else UTC (said so), and whether it
    resolves here. Never the server's local zone."""
    name = registered or DEFAULT_TIMEZONE
    return {"store_timezone": name, "timezone_source": "registration" if registered else "default_utc",
            "timezone_resolved": resolve_timezone(name) is not None}


__all__ = ["DEFAULT_TIMEZONE", "MALFORMED_TIMEZONE", "TIMEZONE_MAX_CHARS", "TIMEZONE_PATTERN", "resolve_timezone",
           "timezone_facts", "timezone_well_formed"]
