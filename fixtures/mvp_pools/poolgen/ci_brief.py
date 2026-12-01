"""CI briefing bundles for CI-3 (weekly briefing writer): 40 fictional weekly bundles per seed.

Each bundle is what CI-3 receives for one week: CI-1 version reports (the records ``change_watcher.watch`` returns,
written as JSON objects: ``changes`` and ``reasons`` as lists), the page records behind them (competitor name and the
address CI-1 read, or no address), CI-2 proposals (exactly CI-2's ten fields), news events (funding, acquisitions)
and the lane table (our features and features outside our lane).

Planted per seed (each kind at least once; dealt over 37 normal bundles; 3 more "big" bundles carry 70 or more
price-rise lines each, so the 450-word cap must overflow):
- urgent: a price cut; a new feature in our lane on a pricing plan and on a changelog (the lane sometimes written in
  another case); funding with and without an amount; an acquisition both ways; a price cut beside two other changes
  in one report; the same funding reported twice under two ids (one line, two sources); a price cut on a page whose
  competitor name holds a quote mark (printed in switched quotes, urgent); a price cut on a page whose address has a
  fragment and a lane feature on one whose scheme is upper-case (both usable: CI-2 accepts them);
- not urgent: a price rise; a feature outside our lane; a removed lane feature; a new and a removed plan; a terms
  change whose text says "price cut"; a feature in neither lane list holding a quote mark (printed, a person checks);
  a plan name that looks like a domain or a path and a feature holding a domain or a path (held for a person); a
  price cut and an unreadable version on ``needs_review`` reports (a person checks, never an alert). CI-2's parity
  competitor "Smith.ai" is not planted: the fixture scan refuses a real domain (the agent's own tests cover it);
- missing links: a page with no address, a page with no record, an ``ftp://`` address, an address with a credential
  key in its query (CI-1's reader refuses it; the fixture scan refuses IP literals, so none is planted), an
  event with no address and one with an ``ftp://`` address (each dropped; each is an urgent kind, so each is also an
  alert with no link);
- duplicates: a report and a proposal given twice; the same price rise on two pages of one competitor;
- proposals: propose, andre_decides (with and without an agent and bar, as CI-2 writes them), no_gap; one with no
  evidence link (CI-2's form for a page it could not link: dropped); one naming a change not in the bundle, one whose evidence link is not
  the change's link, one naming another competitor (each dropped); one whose agent holds a quote mark (held); one
  whose suggested bar holds a quote mark (printed in switched quotes);
- noise: baseline, no_change and refused versions, which make no line;
- held with a review: a CI-2 andre_decides record on a ``needs_review`` price cut (its reason states the prices, as
  CI-2 writes it; the pool leaves out CI-2's "(CI-1 change <id>)" tail, whose hex digits the fixture scan would read as
  a phone number): it is held on the review line (its id among the line's sources), never its own line;
- long and odd names: a CI-2 andre_decides reason past 500 characters on a terms change (still an Andre-decides line,
  its reason withheld); a 250-character competitor on a price cut and a plan now listed (urgent and changes, printed); a
  600-character competitor and one that looks like a bare domain or a path, each on the same pair (the cut held and
  still urgent, the plan line held for a person);
- multi-version weeks (a page changed in more than one version; one line per item, its NET change over the week):
  a price back where it started (not urgent), three lower prices (one urgent line), up then down (urgent only when
  it ends below the start), a lane feature on a plan and a lane changelog entry each listed and then not (not
  urgent), a cut that a later ``needs_review`` version moves back (held for a person, still urgent), and two versions
  that do not agree (held, still urgent);
- held whole (lead ruling ci-3-r4): a page whose v3 is compared with a v2 missing from the bundle (one person_checks
  line, its cut alerted with no detail, and one "incomplete" alert keyed by the page's report ids), a plan removed, listed again and then cut, a cut on a plan later delisted
  and a plan listed then removed (each held per plan, one person_checks line; a cut alerted with no detail), and a
  version where one plan is held by a review and another by disagreeing versions (two urgent lines, never merged);
- round 5 (lead ruling ci-3-r5): a lane changelog entry "Removed:" then "Shipped:" (urgent), a plan listed, removed
  and listed again (held per plan, no alert), a middle report compared with itself (dropped as malformed; its page
  held whole with the incomplete-captures alert), and the malformed-report plant's page likewise alerted;
- round 6 (lead ruling ci-3-r6): every plan removed and listed again also gets a "relisted" alert keyed by all its
  change ids; a page whose missing version leaves only a baseline and a no_change gets its held line (on its report
  ids) and its alert; the malformed-report plant's page gets its held line on its kept report id; and a lane
  changelog entry shipped then removed under another case is one item (changes, no alert);
- round 7 (lead ruling ci-3-r7): every plan listed at the end and not at the start (new, renamed, re-cased, the
  three-toggle plant) gets a "new_plan" alert keyed by all its change ids; a plan renamed in one version; a feature
  re-cased in one version (one "changes" line, still listed, no alert); the conflicting-event plant's id alerts
  (funding, numberless, linked);
- round 8 (lead ruling ci-3-r8): a plan listed only on a needs_review report (its review line only, no alert), an
  event id with a valid funding copy and an invalid acquisition copy (both dropped; one alert per kind). An event with
  no id (dropped and alerted under its place, ``events[n]``) is not planted: the fixture scan refuses that id shape
  in a key, so the agent's own tests cover it;
- round 9 (lead ruling ci-3-r9): two differing copies of one proposal id (both dropped, code ``proposal_conflict``), a
  valid and an invalid copy of one report (both dropped; the page held whole), a plan listed on a changed report and
  then removed by a needs_review version (held per plan with no name; its numberless new-plan alert). A proposal id equal to
  an event id is not planted (the fixture scan holds each id field to its own prefix). The door's
  reading of OrderedDicts, str subclasses and deep values is not planted (JSON fixtures hold none); the agent's tests
  cover it;
- round 11 (lead ruling ci-3-r11): a price cut seen only on a review (the review-cut and review-proposal plants) now
  alerts numberless; a plan whose listing changes include one on a review (the review-only new plan, the new plan then
  a review, the plan removed on a review then listed again) gets one "listing" alert instead of a new-plan or relist
  claim;
- round 10 (lead ruling ci-3-r10): listing alerts read every report: the plan listed only on a review now gets its
  "new_plan" alert, the new-plan-then-review plant's alert carries the review's change too, and a plan removed on a
  review and listed again on a changed report gets its "relisted" alert (held per plan, no name). Mapping-form reports
  and out-of-bound numbers are not planted (the pool's reports become CI-1 objects; JSON holds no such numbers here);
  the agent's tests cover them;
- malformed records, each dropped alone while the rest of the bundle is read: a proposal with an unknown decision,
  an event with an unknown kind, a registry entry with no competitor name (its change then has no page), a report
  whose change carries an extra field, and two events under one id with different amounts (both dropped).

The key per bundle: urgent lines (class and source ids) then the held pages' and plans' alerts (class and source
ids, by source ids), every line (section and source ids, in briefing order),
the urgent records alerted with no link (class and source id; an item changed in several versions is one
alert, keyed by its smallest source id), dropped records (id and code), duplicate ids, and the
counts. It is written from what was planted, never from text.
"""

