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
    assert r.outcome == "refused" and r.evidence == () and r.bundle is None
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
    assert fx.rollback(other, r.bundle, NOW).reasons == ("bundle_unknown",)      # never saved by that store


# ---------------------------------------------------------------- AEGIS round 1, High 1: rollback trusts only the store
@pytest.mark.parametrize("tamper", [
    lambda b: b["entries"][0].update(original="Something else"),
    lambda b: b["entries"][0].update(resource_existed=False),
    lambda b: b["entries"][0].update(resource_type="checkout_settings", resource_id="main", field="order_status_note"),
    lambda b: b["entries"].append(dict(b["entries"][0], resource_id="prod-b")),
    lambda b: b.update(bundle_id="0" * 64),
    lambda b: b.update(extra=1),
])
def test_a_forged_or_tampered_passed_bundle_is_unknown_and_nothing_is_written(tamper):
    store, r = run([fix()])
    after = store.snapshot()
    forged = copy.deepcopy(r.bundle)
    tamper(forged)
    rb = fx.rollback(store, forged, NOW)
    assert (rb.outcome, rb.reasons, rb.evidence) == ("refused", ("bundle_unknown",), ())
    assert store.snapshot() == after


def test_a_bundle_the_store_never_saved_is_unknown():
    store, r = run([fix()])
    other_store, r2 = run([fix(fid="fix-2", aid="appr-2", rid="prod-b", field="seo_description", new="A key tray.")])
    assert r2.outcome == "applied"
    assert fx.rollback(store, r2.bundle, NOW).reasons == ("bundle_unknown",)


def test_a_saved_bundle_tampered_inside_the_store_is_unknown():
    store, r = run([fix()])
    recorded, text = store._bundles[r.bundle["bundle_id"]]
    store._bundles[r.bundle["bundle_id"]] = (recorded, text.replace("Blue Mug | Harbor", "Hacked | Harbor"))
    assert fx.rollback(store, r.bundle, NOW).reasons == ("bundle_unknown",)
    store._bundles[r.bundle["bundle_id"]] = (fx.sha256_text(text.replace("Harbor", "Hack")),
                                             text.replace("Harbor", "Hack"))   # re-hashed text: the id no longer fits
    assert fx.rollback(store, r.bundle, NOW).reasons == ("bundle_unknown",)


def _saved_directly(store, entry_changes):
    """A bundle put straight into the store (not through apply), so only the per-entry checks can stop it."""
    store2, r = run([fix()])
    body = {"store_id": "store-one", "entries": [dict(r.bundle["entries"][0], **entry_changes)]}
    bundle = dict(body, bundle_id=fx._bundle_id(body))
    store.save_bundle(bundle)
    return bundle


@pytest.mark.parametrize("changes, why", [
    ({"resource_type": "checkout_settings", "resource_id": "main", "field": "order_status_note"}, "forbidden_resource"),
    ({"resource_type": "theme_asset", "resource_id": "config/settings_data.json", "field": "content",
      "fix_type": "json_ld"}, "forbidden_resource"),
    ({"resource_type": "payment_settings", "resource_id": "main", "field": "x"}, "forbidden_resource"),
    ({"resource_type": "redirect", "resource_id": "/products/a", "field": "target", "fix_type": "redirect",
      "original": "/cart", "original_sha256": fx.sha256_text("/cart")}, "forbidden_resource"),
    ({"resource_type": "product", "resource_id": "prod-a", "field": "handle"}, "out_of_scope"),
])
def test_a_saved_bundle_that_targets_checkout_settings_or_out_of_scope_fields_is_refused(changes, why):
    store = fx.FixtureStore(snapshot())
    bundle = _saved_directly(store, changes)
    rb = fx.rollback(store, bundle, NOW)
    assert rb.outcome == "refused" and why in rb.reasons and rb.evidence == ()
    assert store.snapshot() == snapshot()


@pytest.mark.parametrize("bad", [None, "x", [], 7])
def test_a_bundle_that_is_not_an_object_is_malformed(bad):
    with pytest.raises(ValueError):
        fx.rollback(fx.FixtureStore(snapshot()), bad, NOW)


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
    ("/products/x", f"https://elsewhere.test:443/products/x", "redirect_off_domain"),
    ("/products/x", "mailto:someone", "redirect_off_domain"),
    ("/products/x", "ftp://elsewhere.test/x", "redirect_off_domain"),
    ("/products/x", "//elsewhere.test/x", "redirect_off_domain"),
    ("/products/x", f"https://{DOMAIN}.evil.test/x", "redirect_off_domain"),
    ("/products/x", f"https://{DOMAIN}@evil.test/x", "redirect_target_ambiguous"),
    ("/products/x", f"https://www.{DOMAIN}/x", "redirect_target_ambiguous"),
    ("/products/x", f"https://{DOMAIN}:8443/x", "redirect_target_ambiguous"),
    ("/products/x", f"https://{DOMAIN}:0443x/x", "redirect_target_ambiguous"),
    ("/products/x", f"https://{DOMAIN}\\products\\x", "redirect_target_ambiguous"),
    ("/products/x", "https://127.0.0.1/x", "redirect_target_ambiguous"),
    ("/products/x", "https://[::1]/x", "redirect_target_ambiguous"),
    ("/products/x", "https://test/x", "redirect_target_ambiguous"),            # a parent of the store's domain
    ("/products/x", "https://xn--b\u00fccher.test/x", "redirect_target_ambiguous"),
    ("/products/Old-Mug", "/products/tray", "redirect_duplicate"),          # High: case variant of a stored source
    ("/products/old-mug/", "/products/tray", "redirect_duplicate"),
    ("/products/x", f"https://{DOMAIN}/products/x?ref=1", "redirect_invalid"),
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


