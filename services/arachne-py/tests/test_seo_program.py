"""What only the real seo-py can show. SEO_PY names its folder when it does not stand beside this service."""

import httpx
import pytest

import seo_rig
from arachne import evidence, sender
from arachne.evidence import Evidence
from arachne.record import Recorder
from ledger import HttpLedgerClient
from test_engine import link, prose, small_site
from test_sender import send, wire  # noqa: F401  (fixtures)

pytestmark = pytest.mark.skipif(seo_rig.program_source() is None, reason="no seo-py that takes crawls here")


@pytest.fixture
def seo(tmp_path):
    s = seo_rig.Program(tmp_path / "seo")
    yield s
    s.close()


def test_the_seo_service_finds_the_end_of_the_crawl_on_the_ledger(rig, site, seo, send, monkeypatch):  # noqa: F811
    monkeypatch.setattr(evidence, "RETRY_S", 0.0)
    small_site(site)
    crawl, book = rig.new(), Recorder(HttpLedgerClient(seo.ledger.url, seo_rig.LEDGER))
    assert rig.crawl(crawl, evidence=Evidence(rig.store, book, 5)).run() == "COMPLETE"
    assert send(crawl)["state"] == "RECEIVED"
    assert len(seo.ledger.of("crawl_received")) == 1
    up, = httpx.get(seo.url + "/seo/v1/tenants/acme/crawls", trust_env=False, timeout=60, headers={
        "Authorization": f"Bearer {seo_rig.TOKEN}", "X-SEO-Caller-Token": seo_rig.AGENT}).json()
    assert up["received"]["on_ledger"] is True and up["received"]["unanchored"] == 0 and up["complete"] is True


def test_pieces_of_full_size_are_taken(rig, site, seo, send, monkeypatch):  # noqa: F811
    monkeypatch.setattr(sender, "PIECE", 90_000)
    site["/"] = link(*(f"/{i}" for i in range(1, 9)))
    for i in range(1, 9):
        site[f"/{i}"] = f"<title>{i}</title>" + prose(i, 6000)
    row = send(rig.go()[0])
    assert row["state"] == "RECEIVED" and row["pieces"] > len(sender.STREAMS), "more than one piece of pages"