from __future__ import annotations

from datetime import date, timedelta

from . import common
from .common import Stream

POOL_ID = "ci-brief"
BUNDLES, BIG = 37, 3
SECTIONS = ("urgent", "changes", "proposals", "andre_decides", "person_checks")

OURS = ("Missed-call text-back", "Review requests", "AI receptionist", "Listing sync", "Rank tracking", "Call tracking")
NOT_OURS = ("Payments by text", "Zapier integration", "Team inbox", "Web chat", "Reporting dashboard")
UNKNOWN = ("Spanish support", "Booking widget", "Auto-replies", "Two-way texting")
NAMES = ("Alder", "Birch", "Cedar", "Dogwood", "Elm", "Fir", "Ginkgo", "Hazel", "Ironwood", "Juniper", "Kapok",
         "Larch", "Maple", "Nutmeg", "Oak", "Pine", "Quince", "Rowan", "Spruce", "Teak", "Upas", "Viburnum", "Willow",
         "Yew", "Zelkova", "Aspen", "Beech", "Cypress", "Ebony", "Hemlock", "Linden", "Magnolia", "Olive", "Poplar",
         "Redwood", "Sequoia", "Tamarack", "Walnut", "Acacia", "Banyan", "Catalpa", "Holly", "Laurel", "Mesquite")
HOLDCOS = ("Northgate Holdings", "Bluefield Partners", "Harbor Lane Capital", "Summit Ridge Group")
PLANS = ("Starter", "Pro", "Elite")
TERMS = ("Month to month. Cancel anytime.", "12-month agreement required.", "Annual plan billed upfront.",
         "Price cut for annual plans: billed yearly.")
AGENTS = ("RR-F2", "SEO-L4", "SEO-L1", "RR-S3", "SEO-X2")
# CI-1's reason sentences, copied (the pool never imports the service; a wrong copy fails the agent's own test)
R_REST = "something outside the known page sections changed; a person checks"
R_UNREADABLE = "the page cannot be read in the fixed form; a person checks"
R_ROBOTS = "the capture does not show robots rules allowed it: the watcher never fetches beyond robots rules"

KINDS = ("price_cut", "price_raise", "lane_plan", "lane_changelog", "not_ours", "unknown_lane", "removed_lane",
         "new_plan", "removed_plan", "terms_trap", "multi", "review_cut", "review_unreadable", "funding",
         "funding_no_amount", "acquired", "acquired_by", "event_twice", "report_dup", "proposal_dup", "no_link",
         "no_page", "ftp_link", "event_no_link", "event_ftp", "propose", "andre", "no_gap", "p_unknown", "p_link",
         "p_competitor", "p_held", "andre_bare", "p_no_evidence", "held_name", "held_competitor", "two_pages", "noise",
         "review_proposal", "long_reason", "long_competitor", "overlong_competitor", "domain_competitor",
         "bad_proposal", "bad_event", "bad_page", "bad_report", "conflict_event", "held_plan", "held_feature",
         "p_quote", "frag_link", "upper_link", "cred_link", "week_revert", "week_cuts", "week_updown",
         "week_plan_blip", "week_feature_blip", "week_entry_blip", "week_cut_delist", "week_review", "week_disagree",
         "week_gap", "week_relist", "week_two_reasons", "week_entry_return", "week_toggle3", "week_self_ref",
         "gap_no_change", "entry_case", "plan_rename", "feature_recase", "feature_recase_drop",
         "review_new_plan", "event_copy_mix", "proposal_conflict", "report_conflict", "new_plan_then_review",
         "review_removed_then_new")
LONG_TERMS = (("Plans renew monthly. " + "Support is by email on business days and we answer within one day. " * 3).strip(),
              ("Plans renew monthly. " + "Support is by email and chat on business days and we answer within four "
               "hours. " * 3).strip())