@pytest.mark.parametrize("target", [f"https://{DOMAIN}/products/tray", f"http://{DOMAIN}/products/tray",
                                    f"HTTPS://{DOMAIN.upper()}:443/products/tray", f"http://{DOMAIN}:80/products/tray",
                                    f"https://{DOMAIN}./products/tray", f"//{DOMAIN}/products/tray"])
def test_a_same_domain_full_url_redirect_is_canonicalised_and_applies(target):
    store, r = run([redirect("/products/x", target)])
    assert r.outcome == "applied", r.decisions


def test_updating_a_stored_redirect_with_its_exact_source_is_not_a_duplicate():
    store, r = run([redirect("/products/old-mug", "/products/tray", base="/products/blue-mug")])
    assert r.outcome == "applied"


# ---------------------------------------------------------------- AEGIS round 1, High 2: hidden redirect chains
@pytest.mark.parametrize("own", [f"http://{DOMAIN}", f"https://{DOMAIN.upper()}", f"https://{DOMAIN}:443",
                                 f"HTTP://{DOMAIN}:80", f"https://{DOMAIN}."])
def test_a_stored_redirect_through_a_non_canonical_own_url_still_makes_a_chain(own):
    snap = snapshot()
    snap["resources"]["redirect"]["/products/older"] = {"target": f"{own}/products/x"}
    assert reasons([redirect("/products/x", "/products/tray")], snap=snap) == [("redirect_chain",)]
    snap["resources"]["redirect"]["/products/older"] = {"target": f"{own}/products/tray"}
    assert reasons([redirect("/products/x", f"{own}/products/older")], snap=snap) == [("redirect_chain",)]
    snap["resources"]["redirect"]["/products/older"] = {"target": f"{own}/products/x"}
    assert reasons([redirect("/products/x", f"{own}/products/older")], snap=snap) == [("redirect_loop",)]


def test_a_stored_redirect_to_an_ambiguous_host_is_followed_as_this_store():
    snap = snapshot()
    snap["resources"]["redirect"]["/products/older"] = {"target": f"https://www.{DOMAIN}/products/x"}
    assert reasons([redirect("/products/x", "/products/tray")], snap=snap) == [("redirect_chain",)]


def test_canonical_target_classifies_definitively_or_says_so():
    c = fx.canonical_target
    assert c(f"HTTPS://{DOMAIN.upper()}:443/a", DOMAIN) == ("path", "/a")
    assert c(f"https://{DOMAIN}", DOMAIN) == ("path", "/")
    assert c("https://elsewhere.test/a", DOMAIN) == ("off", None)
    assert c(f"https://{DOMAIN}.evil.test/a", DOMAIN) == ("off", None)
    assert c(f"https://sub.{DOMAIN}/a", DOMAIN) == ("ambiguous", "/a")
    assert c("products/a", DOMAIN) == ("invalid", None)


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
    # AEGIS round 1, High 4: literal JSON only
    ld({"@context": "https://schema.org", "@type": "Product", "name": "{{ product.title }}"}),
    ld({"@context": "https://schema.org", "@type": "Product", "name": "{% render 'x' %}"}),
    ld({"@context": "https://schema.org", "@type": "Product", "name": "a }} b"}),
    ld({"@context": "https://schema.org", "@type": "Product", "name": "50 %} off"}),
    ld({"@context": "https://schema.org", "@type": "Product", "name": "Mug & Saucer"}),
    ld({"@context": "https://schema.org", "@type": "Product", "name": "Mug &amp; Saucer"}),
    ld({"@context": "https://schema.org", "@type": "Product", "name": "Mug -> Cup"}),
    '<script type="application/ld+json">{"@context":"https://schema.org","@type":"Product","name":"M",'
    '"offers":{"@type":"Offer"}}</script>',                                    # compact nesting ends in "}}"
    '<script type="application/ld+json">{"@context":"https://schema.org","@type":"Product",'
    '"name":{{ product.title | json }}}</script>',
])
def test_invalid_json_ld_is_refused(content):
    assert reasons([jsonld_fix(content)]) == [("jsonld_invalid",)]


def robots_fix(content, wanted=None):
    snap = snapshot()
    if wanted is not None:
        snap["wanted_crawlers"] = wanted
    return [fix("robots", "theme_asset", "templates/robots.txt.liquid", "content", content)], snap


def before_block(addition):
    """Literal rules go before Shopify's default block (AEGIS round 2: a rule after it may join the last default group)."""
    return addition.lstrip("\n") + "\n" + DEFAULT_ROBOTS


