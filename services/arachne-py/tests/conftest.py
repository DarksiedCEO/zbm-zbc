import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
for p in (HERE.parent / "src", HERE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


@pytest.fixture
def store(tmp_path):
    from arachne.store import TenantStore
    s = TenantStore(tmp_path, "acme")
    yield s
    s.close()


@pytest.fixture
def site():
    from sites import Site
    s = Site()
    yield s
    s.close()


@pytest.fixture
def rig(tmp_path, site):
    from rig import Rig
    r = Rig(tmp_path / "data", {n: site.port for n in ("shop.test", "www.shop.test", "other.test", "evil.test")})
    yield r
    r.close()
