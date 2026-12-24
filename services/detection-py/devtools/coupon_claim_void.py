"""Print the void entry for one coupon claim entry the claim book cannot read (docs/rr/coupon-leaks.md section 6).

It only prints. Who may write a void to the evidence ledger is not decided, so ``--write`` is refused, and the claim
book refuses a void it finds (COUPON_VOID_NOT_AUTHORISED) until that decision is made.

    PYTHONPATH=src python3 devtools/coupon_claim_void.py --target-seq 4 --target-event-id rrcc1-... \\
        --operator op-ref --reason UNPARSEABLE_ENTRY
"""

from __future__ import annotations

import argparse
import json
import sys

from agents import coupon_claims as cc


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Print the void entry for one unreadable coupon claim entry.")
    p.add_argument("--target-seq", type=int, required=True)
    p.add_argument("--target-event-id", required=True)
    p.add_argument("--operator", required=True, help="an operator reference id, never a name or an e-mail address")
    p.add_argument("--reason", choices=cc.VOID_REASONS, required=True)
    p.add_argument("--write", action="store_true", help="refused: who may write voids is not decided")
    args = p.parse_args(argv)
    if args.write:
        print("refused: writing voids is parked until it is decided who may do it", file=sys.stderr)
        return 2
    try:
        void = cc.Void(target_seq=args.target_seq, target_event_id=args.target_event_id, reason=args.reason,
                       operator=args.operator)
    except ValueError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    print(json.dumps({"event_id": void.event_id(), "event_type": cc.VOID_EVENT_TYPE,
                      "subject_id": void.subject_id(), "summary": void.summary(),
                      "payload": {"summary": void.summary()}}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
