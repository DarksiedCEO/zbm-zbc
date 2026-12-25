"""Checks on supplied input: what every adapter in this package shares (docs/adr/0017-amendments, SEO checks).

An adapter turns one strict request body into one finished module's own input, runs that module, and turns its answer
into one plain result. It touches no port, clock or file: what the client's record says, its domains and the day come in
as ``Context``. What could not be judged is counted and makes the result PARTIAL; it never reads as clean."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import Field, StrictStr

from models import RequestOnly

ITEMS_MAX = 400                         # items one check takes where each can bring a finding
FINDINGS_MAX = 2 * ITEMS_MAX            # so that none is dropped, points about something else included
REF = r"^[a-z0-9][a-z0-9_-]{0,63}$"
Ref = Annotated[StrictStr, Field(pattern=REF)]
FIRST_PARTY = ("first_party", "first_party_platform")
RECORD_TO_LISTING = {"name": "name", "street_address": "street", "locality": "city", "region": "state",
                     "postal_code": "zip", "telephone": "phone", "website": "website"}


class CheckInput(RequestOnly):
    """Every check says where its input came from and the day it was observed: this service looked nothing up."""
    source: Literal["owner_export", "platform_export", "manual_lookup"]
    observed_on: Annotated[StrictStr, Field(pattern=r"^20[0-9]{2}-[0-9]{2}-[0-9]{2}$")]


class RecordIncomplete(Exception):
    """The client's own record lacks first-party values this check compares with."""

    def __init__(self, missing: list[str]):
        super().__init__("record incomplete")
        self.missing = missing


class NotTheirDomain(Exception):
    """The input names a site that is not registered to this client."""


@dataclass(frozen=True)
class Context:
    domains: tuple[str, ...]
    record: dict | None                     # the canonical entity view, or None
    today: str

    def facts(self, *fields: str) -> dict[str, str]:
        """The record's own first-party values for ``fields``; an estimate is not a fact to correct others by."""
        held = (self.record or {}).get("fields", {})
        missing = [f for f in fields if f not in held or held[f]["authority"] not in FIRST_PARTY]
        if missing:
            raise RecordIncomplete(missing)
        return {f: held[f]["value"] for f in fields}

    def stale(self, *fields: str) -> list[str]:
        return [f for f in fields if self.record["fields"][f]["freshness"] != "fresh"]


@dataclass(frozen=True)
class Check:
    kind: str
    title: str
    what: str                               # one sentence for the client document
    model: type[CheckInput]
    run: Callable[[dict, Context], dict]
    texts: dict[str, tuple[str, str]]       # finding code -> (title, what to do)


def finding(code: str, ref: str, *, person: bool = False, **detail) -> dict:
    return {"code": code, "ref": ref, "needs_person": person, "detail": detail}


def result(items: int, not_judged: list[dict], findings: list[dict], limits: list[str],
           elsewhere: list[dict] | None = None) -> dict:
    """``not_judged``: findings about items the module could not judge. They count, and the outcome says so.
    ``elsewhere``: open points about something that is not among the items; they too keep the outcome from OK."""
    elsewhere = elsewhere or []
    judged = items - len({f["ref"] for f in not_judged})
    every = not_judged + findings + elsewhere
    return {"outcome": "INSUFFICIENT_EVIDENCE" if judged == 0 else "PARTIAL" if not_judged or elsewhere else "OK",
            "items": items, "judged": judged, "findings": every[:FINDINGS_MAX],
            "findings_dropped": max(0, len(every) - FINDINGS_MAX), "limits": limits}


def distinct(refs: list[str]) -> None:
    if len(set(refs)) != len(refs):
        raise ValueError("an id is used twice")


def listing_fields(rows: list[dict]) -> dict[str, str]:
    """``[{"field", "value"}]`` in the entity record's words, as the local modules' listing keys."""
    distinct([r["field"] for r in rows])
    return {RECORD_TO_LISTING[r["field"]]: r["value"] for r in rows}
