"""CI-1 product-change watcher: unit rules, must-nevers, hostile input, and certification against the shared MVP
fixture pool (CI watch corpus, 30 pages x 10 versions per seed). The key is the generator's planted answer; this test
never imports the pool's oracle."""

import ast
import copy
import sys
from collections import OrderedDict
from pathlib import Path

import pytest

import change_watcher as cw

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
SRC = Path(__file__).resolve().parents[1] / "src" / "change_watcher.py"
LABEL = cw.FIXTURE_LABEL
URL = "https://rival-abc123.test/pricing"

PLANS = [("Starter", 59, ["Call tracking", "Review requests", "Web chat"]),
         ("Pro", 109, ["Call tracking", "Review requests", "Team inbox", "Web chat", "Zapier integration",
                       "Auto-replies"])]
ENTRIES = [("ship", "2026-01-13", "Review requests"), ("ship", "2026-02-15", "AI receptionist")]
TERMS = "Setup fee of $299 applies."


def page(plans=PLANS, entries=None, terms=TERMS, csrf="123456789", headline="Grow faster with every call",
         utm="?utm_source=nav&utm_campaign=v1", cookie=False, quotes=("Great tool!", "Saved us hours.", "Five stars."),
         footer="Updated 2026-11-02. Session 240532", head_extra="", body_extra="", feature_order=None):
    parts = [f'<html><head><meta name="csrf-token" content="{csrf}">{head_extra}</head><body>',
             f'<h1 class="ab-headline">{headline}</h1>',
             f'<nav><a href="https://rival-abc123.test/signup{utm}">Sign up</a></nav>']
    if cookie:
        parts.append('<div class="cookie-banner">We use cookies. <button>Accept</button></div>')
    if entries is None:
        for name, price, feats in plans:
            fs = sorted(feats) if feature_order is None else feature_order(feats)
            parts.append(f'<section class="plan" data-plan="{name}"><h3>{name}</h3><span class="price">${price}/mo</span>'
                         f'<ul class="features">{"".join(f"<li>{f}</li>" for f in fs)}</ul></section>')
    else:
        for t, d, f in entries:
            parts.append(f'<article class="entry" data-type="{t}"><time>{d}</time>'
                         f'<p>{"Shipped" if t == "ship" else "Removed"}: {f}</p></article>')
    parts.append(body_extra)
    parts.append('<aside class="testimonials">' + "".join(f"<q>{q}</q>" for q in quotes) + "</aside>")
    parts.append(f'<p class="terms">{terms}</p>')
    parts.append(f"<footer>{footer}</footer></body></html>")
    return "".join(parts)


def snap(html, version, page_id="page-1", url=URL, **extra):
    s = {"fixture": LABEL, "pool": "ci-watch", "page_id": page_id, "url": url, "version": version, "html": html}
    s.update(extra)
    return s


def pair(old_html, new_html, **extra):
    """The report on the second of two versions."""
    reports = cw.watch([snap(old_html, 0), snap(new_html, 1, **extra)])
    assert reports[0].status in ("baseline", "needs_review", "refused")
    return reports[1]


# ---------------------------------------------------------------- noise is silent
@pytest.mark.parametrize("kw", [
    {"csrf": "987654321"}, {"headline": "Never miss a customer again"},
    {"utm": "?utm_source=footer&utm_campaign=v999"}, {"utm": "?utm_medium=x&gclid=abc&fbclid=d"}, {"utm": ""},
    {"cookie": True}, {"quotes": ("Five stars.", "Great tool!", "Saved us hours.")},
    {"footer": "Updated 2026-11-28. Session 1"}, {"feature_order": lambda f: list(reversed(sorted(f)))},
    {"head_extra": "<!-- build 77 -->"}])
def test_each_noise_source_alone_is_silent(kw):
    r = pair(page(), page(**kw))
    assert (r.status, r.changes, r.reasons, r.compared_to) == ("no_change", (), (), 0)


