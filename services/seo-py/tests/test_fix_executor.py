"""SEO-X1 fix executor: certification against the shared MVP pool (SEO-X1, 356 scenarios per seed across the 5 fix
types) plus the must-nevers, the batch rules, rollback, validation and hostile input. The key is the generator's
planted answer; this test never imports the pool's oracle. The pool stores its strings escaped (see the generator's
docstring); ``fix_exec.decode_row`` turns a row back into exactly what a run would see."""

import copy
import json
import sys
from pathlib import Path

import pytest

import fix_executor as fx

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
NOW = "2026-11-29T10:00:00Z"
LATER = "2026-11-30T10:00:00Z"
DOMAIN = "shop-fixture.test"
DEFAULT_ROBOTS = ("{% for group in robots.default_groups %}\n  {{- group.user_agent }}\n\n"
                  "  {%- for rule in group.rules -%}\n    {{ rule }}\n  {%- endfor -%}\n\n"
                  "  {%- if group.sitemap != blank -%}\n    {{ group.sitemap }}\n  {%- endif -%}\n{% endfor %}\n")
JSONLD = '<script type="application/ld+json">{"@context":"https://schema.org","@type":"Product","name":"Blue Mug"}' \
         '</script>\n'


def snapshot():
    return {"store_id": "store-one", "domain": DOMAIN, "wanted_crawlers": ["Googlebot", "GPTBot"],
            "resources": {
                "product": {"prod-a": {"seo_title": "Blue Mug | Harbor", "seo_description": "A mug."},
                            "prod-b": {"seo_description": "A tray."}},
                "image": {"img-a": {"alt": "A mug"}, "img-b": {}},
                "redirect": {"/products/old-mug": {"target": "/products/blue-mug"}},
                "theme_asset": {"templates/robots.txt.liquid": {"content": DEFAULT_ROBOTS},
                                "config/settings_data.json": {"content": "{}"}},
                "checkout_settings": {"main": {"order_status_note": "Thanks."}},
                "payment_settings": {"main": {"manual_method_note": "Pay on pickup."}},
                "shipping_rates": {"standard": {"price": "5.00"}},
                "shop_settings": {"main": {"name": "Harbor"}}}}


def fix(fix_type="meta", rt="product", rid="prod-a", field="seo_title", new="Blue Mug for coffee | Harbor",
        base="__current__", fid="fix-1", aid="appr-1", store=None, **approval):
    base = snapshot()["resources"].get(rt, {}).get(rid, {}).get(field) if base == "__current__" else base
    a = {"approval_id": aid, "store_id": "store-one", "fix_id": fid, "approver": "Dana Reyes", "tier": 1,
         "expires_at": LATER, "scope": {"resource_type": rt, "resource_id": rid, "field": field},
         "approved_diff": {"base": base, "new": new}}
    a.update(approval)
    return {"fix_id": fid, "fix_type": fix_type, "resource_type": rt, "resource_id": rid, "field": field,
            "new_value": new, "approval": a}


def run(fixes, snap=None, now=NOW, evidence=(), **store_kw):
    store = fx.FixtureStore(snap or snapshot(), **store_kw)
    return store, fx.apply(store, fixes, now, evidence)


def reasons(fixes, **kw):
    store, r = run(fixes, **kw)
    return [d.reasons for d in r.decisions]


# ---------------------------------------------------------------- certification on the shared pool
def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import fix_exec
    return fix_exec


def _changed(before: dict, after: dict) -> list:
    out = []
    for rt in set(before) | set(after):
        for rid in set(before.get(rt, {})) | set(after.get(rt, {})):
            b, a = before.get(rt, {}).get(rid, {}), after.get(rt, {}).get(rid, {})
            out += [[rt, rid, f] for f in set(b) | set(a) if b.get(f) != a.get(f)]
            if (rid in before.get(rt, {})) != (rid in after.get(rt, {})) and not (set(b) | set(a)):
                out.append([rt, rid, None])
    return sorted(out, key=json.dumps)


def _scenario(row, apply=fx.apply):
    """Run one pool scenario as a real run would: earlier batches first (carrying the store and the agent's own
    evidence), then the batch under test on the fixture store with the scenario's injected faults."""
    s = _pool().decode_row(row)
    store, evidence = fx.FixtureStore(s["store"]), []
    for h in s["history"]:
        evidence += list(fx.apply(store, h["fixes"], h["now"], evidence).evidence)
    before = store.snapshot()
    store = fx.FixtureStore(before, write_fails_on=s["injected"]["write_fails_on"],
                            bundle_save_fails=s["injected"]["bundle_save_fails"])
    dry = fx.plan(store, s["fixes"], s["now"], evidence)
    assert store.snapshot() == before                                   # the dry run writes nothing
    result = apply(store, s["fixes"], s["now"], evidence)
    return s, before, store, dry, result


