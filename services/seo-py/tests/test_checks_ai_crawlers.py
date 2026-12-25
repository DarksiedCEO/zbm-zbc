"""The ai-crawlers check end to end: registered sites only, nothing unproved reads as open."""

from __future__ import annotations

import pytest

from checks_support import found, opened, report, run, supplied

KIND = "ai-crawlers"
OPEN = "User-agent: *\nDisallow: /admin/\n"


def crawler(name: str = "ClaudeBot", want: str = "allow", identity: str = "verified", status: int = 200,
            **over) -> dict:
    return {"name": name, "want": want, "probe": {"identity": identity, "status": status, "headers": {}},
            "edge": []} | over


def body(*crawlers, text: str = OPEN, **over) -> dict:
    return supplied(**{"domain": "acme.test", "paths": ["/", "/blog/one"], "robots": {"status": 200, "text": text},
                       "baseline": {"status": 200}, "crawlers": list(crawlers), **over})


@pytest.fixture
def o(hd):
    return opened(hd)


def test_each_crawler_is_open_closed_or_not_known(o):
    got = o.ok(run(o, KIND, body(
        crawler(), crawler("PerplexityBot"), crawler("Bingbot", "block"), crawler("OAI-SearchBot", probe=None),
        {"name": "Google-Extended", "want": "allow"},
        text=OPEN + "User-agent: PerplexityBot\nDisallow: /blog/\n")), 201)
    assert found(got) == {"PerplexityBot": "blocked_but_wanted", "Bingbot": "reachable_but_unwanted",
                          "OAI-SearchBot": "not_known"}
    blocked = next(f for f in got["result"]["findings"] if f["ref"] == "PerplexityBot")
    assert blocked["detail"] == {"reasons": ["robots disallowed"], "blocked_paths": ["/blog/one"],
                                 "change_in": ["robots"]}
    assert (got["result"]["outcome"], got["result"]["judged"]) == ("PARTIAL", 4)
    doc = o.ok(report(o, [got["check_id"]]), 201)["content"]
    assert "A crawler you want is blocked" in doc and "Being reachable does not mean being cited." in doc


@pytest.mark.parametrize("over", [{"robots": None}, {"baseline": None}])
def test_what_was_not_observed_is_not_open(o, over):
    got = o.ok(run(o, KIND, body(crawler(), **over)), 201)
    assert found(got) == {"ClaudeBot": "not_known"} and got["result"]["outcome"] == "INSUFFICIENT_EVIDENCE"


def test_a_refusal_under_a_borrowed_name_proves_nothing(o):
    got = o.ok(run(o, KIND, body(crawler(identity="spoofed", status=403))), 201)
    assert found(got) == {"ClaudeBot": "not_known"}


def test_an_encoded_star_in_robots_txt_is_a_review_here_too(o):
    got = o.ok(run(o, KIND, body(crawler(), text="User-agent: *\nDisallow: /\nAllow: /%2A\n")), 201)
    assert got["result"]["findings"][0]["detail"]["reasons"] == ["robots suspect rule"]
    assert found(got) == {"ClaudeBot": "not_known"}


def test_googles_policy_token_open_while_googlebot_is_shut_is_said(o):
    got = o.ok(run(o, KIND, body({"name": "Google-Extended", "want": "allow"},
                                 text=OPEN + "User-agent: Googlebot\nDisallow: /blog/\n")), 201)
    assert found(got) == {"Google-Extended": "crawler_note"}
    assert "Googlebot is blocked on /blog/one" in got["result"]["findings"][0]["detail"]["note"][0]


@pytest.mark.parametrize("domain", ["globex.test", "www.acme.test"])
def test_a_site_that_is_not_this_clients_is_refused(o, domain):
    o.refused(run(o, KIND, body(crawler(), domain=domain)), 403, "DOMAIN_NOT_AUTHORIZED")


def test_neither_headers_nor_robots_text_are_kept(o):
    secret = crawler()
    secret["probe"]["headers"] = {"Set-Cookie": "session=abc123"}
    o.ok(run(o, KIND, body(secret, text=OPEN + "# owner note 77\n")), 201)
    kept = str(list(o.svc.log.iter_records()))
    assert "abc123" not in kept and "owner note" not in kept


def test_malformed_input_is_refused(o):
    o.refused(run(o, KIND, body(crawler(), crawler())), 422, "CHECK_INPUT_INVALID")
    o.refused(run(o, KIND, body(crawler(), paths=["no-slash"])), 422, "CHECK_INPUT_INVALID")
    assert run(o, KIND, body(crawler("OtherBot"))).status_code == 422