@pytest.mark.parametrize("addition", [
    "", "\nUser-agent: ScraperBot\nDisallow: /\n", "\nUser-agent: *\nDisallow: /search\n",
    "\nUser-agent: GPTBot\nDisallow: /search\n", "\nUser-agent: *\nDisallow: /cart.js\nDisallow: /checkouts/*\n",
    "\n# a comment\nSitemap: https://shop-fixture.test/sitemap-2.xml\nUser-agent: *\nDisallow: /search\n", "\nUSER-AGENT: *\ndisallow: /Account/  # x\n",
    "\nUser-agent: *\nDisallow:\n", "\nUser-agent: *\nDisallow: /policies/\nDisallow: /admin\nAllow: /\n",
])
def test_robots_changes_that_disallow_only_non_content_paths_apply(addition):
    fixes, snap = robots_fix(before_block(addition))
    if addition == "":
        fixes[0]["new_value"] = fixes[0]["approval"]["approved_diff"]["new"] = DEFAULT_ROBOTS + "\n"
    store, r = run(fixes, snap=snap)
    assert r.outcome == "applied", r.decisions


@pytest.mark.parametrize("addition, why", [
    ("\nUser-agent: *\nDisallow: /\n", ("robots_blocks_site",)),
    ("\nUser-agent: *\nDisallow: /*\n", ("robots_blocks_site",)),
    ("\nUser-agent: *\nDisallow: /$\n", ("robots_blocks_site",)),
    ("\nUser-agent: *\nDisallow: *\n", ("robots_blocks_site",)),
    ("\nUser-agent: *\nDisallow: /\nAllow: /\n", ("robots_blocks_site",)),         # an Allow never excuses it
    ("\nUser-agent: *\nDisallow: /\nAllow: /products/\n", ("robots_blocks_site",)),
    ("\nUser-agent: Googlebot\nAllow: /\nUser-agent: *\nDisallow: /\n", ("robots_blocks_site",)),
    ("\nUser-agent: *\nDisallow: /products/\n", ("robots_blocks_content",)),
    ("\nUser-agent: *\nDisallow: /p\n", ("robots_blocks_content",)),              # a prefix of /products/
    ("\nUser-agent: *\nDisallow: /tmp\n", ("robots_blocks_content",)),            # not on the fixed list
    ("\nUser-agent: *\nDisallow: /*.json\n", ("robots_blocks_content",)),
    ("\nUser-agent: *\nDisallow: /cartoons/\n", ("robots_blocks_content",)),      # not the cart segment
    ("\nUser-agent: GPTBot\nDisallow: /\n", ("robots_blocks_wanted_crawler",)),
    ("\nUser-agent: gptbot/1.0\nDisallow: /collections/\n", ("robots_blocks_wanted_crawler",)),
    ("\nUser-agent: Googlebot-Image\nDisallow: /\n", ("robots_blocks_wanted_crawler",)),
    ("\nUser-agent: Google\nDisallow: /blogs/\n", ("robots_blocks_wanted_crawler",)),
    ("\nUser-agent: ScraperBot\nUser-agent: *\nDisallow: /\n", ("robots_blocks_site",)),
    ("\nUser-agent: ScraperBot\nUser-agent: GPTBot\nDisallow: /x\n", ("robots_blocks_wanted_crawler",)),
    ("\n{% if shop.name %}\nDisallow: /\n{% endif %}\n", ("robots_unverifiable",)),
    ("\nUser-agent: *\nDissallow: /admin\n", ("robots_unverifiable",)),
    ("\nUser-agent:\nDisallow: /x\n", ("robots_unverifiable",)),
    ("\nUser-agent: Google bot\nDisallow: /x\n", ("robots_unverifiable",)),
    ("\nUseragent: *\nDisallow: /x\n", ("robots_unverifiable",)),
    ("\nUser-agent: *\nDisallow: /" + "a" * 2001 + "\n", ("robots_unverifiable",)),
])
def test_robots_changes_that_can_block_content_or_cannot_be_read_are_refused(addition, why):
    fixes, snap = robots_fix(before_block(addition))
    assert reasons(fixes, snap=snap) == [why]


def _robots_change(base, new):
    snap = snapshot()
    snap["resources"]["theme_asset"]["templates/robots.txt.liquid"] = {"content": base}
    return [fix("robots", "theme_asset", "templates/robots.txt.liquid", "content", new, base=base)], snap


def test_a_pure_removal_from_a_violating_base_cannot_be_applied_its_rollback_would_restore_it():
    """AEGIS round 3: apply proves its rollback first. The pure-removal exemption still clears the new file, but
    restoring the base would put back a Disallow the rules refuse."""
    base = before_block("User-agent: *\nDisallow: /tmp-a\nDisallow: /tmp-b\n")
    fixes, snap = _robots_change(base, before_block("User-agent: *\nDisallow: /tmp-a\n"))
    assert reasons(fixes, snap=snap) == [("rollback_not_possible",)]


