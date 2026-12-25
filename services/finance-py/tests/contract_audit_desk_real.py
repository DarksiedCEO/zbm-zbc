"""
End to end for the audit job's caller ``audit_desk``: the REAL compliance-py, legal-py and finance-py apps and the REAL
client acceptance page in one process, joined by their real thin clients; Stripe is the simulator behind Finance's real
adapter. No network. Run as a script by ``test_audit_desk_e2e_real.py``: the services share module names, so each one's
modules are kept apart and put in place for every request that enters it. Prints one JSON object of observations.

The path: no contract and no search yet: everything refuses -> the client accepts MSA and SOW on the page -> Andre
records the OFAC search -> the job asks for the activation -> ALLOW -> the job drafts at the SOW's price -> Andre
approves -> the same order accepted on a second link is not billed again -> the job makes the page -> the client pays:
``deliver_ok`` -> an open dispute is visible -> it is lost: everything went back, and the job gets no new page.
"""

from __future__ import annotations

import json
import os
import socket
import sys

sys.dont_write_bytecode = True
from datetime import datetime, timezone
from pathlib import Path

import httpx

SERVICES = Path(__file__).resolve().parents[2]


def _refuse(*a, **k):
    raise RuntimeError("network access attempted (not allowed)")


socket.socket.connect = _refuse
socket.create_connection = _refuse


class World:
    """One service's modules and import path. ``with world:`` puts them in place (also nested, also from a thread the
    caller waits for)."""

    def __init__(self, name: str):
        self.root = str(SERVICES / name)
        self.mods: dict = {}
        self.stack: list = []

    @staticmethod
    def _own() -> dict:
        return {k: m for k, m in sys.modules.items() if (getattr(m, "__file__", None) or "").startswith(str(SERVICES))}

    def __enter__(self):
        before, path = self._own(), list(sys.path)
        self.stack.append((before, path))
        for k in before:
            del sys.modules[k]
        sys.modules.update(self.mods)
        sys.path[:] = [self.root + "/src", self.root + "/tests"] + [p for p in path if not p.startswith(str(SERVICES))]
        return self

    def __exit__(self, *exc):
        now = self._own()
        self.mods.update(now)
        for k in now:
            del sys.modules[k]
        before, path = self.stack.pop()
        sys.modules.update(before)
        sys.path[:] = path


class Into(httpx.BaseTransport):
    """Requests to one service's app, answered with that service's modules in place."""

    def __init__(self, world: World, inner):
        self.world, self.inner = world, inner

    def handle_request(self, request):
        with self.world:
            return self.inner.handle_request(request)


COMP, LEGAL, PORTAL, FIN = (World(n) for n in ("compliance-py", "legal-py", "client-portal-py", "finance-py"))
NOW = datetime(2026, 10, 30, 17, 0, tzinfo=timezone.utc)
WHY = "Founder approval (ADR 0022): the audit documents as approved by me as founder."
SOW_VARS = {"client_legal_name": {"type": "string", "max_length": 200},
            "audit_fee_usd": {"type": "string", "max_length": 20},
            "msa_version": {"type": "string", "max_length": 20}}


