"""
The Finance half of ``test_order_number_with_finance.py``: finance-py's REAL app and REAL Legal client, fed with the answers
Legal's real app gave (JSON on standard input: ``answers`` by moment, ``asks`` as [moment, SOW]). No network; Stripe is
Finance's simulator. A script, because both services have modules with the same names. Prints one JSON object.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
FINANCE = Path(__file__).resolve().parents[2] / "finance-py"
sys.path[:0] = [str(FINANCE / "src"), str(FINANCE / "tests")]
os.chdir(FINANCE)
for k in [k for k in os.environ if k.startswith(("FIN_", "LEDGER_", "STRIPE"))]:
    del os.environ[k]
os.environ["FIN_SERVICE_TOKEN"] = "test-fin-service-token-do-not-use-0123456"

import httpx  # noqa: E402
import test_stripe_incoming as stripe_tests  # noqa: E402
from clients import HttpLegal  # noqa: E402
from test_audit_desk_requests import body  # noqa: E402
from test_one_order import approve  # noqa: E402


def main() -> None:
    given = json.load(sys.stdin)
    now = {}
    legal = HttpLegal("http://legal.test", "s" * 40, "c" * 40, transport=httpx.MockTransport(
        lambda q: httpx.Response(now["code"], json=now["body"])))
    with tempfile.TemporaryDirectory(prefix="order-number-") as tmp:
        hr = stripe_tests.make(stripe_tests.keys.__wrapped__(Path(tmp)), FIN_CARD_PREPAYMENTS="1")
        hr.svc.ports.legal.sow_price = legal.sow_price
        out = []
        for moment, sow in given["asks"]:
            now.update(given["answers"][moment])
            r = hr.post("/fin/v1/invoices", body(legal_ref=sow), caller="audit_desk")
            if r.status_code == 201:                                        # Andre issues each draft: only that bills an order
                hr.ok(approve(hr, r.json()["invoice"]))
            out.append({"code": r.status_code, "detail": r.json().get("detail"), "invoices": len(hr.svc.db["invoices"])})
    print(json.dumps(out))


main()