class _Bundle:
    def __init__(self, seed: str, i: int, s: Stream) -> None:
        self.seed, self.i, self.s = seed, i, s
        self.pages, self.reports, self.proposals, self.events = [], [], [], []
        self.lines, self.dropped, self.duplicates, self.unlinked, self.alerts = [], [], [], [], []
        self.counts = {"baseline": 0, "no_change": 0, "refused": 0, "no_gap": 0}
        self.n = 0
        self.names = s.shuffled(NAMES)

    def _next(self) -> int:
        self.n += 1
        return self.n

    def competitor(self) -> str:
        """A name no other draw in this bundle has (so no two records merge unless a plant means them to)."""
        k = self._next()
        return "Rival " + self.names[k % len(self.names)] + ("" if k < len(self.names) else f" {k}")

    def page(self, kind: str = "pricing", url: object = "plain", record: bool = True, competitor: str = None):
        j = self._next()
        pid = common.opaque_id("page", self.seed, "cib", self.i, j)
        host = f"rival-{pid[-6:]}.test"
        comp = competitor or self.competitor()
        address = {"plain": f"https://{host}/{kind}", "none": None, "ftp": f"ftp://{host}/{kind}",
                   "fragment": f"https://{host}/{kind}#plans", "upper": f"HTTPS://{host}/{kind}",
                   "cred": f"https://{host}/{kind}?token=fixture"}[url]
        if record:
            self.pages.append({"page_id": pid, "competitor": comp, "url": address})
        return pid, comp, address

    def report(self, pid: str, version: int, status: str, changes: list, reasons: list, compared_to) -> str:
        self.reports.append({"page_id": pid, "version": version, "status": status, "changes": changes,
                             "reasons": reasons, "compared_to": compared_to})
        return f"{pid}/v{version}"

    def changed(self, pid: str, changes: list) -> list:
        """A baseline then one changed version; returns the change ids."""
        self.report(pid, 0, "baseline", [], [], None)
        self.counts["baseline"] += 1
        self.report(pid, 1, "changed", changes, [], 0)
        return [f"{pid}/v1#{n}" for n in range(len(changes))]

    def week(self, pid: str, versions: list) -> list:
        """A baseline then one changed version per entry of ``versions`` (each compared to the one before); returns
        the change ids per version."""
        self.report(pid, 0, "baseline", [], [], None)
        self.counts["baseline"] += 1
        out = []
        for v, changes in enumerate(versions, start=1):
            self.report(pid, v, "changed", changes, [], v - 1)
            out.append([f"{pid}/v{v}#{n}" for n in range(len(changes))])
        return out

    def line(self, section: str, ids: list, urgent: object = None) -> None:
        self.lines.append({"section": section, "source_ids": sorted(ids), "urgent": urgent})

    def alert(self, urgent: str, ids: list) -> None:
        """A held page or plan's alert with no detail (its line is in "person_checks")."""
        self.alerts.append({"class": urgent, "source_ids": sorted(ids)})

    def proposal(self, cid: str, comp: str, url: str, decision: str, **over) -> str:
        pid = common.opaque_id("prop", self.seed, self.i, self._next())
        rec = {"proposal_id": pid, "change_id": cid, "evidence_url": url, "competitor": comp,
               "agent": self.s.pick(AGENTS), "bar_id": f"bar-{self.s.between(1, 4)}",
               "current_bar": f">= {self.s.between(80, 94)}% caught", "suggested_bar": f">= {self.s.between(95, 99)}% caught",
               "reason": "the competitor's change beats this bar on price", "decision": decision}
        rec.update(over)
        self.proposals.append(rec)
        return pid

    def event(self, kind: str, comp: str, url: object = "plain", amount: object = "draw", counterparty=None) -> str:
        eid = common.opaque_id("evt", self.seed, self.i, self._next())
        host = f"news-{eid[-6:]}.test"
        address = {"plain": f"https://{host}/story", "none": None, "ftp": f"ftp://{host}/story"}[url]
        if amount == "draw":
            amount = self.s.between(2, 90) * 1_000_000
        if kind != "funding" and counterparty is None:
            counterparty = self.s.pick(HOLDCOS)
        self.events.append({"event_id": eid, "competitor": comp, "kind": kind, "url": address, "amount_usd": amount,
                            "counterparty": counterparty})
        return eid


def _price(s: Stream, up: bool) -> dict:
    old = 49 + 10 * s.below(40)
    return {"type": "price_change", "plan": s.pick(PLANS), "from": old, "to": old + (1 if up else -1) * 10 * s.between(1, 4)}


