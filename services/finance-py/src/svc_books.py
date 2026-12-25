"""
Books: rate cards (Andre-published data, §B.3), campaign commercial profiles and client billing profiles, billing
readiness (Onboarding P16), the campaign budget view (no money, for CN/Creative), invoices (intelligence 2: draft by
a caller, issue only by Andre), bank statement lines (receipt matching, F1 / F11a / unapplied cash), disputes,
refunds of unspent deposits (F6), Andre's journal corrections, the month-end close and journal reads.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

import chart as C
import money as M
import reasons as R
from clock import iso, parse_iso
from errors import Conflict, Invalid, NotFound, Unavailable
from intelligences import i01_journal as J
from intelligences import i02_receivables as I2
from intelligences import i07_reconciliation as I7
from ledger import derived_id
from ports import ClientActivation, LegalAnswer, RegisterParameters, SowPrice, StripeSession
from service import LA, Gather, InvalidReasons, Op, PostingRefused, Refused, rid, sha, sha_text
from textguard import banned_words_in

TAX_DETERMINATION_MISSING = ("sales-tax determination FIN-CQ-11 is not verified: Andre amends FIN-CQ-11 to verified "
                             "with the memo reference")
CONTRACT_RENEWAL_WARN_DAYS = 14   # ADR 0022: readiness flags a contract whose renewal date is this close
CLOSE_TASKS = ("preclose_review", "subledgers_closed", "balance_sheet_recs", "restricted_recon_signed",
               "exception_aging", "rollforward_2020_1200")


def legal_version(v) -> str:
    """Legal (37) numbers versions ``major.minor``; a whole number recorded before Legal was wired means ``n.0``."""
    return f"{v}.0" if isinstance(v, int) else str(v)


_RATIO = Decimal("0.0001")


TEST_CLIENT_PREFIX = "zz-test-"        # ADR 0028, AEGIS r2 N-L7: test clients are never billed

class BooksMixin:
    # ================================================================== rate cards (§B.3)

    def _rc_versions(self, doc_id: str, op: Optional[Op] = None) -> list[dict]:
        vs = [v for k, v in self.db["rate_cards"].items() if v["doc_id"] == doc_id]
        if op:
            vs += [v for k, v in op.staged.get("rate_cards", {}).items() if v["doc_id"] == doc_id and
                   k not in self.db["rate_cards"]]
        return sorted(vs, key=lambda v: v["version"])

    def _amount_caps(self, rates: dict, views_cap: Optional[int]) -> None:
        """AEGIS N17-11: rates above FIN_MAX_RATE_PER_1000 and a paid-view cap above FIN_MAX_CERTIFIED_VIEWS are
        refused (422 with a reason), so views x rate / 1000 always fits the money bound -- never a 500 later."""
        bad = [R.item("AMOUNT_OUT_OF_RANGE", f"{k} {M.fmt(v)} is above FIN_MAX_RATE_PER_1000 "
                                             f"{M.fmt(self.cfg.max_rate_per_1000)}")
               for k, v in rates.items() if v > self.cfg.max_rate_per_1000]
        if views_cap is not None and views_cap > self.cfg.max_certified_views:
            bad.append(R.item("AMOUNT_OUT_OF_RANGE", f"max_paid_views_per_clip is above FIN_MAX_CERTIFIED_VIEWS "
                                                     f"{self.cfg.max_certified_views}"))
        if bad:
            raise InvalidReasons("amount out of range", bad)

    @staticmethod
    def _rc_weakening(card: dict, versions: list[dict], now) -> list[str]:
        """Why publishing ``card`` raises exposure against the version PUBLISHED NOW (not the one in force when the
        proposal was drafted -- fix 18, stale-base sweep)."""
        prev = max((v for v in versions if v["status"] == "published"), key=lambda v: v["version"], default=None)
        weak = []
        if prev:
            if any(M.D(card["creator_rate_per_1000"][t]) > M.D(prev["creator_rate_per_1000"][t])
                   for t in card["creator_rate_per_1000"]):
                weak.append("creator_rate_raised")
            if card["max_paid_views_per_clip"] > prev["max_paid_views_per_clip"]:
                weak.append("paid_view_cap_raised")
            if parse_iso(card["effective_at"]) < parse_iso(prev["effective_at"]):
                weak.append("effective_earlier_than_previous_version")
        if parse_iso(card["effective_at"]) < now:
            weak.append("backdated_effective_at")
        return weak

    def _rc_for_campaign(self, campaign_id: str) -> list[dict]:
        return [v for v in self.db["rate_cards"].values() if v["campaign_id"] == campaign_id]

    def propose_rate_card(self, request_id: str, body: dict) -> dict:
        with self.lock:
            key, h, ent = self._idem("andre", request_id, "rate-cards/proposals", body)
            if ent:
                return ent["response"]
            self.require_rules()
            now = self._now()
            doc_id = body.get("doc_id") or rid("rc", body["campaign_id"], request_id)
            existing = self._rc_versions(doc_id)
            if body.get("doc_id") and not existing:
                raise NotFound("no such rate card document")
            if existing and existing[0]["campaign_id"] != body["campaign_id"]:
                raise Invalid("a rate card document belongs to one campaign")
            open_same = [p for p in self.db["rc_proposals"].values() if p["doc_id"] == doc_id and p["status"] == "open"]
            version = (existing[-1]["version"] if existing else 0) + 1 + len(open_same)
            rates = {t: M.fmt(body["creator_rate_per_1000"][t]) for t in ("T0", "T1", "T2", "T3")}
            self._amount_caps({f"creator_rate_per_1000.{t}": M.D(v) for t, v in rates.items()},
                              body["max_paid_views_per_clip"])
            card = {"doc_id": doc_id, "version": version, "campaign_id": body["campaign_id"],
                    "creator_rate_per_1000": rates, "max_paid_views_per_clip": body["max_paid_views_per_clip"],
                    "effective_at": iso(parse_iso(body["effective_at"]))}
            card_sha = sha(card)
            weak = self._rc_weakening(card, existing, now)
            pid = rid("rcp", "andre", request_id)
            p = {"proposal_id": pid, **card, "sha256": card_sha, "status": "open", "created_at": iso(now),
                 "weakening": bool(weak), "weakening_reasons": weak}
            p["content_sha256"] = sha({k: v for k, v in p.items() if k not in ("status",)})
            op = Op(self, pid, "andre", doc_id)
            op.record(derived_id("rcp", pid, p["content_sha256"]), "rules_proposal_created", "andre", doc_id,
                      {"proposal_id": pid, "doc_id": doc_id, "version": version, "sha256": card_sha,
                       "weakening": p["weakening"]}, f"Rate card {doc_id} v{version} proposed")
            op.put("rc_proposals", pid, p)
            resp = self._idem_add(op, key, h, {"proposal": p, "ledger_event_ids": op.events, "request_id": request_id})
            self._commit(op)
            return resp

    def decide_rate_cards(self, request_id: str, decisions: list[dict]) -> dict:
        with self.lock:
            key, h, ent = self._idem("andre", request_id, "rate-cards/decisions", decisions)
            if ent:
                return ent["response"]
            self.require_rules()
            ids = [d["proposal_id"] for d in decisions]
            if len(set(ids)) != len(ids):
                raise Invalid("a proposal may appear only once per decision call")
            chosen = []
            for d in decisions:
                p = self.db["rc_proposals"].get(d["proposal_id"])
                if p is None:
                    raise NotFound(f"no rate card proposal {d['proposal_id']}")
                if p["status"] != "open":
                    raise Conflict(f"proposal {d['proposal_id']} is already {p['status']}")
                if d["content_sha256"] != p["content_sha256"]:
                    raise Conflict(f"proposal {d['proposal_id']} changed since you read it; nothing was applied")
                # stale-base sweep (fix 18): re-judge against the version published NOW, including versions this
                # same call publishes before it
                published_now = [v for v in self._rc_versions(p["doc_id"]) if v["status"] == "published"] + \
                    [q for dd, q in chosen if dd["decision"] == "approve" and q["doc_id"] == p["doc_id"]]
                now_weak = sorted(set(p["weakening_reasons"]) |
                                  set(self._rc_weakening(p, [{**q, "status": "published"} for q in published_now],
                                                         self._now())))
                if d["decision"] == "approve" and now_weak and d.get("acknowledge_weakening") is not True:
                    raise Invalid(f"approval raises exposure ({', '.join(now_weak)}); approving needs "
                                  "acknowledge_weakening: true. Nothing was applied")
                chosen.append((d, p))
            now = iso(self._now())
            op = Op(self, f"rcd|{request_id}", "andre", "rate_cards")
            published = []
            for d, p in chosen:
                op.put("rc_proposals", p["proposal_id"], {**p, "status": "approved" if d["decision"] == "approve"
                                                          else "rejected", "decided_at": now})
                if d["decision"] != "approve":
                    continue
                if f"{p['doc_id']}|{p['version']}" in self.db["rate_cards"]:
                    raise Conflict(f"rate card {p['doc_id']} v{p['version']} already exists (stale proposal)")
                card = {k: p[k] for k in ("doc_id", "version", "campaign_id", "creator_rate_per_1000",
                                          "max_paid_views_per_clip", "effective_at", "sha256")}
                card.update(status="published", approved_by="andre", approved_at=now,
                            acknowledged_weakening=d.get("acknowledge_weakening") is True)
                op.record(derived_id("rcpub", p["doc_id"], p["version"], p["sha256"]), "rate_card_published", "andre",
                          p["doc_id"], {"doc_id": p["doc_id"], "version": p["version"], "sha256": p["sha256"],
                                        "campaign_id": p["campaign_id"], "weakening": p["weakening"]},
                          f"Andre published rate card {p['doc_id']} v{p['version']}")
                op.put("rate_cards", f"{p['doc_id']}|{p['version']}", card)
                published.append({"doc_id": p["doc_id"], "version": p["version"], "sha256": p["sha256"]})
            resp = self._idem_add(op, key, h, {"decided": len(chosen), "published": published,
                                               "ledger_event_ids": op.events, "request_id": request_id})
            self._commit(op)
            return resp

    def rate_card_meta(self, doc_id: str, version: int) -> dict:
        with self.lock:
            v = self.db["rate_cards"].get(f"{doc_id}|{version}")
            if v is None:
                raise NotFound("no such rate card version")
            return {"doc_id": doc_id, "version": version, "published": v["status"] == "published", "sha256": v["sha256"],
                    "campaign_id": v["campaign_id"], "effective_at": v["effective_at"],
                    "rules_pinned": self.rules_pinned}

    def rate_card_document(self, doc_id: str, version: int) -> dict:
        with self.lock:
            v = self.db["rate_cards"].get(f"{doc_id}|{version}")
            if v is None:
                raise NotFound("no such rate card version")
            return dict(v)

    # ================================================================== profiles (§B.3)

    def put_profile(self, request_id: str, campaign_id: str, body: dict) -> dict:
        with self.lock:
            key, h, ent = self._idem("andre", request_id, f"profile/{campaign_id}", body)
            if ent:
                return ent["response"]
            self.require_rules()
            if body.get("account_title") and banned_words_in(body["account_title"]):
                raise InvalidReasons("account title refused", [R.item("BANNED_WORD", "custody wording in an account "
                                                                                      "title (escrow/trust/FBO)")])
            self._amount_caps({"client_rate_per_1000": M.D(body["client_rate_per_1000"])}, None)
            cards = [v for v in self._rc_versions(body["rate_card_doc_id"]) if v["status"] == "published"]
            if not cards or cards[0]["campaign_id"] != campaign_id:
                raise Refused("no published rate card of this campaign", [R.item("RATE_CARD_MISSING",
                                                                                 "publish the campaign's rate card first")])
            old = self.db["profiles"].get(campaign_id)
            if old and old["client_id"] != body["client_id"]:
                raise Invalid("a campaign belongs to one client")
            now = iso(self._now())
            prof = {"campaign_id": campaign_id, "client_id": body["client_id"],
                    "order_form": dict(body["order_form"]), "budget": M.fmt(body["budget"]),
                    "client_rate_per_1000": M.fmt(body["client_rate_per_1000"]),
                    "rate_card_doc_id": body["rate_card_doc_id"],
                    "status": old["status"] if old and old["status"] in ("funded", "paused", "closing", "closed")
                    else "approved", "approved_by": "andre", "approved_at": now,
                    "version": (old["version"] + 1) if old else 1,
                    "account_title": C.DEPOSITS_ACCOUNT_TITLE}
            op = Op(self, f"prof|{request_id}", "andre", campaign_id)
            op.record(derived_id("prof", campaign_id, prof["version"], sha(prof)), "campaign_profile_approved", "andre",
                      campaign_id, {"campaign_id": campaign_id, "version": prof["version"], "sha256": sha(prof),
                                    "budget": prof["budget"]}, f"Andre approved commercial profile v{prof['version']}")
            op.put("profiles", campaign_id, prof)
            resp = self._idem_add(op, key, h, {"profile": prof, "ledger_event_ids": op.events, "request_id": request_id})
            self._commit(op)
            return resp

    @staticmethod
    def _refuse_test_client(client_id: str) -> None:
        """ADR 0028, AEGIS r2 N-L7: a ``zz-test-`` client (the client acceptance runbook's test client) is never
        billed."""
        if str(client_id).casefold().startswith(TEST_CLIENT_PREFIX):     # AEGIS r3 N3-L6: any letter case
            raise Conflict(f"{TEST_CLIENT_PREFIX}* is a test client: it is never billed (no billing profile, no "
                           "invoice)")

    def put_billing_profile(self, request_id: str, client_id: str, body: dict) -> dict:
        self._refuse_test_client(client_id)
        with self.lock:
            key, h, ent = self._idem("andre", request_id, f"billing/{client_id}", body)
            if ent:
                return ent["response"]
            self.require_rules()
            prof = {"client_id": client_id, "entity": body["entity"], "payment_method": body["payment_method"],
                    "msa": dict(body["msa"]), "approved_by": "andre", "approved_at": iso(self._now())}
            op = Op(self, f"bprof|{request_id}", "andre", client_id)
            op.record(derived_id("bprof", client_id, sha(prof)), "campaign_profile_approved", "andre", client_id,
                      {"client_id": client_id, "entity": prof["entity"], "sha256": sha(prof)},
                      "Andre approved a client billing profile")
            op.put("client_profiles", client_id, prof)
            resp = self._idem_add(op, key, h, {"billing_profile": prof, "ledger_event_ids": op.events,
                                               "request_id": request_id})
            self._commit(op)
            return resp

    def _legal(self, g: Gather, ref: dict, client_id: str, entity: str) -> LegalAnswer:
        """Legal (37) confirms the contract: in force, this hash, this entity's, and accepted by THIS client."""
        legal = self.ports.legal
        args = (ref["doc_id"], legal_version(ref["version"]), ref["doc_sha256"], ref["acceptance_id"],
                f"client:{client_id}", entity)
        ans = g.call("legal_37", "document_status", args, lambda: legal.document_status(*args), LegalAnswer(False))
        return ans if isinstance(ans, LegalAnswer) else LegalAnswer(False)

    def _renewal(self, ans: LegalAnswer) -> dict:
        """ADR 0022: the contract's renewal reminder for Andre (never a gate here)."""
        soon = None
        if ans.renew_by and ans.renewal_lapsed is False:
            try:
                soon = parse_iso(ans.renew_by) - self._now() <= timedelta(days=CONTRACT_RENEWAL_WARN_DAYS)
            except ValueError:
                soon = None
        return {"renew_by": ans.renew_by, "renewal_due_soon": soon, "renewal_lapsed": ans.renewal_lapsed}

    def _legal_reasons(self, g: Gather, ref: dict, what: str, client_id: str, entity: str,
                       renewal: Optional[dict] = None, *, require_sow: bool = False) -> list[dict]:
        ans = self._legal(g, ref, client_id, entity)
        if renewal is not None and ans.available:
            renewal[what] = self._renewal(ans)
        if not ans.available:
            return [R.item("DEPENDENCY_UNAVAILABLE:legal_37", f"Legal (37) cannot confirm the {what}", rule="FIN-29")]
        out = []
        if ans.version_basis_in_force is False:
            # AEGIS r2 N6: the version is fine as a document; what Legal no longer counts is its approval basis
            out.append(R.item("LEGAL_NOT_CURRENT", f"the {what}'s approval basis is not in force at Legal: the founder "
                                                   "approval path (LG-20) is closed; Andre reviews it at Legal"))
        elif not ans.current and ans.renewal_lapsed:
            out.append(R.item("LEGAL_NOT_CURRENT", f"the {what} version's renewal date passed on "
                                                   f"{(ans.renew_by or '')[:10]}: Andre renews it at Legal"))
        elif not ans.current:
            out.append(R.item("LEGAL_NOT_CURRENT", f"the {what} version is not current at Legal"))
        if ans.acceptance_basis_in_force is False:
            out.append(R.item("LEGAL_NOT_CURRENT", f"the {what} acceptance's evidence basis is not in force at Legal: "
                                                   "the CQ-19 founder determination it was recorded under has ended "
                                                   "or LG-20 is closed; the client accepts again"))
        elif not ans.acceptance_matches:
            out.append(R.item("LEGAL_NOT_CURRENT", f"the {what} acceptance does not match this document, hash and "
                                                   "client"))
        if require_sow and (ans.doc_type != "sow" or ans.acceptance_via != "client_portal"):
            out.append(R.item("LEGAL_NOT_CURRENT", "a service invoice requires an accepted SOW recorded by the "
                              "client acceptance page", rule="FIN-29"))
        return out

    def _activation(self, g: Gather, client_id: str) -> ClientActivation:
        """ADR 0024: Compliance's CURRENT activation decision for the client (fail closed: anything else is a NO)."""
        cmp_ = self.ports.compliance
        ans = g.call("compliance_38", "client_activation", (client_id,), lambda: cmp_.client_activation(client_id),
                     ClientActivation(False))
        return ans if isinstance(ans, ClientActivation) else ClientActivation(False)

    @staticmethod
    def _activation_reasons(act: ClientActivation, full: bool = False) -> list[dict]:
        """``full``: Compliance's own reason text (Andre's routes and the hold record only Andre reads). Every other
        caller gets a generic "compliance hold" (AEGIS r8: never whether it rests on sanctions)."""
        if not act.available:
            return [R.item("DEPENDENCY_UNAVAILABLE:compliance_38",
                           "Compliance (38) cannot confirm the client's activation: refused")]
        if not act.allowed:
            if not full:
                return [R.item("COMPLIANCE_NOT_ACTIVATED", "no current Compliance activation for this client "
                                                           "(compliance hold)")]
            first = act.reasons[0] if act.reasons else "no current ALLOW"
            return [R.item("COMPLIANCE_NOT_ACTIVATED", f"no current Compliance activation for this client: {first}")]
        return []

    def _fundable_reasons(self, g: Gather, campaign_id: str) -> list[dict]:
        prof = self.db["profiles"].get(campaign_id)
        if prof is None:
            return [R.item("CAMPAIGN_NOT_FUNDED", "no Andre-approved commercial profile for this campaign")]
        out = self._counsel_reasons("FIN-CQ-01")
        out += self._legal_reasons(g, prof["order_form"], "order form", prof["client_id"], "zbc")
        if prof["status"] in ("paused", "closing", "closed"):
            out.append(R.item("CAMPAIGN_NOT_FUNDED", f"campaign is {prof['status']}"))
        return out

    def billing_readiness(self, principal: str, client_id: str) -> dict:
        g = Gather(self, f"bready|{client_id}|{iso(self._now())}", "intel_02_receivables", client_id)
        unmet = list(self._rules_reasons())
        unmet += self._activation_reasons(self._activation(g, client_id))     # ADR 0024: the Compliance hard gate
        renewal: dict = {}
        prof = self.db["client_profiles"].get(client_id)
        if prof is None:
            unmet.append(R.item("LEGAL_NOT_CURRENT", "no Andre-approved client billing profile (entity, payment method, "
                                                     "MSA)"))
        else:
            unmet += self._legal_reasons(g, prof["msa"], "MSA", client_id, prof["entity"], renewal)
            if prof["payment_method"] not in I2.PAYMENT_METHODS:
                unmet.append(R.item("CARD_DISABLED", "payment method must be ACH or wire"))
            if prof["entity"] == "zbc":
                camps = [c for c, p in self.db["profiles"].items() if p["client_id"] == client_id]
                if not camps:
                    unmet.append(R.item("CAMPAIGN_NOT_FUNDED", "no ZBC campaign commercial profile for this client"))
                elif all(self._fundable_reasons(g, c) for c in camps):
                    unmet += self._fundable_reasons(g, camps[0])
        unmet += [R.item("TAX_TREATMENT_UNVERIFIED", TAX_DETERMINATION_MISSING, obligation_id="FIN-CQ-11")
                  for x in self._counsel_reasons("FIN-CQ-11")]
        unmet = R.dedupe(unmet)
        extra = {}
        if principal == "andre":
            # RTM-06: Andre sees which rules every client activation relies on expire soon (Compliance readiness)
            cmp_ = self.ports.compliance
            ans = g.call("compliance_38", "rule_expiry", (), lambda: cmp_.rule_expiry(), None) \
                if hasattr(cmp_, "rule_expiry") else None
            extra["compliance_rule_expiry"] = ans if isinstance(ans, dict) else {"available": False}
        return {**extra, "client_id": client_id, "allowed": not unmet, "unmet": R.lines(unmet), "reasons": unmet,
                "detail": "billing ready" if not unmet else f"{len(unmet)} requirement(s) unmet",
                "contract_renewal": renewal, "rules_pinned": self.rules_pinned, "ledger_event_ids": g.events}

    # ================================================================== ADR 0024: per-jurisdiction sales (nexus)

    NEXUS_ROW = "US-SALESTAX-NEXUS"
    NEXUS_MEMO = "MEMO-FIN-CQ-11-2026-10-30"

    @staticmethod
    def _nexus_thresholds(params: Optional[dict]) -> Optional[dict]:
        """The Compliance row's parameters as {alert_ratio, default, overrides}; None when anything is malformed."""
        try:
            if not isinstance(params["alert_ratio"], str):
                raise ValueError("ratio")
            ratio = Decimal(params["alert_ratio"])

            def one(t: dict) -> dict:
                tx = t.get("transactions")
                if tx is not None and (isinstance(tx, bool) or not isinstance(tx, int) or tx < 1):
                    raise ValueError("transactions")
                sales = M.D(t["sales_usd"])
                if sales <= 0:
                    raise ValueError("sales")
                return {"sales_usd": sales, "transactions": tx, "source": t.get("source")}
            default = one(params["default"])
            default["source"] = params.get("default_source")
            overrides = {k: one(v) for k, v in (params.get("overrides") or {}).items()}
            if not (0 < ratio <= 1):
                raise ValueError("ratio")
            checks = params.get("check_before_first_client") or {}
            if not isinstance(checks, dict) or not all(isinstance(k, str) and isinstance(v, str) and v
                                                       for k, v in checks.items()):
                raise ValueError("checks")
            return {"alert_ratio": ratio, "default": default, "overrides": overrides, "checks": checks}
        except (KeyError, TypeError, ValueError, AttributeError, ArithmeticError, M.MoneyError):
            return None

    def sales_tax_nexus(self) -> dict:
        """Invoiced totals per client state/territory (as Compliance recorded it at invoice approval) for the trailing
        12 months, the calendar year and the previous calendar year, each against its economic-nexus threshold from Compliance's register row
        US-SALESTAX-NEXUS; a jurisdiction at or above ``alert_ratio`` (75%) of either limit is FLAGGED (memo
        MEMO-FIN-CQ-11-2026-10-30: register before the threshold is crossed). Counted: invoices issued, paid or
        returned (never drafts or voids), by ``issued_at``. Thresholds unreadable -> every jurisdiction with sales is
        flagged; invoices with no recorded jurisdiction are their own flagged bucket ``unknown``."""
        now = self._now()
        today = now.date()
        g = Gather(self, f"nexus|{iso(now)}", "intel_02_receivables", "sales-tax-nexus")
        cmp_ = self.ports.compliance
        ans = g.call("compliance_38", "row_parameters", (self.NEXUS_ROW,),
                     lambda: cmp_.row_parameters(self.NEXUS_ROW), RegisterParameters(False, self.NEXUS_ROW))
        th = self._nexus_thresholds(ans.parameters) if isinstance(ans, RegisterParameters) and ans.available else None
        with self.lock:
            invoices = [dict(v) for v in self.db["invoices"].values()
                        if v["status"] in ("issued", "paid", "returned") and v.get("issued_at")]
        # AEGIS F-11: the previous calendar year too (most states test the current OR the previous year)
        windows = {"trailing_12_months": (today - timedelta(days=365), today),
                   "calendar_year": (date(today.year, 1, 1), today),
                   "previous_calendar_year": (date(today.year - 1, 1, 1), date(today.year - 1, 12, 31))}
        starts = windows
        buckets: dict[str, dict] = {}
        with M.money_context():
            for inv in invoices:
                day = parse_iso(inv["issued_at"]).date()
                code = inv.get("client_jurisdiction") or "unknown"
                b = buckets.setdefault(code, {p: {"sales": M.D("0.00"), "transactions": 0} for p in starts})
                for period, (start, end) in windows.items():
                    if start <= day <= end:
                        b[period]["sales"] += M.D(inv["total"])
                        b[period]["transactions"] += 1
            rows, flagged = [], []
            for code in sorted(buckets):
                b = buckets[code]
                check = th["checks"].get(code) if th else None
                # ADR 0024 (12:51 update): a territory with no verified threshold gets no number, only its check
                t = None if check else ((th["overrides"].get(code) or th["default"]) if th else None)
                item = {"jurisdiction": code, "threshold": None if t is None else
                        {"sales_usd": M.fmt(t["sales_usd"]), "transactions": t["transactions"], "source": t["source"]},
                        "flag_reasons": []}
                for period in starts:
                    v = b[period]
                    rec = {"sales_usd": M.fmt(v["sales"]), "transactions": v["transactions"],
                           "sales_ratio": None, "transactions_ratio": None}
                    if t is not None:
                        rec["sales_ratio"] = f"{(v['sales'] / t['sales_usd']).quantize(_RATIO):f}"
                        if v["sales"] >= th["alert_ratio"] * t["sales_usd"]:
                            item["flag_reasons"].append(f"{period}: sales at {rec['sales_ratio']} of the threshold")
                        if t["transactions"]:
                            ratio = Decimal(v["transactions"]) / Decimal(t["transactions"])
                            rec["transactions_ratio"] = f"{ratio.quantize(_RATIO):f}"
                            if ratio >= th["alert_ratio"]:
                                item["flag_reasons"].append(f"{period}: {v['transactions']} transactions, at "
                                                            f"{rec['transactions_ratio']} of the threshold")
                    item[period] = rec
                if check:
                    item["flag_reasons"].append(check)
                if code == "unknown":
                    item["flag_reasons"].append("invoices with no recorded client jurisdiction (issued before ADR 0024"
                                                " or without a Compliance activation): assign them by hand")
                elif t is None and not check and any(b[p]["transactions"] for p in starts):
                    item["flag_reasons"].append("thresholds unavailable from Compliance: review by hand")
                item["flagged"] = bool(item["flag_reasons"])
                if item["flagged"]:
                    flagged.append(code)
                rows.append(item)
        return {"as_of": iso(now), "memo_ref": self.NEXUS_MEMO,
                "thresholds": {"available": th is not None, "obligation_id": self.NEXUS_ROW,
                               "row_status": ans.effective_status if isinstance(ans, RegisterParameters) else "unknown",
                               "source_url": ans.source_url if isinstance(ans, RegisterParameters) else None,
                               "alert_ratio": f"{th['alert_ratio']:f}" if th else None,
                               # jurisdictions with no verified threshold: what to check before the first client there
                               "check_before_first_client": dict(sorted(th["checks"].items())) if th else None},
                "periods": {p: {"from": a.isoformat(), "to": b.isoformat()} for p, (a, b) in windows.items()},
                "jurisdictions": rows, "flagged": flagged, "ledger_event_ids": g.events}

    def budget_view(self, campaign_id: str) -> dict:
        with self.lock:
            prof = self.db["profiles"].get(campaign_id)
            if prof is None:
                raise NotFound("no commercial profile for this campaign")
            remaining = self.bal("2010", f"campaign:{campaign_id}")
            budget = M.D(prof["budget"])
            rate = M.D(prof["client_rate_per_1000"])
            if prof["status"] not in ("funded",) or remaining <= 0:
                state = "exhausted"
            elif remaining * 10 < budget:
                state = "near_exhausted"
            else:
                state = "open"
            with M.money_context():
                est = int((remaining * 1000 / rate).to_integral_value(rounding="ROUND_FLOOR")) if remaining > 0 else 0
            return {"campaign_id": campaign_id, "budget_state": state, "remaining_views_estimate": est,
                    "rules_pinned": self.rules_pinned}

    # ================================================================== invoices (§B.9, §C.2)

    def draft_invoice(self, principal: str, request_id: str, body: dict) -> dict:
        self._refuse_test_client(body.get("client_id"))
        if principal == "audit_desk":
            with self._desk_drafting(request_id):
                return self._draft_invoice(principal, request_id, body)
        return self._draft_invoice(principal, request_id, body)

    def _draft_invoice(self, principal: str, request_id: str, body: dict) -> dict:
        sow_number = None
        if principal == "audit_desk":
            known, sow_number = self._desk_draft_check(request_id, body)
            if known is not None:
                return known
        new = {"invoice_id": rid("inv", principal, request_id), "entity": body["entity"], "kind": body["kind"],
               "client_id": body["client_id"], "legal_ref": body["legal_ref"], "drafted_by": principal,
               "lines": [{"line_code": x["line_code"], "amount": M.fmt(I2.line_amount(x))} for x in body["lines"]]}
        said = {} if new["invoice_id"] in self.db["invoices"] else self._ask_orders(
            Gather(self, f"draft-orders|{principal}|{request_id}|{iso(self._now())}", "intel_02_receivables",
                   body["client_id"]), new, own=principal != "audit_desk")
        if principal == "audit_desk":                # ``_desk_draft_check``: exactly the price, asked a moment ago
            said.setdefault(self._sow_ref(new), SowPrice(True, True, True, M.fmt(I2.lines_total(body["lines"])), sow_number))
        with self.lock:
            if principal == "audit_desk":
                known = self._desk_known_draft(request_id, body)                 # again, under the lock that drafts
                if known is not None:
                    return known
            key, h, ent = self._idem(principal, request_id, "invoices", body)
            if ent:
                return ent["response"]
            self.require_rules()
            problems = I2.text_problems({"lines": [l.get("description") for l in body["lines"]],
                                         "notes": body.get("notes"), "template_vars": body.get("template_vars")})
            codes = I2.LINE_CODES[body["entity"]]
            for i, l in enumerate(body["lines"]):
                if l["line_code"] not in codes:
                    problems.append(R.item("JOURNAL_INVALID" if body["entity"] == "zbm" else "ENTITY_MIX",
                                           f"line {i + 1}: {l['line_code']} is not a {body['entity']} line code"))
            if "card" in body["payment_methods"]:
                problems += I2.card_problems([l["line_code"] for l in body["lines"]], I2.lines_total(body["lines"]),
                                             self.cfg.card_prepayments, self.cfg.card_max_invoice)
            if body["kind"] == I2.MEDIA_KIND or any(l["line_code"] in I2.MEDIA_LINE_CODES for l in body["lines"]):
                problems.append(R.item("JOURNAL_INVALID", "media invoices are drafted from a media buy "
                                                          "(POST /fin/v1/media-buys), never by a caller"))
            if body["entity"] == "zbc" and (body["kind"] != "campaign_deposit" or not body.get("campaign_id")):
                problems.append(R.item("ENTITY_MIX", "a ZBC invoice is a campaign deposit invoice naming its campaign"))
            if body["entity"] == "zbm" and body["kind"] == "campaign_deposit":
                problems.append(R.item("ENTITY_MIX", "campaign deposits are ZBC's, never ZBM's"))
            problems += I2.recurring_problems({"kind": body["kind"], "recurring": body.get("recurring")})
            if I2.lines_total(body["lines"]) > self.cfg.max_invoice_total:
                # RTM-09: no invoice above the configured maximum (a wire would match it with no ceiling)
                problems.append(R.item("AMOUNT_OUT_OF_RANGE", f"INVOICE_ABOVE_MAXIMUM: the total is above the maximum "
                                                              f"of {M.fmt(self.cfg.max_invoice_total)} "
                                                              "(FIN_MAX_INVOICE_TOTAL)"))
            if problems:
                raise InvalidReasons("invoice draft refused", R.dedupe(problems))
            total = I2.lines_total(body["lines"])
            now = self._now()
            iid = rid("inv", principal, request_id)
            try:
                check = self._order_rule(new, said)
            except Unavailable:
                if principal == "audit_desk":
                    raise
                check = self._signed_price(new, said)
                # Legal is silent: a draft bills nobody, and Andre's approval asks again and waits for the answer
            inv = {"invoice_id": iid, "entity": body["entity"], "client_id": body["client_id"],
                   "campaign_id": body.get("campaign_id"), "kind": body["kind"],
                   "lines": [{"line_code": l["line_code"], "quantity": l["quantity"], "unit_price": M.fmt(l["unit_price"]),
                              "amount": M.fmt(I2.line_amount(l)), "description": l.get("description")}
                             for l in body["lines"]],
                   "total": M.fmt(total), "currency": "USD", "payment_methods": sorted(set(body["payment_methods"])),
                   "due_days": body["due_days"], "legal_ref": dict(body["legal_ref"]),
                   "recurring": ({k: (v.isoformat() if isinstance(v, date) else v)
                                  for k, v in body["recurring"].items()} if body.get("recurring") else None),
                   "notes_sha256": sha_text(body["notes"]) if body.get("notes") else None,
                   "template_vars": body.get("template_vars"), "drafted_by": principal, "drafted_at": iso(now),
                   "status": "draft", "tax_treatment": {"status": "verified" if self.counsel_verified("FIN-CQ-11")
                                                        else "unverified", "basis_row": "FIN-CQ-11"}}
            sow_number = sow_number or next((a.sow_number for k, a in said.items() if k[3] == body["legal_ref"]["acceptance_id"]
                                             and a.available), None)
            if sow_number:
                inv["sow_number"] = sow_number
            inv["content_sha256"] = sha({k: v for k, v in inv.items() if k not in ("status", "tax_treatment")})
            if check:                                # what it was held against, or why not: no part of the invoice's content
                inv["price_check"] = check
            op = Op(self, f"inv|{iid}", "intel_02_receivables", iid)
            op.record(derived_id("invd", iid), "invoice_drafted", "intel_02_receivables", iid,
                      {"invoice_id": iid, "entity": inv["entity"], "kind": inv["kind"], "total": inv["total"],
                       "content_sha256": inv["content_sha256"]}, f"Invoice drafted: {inv['total']} ({inv['kind']})")
            self._injection(op, {"notes": body.get("notes"), "lines": [l.get("description") for l in body["lines"]]})
            op.put("invoices", iid, inv)
            resp = self._idem_add(op, key, h, {"invoice": inv, "ledger_event_ids": op.events, "request_id": request_id})
            self._commit(op)
            return resp

    def decide_invoice(self, request_id: str, invoice_id: str, body: dict) -> dict:
        key, h, ent = self._idem("andre", request_id, f"invoice/{invoice_id}", body)
        if ent:
            return ent["response"]
        inv = self.db["invoices"].get(invoice_id)
        if inv is None:
            raise NotFound("no such invoice")
        if body["decision"] == "approve":
            self._refuse_test_client(inv["client_id"])
        g = Gather(self, f"invdec|{request_id}", "intel_02_receivables", invoice_id)
        reasons = list(self._rules_reasons())
        act = ClientActivation(False)
        if body["decision"] == "approve" and not reasons:
            # ADR 0024: no invoice is approved or issued without Compliance's current ALLOW for the client
            act = self._activation(g, inv["client_id"])
            reasons += self._activation_reasons(act, full=True)      # Andre's decision route
            reasons += self._legal_reasons(g, inv["legal_ref"], "contract (MSA/order form/SOW)", inv["client_id"],
                                           inv["entity"], require_sow=inv["kind"] == "service")
            reasons += [R.item("TAX_TREATMENT_UNVERIFIED", TAX_DETERMINATION_MISSING,
                               obligation_id="FIN-CQ-11")] if not self.counsel_verified("FIN-CQ-11") else []
            if inv["kind"] == "campaign_deposit":
                reasons += self._fundable_reasons(g, inv["campaign_id"])
            if inv["kind"] in I2.RECURRING_KINDS:
                reasons += self._rows_reasons(g, ("US-ROSCA",), "FIN-22")
                reasons += self._counsel_reasons("FIN-CQ-10")
                reasons += I2.recurring_problems(inv)
        said = self._ask_orders(g, inv) if body["decision"] == "approve" and not reasons else {}
        if self._legal_owes(inv, said):
            reasons.append(R.item("DEPENDENCY_UNAVAILABLE:legal_37", "Legal (37) cannot say for which order and at what "
                                                                     "price this SOW was accepted", rule="FIN-29"))
        with self.lock:
            inv = self.db["invoices"][invoice_id]
            if inv["status"] != "draft":
                raise Conflict(f"invoice is already {inv['status']}")
            if body["content_sha256"] != inv["content_sha256"]:
                raise Conflict("invoice changed since you read it (content_sha256 mismatch)")
            if reasons:
                raise Refused("invoice cannot be issued", R.dedupe(reasons), ledger_event_ids=g.events)
            if body["decision"] == "approve":
                check = self._order_rule(inv, said)
                if check:
                    inv = {**inv, "price_check": check}
            now = self._now()
            op = Op(self, f"invdec|{request_id}", "andre", invoice_id, g)
            if body["decision"] == "reject":
                new = {**inv, "status": "void", "decided_at": iso(now)}
                op.record(derived_id("invr", invoice_id), "invoice_approved", "andre", invoice_id,
                          {"invoice_id": invoice_id, "decision": "reject"}, "Andre rejected an invoice draft")
                if inv["kind"] == I2.MEDIA_KIND:
                    buy = self.db["media_buys"][inv["media_buy_id"]]
                    op.put("media_buys", buy["buy_id"], {**buy, "status": "cancelled", "cancelled_at": iso(now)})
            else:
                # ADR 0031: calendar terms start on Finance's LA day at the captured issuance instant.
                due = (now.astimezone(LA).date() + timedelta(days=inv["due_days"])).isoformat()
                new = {**inv, "status": "issued", "approved_by": "andre", "issued_at": iso(now), "due_at": due,
                       # ADR 0024: where the client is (Compliance's activation), for the per-jurisdiction totals
                       "client_jurisdiction": act.jurisdiction, "compliance_ruling_id": act.ruling_id}
                op.record(derived_id("inva", invoice_id), "invoice_approved", "andre", invoice_id,
                          {"invoice_id": invoice_id, "content_sha256": inv["content_sha256"]}, "Andre approved an invoice")
                op.record(derived_id("invi", invoice_id), "invoice_issued", "intel_02_receivables", invoice_id,
                          {"invoice_id": invoice_id, "entity": inv["entity"], "total": inv["total"]},
                          f"Invoice issued: {inv['total']} ({inv['entity']})")
                if inv["entity"] == "zbm" and inv["kind"] == I2.MEDIA_KIND:
                    # F12: a media prepayment is a liability until the media runs (M2), per buy
                    amt = M.D(inv["total"])
                    try:
                        self._post(op, "zbm", [J.dr("1100", amt, f"client:{inv['client_id']}"),
                                               J.cr("2120", amt, f"buy:{inv['media_buy_id']}")],
                                   "F12", {"kind": "invoice", "id": invoice_id}, f"F12|{invoice_id}", approval_ref=request_id)
                    except PostingRefused as exc:
                        raise InvalidReasons("invoice posting refused", exc.reasons) from None
                elif inv["entity"] == "zbm":
                    credit = "2110" if inv["kind"] in ("retainer",) else "4110"
                    amt = M.D(inv["total"])
                    try:
                        self._post(op, "zbm", [J.dr("1100", amt, f"client:{inv['client_id']}"),
                                               J.cr(credit, amt, f"client:{inv['client_id']}" if credit == "2110" else None)],
                                   "F11", {"kind": "invoice", "id": invoice_id}, f"F11|{invoice_id}", approval_ref=request_id)
                    except PostingRefused as exc:
                        raise InvalidReasons("invoice posting refused", exc.reasons) from None
            op.put("invoices", invoice_id, new)
            self._restate(op, invoice_id)            # a wire of exactly the price that came before the approval counts now
            new = op.get("invoices", invoice_id)
            resp = self._idem_add(op, key, h, {"invoice": new, "ledger_event_ids": op.events, "request_id": request_id})
            self._commit(op)
            return resp

    def _unpaid_service_original(self, inv: dict, expired: frozenset = frozenset()) -> dict:
        """Conservative proof of one untouched service receivable, under self.lock. ``expired``: its payment pages that Stripe
        itself said, in this very request, are expired and were never paid on (ADR 0061); without them any page refuses."""
        iid = inv["invoice_id"]
        if (inv.get("entity"), inv.get("kind"), inv.get("status"), inv.get("currency")) != \
                ("zbm", "service", "issued", "USD"):
            raise Conflict("only an issued unpaid ZBM service invoice can be voided")
        history_fields = ("paid_at", "returned_at", "refunded", "charged_back", "credited", "credit_notes",
                          "refund_due", "held_compliance", "held_compliance_history")
        if inv.get("page_try"):
            raise Conflict("a payment page was asked for and Stripe has not answered yet")
        if any(k in inv for k in history_fields):
            raise Conflict("invoice has payment, adjustment or hold history")
        if any(b.get("leg") == "stripe_unknown_session" and b.get("status") == "open"
               for b in self.db["breaks"].values()):
            raise Conflict("an unassessed Checkout payment requires external review before any invoice void")
        for coll in ("receipts", "stripe_sessions", "stripe_disputes", "disputes", "refunds", "client_receipts"):
            for rec in self.db[coll].values():
                if coll == "stripe_sessions" and rec.get("session_id") in expired:
                    continue
                hold = rec.get("held_compliance")
                if any(rec.get(field) == iid for field in ("invoice_id", "reference_token", "attributed_invoice_id")) or \
                        (isinstance(hold, dict) and hold.get("attributed_invoice_id") == iid):
                    raise Conflict("invoice has payment or Checkout history")
        candidates = [e for e in self.entries if e.get("entity") == "zbm" and
                      e.get("memo_code") == "F11" and e.get("source") == {"kind": "invoice", "id": iid}]
        if len(candidates) != 1:
            raise Conflict("invoice original posting is missing or ambiguous")
        original = candidates[0]
        try:
            amount = M.parse(inv["total"])
            valid_amount = amount > 0 and amount == I2.lines_total(inv["lines"])
        except (M.MoneyError, KeyError, TypeError):
            valid_amount = False
        if not valid_amount:
            raise Conflict("invoice amount cannot be verified")
        expected = [J.dr("1100", amount, f"client:{inv['client_id']}"), J.cr("4110", amount)]
        if original.get("lines") != expected or original.get("idempotency_key") != f"F11|{iid}" or \
                original.get("entry_sha256") != J.entry_sha256(original) or \
                self.entries_by_id.get(original["entry_id"]) != original or \
                self.entry_keys.get(("zbm", f"F11|{iid}")) != original["entry_id"]:
            raise Conflict("invoice original posting does not match the service receivable")
        after_original = False
        for entry in self.entries:
            if entry is original:
                after_original = True
                continue
            if entry.get("reverses_entry_id") == original["entry_id"] or \
                    entry.get("source") == {"kind": "invoice", "id": iid}:
                raise Conflict("invoice already has a journal adjustment")
            if after_original and entry.get("entity") == "zbm" and entry.get("memo_code") == "correction" and \
                    any(line.get("account") == "4110" or (line.get("account") == "1100" and
                        line.get("subledger") == f"client:{inv['client_id']}") for line in entry["lines"]):
                # Explicit-line corrections need not name the invoice. Revenue is not per-invoice;
                # a later 4110 correction is therefore ambiguous even if another client was intended.
                raise Conflict("later receivable or service revenue correction requires separate review")
        return original

    def _prove_pages_expired(self, request_id: str, invoice_id: str) -> frozenset:
        """ADR 0061: close every page of this invoice at Stripe and read each one back. Only if Stripe itself says of all of them
        that they are expired and nobody ever tried to pay is the answer their ids; tried or paid is a 409, not sure a 503. In
        the Stripe turn, outside the lock."""
        try:
            self._settle_page_try("andre", request_id, invoice_id)
        except Refused as exc:
            raise Unavailable("Stripe has not said whether another page was made; nothing was voided, ask again") from exc
        with self.lock:
            mine = [dict(s) for s in self._invoice_pages(invoice_id)]
            self._unpaid_service_original(self.db["invoices"][invoice_id], frozenset(s["session_id"] for s in mine))
        g = Gather(self, f"voidpages|{request_id}|{iso(self._now())}", "andre", invoice_id)
        self._close_pages(g, f"voidpages|{request_id}", invoice_id,
                          [s["session_id"] for s in mine if s["status"] in ("open", "invoice_paid")])
        port = self.ports.stripe_in
        for s in mine:
            sid = s["session_id"]
            a = g.call("stripe", "session", (sid,), lambda sid=sid: port.session(sid), StripeSession(False))
            if not (a.available and a.found and a.session_id == sid and a.livemode == self.cfg.stripe_livemode) \
                    or a.status not in ("complete", "expired"):
                raise Unavailable("Stripe did not say how a payment page of this invoice ended; nothing was voided, ask again",
                                  ledger_event_ids=g.events)
            if a.status != "expired" or a.payment_intent or s.get("payment_intent"):
                raise Conflict("the client paid or tried to pay on a page of this invoice; it is not voided")
        with self.lock:
            if self._invoice_marked(invoice_id, []):
                raise Conflict("Stripe reported something that is not read yet and may be about this invoice; ask again later")
        return frozenset(s["session_id"] for s in mine)

    def void_invoice(self, request_id: str, invoice_id: str, body: dict) -> dict:
        # Same order as Checkout: serialize creation through its final commit. No remote call unless ``close_pages`` asks for it.
        with self._stripe_turn("unpaid invoice void"):
            with self.lock:
                key, digest, ent = self._idem("andre", request_id, f"invoices/{invoice_id}/void", body)
                if ent:
                    return ent["response"]
                self.require_rules()
                inv = self.db["invoices"].get(invoice_id)
                if inv is None:
                    raise NotFound("no such invoice")
                if body["content_sha256"] != inv["content_sha256"]:
                    raise Conflict("invoice changed since you read it")
            pages = self._prove_pages_expired(request_id, invoice_id) if body.get("close_pages") else frozenset()
            with self.lock:
                inv = self.db["invoices"][invoice_id]
                if body["content_sha256"] != inv["content_sha256"]:
                    raise Conflict("invoice changed since you read it")
                original = self._unpaid_service_original(inv, pages)      # everything once more, under the lock that commits
                op = Op(self, f"invvoid|{request_id}", "andre", invoice_id)
                try:
                    reversal = self._post(op, "zbm", J.reversal_lines(original), "F11v",
                        {"kind": "invoice", "id": invoice_id}, f"F11v|{invoice_id}",
                        approval_ref=request_id, reverses=original["entry_id"])
                except PostingRefused as exc:
                    raise InvalidReasons("invoice void posting refused", exc.reasons) from None
                new = {**inv, "status": "void", "voided_at": iso(self._now()), "void_reason": body["reason"],
                       "void_entry_id": reversal["entry_id"]}
                op.record(derived_id("invvoid", invoice_id), "invoice_voided", "andre", invoice_id,
                          {"invoice_id": invoice_id, "reason": body["reason"],
                           "original_entry_id": original["entry_id"], "reversal_entry_id": reversal["entry_id"]},
                          "Founder voided an unpaid service invoice; no cash moved")
                op.put("invoices", invoice_id, new)
                response = self._idem_add(op, key, digest, {"invoice": new, "request_id": request_id,
                                                           "ledger_event_ids": op.events})
                self._commit(op)
                return response

    def get_invoice(self, invoice_id: str, full: bool = True) -> dict:
        """``full``: Andre's read. Every other caller sees only ``held`` for a Compliance hold, never its sanctions
        marker, reason or history (AEGIS r6)."""
        with self.lock:
            inv = self.db["invoices"].get(invoice_id)
            if inv is None:
                raise NotFound("no such invoice")
            if full:
                return dict(inv)
            out = {k: v for k, v in inv.items() if k not in ("held_compliance", "held_compliance_history",
                                                                  "page_try", "page_replaced", "no_since")}
            out["held"] = bool(inv.get("held_compliance"))
            return out

    def invoice_status(self, invoice_id: str) -> dict:
        """The narrow read for Search & Answer Intelligence (seo_02; AEGIS SEO Wave 3 M2): status, ownership and
        whether anything was refunded or charged back. Finance does not track which audit an invoice paid for."""
        with self.lock:
            inv = self.db["invoices"].get(invoice_id)
            if inv is None:
                raise NotFound("no such invoice")
            again = inv["entity"] == "zbm" and inv["kind"] != I2.MEDIA_KIND and inv["status"] == "paid" \
                and self._money_now(inv).price_is_here
            return {"invoice_id": inv["invoice_id"], "entity": inv["entity"], "client_id": inv["client_id"],
                    "kind": inv["kind"], "status": inv["status"], "currency": inv.get("currency", "USD"),
                    "paid_at": inv.get("paid_at"),
                    # P17: true while the price is not here because money went back; not for ever once he paid again
                    "refunded": bool(inv.get("refunded")) and M.D(inv["refunded"]) > 0 and not again,
                    "charged_back": bool(inv.get("charged_back")) and M.D(inv["charged_back"]) > 0 and not again,
                    # AEGIS r4: a payment held by Compliance is not releasable for delivery (seo-py: INVOICE_HELD)
                    "held": bool(inv.get("held_compliance"))}

    # ================================================================== bank statement lines (receipts)

    def bank_events(self, principal: str, request_id: str, lines: list[dict]) -> dict:
        # RTM-01: the clients whose invoices these lines would match are asked about at Compliance first (outside the
        # lock, as the Stripe path does); a line from a client that is not a current ALLOW is booked but HELD
        with self.lock:
            key, h, ent = self._idem(principal, request_id, "bank/events", lines)
            if ent:
                return ent["response"]
            would = set()
            for ln in lines:
                inv0 = I2.match_receipt(ln["amount"], ln.get("reference_token"), self.db["invoices"], ln["entity"])
                if inv0 is not None:
                    would.add(inv0["client_id"])
                att = self.db["invoices"].get(ln.get("reference_token") or "")
                if att is not None:
                    would.add(att["client_id"])      # AEGIS r10 R10-4: unapplied money that names a client too
        g_cmp = Gather(self, f"bank|{request_id}|compliance", "intel_02_receivables", "bank_feed")
        checks = {cid: self._client_check(g_cmp, cid) for cid in sorted(would)}
        with self.lock:
            key, h, ent = self._idem(principal, request_id, "bank/events", lines)
            if ent:
                return ent["response"]
            self.require_rules()
            # AEGIS (launch hardening) H1: every refusal a line can draw is checked BEFORE anything is posted, so a
            # bad line can never leave an earlier line's ledger events without their local record
            if any(ln["entity"] == "zbm" and ln["account"] == "1020" for ln in lines):
                raise Invalid("ZBM has no restricted deposits account (1020 is ZBC's)")
            period = self._today_la().isoformat()[:7]
            locked = {e for e in ("zbc", "zbm") if (e, period) in self._locked_periods()}
            if any(ln["entity"] in locked for ln in lines):           # AEGIS launch-hardening N3
                raise InvalidReasons("statement lines refused", [R.item(
                    "PERIOD_LOCKED", f"period {period} of {', '.join(sorted(locked))} is locked: nothing in this "
                    "batch was posted")])
            op = Op(self, f"bank|{request_id}", "intel_02_receivables", "bank_feed", g_cmp)
            results = []
            for ln in lines:
                rct = rid("rct", ln["txn_ref_sha256"])
                known = self._feed_confirms(op, ln)              # one register for everybody who reports money (K2)
                if known is not None:
                    results.append(known)
                    continue
                amt = ln["amount"]
                entity, acct = ln["entity"], ln["account"]
                if entity == "zbm" and acct == "1020":
                    raise Invalid("ZBM has no restricted deposits account (1020 is ZBC's)")
                inv = I2.match_receipt(amt, ln.get("reference_token"),
                                       {k: op.get("invoices", k) for k in self.db["invoices"]}, entity)
                ok_zbc = inv is not None and entity == "zbc" and acct == "1020" and inv["kind"] == "campaign_deposit"
                ok_zbm = inv is not None and entity == "zbm" and acct == "1010"
                if (ok_zbc or ok_zbm) and inv["client_id"] not in checks:
                    # matched only after an earlier line in this batch changed the books: not asked yet, so held
                    checks[inv["client_id"]] = ("unverified", "Compliance (38) was not asked about this client before "
                                                "the line was booked", None)
                check = checks.get(inv["client_id"]) if (ok_zbc or ok_zbm) else None
                src = {"kind": "receipt", "id": rct}
                if entity == "zbm":
                    src["on"] = str(ln["value_date"])
                try:
                    po = self._bank_stripe_payout(op, ln, amt, rct) if (inv is None and entity == "zbm"
                                                                         and acct == "1010") else None
                except PostingRefused as exc:
                    raise InvalidReasons("statement line could not be posted", exc.reasons) from None
                if po is not None:
                    # a Stripe payout already in the books (F13p): matched, never booked again as unapplied cash
                    op.put("receipts", rct, {"receipt_id": rct, "invoice_id": None, "entity": entity,
                                             "amount": M.fmt(amt), "method": "stripe_payout",
                                             "bank_txn_ref_sha256": ln["txn_ref_sha256"], "into_account": acct,
                                             "value_date": str(ln["value_date"]), "matched_at": iso(self._now()),
                                             "status": "stripe_payout", "entry_id": po["entry_id"],
                                             "stripe_payout_id": po["payout_id"]})
                    results.append({"receipt_id": rct, "status": "stripe_payout", "entry_id": po["entry_id"]})
                    continue
                try:
                    if ok_zbc:
                        e = self._post(op, "zbc", [J.dr("1020", amt), J.cr("2010", amt, f"campaign:{inv['campaign_id']}")],
                                       "F1", src, f"F1|{rct}")
                        op.put("invoices", inv["invoice_id"], {**inv, "status": "paid", "paid_at": iso(self._now())})
                        prof = op.get("profiles", inv["campaign_id"])
                        if prof and prof["status"] == "approved" and not check:
                            op.put("profiles", inv["campaign_id"], {**prof, "status": "funded"})
                        status, etype = "matched", "receipt_matched"
                    elif ok_zbm:
                        e = self._post(op, "zbm", [J.dr("1010", amt), J.cr("1100", amt, f"client:{inv['client_id']}")],
                                       "F11a", src, f"F11a|{rct}")
                        op.put("invoices", inv["invoice_id"], {**inv, "status": "paid", "paid_at": iso(self._now())})
                        if inv["kind"] == I2.MEDIA_KIND:
                            self._media_prepaid(op, inv, rct, str(ln["value_date"]), M.fmt(amt))
                        status, etype = "matched", "receipt_matched"
                    else:
                        memo = "F1a" if (entity == "zbc" and acct == "1010") else "F1"
                        e = self._post(op, entity, [J.dr(acct, amt), J.cr("2070", amt)], memo, src, f"{memo}u|{rct}")
                        status, etype = "unapplied", "receipt_unapplied"
                        bid = rid("brk", "unapplied", rct)
                        op.put("breaks", bid, {"break_id": bid, "leg": "unapplied_cash", "subject": f"{entity}:{acct}",
                                               "difference": M.fmt(amt), "opened_at": iso(self._now()),
                                               "opened_on": self._today_la().isoformat(), "owner": "andre",
                                               "explanation_code": "misapplied_receipt", "status": "open",
                                               "receipt_id": rct, "resolution": None})
                        op.record(derived_id("brk", bid), "break_opened", "intel_07_reconciliation", bid,
                                  {"break_id": bid, "leg": "unapplied_cash", "difference": M.fmt(amt)},
                                  f"Break opened: unapplied cash {M.fmt(amt)}")
                except PostingRefused as exc:
                    raise InvalidReasons("statement line could not be posted", exc.reasons) from None
                op.record(derived_id("rct", rct), etype, "intel_02_receivables", rct,
                          {"receipt_id": rct, "entity": entity, "account": acct, "amount": M.fmt(amt),
                           "invoice_id": inv["invoice_id"] if inv and status == "matched" else None},
                          f"Receipt {status}: {M.fmt(amt)} into {entity}/{acct}")
                op.put("receipts", rct, {"receipt_id": rct, "invoice_id": inv["invoice_id"] if status == "matched" else None,
                                         "entity": entity, "amount": M.fmt(amt), "method": "ach_or_wire",
                                         "bank_txn_ref_sha256": ln["txn_ref_sha256"], "into_account": acct,
                                         "value_date": ln["value_date"].isoformat() if isinstance(ln["value_date"], date)
                                         else str(ln["value_date"]), "matched_at": iso(self._now()),
                                         "status": status, "entry_id": e["entry_id"],
                                         "reference_token": ln.get("reference_token")})
                if status == "matched" and check:
                    kind, why, ground = check
                    self._open_compliance_hold(op, inv["invoice_id"], kind, why, rct, M.fmt(amt), e["entry_id"],
                                               "ACH or wire", str(ln["value_date"]), sanctions=ground)
                    status = f"matched_held_{'compliance' if kind == 'refused' else 'unverified'}"
                elif status == "matched":
                    self._client_receipt(op, rct, inv, M.fmt(amt), str(ln["value_date"]))
                elif status == "unapplied":
                    # AEGIS r10 R10-4: the line names an invoice (wrong amount, already paid...): its client's money
                    # is held like a matched payment while Compliance does not ALLOW the client
                    att = op.get("invoices", ln.get("reference_token") or "")
                    if att is not None:
                        ucheck = checks.get(att["client_id"], ("unverified", "Compliance (38) was not asked about this "
                                                               "client before the line was booked", None))
                        if ucheck:
                            status = self._hold_unapplied(op, rct, att, ucheck, M.fmt(amt), str(ln["value_date"]),
                                                          "ACH or wire")
                self._restate_payment(op, rct)
                results.append({"receipt_id": rct, "status": status, "entry_id": e["entry_id"]})
            resp = self._idem_add(op, key, h, {"results": results, "ledger_event_ids": op.events,
                                               "request_id": request_id})
            self._commit(op)
            return resp

    def _receipt_source_client(self, rc: dict) -> Optional[str]:
        """AEGIS r11 R11-1: the client an unapplied receipt's money came from: its hold's client, else the client of
        the invoice its reference token names (a bank line), else unknown."""
        hold = rc.get("held_compliance") or {}
        if hold.get("client_id"):
            return hold["client_id"]
        att = self.db["invoices"].get(rc.get("reference_token") or "")
        return att["client_id"] if att is not None else None

    def apply_receipt(self, request_id: str, receipt_id: str, invoice_id: str) -> dict:
        """Andre applies an unapplied receipt (in the deposits account) to an issued campaign deposit invoice. RTM-01:
        for a brand Compliance does not currently ALLOW it is applied but HELD (no campaign funded, no receipt).
        AEGIS r11 R11-1: money held by Compliance (the receipt's own hold) is never applied to any invoice until Andre
        releases that hold on its grounds (``POST /fin/v1/receipts/{id}/compliance-hold/release``), and Compliance is
        asked about the receipt's SOURCE client as well as the target invoice's: money from a client it does not
        ALLOW now is refused (it is not moved onto another client's books)."""
        with self.lock:
            inv0 = self.db["invoices"].get(invoice_id)
            rc0 = self.db["receipts"].get(receipt_id)
            source = self._receipt_source_client(rc0) if rc0 is not None else None
        g_cmp = Gather(self, f"apply|{request_id}|compliance", "andre", receipt_id)
        check = self._client_check(g_cmp, inv0["client_id"]) if inv0 is not None else None
        src_check = (self._client_check(g_cmp, source) if source and (inv0 is None or source != inv0["client_id"])
                     else None)
        with self.lock:
            key, h, ent = self._idem("andre", request_id, f"receipt/{receipt_id}", invoice_id)
            if ent:
                return ent["response"]
            self.require_rules()
            rc = self.db["receipts"].get(receipt_id)
            inv = self.db["invoices"].get(invoice_id)
            if rc is None or inv is None:
                raise NotFound("no such receipt or invoice")
            if rc["status"] != "unapplied" or inv["status"] != "issued" or M.D(inv["total"]) != M.D(rc["amount"]):
                raise Conflict("only an unapplied receipt of exactly an issued invoice's total can be applied")
            if not (rc["entity"] == "zbc" and rc["into_account"] == "1020" and inv["kind"] == "campaign_deposit"):
                raise Conflict("only a receipt that landed in the deposits account can be applied to a deposit invoice "
                               "(a deposit in the operating account is moved by an Andre top-up first)")
            if rc.get("held_compliance"):
                raise Conflict("this money is held by Compliance: it is applied to no invoice until its hold is "
                               "released on its grounds (POST /fin/v1/receipts/{receipt_id}/compliance-hold/release)")
            if src_check and self._receipt_source_client(rc) != inv["client_id"]:
                kind, why, _g = src_check
                raise Refused("application refused", [R.item(
                    "COMPLIANCE_NOT_ACTIVATED", f"the money came from a client Compliance does not currently ALLOW "
                                                f"({kind}: {why})"[:300])], ledger_event_ids=g_cmp.events)
            op = Op(self, f"apply|{request_id}", "andre", receipt_id, g_cmp)
            amt = M.D(rc["amount"])
            try:
                e = self._post(op, "zbc", [J.dr("2070", amt), J.cr("2010", amt, f"campaign:{inv['campaign_id']}")], "F1",
                               {"kind": "receipt", "id": receipt_id}, f"F1apply|{receipt_id}", approval_ref=request_id)
            except PostingRefused as exc:
                raise InvalidReasons("application refused", exc.reasons) from None
            op.put("receipts", receipt_id, {**rc, "status": "matched", "invoice_id": invoice_id})
            op.put("invoices", invoice_id, {**inv, "status": "paid", "paid_at": iso(self._now())})
            prof = self.db["profiles"].get(inv["campaign_id"])
            if prof and prof["status"] == "approved" and not check:
                op.put("profiles", inv["campaign_id"], {**prof, "status": "funded"})
            for b in self.db["breaks"].values():
                if b.get("receipt_id") == receipt_id and b["status"] == "open" \
                        and b.get("leg") not in self.COMPLIANCE_LEGS:     # R11-1: never a Compliance break
                    op.put("breaks", b["break_id"], {**b, "status": "resolved", "resolution": {
                        "entry_id": e["entry_id"], "approved_by": "andre", "at": iso(self._now())}})
                    op.record(derived_id("brkr", b["break_id"], e["entry_id"]), "break_resolved_by_andre", "andre",
                              b["break_id"], {"break_id": b["break_id"], "entry_id": e["entry_id"]},
                              "Andre resolved an unapplied-cash break")
            op.record(derived_id("rcta", receipt_id), "receipt_matched", "andre", receipt_id,
                      {"receipt_id": receipt_id, "invoice_id": invoice_id, "amount": M.fmt(amt)},
                      "Andre applied an unapplied receipt")
            if check:
                kind, why, ground = check
                self._open_compliance_hold(op, invoice_id, kind, why, receipt_id, M.fmt(amt), e["entry_id"],
                                           "ACH or wire", rc["value_date"], sanctions=ground)
            else:
                self._client_receipt(op, receipt_id, inv, M.fmt(amt), rc["value_date"])
            resp = self._idem_add(op, key, h, {"receipt_id": receipt_id, "entry_id": e["entry_id"],
                                               "ledger_event_ids": op.events, "request_id": request_id})
            self._commit(op)
            return resp

    # ================================================================== deposit returns (F1r, AEGIS N17-9)

    def deposit_return(self, principal: str, request_id: str, receipt_id: str, body: dict) -> dict:
        """The bank returned a client deposit that Finance had matched (an ACH return). A FACT flow (spec
        amendment, ADR 0009 "Amendment — AEGIS round 17"):

            F1r   Dr 2010 Client deposits[campaign]   the part still unearned (never below zero)
                  Dr 1100 Accounts receivable[client]  the part creators were already accrued against (shortfall)
                  Cr 1020 Restricted cash              the returned amount

        The client's unearned balance drops by what is left of it; the part already earned by creators becomes a
        receivable from the client AND an open shortfall record that blocks payout runs, releases, sweeps and refunds
        until Andre tops up restricted cash for it (``POST /fin/v1/treasury/top-ups`` with ``shortfall_id``). The
        campaign stops accruing (profile back to ``approved``, or ``shortfall`` while one is open)."""
        with self.lock:
            key, h, ent = self._idem(principal, request_id, f"receipt-return/{receipt_id}",
                                     {k: str(v) for k, v in body.items()})
            if ent:
                return ent["response"]
            self.require_rules()
            rc = self.db["receipts"].get(receipt_id)
            if rc is None:
                raise NotFound("no such receipt")
            if rc.get("into_account") == "1060":
                raise Conflict("a Stripe payment is never returned by hand: a failure or dispute arrives as a Stripe "
                               "event and is booked from there")
            if rc["status"] == "returned":
                raise Conflict("this payment is already booked as returned by the bank; nothing was booked again")
            known = self._movement(body["return_ref_sha256"])
            if known is not None:
                if known["receipt_id"] != receipt_id or known["amount"] != -M.D(rc["amount"]):
                    raise Conflict("this bank reference is already in the books, for another payment or another amount; "
                                   "nothing was booked")
                return {"receipt_id": receipt_id, "entry_id": known["entry_id"], "already_booked": True,
                        "ledger_event_ids": [], "request_id": request_id}
            inv = self.db["invoices"].get(rc.get("invoice_id") or "")
            if rc["status"] == "matched" and inv is not None and inv["kind"] == I2.MEDIA_KIND and rc["entity"] == "zbm":
                op = Op(self, f"rret|{principal}|{request_id}", I2.ACTOR, receipt_id)
                out = self._media_return(op, rc, inv, body)
                resp = self._idem_add(op, key, h, {**out, "ledger_event_ids": op.events, "request_id": request_id})
                self._commit(op)
                return resp
            if rc["entity"] == "zbm" and rc.get("into_account") == "1010" and rc["status"] in ("matched", "unapplied"):
                op = Op(self, f"rret|{principal}|{request_id}", I2.ACTOR, receipt_id)
                out = self._bank_took_back(op, rc, inv, body)
                resp = self._idem_add(op, key, h, {**out, "ledger_event_ids": op.events, "request_id": request_id})
                self._commit(op)
                return resp
            if rc["status"] != "matched" or inv is None or inv["kind"] != "campaign_deposit" or \
                    rc["entity"] != "zbc" or rc["into_account"] != "1020":
                raise Conflict("only a matched campaign deposit in the deposits account can be returned")
            amt = M.D(rc["amount"])
            camp = inv["campaign_id"]
            unearned = max(M.ZERO, self.bal("2010", f"campaign:{camp}"))
            to_2010 = min(amt, unearned)
            shortfall = M.q(amt - to_2010)
            lines = []
            if to_2010 > 0:
                lines.append(J.dr("2010", to_2010, f"campaign:{camp}"))
            if shortfall > 0:
                lines.append(J.dr("1100", shortfall, f"client:{inv['client_id']}"))
            lines.append(J.cr("1020", amt))
            op = Op(self, f"f1r|{receipt_id}|{request_id}", "intel_02_receivables", receipt_id)
            try:
                e = self._post(op, "zbc", lines, "F1r", {"kind": "receipt_return", "id": receipt_id},
                               f"F1r|{receipt_id}", approval_ref=request_id, actor="intel_02_receivables")
            except PostingRefused as exc:
                raise InvalidReasons("deposit return could not be posted", exc.reasons) from None
            ret = {"to_2010": M.fmt(to_2010), "shortfall": M.fmt(shortfall), "entry_id": e["entry_id"],
                   "return_ref_sha256": body["return_ref_sha256"], "return_code": body["return_code"],
                   "value_date": str(body["value_date"]), "recorded_by": principal, "at": iso(self._now())}
            op.put("receipts", receipt_id, {**rc, "status": "returned", "return": ret})
            op.put("invoices", inv["invoice_id"], {**inv, "status": "returned", "returned_at": iso(self._now())})
            self._withdraw_client_receipt(op, receipt_id)        # AEGIS M1: never "thank you" for bounced money
            held = inv.get("held_compliance")
            if held and held.get("receipt_id") == receipt_id:
                # AEGIS r10 RTM-05 (bank path): a held deposit the bank returned is marked like a Stripe refund of a
                # held payment (high severity and the OFAC note on a sanctions ground; Andre pushed); the hold stays
                self._held_refund_mark(op, inv, held, receipt_id, amt, amt, notes=self.HELD_RETURN_NOTE,
                                       how="returned by the bank")
            sf_id = None
            prof = self.db["profiles"].get(camp)
            if shortfall > 0:
                sf_id = rid("sft", receipt_id)
                op.put("shortfalls", sf_id, {"shortfall_id": sf_id, "receipt_id": receipt_id, "campaign_id": camp,
                                             "client_id": inv["client_id"], "amount": M.fmt(shortfall),
                                             "entry_id": e["entry_id"], "status": "open",
                                             "opened_at": iso(self._now()), "closed_by": None})
                op.record(derived_id("sft", sf_id), "deposit_shortfall_opened", "intel_08_treasury", sf_id,
                          {"shortfall_id": sf_id, "receipt_id": receipt_id, "campaign_id": camp,
                           "amount": M.fmt(shortfall)},
                          f"Deposit returned after creators were accrued against it: shortfall {M.fmt(shortfall)} "
                          "blocks runs until Andre tops up")
            if prof and prof["status"] in ("funded", "paused"):
                op.put("profiles", camp, {**prof, "status": "shortfall" if shortfall > 0 else "approved"})
            op.record(derived_id("f1r", receipt_id), "deposit_returned", "intel_02_receivables", receipt_id,
                      {"receipt_id": receipt_id, "amount": M.fmt(amt), "to_2010": M.fmt(to_2010),
                       "shortfall": M.fmt(shortfall), "entry_id": e["entry_id"], "return_code": body["return_code"]},
                      f"Client deposit returned by the bank: {M.fmt(amt)} (shortfall {M.fmt(shortfall)})")
            resp = self._idem_add(op, key, h, {"receipt_id": receipt_id, "entry_id": e["entry_id"],
                                               "to_2010": M.fmt(to_2010), "shortfall": M.fmt(shortfall),
                                               "shortfall_id": sf_id, "ledger_event_ids": op.events,
                                               "request_id": request_id})
            self._commit(op)
            return resp

    def _open_shortfalls(self) -> list[dict]:
        return [x for x in self.db["shortfalls"].values() if x["status"] == "open"]

    def _close_shortfall(self, op: Op, sf_id: str, tid: str) -> None:
        sf = op.get("shortfalls", sf_id)
        if sf is None or sf["status"] != "open":
            return
        op.put("shortfalls", sf_id, {**sf, "status": "closed", "closed_by": tid, "closed_at": iso(self._now())})
        prof = op.get("profiles", sf["campaign_id"])
        if prof and prof["status"] == "shortfall" and not [x for x in self._open_shortfalls()
                                                           if x["campaign_id"] == sf["campaign_id"]
                                                           and x["shortfall_id"] != sf_id]:
            op.put("profiles", sf["campaign_id"], {**prof, "status": "approved"})
        op.record(derived_id("sftc", sf_id, tid), "deposit_shortfall_closed", "andre", sf_id,
                  {"shortfall_id": sf_id, "top_up_op_id": tid}, "Andre's top-up covered a deposit shortfall")

    # ================================================================== disputes (§B.9, FIN-23)

    def open_dispute(self, who: str, request_id: str, body: dict) -> dict:
        with self.lock:
            key, h, ent = self._idem(who, request_id, "disputes", body)
            if ent:
                return ent["response"]
            self.require_rules()
            if body["kind"] == "card_chargeback":
                raise Refused("a card chargeback is never opened by hand: it arrives as a Stripe event and is posted "
                              "from there; nothing recorded as a dispute",
                              [R.item("CARD_DISABLED", "card chargebacks come only from the Stripe adapter")])
            inv = self.db["invoices"].get(body["invoice_id"])
            if inv is None:
                raise NotFound("no such invoice")
            did = rid("dsp", who, request_id)
            now = iso(self._now())
            certs = sorted({p["certification_id"] for p in self.db["payables"].values()
                            if inv.get("campaign_id") and p["campaign_id"] == inv["campaign_id"]})[:200]
            prof = self.db["profiles"].get(inv.get("campaign_id") or "")
            pack = [{"kind": "signed_order_form", "ref": prof["order_form"]["doc_id"],
                     "sha256": prof["order_form"]["doc_sha256"]}] if prof else []
            pack += [{"kind": "verified_view_report", "ref": c, "sha256": sha_text(c)} for c in certs]
            pack += [{"kind": "caller_ref", "ref": r, "sha256": sha_text(r)} for r in body.get("evidence_refs") or []]
            d = {"dispute_id": did, "kind": body["kind"], "invoice_id": inv["invoice_id"], "amount": M.fmt(body["amount"]),
                 "opened_at": now, "respond_by": None, "evidence_pack": pack, "status": "open", "entry_ids": [],
                 "campaign_id": inv.get("campaign_id"), "notes_sha256": sha_text(body["notes"]) if body.get("notes") else None}
            op = Op(self, f"dsp|{did}", who, did)
            op.record(derived_id("dsp", did), "dispute_opened", who, did,
                      {"dispute_id": did, "invoice_id": inv["invoice_id"], "amount": d["amount"], "kind": d["kind"]},
                      f"Dispute opened on an invoice ({d['amount']})")
            self._injection(op, {"notes": body.get("notes"), "refs": body.get("evidence_refs")})
            op.put("disputes", did, d)
            if prof and prof["status"] == "funded":
                op.put("profiles", prof["campaign_id"], {**prof, "status": "paused", "paused_by": did})
            resp = self._idem_add(op, key, h, {"dispute": d, "ledger_event_ids": op.events, "request_id": request_id})
            self._commit(op)
            return resp

    def dispute_outcome(self, request_id: str, dispute_id: str, outcome: str, reason: Optional[str] = None) -> dict:
        """``lost`` means that the client is owed money: on the audit desk's invoices the dispute stays open until that much went
        back, or until Andre ends it here with ``settled`` and a reason (P10)."""
        with self.lock:
            key, h, ent = self._idem("andre", request_id, f"dispute/{dispute_id}", [outcome, reason] if reason else outcome)
            if ent:
                return ent["response"]
            d = self.db["disputes"].get(dispute_id)
            if d is None:
                raise NotFound("no such dispute")
            if d["status"] != ("lost" if outcome == "settled" else "open"):
                raise Conflict(f"dispute is already {d['status']}" if outcome != "settled" else
                               f"only a lost dispute is settled; this one is {d['status']}")
            if outcome == "settled" and len((reason or "").strip()) < 10:
                raise Invalid("settling a lost dispute without the money going back needs a reason (10 characters or more)")
            op = Op(self, f"dspo|{request_id}", "andre", dispute_id)
            new = {**d, "status": outcome, "closed_at": iso(self._now()), **({"reason": reason} if reason else {})}
            op.record(derived_id("dspc", dispute_id, *(("settled",) if outcome == "settled" else ())), "dispute_closed", "andre", dispute_id,
                      {"dispute_id": dispute_id, "outcome": outcome}, f"Dispute closed: {outcome}")
            op.put("disputes", dispute_id, new)
            prof = self.db["profiles"].get(d.get("campaign_id") or "")
            others = [x for x in self.db["disputes"].values() if x["status"] == "open" and x["dispute_id"] != dispute_id
                      and x.get("campaign_id") == d.get("campaign_id")]
            if prof and prof["status"] == "paused" and not others:
                op.put("profiles", prof["campaign_id"], {**prof, "status": "funded", "paused_by": None})
            resp = self._idem_add(op, key, h, {"dispute": new, "ledger_event_ids": op.events, "request_id": request_id})
            self._commit(op)
            return resp

    def _open_disputes(self, campaign_id: str) -> list[dict]:
        return [d for d in self.db["disputes"].values() if d["status"] == "open" and d.get("campaign_id") == campaign_id]

    # ================================================================== refunds (F6)

    def _outflow_reasons(self, g: Gather, client_id: str, full: bool) -> list[dict]:
        """AEGIS r9 R9-1: before ANY money of a client goes out (a deposit refund, its approval, its re-payment),
        Compliance is asked at that moment (outside the lock): anything but a current ALLOW refuses, and so does any
        payment of the client held by Compliance. On a sanctions ground Andre's token (``full``) gets an OFAC
        warning: blocked property is never returned without OFAC's written authorization (runbook step G)."""
        act = self._activation(g, client_id)
        out = list(self._activation_reasons(act, full=full))
        with self.lock:
            held = self._local_holds(client_id)
        sanctions = bool(act.available and not act.allowed and act.sanctions) or \
            any(i["held_compliance"].get("sanctions") for i in held)
        if held:
            out.append(R.item("COMPLIANCE_NOT_ACTIVATED", "a payment of this client is held by Compliance: none of "
                                                          "its money is spent, moved or returned until the hold is "
                                                          "released"))
        if sanctions and full:
            out.append(R.item("COMPLIANCE_NOT_ACTIVATED", "OFAC: this client is refused on sanctions grounds; do NOT "
                                                          "return or move its money; report to OFAC and follow "
                                                          "runbook step G"))
        return R.dedupe(out)

    def _local_holds(self, client_id: Optional[str]) -> list[dict]:
        """Finance's own Compliance holds of a client (under the lock): its held invoices and its held unapplied
        money (AEGIS r11 R11-1/R11-5: read again under the lock right before money moves)."""
        if not client_id:
            return []
        return [i for i in self.db["invoices"].values() if i.get("client_id") == client_id and i.get("held_compliance")] \
            + [r for r in self.db["receipts"].values()
               if (r.get("held_compliance") or {}).get("client_id") == client_id]

    def _local_hold_reasons(self, campaign_id: str, ids=()) -> list[dict]:
        """R11-5: under the lock, a hold booked after the Compliance read still stops the money (generic reason)."""
        client = (self.db["profiles"].get(campaign_id) or {}).get("client_id")
        if not self._local_holds(client):
            return []
        return [R.item("COMPLIANCE_NOT_ACTIVATED", "a payment of this client is held by Compliance: none of its money "
                                                   "is spent, moved or returned until the hold is released",
                       list(ids))]

    def _campaign_outflow(self, g: Gather, campaign_ids, full: bool) -> dict[str, list[dict]]:
        """AEGIS r10 R10-1: per campaign, ``_outflow_reasons`` for the client whose deposit funds it. Every step that
        spends or commits a deposit (a creator accrual, a payout run, Andre's approval, the second approval, rail
        funding, the release) asks Compliance about that client at that moment (outside the lock), so a brand that
        becomes an OFAC match after its campaign was funded pays no creator. Compliance asked once per client."""
        with self.lock:
            clients = {c: (self.db["profiles"].get(c) or {}).get("client_id") for c in sorted(set(campaign_ids))}
        per_client: dict[str, list[dict]] = {}
        out: dict[str, list[dict]] = {}
        for c, client in clients.items():
            if not client:
                out[c] = [R.item("CAMPAIGN_NOT_FUNDED", "no Andre-approved commercial profile for this campaign")]
                continue
            if client not in per_client:
                per_client[client] = self._outflow_reasons(g, client, full)
            out[c] = per_client[client]
        return out

    def _campaigns_reasons(self, g: Gather, campaign_ids, full: bool) -> list[dict]:
        """R10-1: the outflow reasons of every client whose deposit a batch (or its funding) draws on."""
        per = self._campaign_outflow(g, campaign_ids, full)
        return R.dedupe([r for c in sorted(per) for r in per[c]])

    def propose_refund(self, principal: str, request_id: str, campaign_id: str) -> dict:
        with self.lock:
            prof0 = self.db["profiles"].get(campaign_id)
        g_cmp = Gather(self, f"rfd|{request_id}|compliance", "intel_02_receivables", campaign_id)
        out_reasons = self._outflow_reasons(g_cmp, prof0["client_id"], full=False) if prof0 else []
        with self.lock:
            key, h, ent = self._idem(principal, request_id, f"refunds/{campaign_id}", campaign_id)
            if ent:
                return ent["response"]
            self.require_rules()
            prof = self.db["profiles"].get(campaign_id)
            if prof is None:
                raise NotFound("no commercial profile for this campaign")
            reasons = []
            if self._open_disputes(campaign_id):
                reasons.append(R.item("DISPUTE_OPEN", "a dispute is open on this campaign: refunds are frozen"))
            reasons += self._control_block_reasons("refund")
            pending = [p for p in self.db["payables"].values() if p["campaign_id"] == campaign_id
                       and p["status"] in ("pending_checks", "over_budget_hold")]
            if pending:
                reasons.append(R.item("OVER_BUDGET", f"{len(pending)} payable(s) of this campaign still await checks "
                                                     "or Andre", rule="FIN-06"))
            amount = self.bal("2010", f"campaign:{campaign_id}")
            if amount <= 0:
                reasons.append(R.item("CAMPAIGN_NOT_FUNDED", "no unspent deposit to refund"))
            reasons += out_reasons
            if reasons:
                raise Refused("refund refused", R.dedupe(reasons), ledger_event_ids=g_cmp.events)
            fid = rid("rfd", campaign_id, request_id)
            r = {"refund_id": fid, "campaign_id": campaign_id, "client_id": prof["client_id"], "amount": M.fmt(amount),
                 "admin_fee": "0.00", "status": "proposed", "proposed_at": iso(self._now()), "proposed_by": principal}
            r["content_sha256"] = sha({k: r[k] for k in ("refund_id", "campaign_id", "client_id", "amount", "admin_fee")})
            op = Op(self, f"rfd|{fid}", "intel_02_receivables", fid)
            op.record(derived_id("rfdp", fid), "refund_proposed", "intel_02_receivables", fid,
                      {"refund_id": fid, "campaign_id": campaign_id, "amount": r["amount"]},
                      f"Refund of unspent deposit proposed: {r['amount']}")
            op.put("refunds", fid, r)
            op.put("profiles", campaign_id, {**prof, "status": "closing"})
            resp = self._idem_add(op, key, h, {"refund": r, "ledger_event_ids": op.events, "request_id": request_id})
            self._commit(op)
            return resp

    def decide_refund(self, request_id: str, refund_id: str, body: dict) -> dict:
        key, h, ent = self._idem("andre", request_id, f"refund/{refund_id}", body)
        if ent:
            return ent["response"]
        with self.lock:
            r0 = self.db["refunds"].get(refund_id)
        g_cmp = Gather(self, f"rfdd|{request_id}|compliance", "andre", refund_id)
        out_reasons = (self._outflow_reasons(g_cmp, r0["client_id"], full=True)
                       if r0 is not None and body.get("decision") == "approve" else [])
        with self.lock:
            r = self.db["refunds"].get(refund_id)
            if r is None:
                raise NotFound("no such refund")
            if r["status"] != "proposed":
                raise Conflict(f"refund is already {r['status']}")
            if body["content_sha256"] != r["content_sha256"]:
                raise Conflict("refund changed since you read it (content_sha256 mismatch)")
            op = Op(self, f"rfdd|{request_id}", "andre", refund_id)
            if body["decision"] == "reject":
                prof = self.db["profiles"][r["campaign_id"]]
                op.put("refunds", refund_id, {**r, "status": "rejected"})
                op.put("profiles", r["campaign_id"], {**prof, "status": "funded"})
                op.record(derived_id("rfdr", refund_id), "refund_approved", "andre", refund_id,
                          {"refund_id": refund_id, "decision": "reject"}, "Andre rejected a refund")
                resp = self._idem_add(op, key, h, {"refund": {**r, "status": "rejected"}, "ledger_event_ids": op.events,
                                                   "request_id": request_id})
                self._commit(op)
                return resp
            reasons = []
            if self._open_disputes(r["campaign_id"]):
                reasons.append(R.item("DISPUTE_OPEN", "a dispute is open on this campaign: refunds are frozen"))
            reasons += self._control_block_reasons("refund")
            if self.bal("2010", f"campaign:{r['campaign_id']}") != M.D(r["amount"]):
                reasons.append(R.item("CAMPAIGN_NOT_FUNDED", "the unspent deposit changed since the proposal"))
            reasons += out_reasons
            if reasons:
                raise Refused("refund refused", R.dedupe(reasons), ledger_event_ids=g_cmp.events)
            amt = M.D(r["amount"])
            try:
                e = self._post(op, "zbc", [J.dr("2010", amt, f"campaign:{r['campaign_id']}"),
                                           J.cr("2050", amt, f"client:{r['client_id']}")], "F6",
                               {"kind": "refund", "id": refund_id}, f"F6|{refund_id}", approval_ref=request_id)
            except PostingRefused as exc:
                raise Refused("refund posting refused", exc.reasons) from None
            op.record(derived_id("rfda", refund_id), "refund_approved", "andre", refund_id,
                      {"refund_id": refund_id, "amount": r["amount"], "entry_id": e["entry_id"]},
                      f"Andre approved a refund of {r['amount']}")
            new = {**r, "status": "approved", "approved_at": iso(self._now()), "entry_ids": [e["entry_id"]]}
            op.put("refunds", refund_id, new)
            tid = rid("trx", "refund", refund_id)
            op.put("treasury_ops", tid, self._refund_payment_op(tid, r))
            self._commit(op)
        paid = self._execute_transfer(tid)
        resp = {"refund": self.db["refunds"][refund_id], "payment": paid, "ledger_event_ids": op.events,
                "request_id": request_id}
        with self.lock:
            return self._idem_mem(key, h, resp)

    def _refund_payment_op(self, tid: str, r: dict) -> dict:
        t = {"op_id": tid, "kind": "refund_payment", "entity": "zbc", "from": "1020", "to": f"client:{r['client_id']}",
             "amount": r["amount"], "status": "approved", "ref_id": r["refund_id"], "approved_at": iso(self._now()),
             "approved_by": "andre", "attempts": 0}
        t["content_sha256"] = self.treasury_op_sha(t)        # AEGIS c0869c4 H-N1: same canonical form as other ops
        return t

    CANCELLABLE_PAYMENT = ("refused_at_execution", "posting_refused", "not_moved")

    def cancel_refund(self, request_id: str, refund_id: str, body: dict) -> dict:
        """AEGIS r11 (the stuck approved refund): a refund Andre approved whose payment was refused at execution (the
        client stopped being a current ALLOW, or the posting was refused) or settled not moved never paid anybody, but
        it keeps the deposit in 2050 and reads ``approved``. Andre cancels it with a reason: F6 is reversed (Dr 2050,
        Cr 2010: the unspent deposit is the campaign's again), the refund is ``cancelled`` and its payment operation
        closed. Refused while a payment may have moved (executing, bank_unknown, done, or an unknown outcome). Once
        the client is ALLOW again the scheduler proposes a new refund (which asks Compliance again)."""
        with self.lock:
            key, h, ent = self._idem("andre", request_id, f"refund-cancel/{refund_id}", body)
            if ent:
                return ent["response"]
            self.require_rules()
            r = self.db["refunds"].get(refund_id)
            if r is None:
                raise NotFound("no such refund")
            if r["status"] not in ("approved", "payment_not_moved"):
                raise Conflict(f"only an approved refund whose payment never moved is cancelled (it is {r['status']})")
            tid = r.get("payment_op_id") or rid("trx", "refund", refund_id)
            t = self.db["treasury_ops"].get(tid) or {}
            if t.get("status") not in self.CANCELLABLE_PAYMENT or t.get("outcome_unknown"):
                raise Conflict(f"the refund's payment is {t.get('status') or 'unknown'}: money may have moved; it is "
                               "settled first (POST /fin/v1/treasury/operations/{op_id}/settlement)")
            op = Op(self, f"rfdc|{request_id}", "andre", refund_id)
            self._injection(op, {"reason": body.get("reason")})
            amt = M.D(r["amount"])
            try:
                e = self._post(op, "zbc", [J.dr("2050", amt, f"client:{r['client_id']}"),
                                           J.cr("2010", amt, f"campaign:{r['campaign_id']}")], "F6",
                               {"kind": "refund_cancel", "id": refund_id}, f"F6c|{refund_id}", approval_ref=request_id,
                               actor="andre")
            except PostingRefused as exc:
                raise Refused("refund cancellation refused", exc.reasons) from None
            op.put("treasury_ops", tid, {**t, "status": "cancelled", "cancelled_at": iso(self._now())})
            new = {**r, "status": "cancelled", "cancelled_at": iso(self._now()), "cancel_entry_id": e["entry_id"],
                   "cancel_reason_sha256": sha(body["reason"])}
            op.put("refunds", refund_id, new)
            op.record(derived_id("rfdc", refund_id), "refund_cancelled", "andre", refund_id,
                      {"refund_id": refund_id, "amount": r["amount"], "entry_id": e["entry_id"],
                       "reason_sha256": sha(body["reason"])}, f"Andre cancelled an unpaid refund of {r['amount']}")
            resp = self._idem_add(op, key, h, {"refund": new, "entry_id": e["entry_id"], "ledger_event_ids": op.events,
                                               "request_id": request_id})
            self._commit(op)
            return resp

    def repay_refund(self, request_id: str, refund_id: str, body: dict) -> dict:
        """Andre pays a refund again after he settled its payment ``not_moved`` (AEGIS c0869c4 H-N1): a NEW refund
        payment operation (its own key, never the old one), bound to the refund's ``content_sha256``."""
        key, h, ent = self._idem("andre", request_id, f"refund-repay/{refund_id}", body)
        if ent:
            return ent["response"]
        with self.lock:
            r0 = self.db["refunds"].get(refund_id)
        g_cmp = Gather(self, f"rfdr|{request_id}|compliance", "andre", refund_id)
        out_reasons = self._outflow_reasons(g_cmp, r0["client_id"], full=True) if r0 is not None else []
        if out_reasons:
            raise Refused("refund payment refused", out_reasons, ledger_event_ids=g_cmp.events)
        with self.lock:
            self.require_rules()
            r = self.db["refunds"].get(refund_id)
            if r is None:
                raise NotFound("no such refund")
            if r["status"] != "payment_not_moved":
                raise Conflict(f"only a refund whose payment Andre settled as not moved is paid again (it is "
                               f"{r['status']})")
            if body["content_sha256"] != r["content_sha256"]:
                raise Conflict("refund changed since you read it (content_sha256 mismatch)")
            prev = self.db["treasury_ops"].get(r.get("not_moved_op_id") or "") or {}
            evidence = r.get("not_moved_bank_ref") or prev.get("settled_bank_ref")
            if not evidence or prev.get("settled_outcome") != "not_moved" or \
                    prev.get("settled_bank_ref") != evidence:
                # AEGIS 25290ee M-N3: never pay a client again unless the bank evidence that the first payment did
                # not move is recorded with the settlement
                raise Refused("repay refused", [R.item(
                    "BANK_EVIDENCE_REQUIRED", "the earlier payment's not_moved settlement has no recorded bank_ref; "
                    "settle it with the bank evidence first")])
            n = int(r.get("payments", 1)) + 1
            tid = rid("trx", "refund", refund_id, n)
            if tid in self.db["treasury_ops"]:
                raise Conflict("that refund payment already exists; it is never re-created")
            op = Op(self, f"rfdrp|{request_id}", "andre", refund_id)
            op.put("treasury_ops", tid, self._refund_payment_op(tid, r))
            op.put("refunds", refund_id, {**r, "status": "approved", "payments": n, "payment_op_id": tid,
                                          "repaid_on_bank_ref": evidence})
            op.record(derived_id("rfdrp", refund_id, n), "refund_approved", "andre", refund_id,
                      {"refund_id": refund_id, "amount": r["amount"], "payment": n, "op_id": tid,
                       "not_moved_op_id": prev["op_id"], "not_moved_bank_ref": evidence},
                      f"Andre approved paying a refund again (payment {n}): {r['amount']}")
            self._idem_add(op, key, h, {"refund": op.get("refunds", refund_id), "payment": None,
                                        "ledger_event_ids": op.events, "request_id": request_id,
                                        "attested": {"not_moved_op_id": prev["op_id"], "bank_ref": evidence}})
            self._commit(op)
        paid = self._execute_transfer(tid)
        resp = {"refund": self.db["refunds"][refund_id], "payment": paid, "ledger_event_ids": op.events,
                "attested": {"not_moved_op_id": prev["op_id"], "bank_ref": evidence}, "request_id": request_id}
        with self.lock:
            return self._idem_mem(key, h, resp)

    # ================================================================== corrections, close, reads

    def correction(self, request_id: str, entity: str, body: dict) -> dict:
        with self.lock:
            key, h, ent = self._idem("andre", request_id, f"corrections/{entity}", body)
            if ent:
                return ent["response"]
            self.require_rules()
            if entity not in C.ENTITIES:
                raise NotFound("no such entity")
            rev = body.get("reverses_entry_id")
            if rev and (self.entries_by_id.get(rev) or {}).get("memo_code") == "F14":
                raise Conflict("this entry only puts an invoice's money where its sum belongs; Finance would post it again")
            if rev and not body.get("lines"):
                orig = self.entries_by_id.get(rev)
                if orig is None:
                    raise NotFound("no such entry")
                lines = J.reversal_lines(orig)
            elif body.get("lines"):
                raw = [dict(l) for l in body["lines"]]
                mix = [l for l in raw if l.get("entity") not in (None, entity)]
                if mix:
                    raise InvalidReasons("correction refused", [R.item("ENTITY_MIX", "one entry, one entity: a line "
                                                                                     "names another entity")])
                lines = [{"account": l["account"], "subledger": l.get("subledger"), "debit": M.fmt(l["debit"]),
                          "credit": M.fmt(l["credit"])} for l in raw]
            else:
                raise Invalid("a correction names reverses_entry_id, lines, or both")
            op = Op(self, f"corr|{request_id}", "andre", entity)
            self._injection(op, {"notes": body.get("notes")})
            try:
                e = self._post(op, entity, lines, "correction", {"kind": "correction", "id": request_id},
                               f"corr|{request_id}", approval_ref=request_id, reverses=rev,
                               effective_date=body["effective_date"], actor="andre")
            except PostingRefused as exc:
                if exc.status == 409:
                    raise Refused("correction refused", exc.reasons) from None
                raise InvalidReasons("correction refused", exc.reasons) from None
            about = (self._as_booked(e).get("source") or {}).get("id")      # a payment's own entry reversed
            about = (self.db["stripe_disputes"].get(about) or {}).get("receipt_id") or about
            self._restate(op, about if about in self.db["invoices"] else None)
            if about in self.db["receipts"]:
                self._restate_payment(op, about)
            resp = self._idem_add(op, key, h, {"entry": e, "ledger_event_ids": op.events, "request_id": request_id})
            self._commit(op)
            return resp

    def close_task(self, principal: str, request_id: str, entity: str, period: str, task: str) -> dict:
        with self.lock:
            key, h, ent = self._idem(principal, request_id, f"close/{entity}/{period}/{task}", None)
            if ent:
                return ent["response"]
            self.require_rules()
            if entity not in C.ENTITIES or task not in CLOSE_TASKS:
                raise NotFound("no such entity or close task")
            if f"{entity}|{period}" in self.db["locks"]:
                raise Conflict("period already locked")
            if period >= self._today_la().isoformat()[:7]:
                raise Conflict("a period closes only after it has ended")
            reasons = []
            last = self._latest_recon()
            legs = {l["leg"] + ":" + l["subject"]: l for l in (last or {}).get("legs", [])}
            if task == "restricted_recon_signed":
                l1 = [l for k, l in legs.items() if k.startswith("L1")]
                l4 = [l for k, l in legs.items() if k.startswith("L4")]
                if not last or not l1 or not I7.all_matched(l1 + l4):
                    reasons.append(R.item("RECON_BREAK", "1020 not reconciled to the campaign sub-ledgers (L1/L4)"))
            if task == "rollforward_2020_1200":
                l4 = [l for k, l in legs.items() if k.startswith("L4")]
                if not last or not l4 or not I7.all_matched(l4):
                    reasons.append(R.item("RECON_BREAK", "2020/1200 roll-forward does not tie to payables (L4)"))
            if task == "exception_aging":
                old = [b for b in self.db["breaks"].values() if b["status"] == "open"
                       and I7.aging_bucket(date.fromisoformat(b["opened_on"]), self._today_la()) == ">5"]
                if old:
                    reasons.append(R.item("RECON_BREAK", f"{len(old)} break(s) older than 5 business days unexplained"))
            status = "failed" if reasons else "done"
            op = Op(self, f"close|{request_id}", "intel_01_journal", f"{entity}:{period}")
            k = f"{entity}|{period}|{task}"
            op.put("close", k, {"entity": entity, "period": period, "task": task, "status": status,
                                "at": iso(self._now()), "reasons": reasons})
            op.record(derived_id("clt", k, principal, request_id), "control_result_recorded", "intel_01_journal", k[:128],
                      {"task": task, "entity": entity, "period": period, "status": status},
                      f"Close task {task} {status}")
            resp = self._idem_add(op, key, h, {"task": task, "status": status, "reasons": reasons,
                                               "reason_lines": R.lines(reasons), "ledger_event_ids": op.events,
                                               "request_id": request_id})
            self._commit(op)
            return resp

    def close_approve(self, request_id: str, entity: str, period: str) -> dict:
        with self.lock:
            key, h, ent = self._idem("andre", request_id, f"close/{entity}/{period}/approve", None)
            if ent:
                return ent["response"]
            self.require_rules()
            if entity not in C.ENTITIES:
                raise NotFound("no such entity")
            missing = [t for t in CLOSE_TASKS if (self.db["close"].get(f"{entity}|{period}|{t}") or {}).get("status")
                       != "done"]
            if missing:
                raise Refused("close checklist incomplete", [R.item("RECON_BREAK", f"close task not done: {t}",
                                                                    rule="FIN-25") for t in missing])
            draft = self._counsel_reasons("FIN-CQ-03", "FIN-CQ-05") + [R.item(
                "DEPENDENCY_UNAVAILABLE:gl_qbo", "GL tie-out (L5) cannot run: QBO adapter is a stand-in", rule="FIN-26")]
            op = Op(self, f"lock|{request_id}", "andre", f"{entity}:{period}")
            op.put("locks", f"{entity}|{period}", {"entity": entity, "period": period, "locked": True,
                                                   "locked_at": iso(self._now()), "approved_by": "andre",
                                                   "statements": "draft" if draft else "final"})
            op.record(derived_id("lock", entity, period), "period_locked", "andre", f"{entity}:{period}",
                      {"entity": entity, "period": period, "statements": "draft" if draft else "final"},
                      f"Andre approved the {period} close for {entity}; period locked")
            resp = self._idem_add(op, key, h, {"entity": entity, "period": period, "locked": True,
                                               "statements": "draft" if draft else "final", "draft_reasons": draft,
                                               "ledger_event_ids": op.events, "request_id": request_id})
            self._commit(op)
            return resp

    def journal_entries(self, entity: str, cursor: int) -> dict:
        with self.lock:
            if entity not in C.ENTITIES:
                raise NotFound("no such entity")
            es = [e for e in self.entries if e["entity"] == entity]
            page = es[cursor:cursor + 500]
            nxt = cursor + len(page)
            return {"entity": entity, "entries": page, "next_cursor": nxt if nxt < len(es) else None}

    def trial_balance(self, entity: str, as_of: Optional[str]) -> dict:
        with self.lock:
            if entity not in C.ENTITIES:
                raise NotFound("no such entity")
            b: dict = {}
            for e in self.entries:
                if e["entity"] == entity and (as_of is None or e["effective_date"] <= as_of):
                    J.apply_balances(b, e)
            return {**J.trial_balance(b, entity), "as_of": as_of}