def test_a_pure_removal_from_a_clean_base_applies():
    base = before_block("User-agent: *\nDisallow: /search\nDisallow: /cart\n")
    fixes, snap = _robots_change(base, before_block("User-agent: *\nDisallow: /search\n"))
    assert run(fixes, snap=snap)[1].outcome == "applied"


@pytest.mark.parametrize("base, new", [
    ("User-agent: *\nDisallow: /\nAllow: /\n", "User-agent: *\nDisallow: /\n"),               # an Allow removed
    ("User-agent: ScraperBot\nDisallow: /x\nUser-agent: *\nDisallow: /tmp\n",
     "User-agent: ScraperBot\nUser-agent: *\nDisallow: /tmp\n"),                                  # regroups crawlers
    ("User-agent: *\nDisallow: /tmp\n", "User-agent: *\nDisallow: /tmp\nDisallow: /tmp\n"),    # an addition
])
def test_a_change_that_is_not_a_pure_removal_gets_the_full_check(base, new):
    fixes, snap = _robots_change(base, new)
    assert reasons(fixes, snap=snap)[0] != ()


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
    fixes, snap = robots_fix("User-agent: GPTBot\nDisallow: /\n", wanted=["Googlebot"])
    assert run(fixes, snap=snap)[1].outcome == "applied"          # a crawler the client does not want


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


def test_nested_json_ld_written_with_a_space_or_newline_applies():
    spaced = ('<script type="application/ld+json">{"@context":"https://schema.org","@type":"Product","name":"M",'
              '"offers":{"@type":"Offer"} }</script>')
    for content in (spaced, ld({"@context": "https://schema.org", "@type": "Product", "name": "M",
                                "offers": {"@type": "Offer"}}, pretty=True)):
        assert fx.apply(fx.FixtureStore(snapshot()), [jsonld_fix(content)], NOW).outcome == "applied"


# ---------------------------------------------------------------- AEGIS round 1, review items
def test_the_stores_saved_bundles_spend_approvals_whatever_evidence_is_passed():
    store, r1 = run([fix()])
    again = fx.apply(store, [fix()], NOW, ())                        # no evidence passed: still a no-op
    assert again.outcome == "no_op" and again.decisions[0].status == "already_applied"
    other = fix(fid="fix-2", rid="prod-b", field="seo_description", new="A tray for keys.", aid="appr-1")
    assert fx.apply(store, [other], NOW, ()).decisions[0].reasons == ("approval_reused",)
    assert fx.plan(store, [other], NOW, ()).decisions[0].reasons == ("approval_reused",)


def test_a_failed_batch_still_spends_its_approvals_through_the_saved_bundle():
    fixes = three_fixes()
    store, r = run(fixes, write_fails_on=[["theme_asset", "snippets/zbm-jsonld-mug.liquid", "content"]])
    assert r.outcome == "not_applied" and store.saved_bundles
    assert fx.apply(store, [fixes[0]], NOW, ()).decisions[0].reasons == ("approval_reused",)


@pytest.mark.parametrize("src, target", [
    ("/en-us/cart", "/products/tray"), ("/fr/checkout", "/products/tray"), ("/products/x/checkout.json", "/products/t"),
    ("/cart.js", "/products/tray"), ("/products/x", "/pages/account.js"), ("/products/x", "/collections/ORDERS"),
    ("/products/x", f"https://{DOMAIN}/en/cart"), ("/products/x", f"https://www.{DOMAIN}/cart"),
    ("/products/x", "/a/b/c/Admin/"),
])
def test_a_protected_segment_anywhere_in_a_redirect_is_forbidden(src, target):
    assert reasons([redirect(src, target)]) == [("forbidden_resource",)]


def test_a_failed_restore_leaves_a_restore_failed_evidence_entry():
    fixes = three_fixes()
    store, r = run(fixes, write_fails_on=[["theme_asset", "snippets/zbm-jsonld-mug.liquid", "content"]],
                   restore_fails_on=[["product", "prod-a", "seo_title"]])
    failed = [e for e in r.evidence if e["kind"] == "restore_failed"]
    assert len(failed) == 1 and failed[0]["resource_id"] == "prod-a" and failed[0]["field"] == "seo_title"
    assert "write failed" in failed[0]["reason"]


def test_a_restore_that_reads_back_wrong_is_a_failed_rollback(monkeypatch):
    """Kills the mutant that drops the restore read-back check."""
    store, r = run([fix()])
    real = store.write

    def lying(rt, rid, field, value, **k):
        return real(rt, rid, field, (value + "?") if k.get("restoring") and value is not None else value, **k)
    monkeypatch.setattr(store, "write", lying)
    rb = fx.rollback(store, r.bundle, NOW)
    assert (rb.outcome, rb.reasons) == ("rollback_failed", ("rollback_failed",))
    assert [e["kind"] for e in rb.evidence] == ["restore_failed"] and "read-back" in rb.evidence[0]["reason"]
    store2 = fx.FixtureStore(snapshot(), write_fails_on=[["theme_asset", "snippets/zbm-jsonld-mug.liquid", "content"]])
    real2 = store2.write
    monkeypatch.setattr(store2, "write", lambda rt, rid, field, value, **k: real2(
        rt, rid, field, (value + "?") if k.get("restoring") and value is not None else value, **k))
    assert fx.apply(store2, three_fixes(), NOW).outcome == "rollback_failed"