def _plant(b: _Bundle, kind: str) -> None:
    s = b.s.child(f"k{b.n}-{kind}")
    if kind in ("price_cut", "price_raise"):
        pid, _, _ = b.page()
        cid = b.changed(pid, [_price(s, kind == "price_raise")])
        b.line("urgent" if kind == "price_cut" else "changes", cid, "price_cut" if kind == "price_cut" else None)
    elif kind == "lane_plan":
        pid, _, _ = b.page()
        cid = b.changed(pid, [{"type": "new_feature", "plan": s.pick(PLANS), "feature": s.pick(OURS)}])
        b.line("urgent", cid, "lane_feature")
    elif kind == "lane_changelog":
        pid, _, _ = b.page("changelog")
        cid = b.changed(pid, [{"type": "new_feature", "feature": s.pick(OURS)}])
        b.line("urgent", cid, "lane_feature")
    elif kind in ("not_ours", "unknown_lane"):
        pid, _, _ = b.page("changelog")
        cid = b.changed(pid, [{"type": "new_feature", "feature": s.pick(NOT_OURS if kind == "not_ours" else UNKNOWN)}])
        b.line("changes" if kind == "not_ours" else "person_checks", cid)
    elif kind == "removed_lane":
        pid, _, _ = b.page()
        cid = b.changed(pid, [{"type": "removed_feature", "plan": s.pick(PLANS), "feature": s.pick(OURS)}])
        b.line("changes", cid)
    elif kind in ("new_plan", "removed_plan"):
        pid, _, _ = b.page()
        cid = b.changed(pid, [{"type": kind, "plan": f"Plan {s.between(4, 9)}"}])
        b.line("changes", cid)
        if kind == "new_plan":                          # listed now, not at the start: always alerted (ci-3-r7)
            b.alert("new_plan", cid)
    elif kind == "terms_trap":
        pid, _, _ = b.page()
        cid = b.changed(pid, [{"type": "terms_change", "from": TERMS[0], "to": TERMS[3]}])
        b.line("changes", cid)
    elif kind == "multi":
        pid, _, _ = b.page()
        cid = b.changed(pid, [_price(s, False), {"type": "new_feature", "plan": "Pro", "feature": s.pick(NOT_OURS)},
                              {"type": "removed_feature", "plan": "Elite", "feature": s.pick(UNKNOWN)}])
        b.line("urgent", cid[:1], "price_cut")
        b.line("changes", cid[1:2])
        b.line("changes", cid[2:])
    elif kind == "review_cut":
        pid, _, _ = b.page()
        b.report(pid, 0, "baseline", [], [], None)
        b.counts["baseline"] += 1
        rid = b.report(pid, 1, "needs_review", [_price(s, False)], [R_REST], 0)
        b.line("person_checks", [rid])
        b.alert("price_cut", [f"{rid}#0"])                    # seen only on a review: numberless (ruling ci-3-r11)
    elif kind == "review_unreadable":
        pid, _, _ = b.page()
        b.line("person_checks", [b.report(pid, 0, "needs_review", [], [R_UNREADABLE], None)])
    elif kind in ("funding", "funding_no_amount", "acquired", "acquired_by"):
        ek = "funding" if kind.startswith("funding") else kind
        amount = None if kind == "funding_no_amount" or (ek != "funding" and s.chance(1, 2)) else "draw"
        eid = b.event(ek, b.competitor(), amount=amount)
        b.line("urgent", [eid], "funding" if ek == "funding" else "acquisition")
    elif kind == "event_twice":
        comp, amount = b.competitor(), s.between(2, 90) * 1_000_000
        ids = [b.event("funding", comp, amount=amount), b.event("funding", comp, amount=amount)]
        b.line("urgent", ids, "funding")
    elif kind == "report_dup":
        pid, _, _ = b.page()
        cid = b.changed(pid, [_price(s, True)])
        b.reports.append(dict(b.reports[-1]))
        b.duplicates.append(f"{pid}/v1")
        b.line("changes", cid)
    elif kind in ("propose", "andre", "no_gap", "p_unknown", "p_link", "p_competitor", "p_held", "proposal_dup",
                  "andre_bare", "p_no_evidence", "p_quote"):
        pid, comp, url = b.page()
        cid = b.changed(pid, [_price(s, True)])
        b.line("changes", cid)
        decision = {"andre": "andre_decides", "no_gap": "no_gap", "andre_bare": "andre_decides",
                    "p_no_evidence": "andre_decides"}.get(kind, "propose")
        over = {}
        if kind == "p_unknown":
            over["change_id"] = f"{pid}/v7#0"
        elif kind == "p_link":
            over["evidence_url"] = url.replace("/pricing", "/pricing-old")
        elif kind == "p_competitor":
            over["competitor"] = comp + " Inc"
        elif kind == "p_held":
            over["agent"] = 'RR "F2"'
        elif kind == "p_quote":
            over["suggested_bar"] = 'match "instant" replies'
        elif kind == "andre_bare":                       # CI-2's andre_decides with no row: no agent, no bar
            over.update(agent=None, bar_id=None, current_bar=None, suggested_bar=None)
        elif kind == "p_no_evidence":                    # CI-2's andre_decides for a page it could not link
            over.update(evidence_url=None, competitor=None, agent=None, bar_id=None, current_bar=None,
                        suggested_bar=None)
        prop = b.proposal(cid[0], comp, url, decision, **over)
        if kind == "proposal_dup":
            b.proposals.append(dict(b.proposals[-1]))
            b.duplicates.append(prop)
        code = {"p_unknown": "proposal_unknown_change", "p_link": "proposal_link_mismatch",
                "p_competitor": "proposal_competitor_mismatch", "p_no_evidence": "no_link"}.get(kind)
        if code:
            b.dropped.append({"source_id": prop, "code": code})
        elif kind == "no_gap":
            b.counts["no_gap"] += 1
        elif kind == "p_held":
            b.line("person_checks", [prop])
        else:
            b.line("andre_decides" if kind in ("andre", "andre_bare") else "proposals", [prop])
    elif kind in ("no_link", "no_page", "ftp_link"):
        pid, _, _ = b.page(url={"no_link": "none", "ftp_link": "ftp"}.get(kind, "plain"), record=kind != "no_page")
        change = _price(s, False) if kind != "no_page" else {"type": "new_feature", "feature": s.pick(OURS)}
        cid = b.changed(pid, [change])
        b.dropped.append({"source_id": cid[0], "code": {"no_link": "no_link", "no_page": "no_page",
                                                         "ftp_link": "link_unusable"}[kind]})
        b.unlinked.append({"class": "lane_feature" if kind == "no_page" else "price_cut", "source_id": cid[0]})
    elif kind in ("event_no_link", "event_ftp"):
        eid = b.event("funding", b.competitor(), url="none" if kind == "event_no_link" else "ftp")
        b.dropped.append({"source_id": eid, "code": "no_link" if kind == "event_no_link" else "link_unusable"})
        b.unlinked.append({"class": "funding", "source_id": eid})
    elif kind in ("frag_link", "upper_link", "cred_link"):
        pid, _, _ = b.page("changelog" if kind == "upper_link" else "pricing",
                           url={"frag_link": "fragment", "upper_link": "upper", "cred_link": "cred"}[kind])
        lane = kind == "upper_link"
        cid = b.changed(pid, [{"type": "new_feature", "feature": s.pick(OURS)} if lane else _price(s, False)])
        cls = "lane_feature" if lane else "price_cut"
        if kind == "cred_link":                             # CI-2 refuses a credential key: dropped, alerted, no link
            b.dropped.append({"source_id": cid[0], "code": "link_unusable"})
            b.unlinked.append({"class": cls, "source_id": cid[0]})
        else:
            b.line("urgent", cid, cls)
    elif kind == "held_name":
        pid, _, _ = b.page("changelog")
        cid = b.changed(pid, [{"type": "new_feature", "feature": 'Text "Pro" add-on'}])
        b.line("person_checks", cid)                        # printed in switched quotes; in neither lane list
    elif kind == "held_plan":
        pid, _, _ = b.page()
        cid = b.changed(pid, [{"type": "new_plan", "plan": s.pick(("Pro/Team", "team.test", "rival.test"))}])
        b.line("person_checks", cid)
        b.alert("new_plan", cid)                        # the plan withheld in the alert, the alert still sent
    elif kind == "held_feature":
        pid, _, _ = b.page()
        feature = s.pick(("Export to /reports", "Sync with rival.test", "Reports/daily/csv"))
        cid = b.changed(pid, [{"type": "removed_feature", "plan": "Pro", "feature": feature}])
        b.line("person_checks", cid)
    elif kind == "held_competitor":
        pid, _, _ = b.page(competitor=f'Rival "{b.names[0]}" Co')
        cid = b.changed(pid, [_price(s, False)])
        b.line("urgent", cid, "price_cut")
    elif kind == "two_pages":
        comp = b.competitor()
        change = _price(s, True)
        ids = []
        for _ in range(2):
            pid, _, _ = b.page(competitor=comp)
            ids += b.changed(pid, [dict(change)])
        b.line("changes", ids)
    elif kind == "review_proposal":
        pid, comp, url = b.page()
        b.report(pid, 0, "baseline", [], [], None)
        b.counts["baseline"] += 1
        change = _price(s, False)
        rid = b.report(pid, 1, "needs_review", [change], [R_REST], 0)
        reason = (f"the change watcher flagged this version for a person to check: {comp} now lists its "
                  f"'{change['plan']}' plan at ${change['to']}/mo, was ${change['from']}/mo")
        prop = b.proposal(f"{rid}#0", comp, url, "andre_decides", agent=None, bar_id=None, current_bar=None,
                          suggested_bar=None, reason=reason)
        b.line("person_checks", [rid, prop])
        b.alert("price_cut", [f"{rid}#0"])                    # seen only on a review: numberless (ruling ci-3-r11)
    elif kind == "long_reason":
        pid, comp, url = b.page()
        cid = b.changed(pid, [{"type": "terms_change", "from": LONG_TERMS[0], "to": LONG_TERMS[1]}])
        b.line("changes", cid)
        reason = (f"the change is not one the rules can place against a parity bar: {comp} now lists its terms as "
                  f"'{LONG_TERMS[1]}', was '{LONG_TERMS[0]}'")
        prop = b.proposal(cid[0], comp, url, "andre_decides", agent=None, bar_id=None, current_bar=None,
                          suggested_bar=None, reason=reason)
        b.line("andre_decides", [prop])
    elif kind in ("long_competitor", "overlong_competitor", "domain_competitor"):
        base = b.competitor()
        comp = {"long_competitor": (base + " Group of Companies" * 20)[:250].strip(),
                "overlong_competitor": base + " Group of Companies" * 40,
                "domain_competitor": s.pick((base.lower().replace(" ", "-") + ".test", base + "/Labs"))}[kind]
        pid, _, _ = b.page(competitor=comp)
        cid = b.changed(pid, [_price(s, False), {"type": "new_plan", "plan": f"Plan {s.between(4, 9)}"}])
        b.line("urgent", cid[:1], "price_cut")
        b.line("changes" if kind == "long_competitor" else "person_checks", cid[1:])     # held when not printable
        b.alert("new_plan", cid[1:])
    elif kind == "bad_proposal":
        pid, comp, url = b.page()
        cid = b.changed(pid, [_price(s, True)])
        b.line("changes", cid)
        b.dropped.append({"source_id": b.proposal(cid[0], comp, url, "maybe"), "code": "malformed"})
    elif kind == "bad_event":
        b.dropped.append({"source_id": b.event("ipo", b.competitor(), counterparty="none"), "code": "malformed"})
        b.events[-1]["counterparty"] = None
    elif kind == "bad_page":
        pid, _, _ = b.page()
        b.pages[-1]["competitor"] = None
        cid = b.changed(pid, [_price(s, True)])
        b.dropped += [{"source_id": pid, "code": "malformed"}, {"source_id": cid[0], "code": "no_page"}]
    elif kind == "bad_report":
        pid, _, _ = b.page()
        b.changed(pid, [{**_price(s, True), "note": "extra"}])
        b.dropped.append({"source_id": f"{pid}/v1", "code": "malformed"})
        b.alert("incomplete", [f"{pid}/v0", f"{pid}/v1"])        # a dropped report leaves its page's chain incomplete
        b.line("person_checks", [f"{pid}/v0"])                    # and the page its one held line, on its kept ids
    elif kind == "conflict_event":
        eid = b.event("funding", b.competitor())
        b.events.append({**b.events[-1], "amount_usd": b.events[-1]["amount_usd"] + 1_000_000})
        b.dropped += [{"source_id": eid, "code": "malformed"}] * 2
        b.alert("funding", [eid])                       # a readable kind: still alerted, numberless (ci-3-r7)
    elif kind in ("week_revert", "week_cuts", "week_updown", "week_disagree", "week_cut_delist", "week_review"):
        pid, _, _ = b.page()
        plan, old = s.pick(PLANS), 109 + 10 * s.below(30)
        step = 10 * s.between(1, 3)
        def move(a, z):
            return {"type": "price_change", "plan": plan, "from": a, "to": z}
        if kind == "week_revert":                       # back where it started: one line, never urgent
            ids = b.week(pid, [[move(old, old - step)], [move(old - step, old)]])
            b.line("changes", ids[0] + ids[1])
        elif kind == "week_cuts":                       # three lower prices: one urgent line on the net change
            ids = b.week(pid, [[move(old - k * step, old - (k + 1) * step)] for k in range(3)])
            b.line("urgent", ids[0] + ids[1] + ids[2], "price_cut")
        elif kind == "week_updown":                     # up then down: urgent only when it ends below the start
            down = s.chance(1, 2)
            mid, end = (old + step, old - 10) if down else (old - step, old + 10)
            ids = b.week(pid, [[move(old, mid)], [move(mid, end)]])
            b.line("urgent" if down else "changes", ids[0] + ids[1], "price_cut" if down else None)
        elif kind == "week_disagree":                   # the second version does not start where the first ended
            ids = b.week(pid, [[move(old, old - step)], [move(old - step + 5, old - 2 * step)]])
            b.line("urgent", ids[0] + ids[1], "price_cut")
        elif kind == "week_cut_delist":                 # a cut on a plan later delisted: held per plan, alerted
            ids = b.week(pid, [[move(old, old - step)], [{"type": "removed_plan", "plan": plan}]])
            b.line("person_checks", ids[0] + ids[1])
            b.alert("price_cut", ids[0])
        else:                                           # a cut, then a version a person checks moves it back
            ids = b.week(pid, [[move(old, old - step)]])
            rid = b.report(pid, 2, "needs_review", [move(old - step, old)], [R_REST], 1)
            b.line("urgent", ids[0], "price_cut")
            b.line("person_checks", [rid])
    elif kind in ("week_plan_blip", "week_feature_blip", "week_entry_blip"):
        pid, _, _ = b.page("changelog" if kind == "week_entry_blip" else "pricing")
        if kind == "week_plan_blip":
            name = f"Plan {s.between(4, 9)}"
            pair = [{"type": "new_plan", "plan": name}, {"type": "removed_plan", "plan": name}]
        else:
            where = {"plan": s.pick(PLANS)} if kind == "week_feature_blip" else {}
            feature = s.pick(OURS)
            pair = [{"type": "new_feature", **where, "feature": feature},
                    {"type": "removed_feature", **where, "feature": feature}]
        ids = b.week(pid, [[pair[0]], [pair[1]]])
        # listed, then not: one line, never urgent (a plan listed then removed is held per plan)
        b.line("person_checks" if kind == "week_plan_blip" else "changes", ids[0] + ids[1])
    elif kind in ("week_gap", "week_relist", "week_two_reasons"):
        pid, _, _ = b.page()
        plan, old = s.pick(PLANS), 109 + 10 * s.below(30)
        other = PLANS[(PLANS.index(plan) + 1) % len(PLANS)]
        if kind == "week_gap":                          # v2 is not in the bundle: the page's items are not stated
            b.report(pid, 0, "baseline", [], [], None)
            b.counts["baseline"] += 1
            a = b.report(pid, 1, "changed", [{"type": "price_change", "plan": plan, "from": old, "to": old - 20}], [], 0)
            z = b.report(pid, 3, "changed", [{"type": "price_change", "plan": plan, "from": old - 10, "to": old}], [], 2)
            b.line("person_checks", [f"{a}#0", f"{z}#0"])
            b.alert("price_cut", [f"{a}#0"])
            b.alert("incomplete", [f"{pid}/v0", a, z])          # the gap itself alerts, whatever the versions hold
        elif kind == "week_relist":                     # removed, listed again, then cut: held per plan, alerted
            ids = b.week(pid, [[{"type": "removed_plan", "plan": plan}], [{"type": "new_plan", "plan": plan}],
                               [{"type": "price_change", "plan": plan, "from": old, "to": old - 30}]])
            b.line("person_checks", ids[0] + ids[1] + ids[2])
            b.alert("price_cut", ids[2])
            b.alert("relisted", ids[0] + ids[1] + ids[2])       # its price is hidden by the relist: always alerted
        else:                                           # a review on one plan, disagreeing versions on another
            b.report(pid, 0, "baseline", [], [], None)
            b.counts["baseline"] += 1
            v1 = b.report(pid, 1, "changed", [{"type": "price_change", "plan": plan, "from": old, "to": old - 10},
                                              {"type": "price_change", "plan": other, "from": old, "to": old - 20}], [], 0)
            v2 = b.report(pid, 2, "needs_review", [{"type": "price_change", "plan": plan, "from": old - 10,
                                                    "to": old - 15}], [R_REST], 1)
            v3 = b.report(pid, 3, "changed", [{"type": "price_change", "plan": plan, "from": old - 15, "to": old - 25},
                                              {"type": "price_change", "plan": other, "from": old - 15, "to": old - 30}],
                          [], 2)
            b.line("urgent", [f"{v1}#0", f"{v3}#0"], "price_cut")
            b.line("urgent", [f"{v1}#1", f"{v3}#1"], "price_cut")
            b.line("person_checks", [v2])
    elif kind == "week_entry_return":                   # "Removed:" then "Shipped:" for a lane feature: urgent
        pid, _, _ = b.page("changelog")
        feature = s.pick(OURS)
        ids = b.week(pid, [[{"type": "removed_feature", "feature": feature}], [{"type": "new_feature", "feature": feature}]])
        b.line("urgent", ids[0] + ids[1], "lane_feature")
    elif kind == "week_toggle3":                        # listed, removed, listed again: held per plan, no alert
        pid, _, _ = b.page()
        name = f"Plan {s.between(4, 9)}"
        ids = b.week(pid, [[{"type": "new_plan", "plan": name}], [{"type": "removed_plan", "plan": name}],
                           [{"type": "new_plan", "plan": name}]])
        b.line("person_checks", ids[0] + ids[1] + ids[2])
        b.alert("relisted", ids[0] + ids[1] + ids[2])
        b.alert("new_plan", ids[0] + ids[1] + ids[2])           # not listed at the start, listed at the end
    elif kind == "week_self_ref":                       # a middle report compared with itself: dropped, page incomplete
        pid, _, _ = b.page()
        plan, old = s.pick(PLANS), 109 + 10 * s.below(30)
        b.report(pid, 0, "baseline", [], [], None)
        b.counts["baseline"] += 1
        v1 = b.report(pid, 1, "changed", [{"type": "price_change", "plan": plan, "from": old, "to": old - 10}], [], 0)
        v2 = b.report(pid, 2, "changed", [{"type": "price_change", "plan": plan, "from": old - 10, "to": old}], [], 2)
        v3 = b.report(pid, 3, "changed", [{"type": "terms_change", "from": TERMS[0], "to": TERMS[1]}], [], 2)
        b.dropped.append({"source_id": v2, "code": "malformed"})
        b.line("person_checks", [f"{v1}#0", f"{v3}#0"])
        b.alert("price_cut", [f"{v1}#0"])
        b.alert("incomplete", [f"{pid}/v0", v1, v2, v3])
    elif kind == "gap_no_change":                       # v1 missing, nothing changed left: the held line still
        pid, _, _ = b.page()
        b.report(pid, 0, "baseline", [], [], None)
        b.report(pid, 2, "no_change", [], [], 1)
        b.counts["baseline"] += 1
        b.counts["no_change"] += 1
        b.line("person_checks", [f"{pid}/v0", f"{pid}/v2"])
        b.alert("incomplete", [f"{pid}/v0", f"{pid}/v2"])
    elif kind == "entry_case":                          # a lane entry shipped, then removed in another case: one item
        pid, _, _ = b.page("changelog")
        feature = s.pick(OURS)
        ids = b.week(pid, [[{"type": "new_feature", "feature": feature}],
                           [{"type": "removed_feature", "feature": feature.title()}]])
        b.line("changes", ids[0] + ids[1])
    elif kind == "plan_rename":                         # a plan removed and another listed in one version
        pid, _, _ = b.page()
        old = s.pick(PLANS)
        cid = b.changed(pid, [{"type": "new_plan", "plan": old + " AI"}, {"type": "removed_plan", "plan": old}])
        b.line("changes", cid[:1])
        b.line("changes", cid[1:])
        b.alert("new_plan", cid[:1])
    elif kind == "feature_recase":                      # a feature re-cased on a plan in one version: still listed
        pid, _, _ = b.page()
        feature = s.pick(NOT_OURS + OURS)
        plan = s.pick(PLANS)
        cid = b.changed(pid, [{"type": "new_feature", "plan": plan, "feature": feature.upper()},
                              {"type": "removed_feature", "plan": plan, "feature": feature}])
        b.line("changes", cid)
    elif kind == "feature_recase_drop":                 # re-cased, then the new case removed: no longer listed
        pid, _, _ = b.page()
        feature, plan = s.pick(NOT_OURS), s.pick(PLANS)
        ids = b.week(pid, [[{"type": "new_feature", "plan": plan, "feature": feature.upper()},
                            {"type": "removed_feature", "plan": plan, "feature": feature}],
                           [{"type": "removed_feature", "plan": plan, "feature": feature.upper()}]])
        b.line("changes", ids[0] + ids[1])
    elif kind == "review_new_plan":                     # a plan listed only on a review: never stated; one "listing" alert
        pid, _, _ = b.page()
        b.report(pid, 0, "baseline", [], [], None)
        b.counts["baseline"] += 1
        rid = b.report(pid, 1, "needs_review", [{"type": "new_plan", "plan": f"Plan {s.between(4, 9)}"}], [R_REST], 0)
        b.line("person_checks", [rid])
        b.alert("listing", [f"{rid}#0"])                      # a listing change on a review: "plan listing" (ci-3-r11)
    elif kind == "event_copy_mix":                      # one valid funding copy, one invalid acquisition copy: both go
        comp = b.competitor()
        eid = b.event("funding", comp)
        b.events.append({**b.events[-1], "kind": "acquired", "counterparty": s.pick(HOLDCOS), "amount_usd": 0})
        b.dropped += [{"source_id": eid, "code": "malformed"}] * 2
        b.alert("acquisition", [eid])
        b.alert("funding", [eid])
    elif kind == "proposal_conflict":                   # two copies of one proposal id that differ: both dropped
        pid, comp, url = b.page()
        cid = b.changed(pid, [_price(s, True)])
        b.line("changes", cid)
        prop = b.proposal(cid[0], comp, url, "propose")
        b.proposals.append({**b.proposals[-1], "decision": "no_gap", "reason": "no gap: outside every lane"})
        b.dropped += [{"source_id": prop, "code": "proposal_conflict"}] * 2
    elif kind == "report_conflict":                     # a valid and an invalid copy of one report: both dropped
        pid, _, _ = b.page()
        cid = b.changed(pid, [_price(s, False)])
        b.reports.append({**b.reports[-1], "compared_to": 5})
        b.dropped += [{"source_id": f"{pid}/v1", "code": "malformed"}] * 2
        b.line("person_checks", [f"{pid}/v0"])               # the page is incomplete: its held line on its kept id
        b.alert("incomplete", [f"{pid}/v0", f"{pid}/v1"])
    elif kind == "new_plan_then_review":                # newly listed, then a review version removes it
        pid, _, _ = b.page()
        name = f"Plan {s.between(4, 9)}"
        b.report(pid, 0, "baseline", [], [], None)
        b.counts["baseline"] += 1
        v1 = b.report(pid, 1, "changed", [{"type": "new_plan", "plan": name}], [], 0)
        v2 = b.report(pid, 2, "needs_review", [{"type": "removed_plan", "plan": name}], [R_REST], 1)
        b.line("person_checks", [f"{v1}#0"])                  # held per plan, no plan named
        b.line("person_checks", [v2])
        b.alert("listing", [f"{v1}#0", f"{v2}#0"])            # a listing change on a review: "plan listing" (ci-3-r11)
    elif kind == "review_removed_then_new":             # removed on a review, listed again on a changed report
        pid, _, _ = b.page()
        plan = s.pick(PLANS)
        b.report(pid, 0, "baseline", [], [], None)
        b.counts["baseline"] += 1
        v1 = b.report(pid, 1, "needs_review", [{"type": "removed_plan", "plan": plan}], [R_REST], 0)
        v2 = b.report(pid, 2, "changed", [{"type": "new_plan", "plan": plan}], [], 1)
        b.line("person_checks", [v1])                         # the review line
        b.line("person_checks", [f"{v2}#0"])                  # held per plan, no plan named
        b.alert("listing", [f"{v1}#0", f"{v2}#0"])            # a listing change on a review: "plan listing" (ci-3-r11)
    elif kind == "noise":
        pid, _, _ = b.page()
        b.report(pid, 0, "baseline", [], [], None)
        b.report(pid, 1, "no_change", [], [], 0)
        b.counts["baseline"] += 1
        b.counts["no_change"] += 1
        pid, _, _ = b.page()
        b.report(pid, 0, "refused", [], [R_ROBOTS], None)
        b.counts["refused"] += 1
    else:                                                    # pragma: no cover - the kind list is fixed
        raise ValueError(kind)


