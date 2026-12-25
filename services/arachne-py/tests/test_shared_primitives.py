"""The carried primitives are seo-py's certified files, byte for byte. A fix belongs there and is carried again."""

import hashlib
from pathlib import Path

import pytest

SERVICES = Path(__file__).resolve().parents[2]
SHARED = [f"primitives/{n}.py" for n in ("__init__", "fetch", "parse", "robots", "diff")] + ["ledger.py"]
# Carried ahead of its merge: the linear matcher of seo-py commit 38f75fc0. It holds only while seo-py still has the exact
# file it replaces; once that commit is merged the two are compared like the others, and this entry can go.
AHEAD = {"primitives/robots.py": ("4e52f75109944504dc689b3210ab5aa6dcb62bc5ae0290d6a535fe10de8b15fa",
                                  "899e4b634f886a794f58209a2c2d05e2ee6cd67afc8cea6591b1be816db9d0ce")}


@pytest.mark.parametrize("name", SHARED)
def test_a_carried_file_is_the_certified_one(name):
    ours, theirs = ((SERVICES / s / "src" / name).read_bytes() for s in ("arachne-py", "seo-py"))
    if ours != theirs:
        assert tuple(hashlib.sha256(b).hexdigest() for b in (theirs, ours)) == AHEAD.get(name)


def test_nothing_else_is_in_the_carried_package():
    folder = SERVICES / "arachne-py/src/primitives"
    assert sorted(p.name for p in folder.glob("*.py")) == sorted(Path(n).name for n in SHARED[:-1])