def main() -> int:
    out: dict = {}
    # --- compliance-py ---------------------------------------------------------------------------------------------
    with COMP:
        os.environ["COMPLIANCE_SERVICE_TOKEN"] = "test-compliance-service-token-do-not-use"
        import helpers as CH
        import test_service_area_gate as CG
        from clock import FixedClock
        from legal_client import HttpLegal37
        clock = FixedClock(NOW)
        ports = CH.passing_ports(clock)
        cx = CH.Harness(ports=ports, clock=clock)
        cx.approve_seed()
        cx.run_controls()
        to_comp = Into(COMP, cx.client._transport)
        comp_token, comp_callers = CH.SERVICE_TOKEN, CH.CALLERS
    # --- legal-py --------------------------------------------------------------------------------------------------
    with LEGAL:
        os.environ["LEGAL_SERVICE_TOKEN"] = "test-legal-service-token-do-not-use-0123"
        import helpers as LH
        lx = LH.Harness(clock=clock)
        lx.approve_rules()

        def approve(doc, version, digest):
            lx.ok(lx.apost(f"/legal/v1/documents/{doc}/versions/{version}/founder-approval",
                           {"request_id": LH.rid(), "version_sha256": digest, "rationale": WHY,
                            "founder_confirms": True}))
        lx.ok(lx.apost("/legal/v1/register/CQ-19/founder-determination",
                       {"request_id": LH.rid(), "founder_confirms": True,
                        "rationale": "Founder determination (ADR 0022): clients accept on the page by ticking boxes."}))
        m = lx.upload("client_msa", "Master Services Agreement (test text), the same for every client.\n", "1.0", "zbm")
        approve("client_msa", "1.0", m["sha256"])
        t = lx.upload("sow_revenue_recovery", "Audit for {{client_legal_name}}, fee {{audit_fee_usd}} USD, under MSA "
                      "{{msa_version}}.\n", "1.0", "zbm", template_variables=SOW_VARS)
        approve("sow_revenue_recovery", "1.0", t["sha256"])
        s = lx.ok(lx.apost("/legal/v1/documents/sow_revenue_recovery/versions",
                           {"request_id": LH.rid(), "entity": "zbm", "party_ref": "client:acme-1",
                            "variables": {"client_legal_name": "Acme LLC", "audit_fee_usd": "750.00",
                                          "msa_version": "1.0"}}), 201)
        approve("sow_revenue_recovery", s["version"], s["sha256"])
        docs = [{"doc_id": "client_msa", "version": "1.0", "doc_sha256": m["sha256"]},
                {"doc_id": "sow_revenue_recovery", "version": s["version"], "doc_sha256": s["sha256"]}]

        def invite():
            return lx.ok(lx.apost("/legal/v1/client-acceptance-invitations",
                                  {"request_id": LH.rid(), "party_ref": "client:acme-1", "documents": docs,
                                   "display": {"client_legal_name": "Acme LLC", "notice_email": "legal@acme.example",
                                               "contact_first_name": "Pat", "sow_number": "AJ-0123456789AB",
                                               "sow_title": "Revenue Recovery Audit"}}), 201)
        link = invite()
        to_legal = Into(LEGAL, lx.client._transport)
        legal_token, legal_callers = LH.SERVICE_TOKEN, LH.CALLERS
    ports.legal = HttpLegal37("http://testserver", legal_token, legal_callers["compliance_38"], transport=to_legal,
                              timeout=30)
    # --- finance-py ------------------------------------------------------------------------------------------------
    with FIN:
        os.environ["FIN_SERVICE_TOKEN"] = "test-fin-service-token-do-not-use-0123456"
        import tempfile

        import helpers as FH
        import stripe_sim
        import test_stripe_incoming as SI
        from clients import HttpCompliance, HttpLegal
        from stripe_incoming import StripeIncoming
        sim = stripe_sim.SimStripe(clock)
        port = StripeIncoming(stripe_sim.TEST_KEY, stripe_sim.TEST_WHSEC, False, SI.SUCCESS, SI.CANCEL,
                              transport=sim.transport(), clock=clock)
        with tempfile.TemporaryDirectory() as tmp:
            keys = SI.keys.__wrapped__(Path(tmp))
            fx = FH.Harness(env={**keys, "FIN_CARD_PREPAYMENTS": "1"}, clock=clock, stripe_in=port).ready()
        fx.sim = sim
        fx.svc.ports.legal = HttpLegal("http://testserver", legal_token, legal_callers["finance_31"],
                                       transport=to_legal, timeout=30, now=clock.now)
        fx.svc.ports.compliance = HttpCompliance("http://testserver", comp_token, comp_callers["finance_31"],
                                                 transport=to_comp, timeout=30)
        to_fin = Into(FIN, fx.client._transport)
        fin_token, fin_caller = FH.SERVICE_TOKEN, FH.CALLERS["audit_desk"]

    # --- the job: only its own caller tokens, over HTTP ------------------------------------------------------------
    desks = {
        "comp": (to_comp, {"Authorization": f"Bearer {comp_token}",
                           "X-Compliance-Caller-Token": comp_callers["audit_desk"]}),
        "legal": (to_legal, {"Authorization": f"Bearer {legal_token}",
                             "X-LEGAL-Caller-Token": legal_callers["audit_desk"]}),
        "fin": (to_fin, {"Authorization": f"Bearer {fin_token}", "X-FIN-Caller-Token": fin_caller})}

    def job(where, method, path, body=None):
        transport, headers = desks[where]
        with httpx.Client(transport=transport, base_url="http://testserver", headers=headers, timeout=60) as c:
            r = c.request(method, path, json=body)
        return r.status_code, r.json()

    n = iter(range(1, 999))

    def clearance(client="acme-1", msa=None):
        with COMP:
            facts = CH.client_facts(targets=("US",), platforms=("web",), region="US-CA")
        if msa:
            facts["legal_documents"] = [{k: msa[k] for k in ("doc_id", "version", "doc_sha256", "acceptance_id")}]
        code, ruling = job("comp", "POST", "/compliance/v1/audit-desk/activations",
                           {"request_id": f"aj-clear-{next(n)}", "client_id": client, "facts": facts})
        _, now = job("comp", "GET", f"/compliance/v1/audit-desk/clients/{client}/activation")
        return [code, ruling.get("allowed"), now["decision"]]

    def draft(ref, price, client="acme-1", request_id=None):
        return job("fin", "POST", "/fin/v1/invoices", {
            "request_id": request_id or f"aj-draft-{next(n)}", "entity": "zbm", "client_id": client, "kind": "service",
            "lines": [{"line_code": "revenue_recovery_services", "quantity": 1, "unit_price": price}],
            "payment_methods": ["card", "ach"], "due_days": 15, "legal_ref": ref})

    accepted = "/legal/v1/clients/acme-1/accepted-documents"
    out["before_contract"] = job("legal", "GET", accepted)
    out["clearance_before_contract"] = clearance()
    guess = {**docs[1], "acceptance_id": "lg-acc-" + "0" * 26}
    out["draft_before_contract"] = draft(guess, "750.00")[0]

    # --- the client accepts on the real page -----------------------------------------------------------------------
    with PORTAL:
        import helpers as PH
        from app import PortalApp
        from legal_client import LegalClient
        page_app = PortalApp(PH.settings(), LegalClient("http://testserver", legal_token,
                                                        legal_callers["client_portal"], transport=to_legal))
        out["page_submit"] = PH.form_post(page_app, token=link["token"]).status
    code, docs_now = job("legal", "GET", accepted)
    sow, msa = docs_now["sows"][0], docs_now["msa"]
    out["accepted"] = [code, sow["sow_number"], sow["price"], sow["in_force"], msa["in_force"], sow["msa_version"]]
    out["accepted_is_private"] = not any(x in json.dumps(docs_now) for x in ("Acme", "legal@acme.example", "Patricia"))
    ref = {k: sow[k] for k in ("doc_id", "version", "doc_sha256", "acceptance_id")}

    out["clearance_without_search"] = clearance(msa=msa)
    with COMP:
        assert CG.attest(cx, "acme-1").status_code == 200
    out["clearance"] = clearance(msa=msa)

    out["wrong_price"] = [draft(ref, "749.00")[0], draft(ref, "7500.00")[0]]
    out["wrong_client"] = draft(ref, "750.00", client="globex-2")[0]
    out["wrong_hash"] = draft({**ref, "doc_sha256": "f" * 64}, "750.00")[0]
    code, made = draft(ref, "750.00", request_id="aj-1-draft")
    inv = made["invoice"]
    iid = inv["invoice_id"]
    out["draft"] = [code, inv["status"], inv["total"], draft(ref, "750.00", request_id="aj-1-draft")[1]["invoice"][
        "invoice_id"] == iid]
    decision = {"request_id": "aj-self", "content_sha256": inv["content_sha256"], "decision": "approve"}
    out["job_cannot_approve"] = job("fin", "POST", f"/fin/v1/invoices/{iid}/decision", decision)[0]
    with FIN:
        r = fx.post(f"/fin/v1/invoices/{iid}/decision", {**decision, "request_id": FH.rid()}, andre=FH.ANDRE_TOKEN)
        out["andre_approves"] = [r.status_code, r.json().get("invoice", {}).get("status")]
    # --- the same order on a second link -------------------------------------------------------------------------
    with LEGAL:
        again = invite()
    with PORTAL:
        out["second_link"] = PH.form_post(page_app, token=again["token"]).status
    sows = [x for x in job("legal", "GET", accepted)[1]["sows"] if x["acceptance_id"] != ref["acceptance_id"]]
    out["second_link_billed"] = [draft({k: x[k] for k in ref}, "750.00")[0] for x in sows]

    def look():
        _, st = job("fin", "POST", f"/fin/v1/invoices/{iid}/audit-status", {})
        return [st[k] for k in ("status", "state", "deliver_ok", "stripe", "dispute", "past_dispute", "page")]

    def pay_page():
        return job("fin", "POST", f"/fin/v1/invoices/{iid}/stripe-checkout", {"request_id": f"aj-page-{next(n)}"})

    def event(typ, obj):
        with FIN:
            return SI.sent(fx, typ, obj)["status"]
    code, made = pay_page()
    cs = made["checkout"]
    out["page"] = [code, cs["status"], cs["total"], look()]
    pi = sim.pay(cs["session_id"], method="card")
    event("checkout.session.completed", {"id": cs["session_id"], "object": "checkout.session"})
    out["paid"] = look()
    du = sim.dispute(pi)
    event("charge.dispute.created", {"id": du, "object": "dispute", "payment_intent": pi})
    out["disputed"] = look()
    sim.close_dispute(du, won=False)
    event("charge.dispute.closed", {"id": du, "object": "dispute", "payment_intent": pi})
    out["lost"] = look()
    out["page_after_loss"] = pay_page()[0]
    out["status_fields"] = sorted(job("fin", "POST", f"/fin/v1/invoices/{iid}/audit-status", {})[1])
    with COMP:
        CG.attest(cx, "acme-1", result="potential_match")
    out["after_a_hit"] = clearance(msa=msa)
    with LEGAL:
        lx.ok(lx.apost(f"/legal/v1/documents/sow_revenue_recovery/versions/{s['version']}/decision",
                       {"request_id": LH.rid(), "decision": "retire", "version_sha256": s["sha256"]}))
    out["retired_in_force"] = job("legal", "GET", accepted)[1]["sows"][0]["in_force"]
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