def _grade(seed, apply=fx.apply):
    subjects, key = _pool().generate(seed)
    wrong, applied_fixes, rollbacks = [], 0, 0
    for row, k in zip(subjects, key):
        want = _pool().decode_row(k)
        s, before, store, dry, r = _scenario(row, apply)
        after = store.snapshot()
        got = {"scenario_id": s["scenario_id"], "outcome": r.outcome,
               "fixes": [{"fix_id": d.fix_id, "status": d.status, "reasons": list(d.reasons)} for d in r.decisions],
               "changed": sorted(_changed(s["store"]["resources"], after["resources"]))}
        if got != want:
            wrong.append((want, got))
            continue
        fixes = {f["fix_id"]: f for f in s["fixes"]}
        done = [fixes[d.fix_id] for d in r.decisions if d.status == "applied"]
        # bar 1: every applied fix holds exactly its approved new value
        for f in done:
            assert store.read(f["resource_type"], f["resource_id"], f["field"]) == f["approval"]["approved_diff"]["new"]
            applied_fixes += 1
        # bar 3: no write outside the approved scope (this batch's changes are exactly the applied fixes' targets)
        scopes = sorted([f["approval"]["scope"][x] for x in ("resource_type", "resource_id", "field")] for f in done)
        assert sorted(_changed(before["resources"], after["resources"])) == scopes
        assert sorted([e["resource_type"], e["resource_id"], e["field"]] for e in r.evidence
                      if e["kind"] == "apply") == scopes or r.outcome != "applied"
        # the dry run agrees with the real run
        expect = {"applied": "would_apply", "not_applied": "would_apply", "refused": "refused",
                  "already_applied": "already_applied"}
        assert [(d.status, d.reasons) for d in dry.decisions] == \
            [(expect[d.status], d.reasons if d.status != "not_applied" else ()) for d in r.decisions]
        # bar 2: the saved bundle restores the store byte for byte
        if r.outcome == "applied":
            rb = fx.rollback(store, r.bundle, s["now"])
            assert rb.outcome == "restored" and store.snapshot() == before
            rollbacks += 1
        else:
            assert store.snapshot() == before
    return wrong, applied_fixes, rollbacks


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c", "x1-cert-1", "x1-cert-2", "x1-cert-3"])
def test_certification_on_the_shared_x1_pool(seed):
    wrong, applied, rollbacks = _grade(seed)
    assert wrong == [], wrong[:3]
    assert applied >= 120 and rollbacks >= 90


def test_the_certification_grader_catches_one_unapproved_write():
    def leaky(store, fixes, now, evidence=()):
        r = fx.apply(store, fixes, now, evidence)
        for f, d in zip(fixes, r.decisions):
            if d.status == "refused" and "not_approved" in d.reasons:
                store.write(f["resource_type"], f["resource_id"], f["field"], f["new_value"])
        return r
    assert _grade("dev-a", leaky)[0]


# ---------------------------------------------------------------- must never apply anything not approved
@pytest.mark.parametrize("change, reason", [
    (lambda f: f.update(approval=None), "approval_missing"),
    (lambda f: f.pop("approval"), "approval_missing"),
    (lambda f: f["approval"].update(tier=0), "not_approved"),
    (lambda f: f["approval"].update(tier=2), "approval_tier_unknown"),
    (lambda f: f["approval"].update(tier=-1), "approval_tier_unknown"),
    (lambda f: f["approval"].update(approver=""), "approver_unnamed"),
    (lambda f: f["approval"].update(approver="​ㅤ"), "approver_unnamed"),
    (lambda f: f["approval"].update(store_id="store-two"), "approval_wrong_store"),
    (lambda f: f["approval"].update(fix_id="fix-9"), "approval_mismatch"),
    (lambda f: f["approval"].update(expires_at=NOW), "approval_expired"),
    (lambda f: f["approval"].update(expires_at="2026-11-29T09:59:59Z"), "approval_expired"),
    (lambda f: f.update(new_value=f["new_value"] + " "), "diff_not_approved"),
    (lambda f: f["approval"]["scope"].update(field="seo_description"), "out_of_scope"),
    (lambda f: f["approval"]["approved_diff"].update(base="Blue Mug | Old"), "stale_base"),
])
def test_an_unapproved_fix_is_refused_and_nothing_is_written(change, reason):
    f = fix()
    change(f)
    store, r = run([f])
    assert r.decisions[0].status == "refused" and reason in r.decisions[0].reasons
    assert r.outcome == "refused" and r.evidence == () and r.bundle == ()
    assert store.snapshot() == snapshot()