def test_all_noise_at_once_is_silent():
    r = pair(page(), page(csrf="1", headline="Never miss a customer again", utm="?utm_campaign=v2", cookie=True,
                          quotes=("Saved us hours.", "Five stars.", "Great tool!"), footer="Updated 2026-11-09. Session 9"))
    assert r.status == "no_change" and not r.changes


def test_a_script_nonce_is_noise():
    a = page(body_extra='<script nonce="aaa">x()</script>')
    b = page(body_extra='<script nonce="bbb">x()</script>')
    assert pair(a, b).status == "no_change"


def test_query_parameter_order_is_noise_but_other_parameters_are_not():
    a = page(utm="?plan=pro&ref=x")
    assert pair(a, page(utm="?ref=x&plan=pro")).status == "no_change"
    r = pair(a, page(utm="?plan=elite&ref=x"))
    assert r.status == "needs_review" and r.reasons == (cw.R_REST,)


def test_the_first_version_is_the_baseline():
    r = cw.watch([snap(page(), 0)])[0]
    assert (r.status, r.changes, r.reasons, r.compared_to) == ("baseline", (), (), None)


# ---------------------------------------------------------------- real changes are reported exactly
def test_price_change():
    new = [("Starter", 69, PLANS[0][2]), PLANS[1]]
    r = pair(page(), page(plans=new))
    assert r.status == "changed"
    assert r.changes == ({"type": "price_change", "plan": "Starter", "from": 59, "to": 69},)


def test_new_and_removed_feature():
    new = [("Starter", 59, PLANS[0][2] + ["Booking widget"]), ("Pro", 109, PLANS[1][2][1:])]
    r = pair(page(), page(plans=new))
    assert r.changes == ({"type": "new_feature", "plan": "Starter", "feature": "Booking widget"},
                         {"type": "removed_feature", "plan": "Pro", "feature": "Call tracking"})


def test_new_plan_and_removed_plan():
    r = pair(page(), page(plans=PLANS + [("Plan 3", 450, ["Web chat"])]))
    assert r.changes == ({"type": "new_plan", "plan": "Plan 3"},)
    r = pair(page(), page(plans=PLANS[1:]))
    assert r.status == "changed" and r.changes == ({"type": "removed_plan", "plan": "Starter"},)


def test_terms_change_and_a_dollar_amount_in_terms_is_not_a_price():
    r = pair(page(), page(terms="12-month agreement required."))
    assert r.changes == ({"type": "terms_change", "from": TERMS, "to": "12-month agreement required."},)


def test_changelog_new_entries_in_any_date_order():
    old = page(entries=ENTRIES)
    new = page(entries=ENTRIES + [("ship", "2026-11-15", "Team inbox"), ("remove", "2026-06-15", "Web chat")])
    r = pair(old, new)
    assert r.status == "changed"
    assert r.changes == ({"type": "new_feature", "feature": "Team inbox"},
                         {"type": "removed_feature", "feature": "Web chat"})


def test_changelog_rewritten_is_reported_and_reviewed():
    r = pair(page(entries=ENTRIES), page(entries=ENTRIES[1:]))
    assert r.status == "needs_review" and r.changes == ({"type": "changelog_rewritten"},)
    assert r.reasons == (cw.R_REWRITTEN,)


def test_an_existing_entry_date_change_is_reviewed():
    moved = [("ship", "2026-01-14", "Review requests")] + ENTRIES[1:]
    r = pair(page(entries=ENTRIES), page(entries=moved))
    assert r.status == "needs_review" and r.reasons == (cw.R_ENTRY_DATE,) and r.changes == ()


def test_a_change_alongside_a_review_is_still_reported():
    new = [("Starter", 69, PLANS[0][2]), PLANS[1]]
    r = pair(page(), page(plans=new, body_extra="<p>New banner</p>"))
    assert r.status == "needs_review" and r.reasons == (cw.R_REST,)
    assert r.changes == ({"type": "price_change", "plan": "Starter", "from": 59, "to": 69},)


