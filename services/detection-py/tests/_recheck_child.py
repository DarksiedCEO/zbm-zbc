"""One detection-py process lifetime for the re-check restart tests: imports ``api`` (RECHECK built from the
environment, HttpLedger over loopback), posts each JSON body read from stdin to ``POST /revenue-recovery/recheck`` in
order and prints ``[[status, body, Idempotent-Replay], ...]`` as one JSON line. Run as a script by
tests/test_rr_recheck_restart.py; never imported by the suite."""

from __future__ import annotations

import json
import os
import sys


def main() -> None:
    """Post the bodies, print the answers."""
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:0] = [os.path.join(os.path.dirname(here), "src"), here]
    from fastapi.testclient import TestClient

    import api
    client = TestClient(api.app, headers={"Authorization": f"Bearer {os.environ['ZBM_SERVICE_TOKEN']}"})
    out = []
    for body in json.loads(sys.stdin.read()):
        r = client.post("/revenue-recovery/recheck", json=body)
        out.append([r.status_code, r.json(), r.headers.get("Idempotent-Replay")])
    print(json.dumps(out))


if __name__ == "__main__":
    main()