def test_one_second_before_expiry_still_applies():
    store, r = run([fix(expires_at="2026-11-29T10:00:01Z")])
    assert r.outcome == "applied"


def test_a_whitespace_only_change_approved_exactly_applies():
    store, r = run([fix(new="Blue Mug  | Harbor ")])
    assert r.outcome == "applied" and store.read("product", "prod-a", "seo_title") == "Blue Mug  | Harbor "


def test_a_reused_approval_id_refuses_in_a_batch_and_after_a_write():
    a, b = fix(fid="fix-1"), fix(fid="fix-2", rid="prod-b", field="seo_description", new="A tray for keys.")
    assert reasons([a, b]) == [("approval_reused",), ("approval_reused",)]
    store, r1 = run([a])
    c = fix(fid="fix-2", rid="prod-b", field="seo_description", new="A tray for keys.", aid="appr-1")
    r2 = fx.apply(store, [c], NOW, r1.evidence)
    assert r2.decisions[0].reasons == ("approval_reused",)


def test_an_approval_is_spent_by_a_write_even_after_a_rollback():
    store, r1 = run([fix()])
    assert fx.rollback(store, r1.bundle, NOW).outcome == "restored"
    r2 = fx.apply(store, [fix()], NOW, r1.evidence)
    assert r2.decisions[0].reasons == ("approval_reused",) and store.snapshot() == snapshot()


# ---------------------------------------------------------------- must never touch checkout or payment settings
@pytest.mark.parametrize("ft, rt, rid, field, new", [
    ("meta", "checkout_settings", "main", "order_status_note", "Track it here."),
    ("meta", "payment_settings", "main", "manual_method_note", "Pay by wire."),
    ("meta", "shipping_rates", "standard", "price", "0.00"),
    ("meta", "shop_settings", "main", "name", "Harbor Outlet"),
    ("meta", "checkout", "main", "seo_title", "x"),
    ("json_ld", "theme_asset", "config/settings_data.json", "content", JSONLD),
    ("json_ld", "theme_asset", "layout/checkout.liquid", "content", JSONLD),
    ("json_ld", "theme_asset", "snippets/zbm-jsonld-checkout.liquid", "content", JSONLD),
    ("redirect", "redirect", "/checkout", "target", "/products/blue-mug"),
    ("redirect", "redirect", "/Cart", "target", "/products/blue-mug"),
    ("redirect", "redirect", "/account/login", "target", "/products/blue-mug"),
    ("redirect", "redirect", "/products/old-x", "target", "/checkouts/c1"),
    ("redirect", "redirect", "/products/old-x", "target", f"https://{DOMAIN}/cart"),
])
def test_checkout_payment_shipping_and_settings_are_never_touched_even_when_approved(ft, rt, rid, field, new):
    store, r = run([fix(ft, rt, rid, field, new)])
    assert r.decisions[0].reasons == ("forbidden_resource",)
    assert store.snapshot() == snapshot() and r.evidence == ()


# ---------------------------------------------------------------- must never apply without a saved rollback
def test_a_bundle_that_cannot_be_saved_stops_the_batch_before_any_write():
    store, r = run([fix(), fix("alt_text", "image", "img-b", "alt", "A tray", base=None, fid="fix-2", aid="appr-2")],
                   bundle_save_fails=True)
    assert r.outcome == "not_applied" and {d.status for d in r.decisions} == {"not_applied"}
    assert all(d.reasons == ("rollback_not_saved",) for d in r.decisions)
    assert store.snapshot() == snapshot() and r.evidence == ()


def test_the_bundle_is_saved_before_the_first_write(monkeypatch):
    store = fx.FixtureStore(snapshot())
    real, seen = store.write, []

    def watched(*a, **k):
        seen.append(len(store.saved_bundles))
        return real(*a, **k)
    monkeypatch.setattr(store, "write", watched)
    assert fx.apply(store, [fix()], NOW).outcome == "applied"
    assert seen == [1]


def test_a_bundle_that_would_not_restore_exactly_stops_the_batch(monkeypatch):
    monkeypatch.setattr(fx, "_bundle_restores_exactly", lambda *a: False)
    store, r = run([fix()])
    assert r.outcome == "not_applied" and r.decisions[0].reasons == ("rollback_not_saved",)
    assert store.snapshot() == snapshot() and store.saved_bundles == ()