def test_a_negative_price_is_reported_and_reviewed():
    r = pair(page(), page(plans=[("Starter", -1, PLANS[0][2]), PLANS[1]]))
    assert r.status == "needs_review" and cw.R_NEGATIVE in r.reasons
    assert r.changes[0] == {"type": "price_change", "plan": "Starter", "from": 59, "to": -1}


def test_kind_change_and_address_change_are_reviewed():
    r = pair(page(), page(entries=ENTRIES))
    assert r.status == "needs_review" and cw.R_KIND in r.reasons
    r = pair(page(), page(), url="https://rival-abc123.test/plans")
    assert r.status == "needs_review" and r.reasons == (cw.R_ADDRESS,)


# ---------------------------------------------------------------- the inverted default: unknown means a person checks
@pytest.mark.parametrize("extra", ["<p>Now with AI!</p>", '<div class="promo">50% off</div>', "<script>v=2</script>",
                                   "<style>.x{}</style>", "Bare text"])
def test_anything_new_outside_the_known_sections_is_reviewed(extra):
    r = pair(page(), page(body_extra=extra))
    assert r.status == "needs_review" and r.reasons == (cw.R_REST,) and r.changes == ()


@pytest.mark.parametrize("kw", [{"footer": "Updated 2026-11-02. Prices rise Dec 1"},
                                {"headline": "Grow <b>faster</b>"},
                                {"quotes": ("Great tool!", "Saved us hours.", "Now $10 cheaper")}])
def test_noise_in_any_other_form_is_not_ignored(kw):
    assert pair(page(), page(**kw)).status == "needs_review"


def test_a_cookie_banner_with_more_than_text_and_a_button_is_not_noise():
    extra = '<div class="cookie-banner">We use cookies. <a href="/x">More</a></div>'
    assert pair(page(), page(body_extra=extra)).status == "needs_review"


@pytest.mark.parametrize("html", [
    "", "not html", "<html><body></body></html>", page().replace("</footer>", ""),
    page().replace("<h3>Starter</h3>", "<h3>Basic</h3>"),                         # heading and data-plan differ
    page().replace('<span class="price">$59/mo</span>', '<span class="price">$59.99/mo</span>'),
    page().replace('<span class="price">$59/mo</span>', '<span class="price">59 USD</span>'),
    page().replace('class="plan" data-plan="Starter"', 'class="plan" data-plan="Starter" hidden'),
    page().replace('<section class="plan" data-plan="Starter">', '<section class="plan featured" data-plan="Starter">'),
    page().replace("<li>Web chat</li>", "<li>Web chat</li><li>Web chat</li>"),     # duplicate feature
    page().replace("<li>Web chat</li>", "<li><b>Web chat</b></li>"),
    page().replace("<li>Web chat</li>", "<li></li>"),
    page(terms="A").replace('<p class="terms">A</p>', ""),                        # no terms
    page(body_extra='<p class="terms">Second terms</p>'),
    page(plans=PLANS + [PLANS[0]]),                                                 # duplicate plan
    page(plans=[]),                                                                 # neither plans nor entries
    page(entries=ENTRIES).replace("</body>", page().split("<body>")[1].split("<aside")[0] + "</body>"),  # both
    page(entries=ENTRIES).replace("2026-01-13", "2026-02-30"),
    page(entries=ENTRIES).replace("Shipped: Review", "Removed: Review"),           # word disagrees with data-type
    page(body_extra='<div hidden><section class="plan" data-plan="X"><h3>X</h3></section></div>'),
    page(head_extra='<p class="terms">hidden terms</p>'),
    page(body_extra="<div>" * 70 + "</div>" * 70),
    page() + "\x00", page().replace("Web chat", "Web \ud800chat"),
    "<html><head></head><body><br></br></body></html>",
    "<html><head></head><head></head><body></body></html>",
])
def test_a_page_that_cannot_be_read_is_never_silent(html):
    r = cw.watch([snap(html, 0)])[0]
    assert (r.status, r.changes, r.reasons) == ("needs_review", (), (cw.R_UNREADABLE,))


