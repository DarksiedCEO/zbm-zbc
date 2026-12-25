"""Our own rules at Compliance have a last day. When one is over, every client reads "refused" and did nothing for it.

The read of a client's activation names such rules (``rules_over``), and those that end within two weeks
(``rules_soon_over``). They are the same for every client, so Andre hears of each once, for all orders together: a
record of the desk, not of an order (``our_rules``). A rule that was in force again and is over once more is told again.

A field that is missing, or an entry that cannot be read, counts as nothing: then a refusal is told as before."""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from book import Book
    from journal import Journal

IS_OVER, ENDS_SOON = "OUR_RULE_IS_OVER", "OUR_RULE_ENDS_SOON"
MOST = 20
_RULE = re.compile(r"[A-Z]{2,5}(-[A-Z0-9]{1,12}){1,5}\Z")


def read(answer: dict) -> tuple[list[str], list[list[str]]]:
    over, soon = answer.get("rules_over"), answer.get("rules_soon_over")
    ids = sorted({r for r in over if _is_rule(r)}) if isinstance(over, list) else []
    ends = [[r["id"], r["over_from"]] for r in soon if _ends(r)] if isinstance(soon, list) else []
    return ids[:MOST], ends[:MOST]


def note(journal: Journal, book: Book, over: list[str], soon: list[list[str]]) -> None:
    """One record when something about our rules is new, or when one that was over is in force again."""
    with journal.lock:
        news = [r for r in soon if tuple(r) not in book.rules_ending]
        if over != book.rules_over or news:
            journal.commit("our_rules", {"over": over, "soon": news})


def which(book: Book, cause: str) -> str | None:
    """The rules of this cause, as Andre reads them. None: there are none now."""
    if cause == IS_OVER:
        return ", ".join(book.rules_over) or None
    if cause == ENDS_SOON:
        return (
            ", ".join(f"{r} (last day {_last_day(d)})" for r, d in book.rules_soon if r not in book.rules_over) or None
        )
    return None


def _last_day(over_from: str) -> str:
    return (date.fromisoformat(over_from) - timedelta(days=1)).isoformat()


def _is_rule(r: Any) -> bool:
    return isinstance(r, str) and _RULE.match(r) is not None


def _ends(r: Any) -> bool:
    if not isinstance(r, dict) or not _is_rule(r.get("id")) or not isinstance(r.get("over_from"), str):
        return False
    try:
        return date.fromisoformat(r["over_from"]).isoformat() == r["over_from"] and r["over_from"] > "2000"
    except ValueError:
        return False