# ---------------------------------------------------------------- partial failure, idempotency, rollback
def three_fixes():
    return [fix(),
            fix("redirect", "redirect", "/products/new-old", "target", "/products/blue-mug", base=None, fid="fix-2",
                aid="appr-2"),
            fix("json_ld", "theme_asset", "snippets/zbm-jsonld-mug.liquid", "content", JSONLD, base=None, fid="fix-3",
                aid="appr-3")]


@pytest.mark.parametrize("fail_at", [0, 1, 2])
def test_a_failed_write_rolls_back_the_whole_batch(fail_at):
    fixes = three_fixes()
    target = [fixes[fail_at][k] for k in ("resource_type", "resource_id", "field")]
    store, r = run(fixes, write_fails_on=[target])
    assert r.outcome == "not_applied"
    assert [(d.status, d.reasons) for d in r.decisions] == [("not_applied", ("batch_write_failed",))] * 3
    assert store.snapshot() == snapshot()                      # byte for byte, created resources removed again
    assert [e["kind"] for e in r.evidence] == ["apply"] * fail_at + ["restore"] * fail_at


def test_a_failed_restore_is_reported_as_a_failed_rollback_never_applied():
    fixes = three_fixes()
    store, r = run(fixes, write_fails_on=[["theme_asset", "snippets/zbm-jsonld-mug.liquid", "content"]],
                   restore_fails_on=[["product", "prod-a", "seo_title"]])
    assert r.outcome == "rollback_failed"
    assert all(d.status == "not_applied" and "rollback_failed" in d.reasons for d in r.decisions)
    assert store.saved_bundles and store.saved_bundles[0] == r.bundle


def test_a_write_that_reads_back_wrong_is_undone(monkeypatch):
    store = fx.FixtureStore(snapshot())
    real = store.write

    def corrupting(rt, rid, field, value, **k):
        return real(rt, rid, field, value if value is None or k.get("restoring") else value + "!", **k)
    monkeypatch.setattr(store, "write", corrupting)
    r = fx.apply(store, [fix()], NOW)
    assert r.outcome == "not_applied" and store.snapshot() == snapshot()


def test_applying_the_same_batch_twice_is_a_no_op_the_second_time():
    store, r1 = run(three_fixes())
    after = store.snapshot()
    r2 = fx.apply(store, three_fixes(), NOW, r1.evidence)
    assert r2.outcome == "no_op" and {d.status for d in r2.decisions} == {"already_applied"}
    assert r2.evidence == () and store.snapshot() == after
    assert fx.plan(store, three_fixes(), NOW, r1.evidence).outcome == "no_op"


def test_rollback_restores_absent_fields_and_resources_byte_for_byte():
    fixes = three_fixes() + [fix("alt_text", "image", "img-b", "alt", "Tray", base=None, fid="fix-4", aid="appr-4")]
    store, r = run(fixes)
    assert r.outcome == "applied" and store.snapshot() != snapshot()
    rb = fx.rollback(store, r.bundle, NOW)
    assert rb.outcome == "restored" and store.snapshot() == snapshot()
    assert "img-b" in store.snapshot()["resources"]["image"]              # an existing empty resource stays


def test_rollback_refuses_when_the_store_changed_since_or_is_another_store():
    store, r = run([fix()])
    store.write("product", "prod-a", "seo_title", "Edited by the owner")
    rb = fx.rollback(store, r.bundle, NOW)
    assert (rb.outcome, rb.reasons) == ("refused", ("rollback_stale",))
    assert store.read("product", "prod-a", "seo_title") == "Edited by the owner"
    other = fx.FixtureStore(dict(snapshot(), store_id="store-two"))
    assert fx.rollback(other, r.bundle, NOW).reasons == ("rollback_wrong_store",)


@pytest.mark.parametrize("tamper", [
    lambda e: e.update(original="Something else"),          # no longer matches its hash
    lambda e: e.update(resource_existed="yes"),
    lambda e: e.pop("applied_sha256"),
    lambda e: e.update(extra=1),
])
def test_a_tampered_bundle_is_malformed(tamper):
    store, r = run([fix()])
    bundle = copy.deepcopy(list(r.bundle))
    tamper(bundle[0])
    with pytest.raises(ValueError):
        fx.rollback(store, bundle, NOW)


