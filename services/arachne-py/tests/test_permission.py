"""Whose site may be crawled: the client's own with his consent, or another's on a recorded basis. Else nobody's."""

import pytest

from arachne import __main__ as cli
from arachne.config import Config, permission
from arachne.control import Control
from arachne.coordinator import Schedule
from arachne.engine import Crawl
from arachne.outbound import Outbound
from arachne.store import TenantStore
from arachne.urls import parse

AT = "2026-12-24T00:00:00Z"


def consent(site="shop.example"):
    return {"site": site, "reference": "consent-0001", "recorded_at": AT}


def basis(site="shop.example", **more):
    return {**consent(site), "listed_by": "account manager", "terms_read_at": AT, **more}


@pytest.mark.parametrize("config, hosts, answer", [
    ({}, [], None), ({"own_site_consent": consent()}, [], "OWN_SITE"), ({"site_basis": basis()}, [], "RECORDED_BASIS"),
    ({"own_site_consent": consent("www.shop.example")}, ["www.shop.example"], "OWN_SITE"),
    ({"own_site_consent": consent()}, ["blog.shop.example"], "OWN_SITE"),
    ({"own_site_consent": consent("other.example")}, [], None), ({"site_basis": basis("other.example")}, [], None),
    ({"own_site_consent": consent()}, ["rival.example"], None),
    ({"own_site_consent": consent()}, ["notshop.example"], None),
    ({"agreed_pace": {**consent(), "delay_ms": 500}}, [], None)])
def test_who_may_be_crawled(config, hosts, answer):
    seed = parse("https://shop.example/")
    assert permission(Config(**config), seed, [seed.host, *hosts]) == answer


def test_test_names_need_no_paper_but_cannot_carry_a_real_site_with_them():
    seed = parse("http://shop.test/")
    assert permission(Config(), seed, ["shop.test"]) == "LOCAL_TEST"
    assert permission(Config(), seed, ["shop.test", "rival.example"]) is None


@pytest.mark.parametrize("wrong", [
    {"terms_read_at": "yesterday"}, {"terms_read_at": ""}, {"listed_by": " "}, {"listed_by": None}, {"reference": "x"},
    {"extra": "1"}])
def test_a_basis_with_a_hole_in_it_is_refused(wrong):
    with pytest.raises(ValueError):
        Config(site_basis=basis(**wrong))
    with pytest.raises(ValueError):
        Config(site_basis=consent())


class NoDoor(Outbound):
    def get(self, *_, **__):
        raise AssertionError("a request was about to be made")


def test_a_crawl_without_a_basis_sends_nothing_even_when_it_was_under_way(tmp_path):
    store, door = TenantStore(tmp_path, "acme"), NoDoor(Control(tmp_path))
    crawl = store.create_crawl(parse("https://shop.example/"), ["shop.example"], Config().as_dict())
    Crawl(store, door, crawl, None).start()
    assert store.crawl(crawl)["state"] == "REFUSED", "before the first step already"
    assert Crawl(store, door, crawl, None).run(1) == "REFUSED"
    assert store.crawl(crawl)["stopped_by"] == "NO_BASIS"
    store.set_state(crawl, "RUNNING")
    assert Crawl(store, door, crawl, None).step() is None and store.crawl(crawl)["state"] == "REFUSED"
    store.close()


def test_the_schedule_and_the_command_line_refuse_it_too(tmp_path, monkeypatch, capsys):
    store = TenantStore(tmp_path / "a", "acme")
    with pytest.raises(ValueError, match="basis"):
        Schedule(store).add("https://shop.example/", 3600)
    Schedule(store).add("https://shop.example/", 3600, site_basis=basis())
    store.close()
    monkeypatch.setenv("LEDGER_SERVICE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("LEDGER_SERVICE_TOKEN", "x" * 32)
    ask = ["crawl", "--data", str(tmp_path / "b"), "--tenant", "acme", "--seed", "https://shop.example/"]
    assert cli.main(ask) == 2
    assert "recorded basis" in capsys.readouterr().err and not (tmp_path / "b").exists()
