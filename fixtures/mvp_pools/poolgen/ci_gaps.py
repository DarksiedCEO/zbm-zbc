"""CI gap corpus for CI-2 (gap analyst): CI-1 change records with planted graded calls (test-set spec v0).

Each case is one CI-1 ``VersionReport`` (as JSON: page_id, version, status, changes, reasons, compared_to) and the
page-registry entry for its page (competitor name and the registry address), or no entry (a dependency failure). The
key holds the graded call for every change: decision (propose / no_gap / andre_decides), the agent and bar in
question, the competitor and the evidence address.

The labels are SYNTHETIC: they are this lane's reading of the spec's rules, planted by class, not Andre's own calls.
Competitor names are the products named on the MVP spec's "Beat" lines; every price, plan and change here is invented
fixture data and says nothing about those companies.

Ground truth is planted per class (the generator never runs a rule); ``ci_gaps_oracle.py`` re-derives every row from
the case alone with its own copy of the parity lanes. A report lists only what changed, so an in-lane add on a pricing
plan, or one the same report also removes, is planted as Andre's call; only a changelog ship by a Beat competitor is
planted as a proposal, once per report. The out-of-lane list is unconfirmed, so a match there is Andre's call too.
"""

from __future__ import annotations

from . import common
from .common import Stream

POOL_ID = "ci-gaps"

# The planted world: bar id -> (agent, competitors on the Beat line, lane features). Drafted from the MVP spec
# (claude/spec-2026-11-21-mvp-32-agent-draft-specs.md); the lane feature names are drafted by the CI-2 lane.
BARS = {
    "RR-S1/form-and-reply": ("RR-S1", ("Podium",), ("Speed-to-lead reporting", "Form testing")),
    "RR-S3/one-tap": ("RR-S3", ("Lighthouse",), ("Mobile tap-target audit", "Click-to-call check")),
    "RR-S4/field-accuracy": ("RR-S4", ("BrightLocal", "Local Falcon"), ("Profile completeness audit",)),
    "RR-S5/review-metrics": ("RR-S5", ("Birdeye", "Podium"), ("Review dashboard", "Competitor review benchmark")),
    "SEO-L1/field-match": ("SEO-L1", ("Yext", "BrightLocal"), ("Listing sync", "Apple Business Connect sync")),
    "SEO-L2/policy-and-facts": ("SEO-L2", ("Local Viking", "Local Optics"), ("Scheduled GBP posts",)),
    "SEO-C3/crawler-verdicts": ("SEO-C3", ("Cloudflare",), ("AI crawler report",)),
    "SEO-X2/position-match": ("SEO-X2", ("Semrush", "SE Ranking"),
                              ("Rank tracking", "AI Overview tracking", "Local rank grid")),
    "SEO-X3/schema-valid": ("SEO-X3", ("Schema App",), ("Schema markup generator",)),
    "SEO-X4/redirects": ("SEO-X4", ("Screaming Frog",), ("Redirect map", "Broken link crawl")),
    "RR-F6/no-double-booking": ("RR-F6", ("Empathia", "Smith.ai", "Goodcall"),
                                ("AI receptionist booking", "Calendar write-back")),
}
OUT_OF_LANE = ("Payments by text", "Zapier integration", "Team inbox", "Web chat", "Two-way texting",
               "Spanish support", "Reporting dashboard", "Invoicing", "Email marketing")
UNKNOWN_FEATURES = ("Loyalty points", "Inventory sync", "Gift cards", "Voice notes", "Fleet tracking")
UNKNOWN_COMPETITORS = ("Acme Rivals", "Northwind Local", "Contoso Reach")
PLANS = ("Starter", "Pro", "Elite", "Growth")
TERMS = ("Month to month. Cancel anytime.", "12-month agreement required.", "Annual plan billed upfront.")
REVIEW_REASONS = ("something outside the known page sections changed; a person checks",
                  "the page's address changed; a person checks")