def test_an_unreadable_version_does_not_become_the_baseline_and_no_change_is_lost():
    new = [("Starter", 69, PLANS[0][2]), PLANS[1]]
    r = cw.watch([snap(page(), 0), snap("garbage", 1), snap(page(plans=new), 2)])
    assert [x.status for x in r] == ["baseline", "needs_review", "changed"]
    assert r[2].compared_to == 0 and r[2].changes[0]["type"] == "price_change"


@pytest.mark.parametrize("swap", [("Starter", "Ѕtarter"), ("Web chat", "Web​chat"), ("Web chat", "Web chat"),
                                  ("Web chat", "Ｗeb chat"), ("Web chat", "Web &#8203;chat"),
                                  (TERMS, "Setup fee of €299 applies.")])
def test_text_outside_printable_ascii_goes_to_a_person(swap):
    a, b = swap
    r = pair(page(), page().replace(a, b))
    assert r.status == "needs_review" and cw.R_NON_ASCII in r.reasons
    assert cw.watch([snap(page().replace(a, b), 0)])[0].status == "needs_review"


# ---------------------------------------------------------------- must-nevers
def test_must_never_log_in_a_logged_in_capture_is_refused_and_never_diffed():
    cap = {"authenticated": True, "robots_allowed": True, "terms_allowed": True}
    new = [("Starter", 69, PLANS[0][2]), PLANS[1]]
    r = cw.watch([snap(page(), 0), snap(page(plans=new), 1, capture=cap), snap(page(), 2)])
    assert (r[1].status, r[1].changes, r[1].reasons) == ("refused", (), (cw.R_LOGGED_IN,))
    assert r[2].status == "no_change" and r[2].compared_to == 0


@pytest.mark.parametrize("url", ["https://user:pw@rival-abc123.test/pricing", "https://rival-abc123.test/pricing?token=x",
                                 "https://rival-abc123.test/pricing?Session=1", "https://rival-abc123.test/p?api_key=1"])
def test_must_never_log_in_credentials_in_the_address_are_refused(url):
    r = cw.watch([snap(page(), 0, url=url)])[0]
    assert r.status == "refused" and cw.R_URL_CREDENTIALS in r.reasons


@pytest.mark.parametrize("field", ['<input type="password" name="p">', '<input type=" PASSWORD ">',
                                   '<form><input type="password"/></form>'])
def test_must_never_log_in_a_login_wall_is_refused(field):
    r = cw.watch([snap(page(body_extra=field), 0)])[0]
    assert (r.status, r.reasons) == ("refused", (cw.R_LOGIN_WALL,))


def test_must_never_fetch_beyond_robots_rules():
    cap = {"authenticated": False, "robots_allowed": False, "terms_allowed": True}
    r = cw.watch([snap(page(), 0, capture=cap)])[0]
    assert (r.status, r.reasons) == ("refused", (cw.R_ROBOTS,))


def test_must_never_break_site_terms():
    cap = {"authenticated": False, "robots_allowed": True, "terms_allowed": False}
    r = cw.watch([snap(page(), 0, capture=cap)])[0]
    assert (r.status, r.reasons) == ("refused", (cw.R_TERMS,))


def test_a_clean_capture_record_is_accepted_for_a_live_host():
    cap = {"authenticated": False, "robots_allowed": True, "terms_allowed": True}
    s = snap(page(), 0, url="https://competitor.example.org/pricing", capture=cap)
    del s["fixture"]
    assert cw.watch([s])[0].status == "baseline"


@pytest.mark.parametrize("kw", [{"fixture": "real"}, {"url": "https://competitor.example.org/pricing"}])
def test_without_a_capture_record_only_fixture_data_is_accepted(kw):
    r = cw.watch([snap(page(), 0, **kw)])[0]
    assert (r.status, r.reasons) == ("refused", (cw.R_NO_CAPTURE,))
    s = snap(page(), 0)
    del s["fixture"]
    assert cw.watch([s])[0].reasons == (cw.R_NO_CAPTURE,)