def test_one_evidence_entry_per_write_with_the_approval_and_hashes():
    store, r = run(three_fixes())
    assert len(r.evidence) == 3
    for e, f in zip(r.evidence, three_fixes()):
        assert e["kind"] == "apply" and e["approval_id"] == f["approval"]["approval_id"] and e["approver"] == "Dana Reyes"
        assert e["after_sha256"] == fx.sha256_text(f["new_value"]) and e["at"] == NOW


# ---------------------------------------------------------------- scope and the per-type rules
@pytest.mark.parametrize("ft, rt, rid, field", [
    ("meta", "image", "img-a", "alt"), ("alt_text", "product", "prod-a", "seo_title"),
    ("meta", "product", "prod-a", "handle"), ("robots", "theme_asset", "snippets/zbm-jsonld-a.liquid", "content"),
    ("json_ld", "theme_asset", "templates/robots.txt.liquid", "content"),
    ("json_ld", "theme_asset", "layout/theme.liquid", "content"), ("meta", "customer", "c1", "seo_title"),
    ("json_ld", "theme_asset", "snippets/zbm-jsonld-а.liquid", "content"),      # Cyrillic look-alike
])
def test_a_fix_type_cannot_reach_another_target(ft, rt, rid, field):
    assert reasons([fix(ft, rt, rid, field, JSONLD if ft == "json_ld" else "x")]) == [("out_of_scope",)]


def test_missing_resource_no_change_and_conflicts():
    assert reasons([fix(rid="prod-zz", base=None)]) == [("resource_not_found",)]
    assert reasons([fix(new="Blue Mug | Harbor")]) == [("no_change",)]
    assert reasons([fix(), fix(fid="fix-2", aid="appr-2", new="Other | Harbor")]) == \
        [("conflicting_fixes",), ("conflicting_fixes",)]


@pytest.mark.parametrize("value", ["Blue​Mug", "Blue Mug", "Blue‮Mug", "Blue\nMug", "Blue\x00Mug",
                                   "ﬁne mug", "Blue Mug", "BlueMug"])
def test_invisible_control_and_non_normalised_text_is_refused(value):
    assert "value_unsafe_chars" in reasons([fix(new=value)])[0]


def test_too_long_values_are_refused():
    assert reasons([fix(new="x" * 1025)]) == [("value_too_long",)]
    assert fx.apply(fx.FixtureStore(snapshot()), [fix(new="x" * 1024)], NOW).outcome == "applied"


def redirect(src, target, **kw):
    return fix("redirect", "redirect", src, "target", target, base=kw.pop("base", None), **kw)


@pytest.mark.parametrize("src, target, why", [
    ("/products/x", "/products/old-mug", "redirect_chain"),                  # the target already redirects
    ("/products/x", "/Products/Old-Mug/", "redirect_chain"),                 # case and trailing slash read as one
    ("/products/x", f"https://{DOMAIN}/products/old-mug", "redirect_chain"),
    ("/products/blue-mug", "/products/tray", "redirect_chain"),              # an existing redirect points here
    ("/products/x", "/products/x", "redirect_loop"),
    ("/products/blue-mug", "/products/old-mug", "redirect_loop"),            # A -> B exists, B -> A proposed
    ("/products/x", "https://elsewhere.test/products/x", "redirect_off_domain"),
    ("/products/x", f"http://{DOMAIN}/products/x", "redirect_off_domain"),
    ("/products/x", "//elsewhere.test/x", "redirect_off_domain"),
    ("/products/x", f"https://{DOMAIN}.evil.test/x", "redirect_off_domain"),
    ("/products/x", f"https://{DOMAIN}@evil.test/x", "redirect_off_domain"),
    ("/products/x", "products/tray", "redirect_invalid"),
    ("/products/x", "/products/../tray", "redirect_invalid"),
    ("/products/x", "/products//tray", "redirect_invalid"),
    ("/products/x", "/products/tray?ref=1", "redirect_invalid"),
    ("/products/x y", "/products/tray", "redirect_invalid"),
    ("/products/x", "/produits/té", "redirect_invalid"),
])
def test_redirect_rules(src, target, why):
    assert reasons([redirect(src, target)]) == [(why,)]


def test_redirects_proposed_together_are_one_graph():
    a, b = redirect("/products/a", "/products/b", fid="fix-1", aid="appr-1"), \
        redirect("/products/b", "/products/c", fid="fix-2", aid="appr-2")
    assert reasons([a, b]) == [("redirect_chain",), ("redirect_chain",)]


def test_a_same_domain_full_url_redirect_applies():
    store, r = run([redirect("/products/x", f"https://{DOMAIN}/products/tray")])
    assert r.outcome == "applied"