REFUSED_REASON = "captured while logged in: the watcher never logs in"
REWRITTEN_REASON = "the changelog's earlier entries changed; a person checks"

# class -> how many cases per seed
CLASSES = (
    ("in_lane_changelog", 14), ("in_lane_plan", 8), ("in_lane_moved", 4), ("in_lane_repeat", 3),
    ("in_lane_other_competitor", 6), ("out_of_lane", 8),
    ("unknown_feature", 4), ("near_match_trap", 5), ("competitor_case_trap", 3),
    ("removed_in_lane", 6), ("removed_plan", 3),
    ("price_rise", 4), ("price_cut", 5), ("negative_price", 2), ("new_plan", 3), ("terms_change", 4),
    ("ci1_review", 4), ("changelog_rewritten", 2), ("no_registry", 3), ("bad_url", 5), ("unknown_competitor", 3),
    ("null", 6), ("multi", 3), ("multi_changelog", 3),
)


def _named(names) -> list:
    """Competitor names the shared fixture scan accepts: a domain-shaped name ("Smith.ai") reads as a real host, so
    the pool never renders it (the agent's table still holds it)."""
    return sorted(c for c in names if "." not in c)


def _all_competitors() -> list:
    return _named({c for _a, cs, _f in BARS.values() for c in cs})


def _row(change_id, decision, agent, bar_id, competitor, url) -> dict:
    return {"change_id": change_id, "decision": decision, "agent": agent, "bar_id": bar_id,
            "competitor": competitor, "evidence_url": url}


def _lane(s: Stream) -> tuple:
    bar_id = s.pick(sorted(BARS))
    agent, comps, feats = BARS[bar_id]
    return bar_id, agent, comps, s.pick(feats)


def _feature_change(s: Stream, feature: str, kind: str = "new_feature", changelog: bool = False) -> dict:
    c = {"type": kind, "feature": feature}
    if not changelog:
        c["plan"] = s.pick(PLANS)
    return c