def _lane(s: Stream) -> dict:
    ours = [x.lower() if s.chance(1, 3) else x for x in OURS]
    return {"ours": s.shuffled(ours), "not_ours": s.shuffled(NOT_OURS)}


def _key(b: _Bundle, bundle_id: str) -> dict:
    order = {sec: n for n, sec in enumerate(SECTIONS)}
    lines = sorted(b.lines, key=lambda x: (order[x["section"]], x["source_ids"][0]))
    return {"bundle_id": bundle_id,
            "urgent": [{"class": x["urgent"], "source_ids": x["source_ids"]} for x in lines if x["urgent"]] +
            sorted(b.alerts, key=lambda a: (a["source_ids"], a["class"])),
            "lines": [{"section": x["section"], "source_ids": x["source_ids"]} for x in lines],
            "dropped": sorted(b.dropped, key=lambda d: (d["source_id"], d["code"])),
            "duplicates": sorted(b.duplicates), "counts": dict(b.counts),
            "unlinked_urgent": sorted(b.unlinked, key=lambda u: u["source_id"])}


def generate(seed: str) -> tuple[list[dict], list[dict]]:
    root = Stream(f"{POOL_ID}|{seed}")
    deal = root.child("deal").shuffled([k for k in KINDS for _ in range(3)])
    per = [deal[n::BUNDLES] for n in range(BUNDLES)]
    bundles, key = [], []
    for i in range(BUNDLES + BIG):
        s = root.child(f"b{i}")
        b = _Bundle(seed, i, s)
        if i < BUNDLES:
            kinds = per[i] + [s.pick(KINDS) for _ in range(s.between(0, 3))] + ["noise"]
        else:
            kinds = ["price_raise"] * s.between(70, 80) + ["price_cut", "lane_plan", "funding", "noise"]
        for kind in s.shuffled(kinds):
            _plant(b, kind)
        bundle_id = common.opaque_id("cib", seed, i)
        bundles.append({"fixture": common.FIXTURE_LABEL, "pool": POOL_ID, "bundle_id": bundle_id,
                        "week_of": (date(2026, 1, 5) + timedelta(weeks=i)).isoformat(),
                        "reports": s.child("order").shuffled(b.reports), "pages": s.child("pages").shuffled(b.pages),
                        "proposals": b.proposals, "events": b.events, "lane": _lane(s.child("lane"))})
        key.append(_key(b, bundle_id))
    return bundles, key