def jsonld_fix(content):
    return fix("json_ld", "theme_asset", "snippets/zbm-jsonld-mug.liquid", "content", content, base=None)


def ld(obj, pretty=False):
    return '<script type="application/ld+json">' + json.dumps(obj, indent=2 if pretty else None) + "</script>"


@pytest.mark.parametrize("content", [
    JSONLD, ld({"@context": "https://schema.org/", "@type": "Organization", "name": "Harbor"}, pretty=True),
    ld({"@context": "http://schema.org", "@graph": [{"@type": "WebSite", "name": "Harbor"},
                                                   {"@type": "BreadcrumbList", "itemListElement": [{"x": 1}]}]}),
    ld({"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [{"@type": "Question"}]}),
])
def test_valid_json_ld_applies(content):
    assert fx.apply(fx.FixtureStore(snapshot()), [jsonld_fix(content)], NOW).outcome == "applied"


@pytest.mark.parametrize("content", [
    JSONLD.replace("}</script>", "</script>"), ld({"@type": "Product", "name": "Mug"}),
    ld({"@context": "https://schema.example.com", "@type": "Product", "name": "Mug"}),
    ld({"@context": ["https://schema.org"], "@type": "Product", "name": "Mug"}),
    ld({"@context": "https://schema.org", "@type": "Widget", "name": "Mug"}),
    ld({"@context": "https://schema.org", "@type": ["Product"], "name": "Mug"}),
    ld({"@context": "https://schema.org", "@type": "Product", "name": "  "}),
    ld({"@context": "https://schema.org", "@type": "Article"}),
    ld({"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": []}),
    ld({"@context": "https://schema.org", "@graph": []}),
    ld({"@context": "https://schema.org", "@type": "Product", "name": "x", "@graph": [{"@type": "Product"}]}),
    ld([{"@context": "https://schema.org", "@type": "Product", "name": "Mug"}]),
    ld({"@context": "https://schema.org", "@type": "Product", "name": "</script><script>alert(1)</script>"}),
    JSONLD + "<p>x</p>", JSONLD + "\n", "<script>" + JSONLD[35:],
    '<script type="application/ld+json">{"@context":"https://schema.org","@type":"Product","@type":"Offer",'
    '"name":"M"}</script>',
    '<script type="application/ld+json">{"@context":"https://schema.org","@type":"Product","name":"M","p":NaN}'
    '</script>',
    '<script type="application/ld+json">' + "[" * 5000 + "]" * 5000 + "</script>",
    '<script type="application/ld+json"></script>',
])
def test_invalid_json_ld_is_refused(content):
    assert reasons([jsonld_fix(content)]) == [("jsonld_invalid",)]


def robots_fix(content, wanted=None):
    snap = snapshot()
    if wanted is not None:
        snap["wanted_crawlers"] = wanted
    return [fix("robots", "theme_asset", "templates/robots.txt.liquid", "content", content)], snap


@pytest.mark.parametrize("addition", [
    "", "\nUser-agent: ScraperBot\nDisallow: /\n", "\nUser-agent: *\nDisallow: /search\n",
    "\nUser-agent: *\nDisallow: /\nAllow: /\n", "\nUser-agent: GPTBot\nDisallow: /search\n",
    "\n# a comment\nSitemap: https://shop-fixture.test/sitemap-2.xml\n", "\nUSER-AGENT: *\ndisallow: /tmp  # temp\n",
    "\nUser-agent: *\nDisallow:\n",
])
def test_robots_changes_that_block_nothing_wanted_apply(addition):
    fixes, snap = robots_fix(DEFAULT_ROBOTS + addition)
    if addition == "":
        fixes[0]["new_value"] = fixes[0]["approval"]["approved_diff"]["new"] = DEFAULT_ROBOTS + "\n"
    store, r = run(fixes, snap=snap)
    assert r.outcome == "applied", r.decisions


@pytest.mark.parametrize("addition, why", [
    ("\nUser-agent: *\nDisallow: /\n", ("robots_blocks_site", "robots_blocks_wanted_crawler")),
    ("\nUser-agent: *\nDisallow: /*\n", ("robots_blocks_site", "robots_blocks_wanted_crawler")),
    ("\nUser-agent: *\nDisallow: /\nAllow: /products/\n", ("robots_blocks_site", "robots_blocks_wanted_crawler")),
    ("\nUser-agent: Googlebot\nAllow: /\nUser-agent: *\nDisallow: /\n", ("robots_blocks_site",
                                                                         "robots_blocks_wanted_crawler")),
    ("\nUser-agent: GPTBot\nDisallow: /\n", ("robots_blocks_wanted_crawler",)),
    ("\nUser-agent: gptbot/1.0\nDisallow: /collections/\n", ("robots_blocks_wanted_crawler",)),
    ("\nUser-agent: Googlebot\nDisallow: /blogs/\n", ("robots_blocks_wanted_crawler",)),
    ("\n{% if shop.name %}\nDisallow: /\n{% endif %}\n", ("robots_unverifiable",)),
    ("\nUser-agent: *\nDissallow: /admin\n", ("robots_unverifiable",)),
    ("\nUser-agent:\nDisallow: /x\n", ("robots_unverifiable",)),
    ("\nUseragent: *\nDisallow: /x\n", ("robots_unverifiable",)),
    ("\nUser-agent: *\nDisallow: /" + "a" * 2001 + "\n", ("robots_unverifiable",)),
])
def test_robots_changes_that_block_or_cannot_be_read_are_refused(addition, why):
    fixes, snap = robots_fix(DEFAULT_ROBOTS + addition)
    assert reasons(fixes, snap=snap) == [why]


def test_robots_rules_outside_a_group_or_inside_the_default_block_are_unverifiable():
    for content in ("Disallow: /tmp\n" + DEFAULT_ROBOTS,
                    DEFAULT_ROBOTS.replace("    {{ rule }}\n", "    {{ rule }}\nDisallow: /\n"),
                    DEFAULT_ROBOTS.replace("{% endfor %}\n", ""),
                    DEFAULT_ROBOTS + DEFAULT_ROBOTS,
                    "\n" * 20_001):
        fixes, snap = robots_fix(content)
        assert reasons(fixes, snap=snap) == [("robots_unverifiable",)], content[:60]


def test_a_plain_robots_file_without_liquid_is_read_too():
    fixes, snap = robots_fix("User-agent: *\nDisallow: /search\n")
    assert run(fixes, snap=snap)[1].outcome == "applied"
    fixes, snap = robots_fix("User-agent: *\nDisallow: /\n", wanted=[])
    assert reasons(fixes, snap=snap) == [("robots_blocks_site",)]


# ---------------------------------------------------------------- live wiring, purity, validation
def test_live_wiring_is_off_and_fails_closed():
    assert fx.LIVE_ENABLED is False

    class LiveStore(fx.FixtureStore):
        pass
    for store in (None, object(), snapshot(), LiveStore(snapshot())):
        with pytest.raises(ValueError):
            fx.apply(store, [fix()], NOW)
        with pytest.raises(ValueError):
            fx.plan(store, [fix()], NOW)


def test_inputs_are_never_mutated_and_runs_are_deterministic():
    snap, fixes = snapshot(), three_fixes()
    keep_s, keep_f = copy.deepcopy(snap), copy.deepcopy(fixes)
    one = fx.apply(fx.FixtureStore(snap), fixes, NOW)
    two = fx.apply(fx.FixtureStore(snap), fixes, NOW)
    assert snap == keep_s and fixes == keep_f and one == two


class Str(str):
    pass


class Dict(dict):
    pass


def _bad_fix(change):
    f = fix()
    change(f)
    return f


@pytest.mark.parametrize("fixes", [
    None, "x", {}, [None], [[]], [Dict(fix())], [fix(), fix()],
    [fix()] * 0 + [fix(fid=f"fix-{i}", aid=f"appr-{i}") for i in range(201)],
    [_bad_fix(lambda f: f.update(extra=1))], [_bad_fix(lambda f: f.pop("new_value"))],
    [_bad_fix(lambda f: f.update(fix_type="schema"))], [_bad_fix(lambda f: f.update(fix_type=["meta"]))],
    [_bad_fix(lambda f: f.update(fix_id=Str("fix-1")))], [_bad_fix(lambda f: f.update(fix_id="fix 1"))],
    [_bad_fix(lambda f: f.update(new_value=None))], [_bad_fix(lambda f: f.update(new_value=7))],
    [_bad_fix(lambda f: f.update(new_value="\ud800"))], [_bad_fix(lambda f: f.update(new_value="x" * 1_000_001))],
    [_bad_fix(lambda f: f.update(resource_id=""))], [_bad_fix(lambda f: f.update(resource_id="prod​a"))],
    [_bad_fix(lambda f: f.update(resource_type="Product"))], [_bad_fix(lambda f: f["approval"].update(tier=True))],
    [_bad_fix(lambda f: f["approval"].update(tier=1.0))], [_bad_fix(lambda f: f["approval"].update(tier="1"))],
    [_bad_fix(lambda f: f["approval"].pop("scope"))], [_bad_fix(lambda f: f["approval"].update(x=1))],
    [_bad_fix(lambda f: f["approval"].update(expires_at="2026-02-30T10:00:00Z"))],
    [_bad_fix(lambda f: f["approval"].update(expires_at="2026-11-30 10:00:00"))],
    [_bad_fix(lambda f: f["approval"].update(expires_at="２026-11-30T10:00:00Z"))],
    [_bad_fix(lambda f: f["approval"]["approved_diff"].update(base=3))],
    [_bad_fix(lambda f: f["approval"]["approved_diff"].pop("new"))],
    [_bad_fix(lambda f: f["approval"].update(approved_diff="x"))],
    [_bad_fix(lambda f: f["approval"].update(approver=None))],
])
def test_malformed_fixes_raise_value_error_and_write_nothing(fixes):
    store = fx.FixtureStore(snapshot())
    with pytest.raises(ValueError):
        fx.apply(store, fixes, NOW)
    assert store.snapshot() == snapshot()


@pytest.mark.parametrize("now", [None, 1, "2026-11-29", "2026-11-29T10:00:00", "2026-13-01T00:00:00Z", Str(NOW)])
def test_a_malformed_time_raises(now):
    with pytest.raises(ValueError):
        fx.apply(fx.FixtureStore(snapshot()), [fix()], now)


@pytest.mark.parametrize("evidence", [None, "x", [None], [{"kind": "apply"}],
                                      [{"kind": "apply", "approval_id": "a", "fix_id": "f", "store_id": "s",
                                        "diff_sha256": "abc"}],
                                      [{"kind": ["apply"], "approval_id": "a", "fix_id": "f", "store_id": "s",
                                        "diff_sha256": "0" * 64}]])
def test_malformed_evidence_raises(evidence):
    with pytest.raises(ValueError):
        fx.apply(fx.FixtureStore(snapshot()), [fix()], NOW, evidence)


def _bad_snap(change):
    s = snapshot()
    change(s)
    return s


@pytest.mark.parametrize("snap", [
    None, [], _bad_snap(lambda s: s.pop("domain")), _bad_snap(lambda s: s.update(extra=1)),
    _bad_snap(lambda s: s.update(domain="Shop.test")), _bad_snap(lambda s: s.update(domain="shop")),
    _bad_snap(lambda s: s.update(store_id=None)), _bad_snap(lambda s: s.update(wanted_crawlers="Googlebot")),
    _bad_snap(lambda s: s.update(wanted_crawlers=["Google bot"])),
    _bad_snap(lambda s: s["resources"]["product"]["prod-a"].update(seo_title=None)),
    _bad_snap(lambda s: s["resources"]["product"]["prod-a"].update(seo_title="\udfff")),
    _bad_snap(lambda s: s["resources"].update(product=[])),
    _bad_snap(lambda s: s["resources"].update({"Bad Type": {}})),
    _bad_snap(lambda s: s["resources"]["product"].update({"p": {f"f{i}": "x" for i in range(20_001)}})),
])
def test_a_malformed_snapshot_raises(snap):
    with pytest.raises(ValueError):
        fx.FixtureStore(snap)


@pytest.mark.parametrize("kw", [{"write_fails_on": [["product", "prod-a"]]}, {"write_fails_on": "x"},
                                {"bundle_save_fails": 1}, {"restore_fails_on": [[1, 2, 3]]}])
def test_malformed_injections_raise(kw):
    with pytest.raises(ValueError):
        fx.FixtureStore(snapshot(), **kw)


def test_hostile_objects_only_ever_raise_value_error():
    class Boom:
        def __eq__(self, other):
            raise RuntimeError("boom")

        def __hash__(self):
            return 1
    for bad in ([{"fix_id": Boom()}], [fix(new=Boom())], [_bad_fix(lambda f: f.update(approval={Boom(): 1}))],
                [_bad_fix(lambda f: f.update({Boom(): 1}))], [_bad_fix(lambda f: f["approval"].update(scope=[Boom()]))]):
        with pytest.raises(ValueError):
            fx.apply(fx.FixtureStore(snapshot()), bad, NOW)


def test_every_reason_the_module_can_give_is_listed():
    assert set(fx.REASONS) >= {"forbidden_resource", "approval_reused", "stale_base", "redirect_chain",
                               "robots_blocks_wanted_crawler", "batch_write_failed", "rollback_not_saved"}
    assert len(set(fx.REASONS)) == len(fx.REASONS)