@pytest.mark.parametrize("rt, f", [
    ("redirect", lambda: redirect("/products/x", "/products/tray")),
    ("image", lambda: fix("alt_text", "image", "img-a", "alt", "A blue mug")),
])
def test_an_empty_resource_type_does_not_block_a_clean_fix_and_rollback_keeps_it(rt, f):
    snap = snapshot()
    if rt == "redirect":
        snap["resources"]["redirect"] = {}
    else:
        snap["resources"]["article"] = {}
    store, r = run([f()], snap=snap)
    assert r.outcome == "applied", r.decisions
    assert fx.rollback(store, r.bundle, NOW).outcome == "restored" and store.snapshot() == snap


@pytest.mark.parametrize("name, ok", [("Dana Reyes", True), ("\uff24\uff41\uff4e\uff41", True), ("Dan\u00e9", False),
                                      ("\u674e\u96f7", False), ("Dana\u200b", False), ("\u2800", False),
                                      ("D\u0430na", False)])
def test_approver_names_must_be_printable_ascii_after_nfkc(name, ok):
    store, r = run([fix(approver=name)])
    assert (r.outcome == "applied") is ok, r.decisions


def test_a_saved_bundle_whose_text_changed_only_in_whitespace_is_unknown():
    """Byte for byte: the same JSON with other spacing no longer matches the hash recorded at save time."""
    store, r = run([fix()])
    recorded, text = store._bundles[r.bundle["bundle_id"]]
    store._bundles[r.bundle["bundle_id"]] = (recorded, text.replace(",", ", ", 1))
    assert fx.rollback(store, r.bundle, NOW).reasons == ("bundle_unknown",)


def test_a_bundle_save_that_silently_keeps_nothing_stops_the_batch(monkeypatch):
    store = fx.FixtureStore(snapshot())
    monkeypatch.setattr(store, "save_bundle", lambda bundle: None)
    r = fx.apply(store, [fix()], NOW)
    assert (r.outcome, r.decisions[0].reasons) == ("not_applied", ("rollback_not_saved",))
    assert store.snapshot() == snapshot()


def test_a_backslash_after_the_host_is_ambiguous_not_just_invalid():
    assert reasons([redirect("/products/x", f"https://{DOMAIN}/products\\x")]) == [("redirect_target_ambiguous",)]



# ---------------------------------------------------------------- AEGIS round 2
@pytest.mark.parametrize("after", ["User-agent: *\nDisallow: /search\n", "Sitemap: https://shop-fixture.test/s.xml\n",
                                   "  Disallow: /admin\n", "User-agent: ScraperBot\nDisallow: /\n"])
def test_a_rule_after_the_default_block_is_refused(after):
    fixes, snap = robots_fix(DEFAULT_ROBOTS + "\n" + after)
    assert reasons(fixes, snap=snap) == [("robots_rule_after_default_block",)]


def test_comments_and_blank_lines_after_the_default_block_are_fine():
    fixes, snap = robots_fix(before_block("User-agent: *\nDisallow: /search\n") + "\n# end of file\n\n")
    assert run(fixes, snap=snap)[1].outcome == "applied"


def test_a_pure_removal_is_not_strict_when_nothing_was_removed():
    """Kills the mutant that drops pure-removal strictness: an edit that removes no rule (a comment added) gets the
    full check, so a base that already disallows an unlisted path is refused, not waved through."""
    base = before_block("User-agent: *\nDisallow: /tmp\n")
    fixes, snap = _robots_change(base, before_block("# reviewed\nUser-agent: *\nDisallow: /tmp\n"))
    assert reasons(fixes, snap=snap) == [("robots_blocks_content",)]


@pytest.mark.parametrize("stored, new_src, new_target, why", [
    (f"https://{DOMAIN}/products/x#top", "/products/x", "/products/tray", "redirect_chain"),
    ("/products/x?ref=nav", "/products/x", "/products/tray", "redirect_chain"),
    (f"https://:secret@{DOMAIN}/products/x", "/products/x", "/products/tray", "redirect_chain"),
    (f"https://u@{DOMAIN.upper()}:443/products/x?a=1#b", "/products/x", "/products/tray", "redirect_chain"),
    (f"//{DOMAIN}/products/x", "/products/x", "/products/tray", "redirect_chain"),
    ("https://elsewhere.test/products/x?a=1", "/products/x", "/products/tray", None),
    ("mailto:someone", "/products/x", "/products/tray", None),
])
def test_stored_targets_are_followed_after_stripping_fragment_query_and_userinfo(stored, new_src, new_target, why):
    snap = snapshot()
    snap["resources"]["redirect"]["/products/older"] = {"target": stored}
    got = reasons([redirect(new_src, new_target)], snap=snap)
    assert got == [(why,) if why else ()]


@pytest.mark.parametrize("stored", ["https:/products/x", "http:products/x", "products/x", "", "#top",
                                    f"https://{DOMAIN}\\products\\x", "https://[::1]/x", "https://shop_x.test/x",
                                    f"https://{DOMAIN}/products/a b", f"https://{DOMAIN}:99999x/x"])
