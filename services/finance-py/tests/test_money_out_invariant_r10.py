"""AEGIS r10 R10-1 invariant (ADR 0024): every route that sends a client's money out, or commits it, asks Compliance.

Every state-changing Finance route is classified below as MONEY_OUT (sends, spends or commits a client's money: it
must reach Compliance's client activation, ``_activation``), MONEY_IN_GATED (applies a client's money: it must reach
it too, RTM-01) or NOT_CLIENT_MONEY (with the reason). A new route that is in none of the tables fails the first test,
so it cannot skip the question by being forgotten; a classified route whose service method no longer reaches
``_activation`` (statically, through ``self.<method>`` references across the service mixins) fails the second.
AEGIS r11 R11-7: routes are discovered from the LIVE app (``create_app(...).routes``: any declaration form, ``path=``
and ``api_route`` included), and every money route is paired with behavioural tests (BEHAVIOUR) that drive it with a
refused client and assert that THAT client's money does not move (source and target client for a receipt applied to
an invoice); the pairing is checked and those tests are run, so an ask on one branch only, or about the wrong client,
fails here too.
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
SERVICE_MODULES = ("service.py", "svc_books.py", "svc_media.py", "svc_payables.py", "svc_payees.py", "svc_payouts.py",
                   "svc_recon.py", "svc_stripe.py", "svc_alerts.py", "svc_audit_desk.py", "svc_money.py",
                   "svc_orders.py")
TARGET = "_activation"

MONEY_OUT = {
    ("POST", "/fin/v1/payout-handoffs"): "a creator accrual spends the brand's deposit (F2)",
    ("POST", "/fin/v1/payout-runs"): "proposes paying creators from brands' deposits",
    ("POST", "/fin/v1/payout-batches/{batch_id}/decision"): "Andre commits the batch (OFAC warning shown here)",
    ("POST", "/fin/v1/payout-batches/{batch_id}/second-approval"): "the second approver commits the batch",
    ("POST", "/fin/v1/payout-batches/{batch_id}/release"): "sends creators the money",
    ("POST", "/fin/v1/treasury/funding"): "moves restricted cash to the rail for a batch",
    ("POST", "/fin/v1/treasury/funding/{op_id}/decision"): "Andre approves and executes the rail funding",
    ("POST", "/fin/v1/refunds/{campaign_id}"): "proposes returning a deposit",
    ("POST", "/fin/v1/refunds/{refund_id}/decision"): "Andre approves and pays a deposit refund",
    ("POST", "/fin/v1/refunds/{refund_id}/repay"): "Andre pays a deposit refund again",
    ("POST", "/fin/v1/media-buys/{buy_id}/vendor-payments"): "pays a media vendor from the client's prepayment",
    ("POST", "/fin/v1/invoices/{invoice_id}/compliance-hold/release"): "releases held money to the client's account",
    ("POST", "/fin/v1/receipts/{receipt_id}/compliance-hold/release"): "releases held unapplied money (AEGIS r11 R11-2)",
    ("POST", "/fin/v1/jobs/{job}/run"): "the accrual job accrues; rail-sync retries transfers; stripe-sessions "
                                        "releases holds",
}
MONEY_IN_GATED = {
    ("POST", "/fin/v1/bank/events"): "applies a wire or ACH to an invoice (RTM-01)",
    ("POST", "/fin/v1/receipts/{receipt_id}/apply"): "Andre applies unapplied money to an invoice (RTM-01)",
    ("POST", "/fin/v1/stripe/events"): "applies a Stripe payment",
    ("POST", "/fin/v1/invoices/{invoice_id}/audit-status"): "asks Stripe; books a payment Finance had not heard of",
    ("POST", "/fin/v1/receipts/{receipt_id}/movements"): "Andre books or applies one movement of a client's money",
    ("POST", "/fin/v1/invoices/{invoice_id}/decision"): "Andre issues an invoice",
    ("POST", "/fin/v1/invoices/{invoice_id}/stripe-checkout"): "opens a payment page",
    ("POST", "/fin/v1/invoices/{invoice_id}/stripe-checkout/replace"): "closes a payment page and opens a new one",
    ("POST", "/fin/v1/invoices/{invoice_id}/stripe-checkout/close"): "closes payment pages; books what was paid on one",
}
NOT_CLIENT_MONEY = {
    ("POST", "/fin/v1/ops/observations/run"): "reads local breaks; private observation sidecar only, no financial Op or ledger posting",
    ("POST", "/fin/v1/invoices/{invoice_id}/void"): "cancels a wholly unpaid service receivable; no cash movement",
    ("PUT", "/fin/v1/clients/{client_id}/billing-contact"): "private receipt contact; no money movement",
    ("POST", "/fin/v1/client-receipts/{client_receipt_id}/delivery-review"): "operator evidence; no send or money movement",
    ("POST", "/fin/v1/payees"): "creates a creator payee record",
    ("POST", "/fin/v1/payees/{payee_id}/offboarding-notices"): "payee lifecycle",
    ("POST", "/fin/v1/payees/{payee_id}/callbacks"): "payee callback confirmation",
    ("POST", "/fin/v1/payees/{payee_id}/tax/b-notices"): "tax notice",
    ("POST", "/fin/v1/rate-cards/proposals"): "rate card text",
    ("POST", "/fin/v1/rate-cards/decisions"): "rate card approval",
    ("PUT", "/fin/v1/campaigns/{campaign_id}/commercial-profile"): "profile terms (funding happens on a matched "
                                                                     "deposit, which is gated)",
    ("PUT", "/fin/v1/clients/{client_id}/billing-profile"): "billing terms",
    ("POST", "/fin/v1/invoices"): "a draft (issuing it is gated)",
    ("POST", "/fin/v1/media-buys"): "a draft buy and its invoice (issuing it is gated)",
    ("POST", "/fin/v1/media-buys/{buy_id}/delivery"): "records the vendor's delivery",
    ("POST", "/fin/v1/media-buys/{buy_id}/cancel"): "voids an UNPAID buy (no money moves)",
    ("POST", "/fin/v1/client-receipts/{client_receipt_id}/send"): "a document",
    ("POST", "/fin/v1/receipts/{receipt_id}/return"): "records a return the BANK made (a fact); a sanctions-held "
                                                       "one is flagged OFAC (RTM-05)",
    ("POST", "/fin/v1/rails/{rail}/events"): "records what the payout rail did",
    ("POST", "/fin/v1/disputes"): "records a Stripe dispute (Stripe moves the money)",
    ("POST", "/fin/v1/disputes/{dispute_id}/outcome"): "records a dispute outcome",
    ("POST", "/fin/v1/reconciliations/run"): "reconciliation",
    ("POST", "/fin/v1/breaks/{break_id}/resolution"): "break bookkeeping",
    ("POST", "/fin/v1/treasury/sweeps"): "margin sweep: earned margin only, client deposits (2010) are never "
                                         "sweepable",
    ("POST", "/fin/v1/treasury/sweeps/{op_id}/decision"): "margin sweep approval (same)",
    ("POST", "/fin/v1/treasury/operations/{op_id}/settlement"): "Andre records a bank outcome already approved",
    ("POST", "/fin/v1/treasury/top-ups"): "Andre's operating cash INTO restricted cash",
    ("POST", "/fin/v1/clawbacks/{payee_id}/write-off"): "writes off a creator receivable",
    ("POST", "/fin/v1/exceptions/{exception_id}/decision"): "a limit override; the run and release are gated",
    ("POST", "/fin/v1/close/{entity}/{period}/tasks/{task}"): "month-end close",
    ("POST", "/fin/v1/close/{entity}/{period}/approve"): "month-end close",
    ("POST", "/fin/v1/journal/{entity}/corrections"): "Andre's journal correction (no bank movement)",
    ("POST", "/fin/v1/controls/{control_id}/results"): "control attestation",
    ("POST", "/fin/v1/rules/proposals"): "rules",
    ("POST", "/fin/v1/rules/decisions"): "rules",
    ("POST", "/fin/v1/tax/readiness"): "tax filing readiness",
    ("POST", "/fin/v1/reconcile"): "local-log / ledger reconcile",
    ("POST", "/fin/v1/refunds/{refund_id}/cancel"): "an UNPAID refund back to the campaign's deposit (2050 to 2010); "
                                                    "nothing leaves",
}
# AEGIS r11 R11-7: each money route's behavioural proof (a refused client's money does not move through it)
_P10, _R9, _BANK, _R11 = ("test_compliance_payouts_r10.py", "test_compliance_outflows_r9.py",
                          "test_compliance_bank_rtm.py", "test_aegis_r11_fin.py")
BEHAVIOUR = {
    ("POST", "/fin/v1/payout-handoffs"): [f"{_P10}::test_aegis_r10_1_probe_a_sanctioned_brands_deposit_pays_no_creator"],
    ("POST", "/fin/v1/payout-runs"): [f"{_P10}::test_a_payout_run_excludes_payables_of_a_brand_that_is_no_longer_allowed",
                                      f"{_P10}::test_another_brands_refusal_does_not_block_this_brands_creators"],
    ("POST", "/fin/v1/payout-batches/{batch_id}/decision"): [
        f"{_P10}::test_andres_approval_is_refused_with_the_ofac_warning_after_a_match"],
    ("POST", "/fin/v1/payout-batches/{batch_id}/second-approval"): [f"{_P10}::test_the_second_approver_is_refused_too"],
    ("POST", "/fin/v1/payout-batches/{batch_id}/release"): [
        f"{_P10}::test_the_release_excludes_an_item_whose_brand_was_matched_after_approval_and_funding",
        f"{_R11}::test_r11_5_p5_a_hold_booked_while_the_release_gathers_excludes_the_item"],
    ("POST", "/fin/v1/treasury/funding"): [
        f"{_P10}::test_rail_funding_is_refused_after_a_match_at_proposal_and_at_andres_decision"],
    ("POST", "/fin/v1/treasury/funding/{op_id}/decision"): [
        f"{_P10}::test_rail_funding_approved_while_allowed_is_refused_at_execution_after_a_match"],
    ("POST", "/fin/v1/refunds/{campaign_id}"): [f"{_R9}::test_aegis_r9_probe_a_sanctioned_clients_deposit_is_never_refunded"],
    ("POST", "/fin/v1/refunds/{refund_id}/decision"): [
        f"{_R9}::test_a_refund_proposed_while_allowed_is_refused_at_approval_with_an_ofac_warning_for_andre"],
    ("POST", "/fin/v1/refunds/{refund_id}/repay"): [
        f"{_P10}::test_o4_a_refund_is_not_paid_again_after_the_client_becomes_an_ofac_match"],
    ("POST", "/fin/v1/media-buys/{buy_id}/vendor-payments"): [
        f"{_BANK}::test_a_vendor_payment_reads_the_clients_activation_at_the_moment_of_payment",
        f"{_BANK}::test_rtm01b_no_vendor_is_paid_from_a_sanctioned_clients_wire"],
    ("POST", "/fin/v1/invoices/{invoice_id}/compliance-hold/release"): [
        "test_compliance_hold_r5.py::test_a_sanctions_hold_is_marked_and_never_released_by_refund_or_allow"],
    ("POST", "/fin/v1/receipts/{receipt_id}/compliance-hold/release"): [
        f"{_R11}::test_r11_2_the_receipt_release_is_andre_only_and_refuses_a_plain_hold_while_still_refused"],
    ("POST", "/fin/v1/jobs/{job}/run"): [
        f"{_P10}::test_an_accrual_job_retry_accrues_only_once_the_brand_is_allowed_again"],
    ("POST", "/fin/v1/bank/events"): [f"{_BANK}::test_rtm01a_a_wire_from_a_sanctioned_client_is_booked_but_held"],
    ("POST", "/fin/v1/receipts/{receipt_id}/apply"): [
        f"{_R11}::test_r11_1_p2_held_unapplied_money_is_never_applied_to_another_clients_invoice",
        f"{_R11}::test_r11_1_an_unheld_receipt_whose_source_client_is_refused_now_is_not_applied_elsewhere"],
    ("POST", "/fin/v1/stripe/events"): [
        "test_compliance_gate_adr0024.py::test_a_payment_from_a_client_refused_at_booking_is_booked_and_held"],
    ("POST", "/fin/v1/invoices/{invoice_id}/audit-status"): [
        "test_audit_desk_status.py::test_a_refused_clients_payment_the_status_itself_finds_is_booked_and_held"],
    ("POST", "/fin/v1/receipts/{receipt_id}/movements"): [
        "test_one_register.py::test_money_compliance_does_not_allow_is_not_given_to_a_payment",
        "test_one_register.py::test_money_in_by_hand_from_a_client_compliance_refuses_is_held"],
    ("POST", "/fin/v1/invoices/{invoice_id}/decision"): [
        "test_compliance_gate_adr0024.py::test_a_refused_or_lapsed_activation_refuses_the_invoice"],
    ("POST", "/fin/v1/invoices/{invoice_id}/stripe-checkout"): [
        "test_compliance_gate_adr0024.py::test_no_stripe_page_without_a_current_allow"],
    ("POST", "/fin/v1/invoices/{invoice_id}/stripe-checkout/close"): [
        "test_close_pages.py::test_a_refused_clients_payment_the_closing_finds_is_booked_and_held"],
    ("POST", "/fin/v1/invoices/{invoice_id}/stripe-checkout/replace"): [
        "test_audit_desk_replace.py::test_no_new_page_for_a_client_compliance_refuses_and_the_old_one_is_closed"],
}
# the jobs route dispatches by name: these jobs move or commit client money and must each reach Compliance
JOBS_MONEY_OUT = ("job_accrual", "job_rail_sync", "job_stripe_sessions")
# handler helpers that are not the route's action (the founder-refusal audit of an Andre route)
NOT_ACTIONS = ("founder_refused",)


def _handler_calls(tree: ast.AST) -> set[str]:
    """The service methods a handler can reach: every ``<alias>.<name>`` (called or not) where ``<alias>`` is ``svc`` or
    a name bound to it (``s = svc``; ``t = s``), and every ``getattr(<alias>, "<name>")``. A ``getattr`` whose name is
    not a literal yields ``"*"`` (unknown: treated as a write). AEGIS r13 R13-4."""
    aliases = {"svc"}
    grew = True
    while grew:
        grew = False
        for n in ast.walk(tree):
            if isinstance(n, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and isinstance(n.value, ast.Name) \
                    and n.value.id in aliases:
                targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                for t in targets:
                    if isinstance(t, ast.Name) and t.id not in aliases:
                        aliases.add(t.id)
                        grew = True
    out: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in aliases:
            out.add(n.attr)
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "getattr" and n.args \
                and isinstance(n.args[0], ast.Name) and n.args[0].id in aliases:
            name = n.args[1] if len(n.args) > 1 else None
            out.add(name.value if isinstance(name, ast.Constant) and isinstance(name.value, str) else "*")
    return out


def _routes() -> dict[tuple[str, str], set[str]]:
    """(method, path) -> the ``svc.<name>`` service methods its handler calls. AEGIS r11 R11-7: discovered from the
    LIVE app's routes (every declaration form), each handler's own source parsed for ``svc.<name>(...)`` calls."""
    import inspect
    import textwrap

    from helpers import Harness
    out: dict[tuple[str, str], set[str]] = {}
    for r in Harness().app.routes:
        methods = set(getattr(r, "methods", None) or ()) & {"POST", "PUT", "PATCH", "DELETE"}
        if not methods:
            continue
        tree = ast.parse(textwrap.dedent(inspect.getsource(r.endpoint)))
        calls = _handler_calls(tree)
        for m in methods:
            out[(m, r.path)] = calls
    return out


def _graph() -> dict[str, set[str]]:
    """Service method name -> every ``self.<name>`` it references (calls, and dispatch tables), over the mixins."""
    g: dict[str, set[str]] = {}
    for mod in SERVICE_MODULES:
        tree = ast.parse((SRC / mod).read_text())
        for cls in tree.body:
            if not isinstance(cls, ast.ClassDef) or not (cls.name.endswith("Mixin") or cls.name == "FinanceService"):
                continue
            for f in cls.body:
                if isinstance(f, ast.FunctionDef):
                    g.setdefault(f.name, set()).update(
                        n.attr for n in ast.walk(f) if isinstance(n, ast.Attribute)
                        and isinstance(n.value, ast.Name) and n.value.id == "self")
    return g


def _reaches(g: dict[str, set[str]], start: str, target: str = TARGET) -> bool:
    seen, todo = set(), [start]
    while todo:
        m = todo.pop()
        if m == target:
            return True
        if m in seen:
            continue
        seen.add(m)
        todo += sorted(g.get(m, ()))
    return False


def test_every_state_changing_route_is_classified():
    routes = set(_routes())
    tables = (MONEY_OUT, MONEY_IN_GATED, NOT_CLIENT_MONEY)
    classified = set().union(*map(set, tables))
    assert routes - classified == set(), ("unclassified route(s): decide whether they move a client's money",
                                          sorted(routes - classified))
    assert classified - routes == set(), ("classified route(s) that no longer exist", sorted(classified - routes))
    for a, b in ((0, 1), (0, 2), (1, 2)):
        assert not set(tables[a]) & set(tables[b])


def test_every_money_route_reaches_the_compliance_check():
    routes, g = _routes(), _graph()
    assert TARGET in g and "client_activation" in str(ast.dump(ast.parse((SRC / "svc_books.py").read_text())))
    missing = []
    for key in sorted(set(MONEY_OUT) | set(MONEY_IN_GATED)):
        methods = routes[key]
        assert methods, (key, "handler calls no service method")
        for m in methods:
            if m == "run_job" or m in NOT_ACTIONS:
                continue
            if not _reaches(g, m):
                missing.append((key, m))
    for m in JOBS_MONEY_OUT + ("_execute_transfer",):
        if not _reaches(g, m):
            missing.append(("job/transfer", m))
    assert not missing, ("money routes that never ask Compliance", missing)


def test_the_jobs_route_dispatches_the_money_jobs():
    src = (SRC / "svc_recon.py").read_text()
    for m in JOBS_MONEY_OUT:
        assert f"self.{m}" in src, m


def test_the_invariant_catches_a_route_that_stops_asking():
    """Self-test: drop the Compliance question from the scheduler's refund proposal and the graph no longer reaches it
    from that route (``repay_refund`` asks twice, before the approval and at every transfer attempt, so dropping one
    of the two is caught by the o4 tests in test_compliance_payouts_r10.py instead)."""
    g = _graph()
    assert _reaches(g, "propose_refund")
    g2 = {k: (v - {"_outflow_reasons"} if k == "propose_refund" else v) for k, v in g.items()}
    assert not _reaches(g2, "propose_refund")


def test_every_money_route_is_paired_with_behavioural_tests_that_pass(tmp_path):
    """AEGIS r11 R11-7: each money route has behavioural proof that the REFUSED client's money does not move through
    it (the right client asked, on every branch to the effect); the named tests exist and are run here."""
    import re
    import subprocess
    import sys
    from pathlib import Path as P
    here = P(__file__).resolve().parent
    money = set(MONEY_OUT) | set(MONEY_IN_GATED)
    assert set(BEHAVIOUR) == money, ("money routes without behavioural proof", sorted(money - set(BEHAVIOUR)),
                                     "stale", sorted(set(BEHAVIOUR) - money))
    ids = []
    for key, tests in sorted(BEHAVIOUR.items()):
        assert tests, key
        for t in tests:
            mod, fn = t.split("::")
            assert re.search(rf"^def {re.escape(fn)}\(", (here / mod).read_text(), re.M), (key, t)
            ids.append(str(here / mod) + "::" + fn)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        "--basetemp", str(tmp_path / "behavioural-proof"), *sorted(set(ids))],
                       cwd=str(here.parent), capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, (r.stdout[-3000:], r.stderr[-1000:])


# AEGIS r12 R12-4: GET handlers that write at all (never a money effect) -- any other GET that can write fails
GET_WRITES = {
    ("GET", "/fin/v1/integrity"): "the route passes record=False; FC-04's recorded check is the scheduler job's",
    ("GET", "/fin/v1/rules"): "records the seed rules proposal once (rules, not money)",
}
MONEY_EFFECTS = ("_post", "_execute_transfer", "_submit_item", "_accrue", "_release_compliance_hold",
                 "_release_receipt_hold")


def _all_routes():
    import inspect
    import textwrap

    from helpers import Harness
    return list(Harness().app.routes), inspect, textwrap


def test_every_entry_of_the_app_is_a_plain_api_route_no_mount():
    """AEGIS r12 R12-4: a mounted sub-app (or any other route type) would escape route discovery: none is allowed."""
    from fastapi.routing import APIRoute
    routes, _i, _t = _all_routes()
    other = [(type(r).__name__, getattr(r, "path", "?")) for r in routes if not isinstance(r, APIRoute)]
    assert not other, ("routes that are not APIRoutes (mounts, sub-apps)", other)


def test_no_get_route_changes_state_beyond_its_declared_reason():
    """AEGIS r12 R12-4: a GET (or HEAD) handler that can reach a write is allowed only in GET_WRITES, and none of those
    reaches a money effect."""
    routes, inspect, textwrap = _all_routes()
    g = _graph()
    found = {}
    for r in routes:
        methods = set(getattr(r, "methods", None) or ()) & {"GET", "HEAD"}
        if not methods:
            continue
        tree = ast.parse(textwrap.dedent(inspect.getsource(r.endpoint)))
        calls = _handler_calls(tree)
        writes = sorted(c for c in calls if c == "*" or _reaches(g, c, "_commit") or _reaches(g, c, "_post"))
        if writes:
            found[("GET", r.path)] = writes
    assert set(found) <= set(GET_WRITES), ("GET routes that write", {k: v for k, v in found.items()
                                                                     if k not in GET_WRITES})
    for key, methods in found.items():
        for m in methods:
            for eff in MONEY_EFFECTS:
                assert not _reaches(g, m, eff), (key, m, eff)
