"""Gate 5, N24: what one more client, and a day without a new client, may write into the five stores. The rehearsal runs the REAL Legal, client
page, Finance, Compliance and SEO (devtools/capacity_rehearsal.py); it lives here because this suite has the pins of all of them."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_a_client_and_a_day_stay_in_their_budget():
    p = subprocess.run([sys.executable, "-B", str(ROOT / "devtools/capacity_rehearsal.py"), "--clients", "3", "--check"],
                       capture_output=True, text=True, timeout=600,
                       env={"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1", "TMPDIR": tempfile.gettempdir()})
    assert p.returncode == 0, p.stderr[-4000:]
    assert p.stdout.startswith("REHEARSAL with made-up clients")