def test_an_unreadable_stored_target_blocks_every_redirect_write_and_is_named(stored):
    snap = snapshot()
    snap["resources"]["redirect"]["/products/broken"] = {"target": stored}
    store = fx.FixtureStore(snap)
    unrelated = redirect("/products/new-one", "/products/tray", fid="fix-9", aid="appr-9")
    p = fx.plan(store, [unrelated, fix()], NOW)
    assert p.unreadable_redirects == ("/products/broken",)
    assert "store_redirects_unreadable" in p.decisions[0].reasons
    assert p.decisions[1].status == "would_apply"                 # a non-redirect fix is not blocked
    r = fx.apply(store, [unrelated], NOW)
    assert r.unreadable_redirects == ("/products/broken",) and store.snapshot() == snap


def test_proposed_targets_with_a_fragment_query_or_userinfo_are_still_refused():
    for target in ("/products/tray#top", "/products/tray?x=1", f"https://u@{DOMAIN}/products/tray"):
        assert reasons([redirect("/products/new-one", target)])[0] != ()


def test_rollback_is_newest_only_per_target():
    store = fx.FixtureStore(snapshot())
    bundles, base = [], "Blue Mug | Harbor"
    for n, value in enumerate(("B title", "C title", "B title"), 1):
        f = fix(new=value, base=base, fid=f"fix-{n}", aid=f"appr-{n}")
        r = fx.apply(store, [f], NOW)
        assert r.outcome == "applied", r.decisions
        bundles.append(r.bundle)
        base = value
    rb = fx.rollback(store, bundles[0], NOW)                        # A->B, but B came back from C->B later
    assert (rb.outcome, rb.reasons) == ("refused", ("rollback_not_latest",))
    assert "rollback_not_latest" in fx.rollback(store, bundles[1], NOW).reasons
    for b, expect in zip(reversed(bundles), ("C title", "B title", "Blue Mug | Harbor")):
        assert fx.rollback(store, b, NOW).outcome == "restored"
        assert store.read("product", "prod-a", "seo_title") == expect
    assert store.snapshot() == snapshot()
    assert "rollback_not_latest" in fx.rollback(store, bundles[0], NOW).reasons     # already rolled back


def test_a_bundle_whose_batch_failed_cannot_be_rolled_back():
    store, r = run(three_fixes(), write_fails_on=[["theme_asset", "snippets/zbm-jsonld-mug.liquid", "content"]])
    assert r.outcome == "not_applied"
    assert "rollback_not_latest" in fx.rollback(store, r.bundle, NOW).reasons


def test_rollback_is_last_in_first_out_across_the_whole_store():
    """AEGIS round 3: a newer bundle on ANOTHER target also blocks rolling back an older one."""
    store, r1 = run([fix()])
    r2 = fx.apply(store, [fix(fid="fix-2", aid="appr-2", rid="prod-b", field="seo_description", new="Key tray.")], NOW)
    assert fx.rollback(store, r1.bundle, NOW).reasons == ("rollback_not_latest",)
    assert fx.rollback(store, r2.bundle, NOW).outcome == "restored"
    assert fx.rollback(store, r1.bundle, NOW).outcome == "restored" and store.snapshot() == snapshot()


def test_a_later_bundle_that_was_never_applied_does_not_block_rollback():
    """Kills the mutant that counts every later bundle, not only applied ones."""
    store, r1 = run([fix()])
    r2 = fx.apply(store, [redirect("/products/new-one", "/products/tray", fid="fix-2", aid="appr-2")], NOW)
    store._fail = frozenset({("image", "img-b", "alt")})              # the batch below fails: saved, never applied
    r3 = fx.apply(store, [fix("alt_text", "image", "img-b", "alt", "Tray", base=None, fid="fix-3", aid="appr-3")], NOW)
    assert r3.outcome == "not_applied" and store.bundle_state(r3.bundle["bundle_id"]) == "saved"
    assert fx.rollback(store, r2.bundle, NOW).outcome == "restored"
    assert fx.rollback(store, r1.bundle, NOW).outcome == "restored" and store.snapshot() == snapshot()


def test_a_saved_bundle_whose_content_no_longer_fits_its_id_is_unknown():
    """Kills the mutant that drops the id-fits-content check: the forged entry is self-consistent (its original
    matches its hash), the saved text's recorded hash is updated, and the bundle passed is the forged one."""
    store, r = run([fix()])
    forged = copy.deepcopy(r.bundle)
    forged["entries"][0]["original"] = "Planted by someone"
    forged["entries"][0]["original_sha256"] = fx.sha256_text("Planted by someone")
    text = fx._canonical(forged)
    store._bundles[forged["bundle_id"]] = (fx.sha256_text(text), text)
    after = store.snapshot()
    assert fx.rollback(store, forged, NOW).reasons == ("bundle_unknown",)
    assert store.snapshot() == after