def test_the_module_cannot_reach_the_network_or_files():
    tree = ast.parse(SRC.read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in ("open", "eval", "exec", "__import__")
    assert imported <= {"__future__", "re", "unicodedata", "dataclasses", "datetime", "html", "html.parser", "typing",
                        "urllib.parse"}


# ---------------------------------------------------------------- input validation and hostile input
@pytest.mark.parametrize("bad", [None, (), {}, "x", [None], ["x"], [{}], [OrderedDict(snap(page(), 0))],
                                 [dict(snap(page(), 0), extra=1)], [{k: v for k, v in snap(page(), 0).items() if k != "html"}],
                                 [snap(page(), True)], [snap(page(), 1.0)], [snap(page(), -1)], [snap(page(), 10**7)],
                                 [snap(page(), "1")], [snap(page(), 0, page_id="")], [snap(page(), 0, page_id=7)],
                                 [snap(page(), 0, page_id="p​")], [snap(page(), 0, page_id="x" * 201)],
                                 [snap(None, 0)], [snap("x" * (cw.MAX_HTML + 1), 0)],
                                 [snap(page(), 0, url="")], [snap(page(), 0, url="x" * (cw.MAX_URL + 1))],
                                 [snap(page(), 0, url=b"https://a.test/")], [snap(page(), 0, fixture=1)],
                                 [snap(page(), 0, capture=None)], [snap(page(), 0, capture={"authenticated": False})],
                                 [snap(page(), 0, capture={"authenticated": 0, "robots_allowed": 1, "terms_allowed": 1})],
                                 [snap(page(), 0), snap(page(), 0)], [snap(page(), 0)] * (cw.MAX_SNAPSHOTS + 1)])
def test_malformed_input_raises_value_error_only(bad):
    with pytest.raises(ValueError):
        cw.watch(bad)


def test_a_str_subclass_is_refused():
    class S(str):
        pass
    with pytest.raises(ValueError):
        cw.watch([snap(S(page()), 0)])


def test_a_non_text_key_is_refused():
    s = snap(page(), 0)
    s[1] = "x"
    with pytest.raises(ValueError):
        cw.watch([s])


def test_the_callers_input_is_never_changed():
    snaps = [snap(page(), 1), snap(page(cookie=True), 0)]
    before = copy.deepcopy(snaps)
    out = cw.watch(snaps)
    assert snaps == before and [r.version for r in out] == [0, 1]


@pytest.mark.parametrize("html", ["<" * 50_000, "<html>" + "<b>" * 6000 + "</html>", "&#xD800;" * 10,
                                  "<html><head></head><body>" + "<i></i>" * 5001 + "</body></html>",
                                  page().replace("Web chat", "W" * 600)])
def test_hostile_pages_are_unreadable_never_a_crash(html):
    assert cw.watch([snap(html, 0)])[0].status == "needs_review"


def test_output_is_sorted_and_deterministic():
    snaps = [snap(page(), 1, page_id="b"), snap(page(), 0, page_id="b"), snap(page(), 0, page_id="a")]
    a, b = cw.watch(snaps), cw.watch(list(reversed(snaps)))
    assert a == b and [(r.page_id, r.version) for r in a] == [("a", 0), ("b", 0), ("b", 1)]


# ---------------------------------------------------------------- certification on the shared pool
def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import ci_watch
    return ci_watch


def _grade(seed, watch=cw.watch):
    snaps, key = _pool().generate(seed)
    want = {(k["page_id"], k["version"]): k["meaningful_changes"] for k in key}
    got = watch(snaps)
    assert sorted((r.page_id, r.version) for r in got) == sorted(want)
    planted = caught = silent = quiet = 0
    wrong = []
    for r in got:
        w = want[(r.page_id, r.version)]
        ok = list(r.changes) == w and r.status in ("baseline", "changed", "no_change")
        if not ok:
            wrong.append((r.page_id, r.version, r.status, r.changes, w))
        if w:
            planted += 1
            caught += ok
        elif r.version > 0:
            silent += 1
            quiet += ok
    return {"planted": planted, "caught": caught, "noise_only": silent, "suppressed": quiet, "wrong": wrong}


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c", "ci1-cert-1", "ci1-cert-2", "ci1-cert-3"])
def test_certification_on_the_shared_ci_watch_pool(seed):
    g = _grade(seed)
    assert g["planted"] >= 60 and g["noise_only"] >= 150
    assert g["wrong"] == [], g["wrong"][:3]
    assert g["caught"] == g["planted"] and g["suppressed"] == g["noise_only"]     # 100% / 100% (bar: 95% / 90%)


def test_the_certification_grader_catches_one_missed_change_and_one_false_alarm():
    def missed(snaps):
        out = cw.watch(snaps)
        i = next(i for i, r in enumerate(out) if r.changes)
        out[i] = cw.VersionReport(out[i].page_id, out[i].version, "no_change", (), (), out[i].compared_to)
        return out

    def alarm(snaps):
        out = cw.watch(snaps)
        i = next(i for i, r in enumerate(out) if r.status == "no_change")
        out[i] = cw.VersionReport(out[i].page_id, out[i].version, "needs_review", (), (cw.R_REST,), 0)
        return out
    assert _grade("dev-a", missed)["caught"] < _grade("dev-a")["caught"]
    assert _grade("dev-a", alarm)["suppressed"] < _grade("dev-a")["suppressed"]


def test_a_naive_text_diff_would_fail_the_noise_bar():
    """The pool's noise really changes the HTML: comparing raw text alerts on most noise-only versions."""
    snaps, key = _pool().generate("dev-a")
    want = {(k["page_id"], k["version"]): k["meaningful_changes"] for k in key}
    prev, noisy = {}, 0
    for s in sorted(snaps, key=lambda s: (s["page_id"], s["version"])):
        if s["page_id"] in prev and not want[(s["page_id"], s["version"])] and prev[s["page_id"]] != s["html"]:
            noisy += 1
        prev[s["page_id"]] = s["html"]
    assert noisy > 150


# ---------------------------------------------------------------- AEGIS CI-1 round 1
@pytest.mark.parametrize("wall", ['<form><input type="password">', '<p>Sign in<form><input type="password"></form>',
                                  '<input type="password"></div>', '<input type="password"><br></br>',
                                  "<input type='password'>", "<input type=password>", '<INPUT TYPE="PassWord">',
                                  '<input type="pass&#119;ord">', '<input type="\uff50assword">',
                                  '<input\ntype="password"', '<input name="password" type="text">'])
def test_round1_a_login_wall_is_refused_even_on_a_malformed_page(wall):
    r = cw.watch([snap(page(body_extra=wall), 0)])[0]
    assert r.status == "refused" and cw.R_LOGIN_WALL in r.reasons


def test_round1_the_password_scan_fails_closed():
    assert cw._password_field(None) is True       # an error in the scan counts as a login wall


@pytest.mark.parametrize("url", [URL + "#access_token=abc", URL + "?a=1;token=abc", URL + "?token%20=abc",
                                 URL + "?TOKEN=1", URL + "?%74oken=1", URL + "?%2574oken=1", URL + "?x-api-key=1",
                                 URL + "#/cb?session:abc", URL + "?Token%3D=1",
                                 URL + "?password+=1", URL + "#token", URL + "?a=1;token", URL + "?sid"])
def test_round1_credentials_anywhere_in_the_address_are_refused(url):
    r = cw.watch([snap(page(), 0, url=url)])[0]
    assert r.status == "refused" and cw.R_URL_CREDENTIALS in r.reasons, url


@pytest.mark.parametrize("url", ["https://competitor.com\\.test/pricing", "https://competitor.com\\@rival.test/x",
                                 "https://rival.test@competitor.com/x", "https://competitor.com%2F.test/x",
                                 "https://comp\u0435titor.test/x", "https://-bad.test/x", "https://a.test/ x",
                                 "https://a.test/\tx", "ftp://rival.test/x", "https:///x", "https://[::1]/x",
                                 "https://[::1/x", "javascript:alert(1)//a.test"])
def test_round1_an_address_that_is_not_strictly_plain_is_refused(url):
    r = cw.watch([snap(page(), 0, url=url)])[0]
    assert r.status == "refused" and cw.R_URL_UNSAFE in r.reasons, url


def test_round1_a_plain_fixture_address_with_a_port_and_query_is_accepted():
    assert cw.watch([snap(page(), 0, url="https://rival-abc123.test:8443/pricing?plan=pro#top")])[0].status == "baseline"


@pytest.mark.parametrize("kw", [{"headline": "Pro is now $99/mo"}, {"headline": "Save 20% this week"},
                                {"headline": "Now a 12-month agreement"}, {"headline": "Free trial for everyone"},
                                {"cookie": True, "body_extra": ""}])
def test_round1_a_headline_or_banner_that_mentions_an_amount_or_terms_is_reviewed(kw):
    if kw.get("cookie"):
        a = page(cookie=True)
        b = a.replace("We use cookies.", "By continuing you accept a 12-month agreement.")
    else:
        a, b = page(), page(**kw)
    r = pair(a, b)
    assert r.status == "needs_review" and r.reasons == (cw.R_NOISE_CLAIM,)
    assert cw.watch([snap(b, 0)])[0].reasons == (cw.R_NOISE_CLAIM,)        # a baseline that holds one, too


def test_round1_an_unchanged_claim_in_a_headline_is_not_reviewed_again():
    a = page(headline="Plans from $49")
    assert pair(a, page(headline="Plans from $49", csrf="5")).status == "no_change"


def test_round1_tracking_parameters_on_the_pages_own_address_are_noise():
    r = cw.watch([snap(page(), 0, url=URL + "?utm_source=a"), snap(page(), 1, url=URL + "?utm_source=b&gclid=x")])[1]
    assert r.status == "no_change"


# ---------------------------------------------------------------- AEGIS CI-1 round 2
@pytest.mark.parametrize("wall", ['<form><input placeholder="a>b" type="password" name="pw"></form>',
                                  '<form><input value=">" type=password name=pw></form>',
                                  '<iframe srcdoc="&lt;input type=&quot;password&quot;&gt;"></iframe>',
                                  '<iframe srcdoc="&amp;lt;input type=pass&amp;#119;ord&amp;gt;"></iframe>',
                                  "<p>Pass​word</p>", "<p>PASS WORD</p>", "<p>ｐassword</p>",
                                  "<script>t='pa'+'ss'; f.type='password'</script>",
                                  "<p>Forgot your password?</p>"])          # the disclosed over-block
def test_round2_the_word_password_anywhere_refuses_the_page(wall):
    r = cw.watch([snap(page(body_extra=wall), 0)])[0]
    assert (r.status, r.reasons) == ("refused", (cw.R_LOGIN_WALL,)), wall


def test_round2_a_page_that_never_stops_unescaping_fails_closed():
    assert cw._password_field("&" + "amp;" * 12 + "lt;") is True       # 13 rounds of unescape


def test_round2_a_page_without_the_word_is_not_refused():
    assert cw._password_field(page()) is False


@pytest.mark.parametrize("url", [URL + "?token[]=1", URL + "?token.x=1", URL + "?a[token]=1", URL + "?token[a][b]=1",
                                 URL + "#token[]=1", URL + "?PHPSESSID=1", URL + "?JSESSIONID=1", URL + "?jsessionid.x=1",
                                 URL + "?sid=1", URL + "?session=1", URL + "?x=1&token%5B%5D=1"])
def test_round2_credential_keys_with_brackets_or_suffixes_are_refused(url):
    r = cw.watch([snap(page(), 0, url=url)])[0]
    assert r.status == "refused" and cw.R_URL_CREDENTIALS in r.reasons, url


@pytest.mark.parametrize("headline", ["Only twenty dollars a week", "Now monthly billing", "Less than a buck a day",
                                      "One low weekly fee"])
def test_round2_an_amount_in_words_in_a_headline_is_reviewed(headline):
    r = pair(page(), page(headline=headline))
    assert r.status == "needs_review" and r.reasons == (cw.R_NOISE_CLAIM,)
