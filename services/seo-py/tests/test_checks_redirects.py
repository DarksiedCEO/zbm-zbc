"""The redirects check end to end: real app, registered sites only, stored result, client document."""

from __future__ import annotations

import pytest

import redirect_planner
from checks import redirects
from checks_support import found, opened, report, run, supplied

KIND = "redirects"
S = "https://acme.test"


def page(path: str, key: str | None = "k") -> dict:
    return {"url": S + path, "key": key}


def seen(path: str, status: int | None = 200, key: str | None = None, to: str | None = None) -> dict:
    return {"url": S + path, "status": status, "key": key, "location": to}


def body(old: list, new: list, crawl: list) -> dict:
    return supplied(old_pages=old, new_pages=new, crawl=crawl)


@pytest.fixture
def o(hd):
    return opened(hd)


def test_each_old_address_gets_its_plan_or_a_person(o):
    b = body([page("/gone", "a"), page("/hop", "b"), page("/lost", "zz"), page("/unseen", "a"), page("/fine", "f"),
              page("/nokey", None)],
             [page("/a", "a"), page("/b", "b"), page("/fine", "f")],
             [seen("/gone", 404), seen("/hop", 301, to="/hop2"), seen("/hop2", 301, to="/b"), seen("/b", key="b"),
              seen("/a", key="a"), seen("/lost", 404), seen("/fine", key="f"), seen("/nokey", key="a")])
    got = o.ok(run(o, KIND, b), 201)
    assert found(got) == {"old-1": "fix_404", "old-2": "collapse_chain", "old-3": "no_matching_page",
                          "old-4": "crawl_unusable", "old-6": "no_content_key"}
    assert (got["result"]["outcome"], got["result"]["judged"], got["result"]["items"]) == ("PARTIAL", 4, 6)
    chain = next(f for f in got["result"]["findings"] if f["ref"] == "old-2")
    assert chain["detail"] == {"address": S + "/hop", "now": "chain", "hops": 2, "redirect_to": S + "/b"}
    again = o.restart()
    doc = again.ok(report(again, [got["check_id"]]), 201)["content"]
    assert S + "/hop" in doc and S + "/b" in doc and "None was set." in doc


@pytest.mark.parametrize("where", ["old_pages", "new_pages"])
@pytest.mark.parametrize("host", ["globex.test", "acme.test.evil.test", "www.acme.test"])
def test_a_site_that_is_not_this_clients_is_refused(o, where, host):
    b = body([page("/x")], [page("/y")], [])
    b[where][0]["url"] = f"https://{host}/x"
    o.refused(run(o, KIND, b), 403, "DOMAIN_NOT_AUTHORIZED")
    assert not o.svc.checks


def test_a_redirect_that_leaves_the_site_is_evidence_not_an_error(o):
    got = o.ok(run(o, KIND, body([page("/x", "a")], [page("/a", "a")], [
        seen("/x", 301, to="https://shop.example.com/x"), seen("/a", key="a"),
        {"url": "https://shop.example.com/x", "status": 404, "key": None, "location": None}])), 201)
    assert found(got) == {"old-1": "fix_broken_redirect"}


def test_an_address_that_looks_like_personal_data_is_judged_but_not_kept(o):
    path = "/unsubscribe?email=jane.roe%40example.com"
    got = o.ok(run(o, KIND, body([page(path, "a")], [page("/a", "a")], [seen(path, 404), seen("/a", key="a")])), 201)
    assert found(got) == {"old-1": "fix_404"}
    assert got["result"]["findings"][0]["detail"]["address"] == redirects.WITHHELD
    assert "jane" not in str(list(o.svc.log.iter_records()))


@pytest.mark.parametrize("b", [
    body([page("/x"), page("/x")], [], []), body([{"url": "ftp://acme.test/x", "key": "k"}], [], []),
    body([page("/x", "Not A Key")], [], []),
])
def test_malformed_sites_are_refused(o, b):
    o.refused(run(o, KIND, b), 422, "CHECK_INPUT_INVALID")


def test_one_clients_plan_does_not_exist_for_another(o):
    cid = o.ok(run(o, KIND, body([page("/x")], [], [seen("/x", 404)])), 201)["check_id"]
    o.refused(o.get(f"/tenants/globex/checks/{cid}"), 404, "CHECK_NOT_FOUND")
    o.refused(report(o, [cid], tid="globex"), 404, "CHECK_NOT_FOUND")


def test_the_document_never_cuts_an_address(o):
    long = "/" + "very-long-name-" * 20 + "end"
    cid = o.ok(run(o, KIND, body([page("/x", "a")], [page(long, "a")], [seen("/x", 404), seen(long, key="a")])),
               201)["check_id"]
    assert S + long in o.ok(report(o, [cid]), 201)["content"]


def test_every_reason_the_planner_gives_has_words(o):
    person = {"crawl_unusable", "no_content_key", "inventory_conflict", "source_is_live_page", "no_matching_page",
              "ambiguous_target", "target_not_live"}
    assert set(redirects.CHECK.texts) == person | set(redirect_planner.REDIRECT_REASONS.values())