# ---------------------------------------------------------------- AEGIS round 3
def test_rollback_that_would_recreate_a_chain_is_refused_and_writes_nothing():
    """The state a rollback produces gets the same redirect rules apply runs."""
    store, r = run([redirect("/products/old-mug", "/products/tray", base="/products/blue-mug")])
    assert r.outcome == "applied"
    store.write("redirect", "/products/blue-mug", "target", "/products/zebra")   # the owner adds a redirect later
    after = store.snapshot()
    rb = fx.rollback(store, r.bundle, NOW)
    assert rb.outcome == "refused" and {"rollback_would_violate", "redirect_chain"} <= set(rb.reasons)
    assert store.snapshot() == after and rb.evidence == ()


@pytest.mark.parametrize("original", ["/cart", "/en/checkout.json", "/account/login", f"https://{DOMAIN}/cart"])
def test_retargeting_a_redirect_whose_current_target_is_forbidden_is_refused_before_any_write(original):
    snap = snapshot()
    snap["resources"]["redirect"]["/products/old-mug"] = {"target": original}
    f = redirect("/products/old-mug", "/products/tray", base=original)
    store = fx.FixtureStore(snap)
    assert fx.plan(store, [f], NOW).decisions[0].reasons == ("rollback_not_possible",)
    r = fx.apply(store, [f], NOW)
    assert r.decisions[0].reasons == ("rollback_not_possible",) and store.snapshot() == snap and r.bundle is None


def test_repairing_an_existing_chain_is_refused_because_its_rollback_would_recreate_it():
    """Disclosed limit: the executor cannot apply a fix whose rollback would restore a chain; a person does it."""
    snap = snapshot()
    snap["resources"]["redirect"]["/products/first"] = {"target": "/products/old-mug"}   # first -> old-mug -> blue-mug
    f = redirect("/products/first", "/products/blue-mug", base="/products/old-mug")
    assert reasons([f], snap=snap) == [("rollback_not_possible",)]


def test_a_robots_fix_whose_current_file_breaks_the_rules_is_refused():
    base = before_block("User-agent: *\nDisallow: /tmp\n")
    fixes, snap = _robots_change(base, before_block("User-agent: *\nDisallow: /tmp\nDisallow: /search\n"))
    assert "rollback_not_possible" not in reasons(fixes, snap=snap)[0]              # already refused on its own
    fixes, snap = _robots_change(base, before_block("User-agent: *\nDisallow: /search\n"))
    assert reasons(fixes, snap=snap) == [("rollback_not_possible",)]


@pytest.mark.parametrize("stored", ["/products/x?a=\\b", f"https://{DOMAIN}/products/x#\\", f"https://u\\@{DOMAIN}/x",
                                    "/products\\x"])
def test_a_backslash_anywhere_in_a_stored_target_is_unreadable(stored):
    snap = snapshot()
    snap["resources"]["redirect"]["/products/broken"] = {"target": stored}
    assert reasons([redirect("/products/new-one", "/products/tray")], snap=snap) == [("store_redirects_unreadable",)]


@pytest.mark.parametrize("source", ["/products/x?ref=1", "/products/x#a", "/products/%2Fx", "products/x",
                                    "/products/x\\y", "/products/a b", "/products/%zz"])
def test_an_unreadable_stored_source_blocks_every_redirect_write(source):
    snap = snapshot()
    snap["resources"]["redirect"][source] = {"target": "/products/tray"}
    store = fx.FixtureStore(snap)
    p = fx.plan(store, [redirect("/products/new-one", "/products/tray")], NOW)
    assert p.unreadable_redirects == (source,) and "store_redirects_unreadable" in p.decisions[0].reasons


@pytest.mark.parametrize("source", ["/products//x", "/Products/%78/", "/products/%58", "//products/x"])
def test_stored_sources_are_canonicalised_before_the_graph(source):
    snap = snapshot()
    snap["resources"]["redirect"][source] = {"target": "/products/tray"}
    assert reasons([redirect("/products/new-one", "/products/x")], snap=snap) == [("redirect_chain",)]
    assert "redirect_duplicate" in reasons([redirect("/products/x", "/products/zebra")], snap=snap)[0]


def test_stored_target_paths_are_normalised_like_sources():
    snap = snapshot()
    snap["resources"]["redirect"]["/products/older"] = {"target": "/products//%78"}
    assert reasons([redirect("/products/x", "/products/tray")], snap=snap) == [("redirect_chain",)]


@pytest.mark.parametrize("before", ["User-agent: GPTBot\n\n", "Sitemap: https://shop-fixture.test/s.xml\n",
                                    "User-agent: *\nDisallow: /search\nUser-agent: ScraperBot\n# note\n\n"])
def test_a_dangling_directive_right_before_the_default_block_is_refused(before):
    fixes, snap = robots_fix(before + DEFAULT_ROBOTS)
    assert reasons(fixes, snap=snap) == [("robots_dangling_group",)]


