"""The carried primitives are seo-py's certified files, byte for byte. A fix belongs there and is carried again."""

from pathlib import Path

import pytest

SERVICES = Path(__file__).resolve().parents[2]
SHARED = [f"primitives/{n}.py" for n in ("__init__", "fetch", "parse", "robots", "diff")] + ["ledger.py"]


@pytest.mark.parametrize("name", SHARED)
def test_a_carried_file_is_the_certified_one(name):
    assert (SERVICES / "arachne-py/src" / name).read_bytes() == (SERVICES / "seo-py/src" / name).read_bytes()


def test_nothing_else_is_in_the_carried_package():
    folder = SERVICES / "arachne-py/src/primitives"
    assert sorted(p.name for p in folder.glob("*.py")) == sorted(Path(n).name for n in SHARED[:-1])
