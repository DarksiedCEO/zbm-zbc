"""Trust boundary of the 2026 code harness (Lane G): what a change may NOT do to the harness's own inputs.

``check --strict-allowlist`` compares three committed files with their BASE versions (``git show <base>:<path>``):

* ``devtools/modern_code_allowlist.json``: any widening is a violation unless approved by an approver named in the
  BASE approvers file: a new entry, a larger count, an entry whose rule/path/line text changed (it is a new key), an
  ``approved_by`` added or changed, and ``release_date_floor`` removed (null) or lowered (that one needs
  ``release_date_floor_approved_by``).
* ``devtools/modern_code_approvers.json``: any approver added since the base is a violation. Approvers therefore
  change only by a commit a human lands on the protected branch over a red check (docs/ci.md).
* ``devtools/release_dates.json``: a date changed or removed since the base is a violation; an added date is
  allowed offline (``release_dates.py verify`` re-fetches added dates in CI, where there is network).

``approved_by`` is ``"<approver id>: <where the approval was given>"``. This binds approvals to a short list a PR
cannot extend; it does NOT prove who typed the string (anyone can write an approver's id): that needs signed
approvals or CODEOWNERS review, proposed in docs/ci.md. Without an approvers file at the base, approvals are
honoured as free text (the pre-Dec-9 behaviour) except in CI mode, where none is honoured (fail closed).
"""

from __future__ import annotations

import json
from collections import Counter

APPROVERS_REL = "devtools/modern_code_approvers.json"
TAG = "HYGIENE M9x-allowlist"


class ApproversError(Exception):
    """The approvers file is malformed: the check fails closed (exit 2)."""


def parse_approvers(text: str, where: str) -> set[str]:
    """Approver ids from ``{"approvers": [{"id": "...", "name": "...", ...}]}``."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ApproversError(f"{where}: {e}") from e
    items = data.get("approvers") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ApproversError(f"{where}: needs an 'approvers' list")
    ids: set[str] = set()
    for i, a in enumerate(items):
        if not (isinstance(a, dict) and isinstance(a.get("id"), str) and a["id"].strip()
                and ":" not in a["id"] and isinstance(a.get("name"), str) and a["name"].strip()):
            raise ApproversError(f"{where}: approver {i} needs a non-empty id (no ':') and a name: {a!r}")
        ids.add(a["id"].strip())
    return ids


def approver_of(approved_by: object) -> str | None:
    """The approver id an ``approved_by`` string names (text before the first ':'), or None."""
    if not isinstance(approved_by, str) or ":" not in approved_by:
        return None
    who = approved_by.split(":", 1)[0].strip()
    return who or None


def is_approved(approved_by: object, approvers: set[str] | None) -> bool:
    """Whether ``approved_by`` counts. ``approvers`` None means no approvers file at the base (legacy: any
    non-empty string counts; CI mode passes an empty set instead, so nothing counts)."""
    if not isinstance(approved_by, str) or not approved_by.strip():
        return False
    if approvers is None:
        return True
    return approver_of(approved_by) in approvers


def honoured(entries: list[dict], approvers: set[str] | None) -> tuple[list[dict], list[str]]:
    """The entries with every ``approved_by`` that does not count removed (an unapproved entry is still recorded
    debt; it just cannot cover a changed line), and one note per removal."""
    out, notes = [], []
    for e in entries:
        by = e.get("approved_by")
        if by and not is_approved(by, approvers):
            e = {k: v for k, v in e.items() if k != "approved_by"}
            notes.append(f"{e['rule']} {e['path']} {e['contains']!r}: approved_by {by!r} does not name an approver "
                         f"of {APPROVERS_REL} at the base; not honoured")
        out.append(e)
    return out, notes


def _entries(data: dict) -> tuple[Counter, dict[tuple[str, str, str], set[str]]]:
    count: Counter = Counter()
    by: dict[tuple[str, str, str], set[str]] = {}
    for e in data.get("allow", []):
        key = (e["rule"], e["path"], e["contains"])
        count[key] += e["count"]
        if e.get("approved_by"):
            by.setdefault(key, set()).add(e["approved_by"])
    return count, by


def allowlist_widening(base: dict | None, head: dict, approvers: set[str] | None, allow_rel: str) -> list[str]:
    """Violations: the allowlist widened since the base without a counting approval. ``base`` None: the base has
    no allowlist (bootstrap): nothing to compare, the caller prints a note."""
    if base is None:
        return []
    out: list[str] = []
    bf, hf = base.get("release_date_floor"), head.get("release_date_floor")
    if bf and (not hf or hf < bf) and not is_approved(head.get("release_date_floor_approved_by"), approvers):
        out.append(f"{TAG} {allow_rel}: release_date_floor {bf} -> {hf} since the base: removing or lowering the "
                   "floor needs release_date_floor_approved_by naming a base approver")
    before, before_by = _entries(base)
    now, now_by = _entries(head)
    for key, n in sorted(now.items()):
        grew = n > before.get(key, 0)
        new_approvals = now_by.get(key, set()) - before_by.get(key, set())
        if not (grew or new_approvals):
            continue
        bad = [a for a in new_approvals if not is_approved(a, approvers)]
        if grew and now_by.get(key) and not any(is_approved(a, approvers) for a in now_by[key]):
            bad = sorted(now_by[key])
        for a in bad:
            out.append(f"{TAG} {allow_rel}: {key[0]} {key[1]} {key[2]!r}: widened since the base (count "
                       f"{before.get(key, 0)} -> {n}) with approved_by {a!r}, which does not name an approver of "
                       f"{APPROVERS_REL} at the base")
    return out


def approvers_widening(base: set[str] | None, head: set[str] | None) -> list[str]:
    """Violations: approvers added since the base (removing one narrows and is fine)."""
    added = sorted((head or set()) - (base or set()))
    return [f"{TAG} {APPROVERS_REL}: approver {a!r} added since the base: approvers are added only by a commit a "
            "human lands on the protected branch, never by the change that uses them" for a in added]


def snapshot_widening(base: dict[str, dict[str, str]] | None, head: dict[str, dict[str, str]],
                      snapshot_rel: str) -> tuple[list[str], int]:
    """(violations, number of added dates): a date changed or removed since the base is a violation."""
    if base is None:
        return [], sum(len(v) for v in head.values())
    out: list[str] = []
    added = 0
    for eco in sorted(set(base) | set(head)):
        b, h = base.get(eco, {}), head.get(eco, {})
        for k in sorted(set(b) | set(h)):
            if k not in h:
                out.append(f"{TAG} {snapshot_rel}: {eco} {k} date removed since the base")
            elif k not in b:
                added += 1
            elif b[k] != h[k]:
                out.append(f"{TAG} {snapshot_rel}: {eco} {k} date changed {b[k]} -> {h[k]} since the base")
    return out, added