def _case(cls: str, s: Stream, page_id: str, host: str) -> tuple:
    """(report, page entry or None, key rows given the change ids)."""
    version = s.between(1, 9)
    url = f"https://{host}/pricing"
    competitor = s.pick(_all_competitors())
    status, reasons, changes, rows = "changed", [], [], []

    def cid(i):
        return f"{page_id}/v{version}#{i}"

    page = {"competitor": competitor, "url": url}
    if cls in ("in_lane_changelog", "in_lane_plan", "ci1_review", "no_registry", "bad_url", "unknown_competitor",
               "competitor_case_trap"):
        bar_id, agent, comps, feat = _lane(s)
        competitor = s.pick(_named(comps))
        page["competitor"] = competitor
        # every class but in_lane_plan is a changelog ship, which would be proposed if nothing else applied
        changes.append(_feature_change(s, feat, changelog=cls != "in_lane_plan"))
        row = _row(cid(0), "propose", agent, bar_id, competitor, url)
        if cls == "in_lane_plan":                  # the report cannot show the plans it left unchanged
            row.update(decision="andre_decides")
        elif cls == "ci1_review":
            status, reasons = "needs_review", [s.pick(REVIEW_REASONS)]
            row.update(decision="andre_decides", agent=None, bar_id=None)
        elif cls == "no_registry":
            page = None
            row.update(decision="andre_decides", agent=None, bar_id=None, competitor=None, evidence_url=None)
        elif cls == "bad_url":
            page["url"] = s.pick([f"https://{host}/pricing#access_token=fixture", f"https://{host}/pricing?session=fixture",
                                  f"https://{host}\\pricing", f"ftp://{host}/pricing", f"https://{host}:99999/pricing",
                                  f"https://{host}:0/pricing", f"https://{host}:123456/pricing"])
            row.update(decision="andre_decides", agent=None, bar_id=None, evidence_url=None)
        elif cls == "unknown_competitor":
            page["competitor"] = s.pick(UNKNOWN_COMPETITORS)
            row.update(decision="andre_decides", agent=None, bar_id=None, competitor=page["competitor"])
        elif cls == "competitor_case_trap":        # the right competitor in the wrong case: not a match
            page["competitor"] = s.pick([competitor.lower(), competitor.upper()])
            row.update(decision="andre_decides", agent=None, bar_id=None, competitor=page["competitor"])
        rows.append(row)
    elif cls == "in_lane_moved":                   # added here, removed there in the same report: not shown as new
        bar_id, agent, comps, feat = _lane(s)
        competitor = s.pick(_named(comps))
        page["competitor"] = competitor
        if s.chance(1, 2):                         # pricing: moved between two plans
            to_plan, from_plan = s.shuffled(PLANS)[:2]
            changes += [{"type": "new_feature", "plan": to_plan, "feature": feat},
                        {"type": "removed_feature", "plan": from_plan, "feature": feat}]
        else:                                      # changelog: a ship and a removal of the same name, either order
            changes += s.shuffled([{"type": "new_feature", "feature": feat},
                                   {"type": "removed_feature", "feature": feat}])
        for i, c in enumerate(changes):
            rows.append(_row(cid(i), "andre_decides" if c["type"] == "new_feature" else "no_gap", agent, bar_id,
                             competitor, url))
    elif cls == "in_lane_repeat":                  # the same changelog ship twice in one report: one proposal
        bar_id, agent, comps, feat = _lane(s)
        competitor = s.pick(_named(comps))
        page["competitor"] = competitor
        changes += [{"type": "new_feature", "feature": feat}, {"type": "new_feature", "feature": s.pick(OUT_OF_LANE)},
                    {"type": "new_feature", "feature": feat}]
        rows += [_row(cid(0), "propose", agent, bar_id, competitor, url),
                 _row(cid(1), "andre_decides", None, None, competitor, url),
                 _row(cid(2), "andre_decides", agent, bar_id, competitor, url)]
    elif cls == "in_lane_other_competitor":
        bar_id, agent, comps, feat = _lane(s)
        competitor = s.pick([c for c in _all_competitors() if c not in comps])
        page["competitor"] = competitor
        changes.append(_feature_change(s, feat, changelog=s.chance(1, 3)))
        rows.append(_row(cid(0), "andre_decides", agent, bar_id, competitor, url))
    elif cls == "out_of_lane":                    # drafted list, not yet confirmed by Andre: his call
        changes.append(_feature_change(s, s.pick(OUT_OF_LANE), changelog=s.chance(1, 3)))
        rows.append(_row(cid(0), "andre_decides", None, None, competitor, url))
    elif cls == "unknown_feature":
        changes.append(_feature_change(s, s.pick(UNKNOWN_FEATURES)))
        rows.append(_row(cid(0), "andre_decides", None, None, competitor, url))
    elif cls == "near_match_trap":                 # one letter's case, an extra word: not an exact match
        _b, _a, comps, feat = _lane(s)
        competitor = s.pick(_named(comps))
        page["competitor"] = competitor
        changes.append(_feature_change(s, s.pick([feat.lower(), feat.upper(), feat + " Pro", "New " + feat]),
                                       changelog=True))
        rows.append(_row(cid(0), "andre_decides", None, None, competitor, url))
    elif cls == "removed_in_lane":                 # an in-lane name, but removed: not a gap
        bar_id, agent, comps, feat = _lane(s)
        competitor = s.pick(_named(comps))
        page["competitor"] = competitor
        changes.append(_feature_change(s, feat, kind="removed_feature", changelog=s.chance(1, 2)))
        rows.append(_row(cid(0), "no_gap", agent, bar_id, competitor, url))
    elif cls == "removed_plan":
        changes.append({"type": "removed_plan", "plan": s.pick(PLANS)})
        rows.append(_row(cid(0), "no_gap", None, None, competitor, url))
    elif cls in ("price_rise", "price_cut", "negative_price"):
        old = 29 + s.below(300)
        new = {"price_rise": old + s.pick([10, 20, 50]), "price_cut": old - s.pick([5, 10, 20]),
               "negative_price": -s.between(1, 50)}[cls]
        changes.append({"type": "price_change", "plan": s.pick(PLANS), "from": old, "to": new})
        rows.append(_row(cid(0), "no_gap" if cls == "price_rise" else "andre_decides", None, None, competitor, url))
    elif cls == "new_plan":
        changes.append({"type": "new_plan", "plan": f"Plan {s.between(4, 9)}"})
        rows.append(_row(cid(0), "andre_decides", None, None, competitor, url))
    elif cls == "terms_change":
        old, new = s.shuffled(TERMS)[:2]
        changes.append({"type": "terms_change", "from": old, "to": new})
        rows.append(_row(cid(0), "andre_decides", None, None, competitor, url))
    elif cls == "changelog_rewritten":
        status, reasons = "needs_review", [REWRITTEN_REASON]
        changes.append({"type": "changelog_rewritten"})
        rows.append(_row(cid(0), "andre_decides", None, None, competitor, url))
    elif cls == "null":                            # no change: nothing to grade
        status = s.pick(["baseline", "no_change", "refused"])
        if status == "refused":
            reasons = [REFUSED_REASON]
    elif cls == "multi":                           # pricing: an in-lane add, a price rise and an out-of-lane removal
        bar_id, agent, comps, feat = _lane(s)
        competitor = s.pick(_named(comps))
        page["competitor"] = competitor
        plan = s.pick(PLANS)
        old = 49 + s.below(100)
        changes += [{"type": "new_feature", "plan": plan, "feature": feat},
                    {"type": "price_change", "plan": plan, "from": old, "to": old + 10},
                    {"type": "removed_feature", "plan": plan, "feature": s.pick(OUT_OF_LANE)}]
        rows += [_row(cid(0), "andre_decides", agent, bar_id, competitor, url),
                 _row(cid(1), "no_gap", None, None, competitor, url),
                 _row(cid(2), "no_gap", None, None, competitor, url)]
    elif cls == "multi_changelog":                 # changelog: an in-lane ship, an out-of-lane ship, a terms change
        bar_id, agent, comps, feat = _lane(s)
        competitor = s.pick(_named(comps))
        page["competitor"] = competitor
        old, new = s.shuffled(TERMS)[:2]
        changes += [{"type": "new_feature", "feature": s.pick(OUT_OF_LANE)}, {"type": "new_feature", "feature": feat},
                    {"type": "terms_change", "from": old, "to": new}]
        rows += [_row(cid(0), "andre_decides", None, None, competitor, url),
                 _row(cid(1), "propose", agent, bar_id, competitor, url),
                 _row(cid(2), "andre_decides", None, None, competitor, url)]
    else:  # pragma: no cover - CLASSES and this function are kept in step
        raise ValueError(cls)
    compared_to = None if status in ("baseline", "refused") else version - 1
    report = {"page_id": page_id, "version": version, "status": status, "changes": changes, "reasons": reasons,
              "compared_to": compared_to}
    return report, page, rows


def generate(seed: str) -> tuple[list[dict], list[dict]]:
    root = Stream(f"{POOL_ID}|{seed}")
    plan = [cls for cls, n in CLASSES for _ in range(n)]
    order = root.child("order").shuffled(range(len(plan)))
    subjects, key = [], []
    for i in order:
        cls = plan[i]
        s = root.child(f"c{i}")
        page_id = common.opaque_id("page", seed, i)
        host = f"rival-{common.opaque_id('h', seed, i)[-6:]}.test"
        report, page, rows = _case(cls, s, page_id, host)
        case_id = common.opaque_id("gapcase", seed, i)
        subjects.append({"fixture": common.FIXTURE_LABEL, "pool": POOL_ID, "case_id": case_id, "report": report,
                         "page": page})
        key.append({"case_id": case_id, "class": cls, "rows": rows})
    return subjects, key