def test_a_redirect_write_of_any_shape_is_blocked_by_an_unreadable_store():
    """Kills the mutants that narrow the blocked condition to one of fix type or resource type."""
    snap = snapshot()
    snap["resources"]["redirect"]["/products/broken"] = {"target": "https:/x"}
    a = fix("meta", "redirect", "/products/new-one", "target", "/products/tray", base=None)
    b = fix("redirect", "product", "prod-a", "seo_title", "/products/tray", fid="fix-2", aid="appr-2")
    got = reasons([a, b], snap=snap)
    assert all({"store_redirects_unreadable", "out_of_scope"} <= set(r) for r in got)


def test_rollback_is_refused_when_another_stored_redirect_became_unreadable():
    """Kills the mutant that drops the unreadable-store check from the rollback post-state."""
    store, r = run([redirect("/products/old-mug", "/products/tray", base="/products/blue-mug")])
    store.write("redirect", "/products/elsewhere", "target", "https:/products/x")    # written outside the executor
    rb = fx.rollback(store, r.bundle, NOW)
    assert rb.outcome == "refused" and {"rollback_would_violate", "store_redirects_unreadable"} <= set(rb.reasons)



# ---------------------------------------------------------------- AEGIS round 4
def test_rollback_checks_the_restored_state_not_the_current_one():
    """Kills the 'trial-state build removed' mutant: a batch that retargets one redirect and creates another whose
    source is the first one's old target. Checked against the post-apply state, restoring the first would look like a
    chain; against the state the rollback actually produces it is clean."""
    fixes = [redirect("/products/old-mug", "/products/tray", base="/products/blue-mug"),
             redirect("/products/blue-mug", "/products/zebra", fid="fix-2", aid="appr-2")]
    store, r = run(fixes)
    assert r.outcome == "applied", r.decisions
    rb = fx.rollback(store, r.bundle, NOW)
    assert (rb.outcome, rb.reasons) == ("restored", ()) and store.snapshot() == snapshot()


JID = "snippets/zbm-jsonld-x.liquid"
GOOD_LD = '<script type="application/ld+json">{"@context": "https://schema.org", "@type": "WebSite", "name": "S"}</script>'


def _forged_restore(field_type, rt, rid, field, current, original):
    """The round-4 forged-bundle repro: a bundle put in through the store's own save_bundle / mark_bundle."""
    snap = {"store_id": "s1", "domain": DOMAIN, "wanted_crawlers": [], "resources": {rt: {rid: {field: current}}}}
    store = fx.FixtureStore(snap)
    ent = {"store_id": "s1", "fix_id": "zz", "approval_id": "zz", "fix_type": field_type, "resource_type": rt,
           "resource_id": rid, "field": field, "original": original, "resource_existed": True, "type_existed": True,
           "original_sha256": fx.sha256_text(original), "applied_sha256": fx.sha256_text(current),
           "diff_sha256": "0" * 64}
    body = {"store_id": "s1", "entries": [ent]}
    forged = {**body, "bundle_id": fx._bundle_id(body)}
    store.save_bundle(forged)
    store.mark_bundle(forged["bundle_id"], "applied")
    return store, snap, fx.rollback(store, forged, NOW)


@pytest.mark.parametrize("ft, rt, rid, field, current, original, why", [
    ("json_ld", "theme_asset", JID, "content", GOOD_LD,
     '<script type="application/ld+json">{}</script><script>{{ customer.email }}</script>', "jsonld_invalid"),
    ("json_ld", "theme_asset", JID, "content", GOOD_LD, GOOD_LD.replace('"S"', '"{{ shop.name }}"'), "jsonld_invalid"),
    ("meta", "product", "p1", "seo_title", "Mug", "Mug\u200b", "value_unsafe_chars"),
    ("meta", "product", "p1", "seo_title", "Mug", "x" * 1025, "value_too_long"),
    ("alt_text", "image", "i1", "alt", "A mug", "A\nmug", "value_unsafe_chars"),
    ("robots", "theme_asset", "templates/robots.txt.liquid", "content", "User-agent: *\nDisallow: /search\n",
     "User-agent: *\nDisallow: /\n", "robots_blocks_site"),
])
def test_rollback_reruns_apply_value_rules_on_every_restored_value(ft, rt, rid, field, current, original, why):
    store, snap, rb = _forged_restore(ft, rt, rid, field, current, original)
    assert rb.outcome == "refused" and {"rollback_would_violate", why} <= set(rb.reasons), rb.reasons
    assert store.snapshot() == snap and rb.evidence == ()


def test_replacing_an_invalid_current_value_is_refused_because_its_rollback_would_restore_it():
    """Consequence of the round-4 rule plus 'apply proves its rollback': a person fixes an invalid value."""
    snap = snapshot()
    snap["resources"]["product"]["prod-a"]["seo_title"] = "Blue\u00a0Mug | Harbor"
    assert reasons([fix(base="Blue\u00a0Mug | Harbor")], snap=snap) == [("rollback_not_possible",)]


@pytest.mark.parametrize("bad_row", [["1", "applied"], [1.0, "applied"], [True, "applied"], [1], "x", [1, None]])
def test_an_unreadable_bundle_table_raises_value_error(bad_row):
    store, r = run([fix()])
    store._bundle_state[r.bundle["bundle_id"]] = bad_row
    with pytest.raises(ValueError):
        fx.rollback(store, r.bundle, NOW)
