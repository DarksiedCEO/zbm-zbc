"""Lane D: the fake-store generator, the sandbox load plan and their CLI (builder's tests; the tester's independent
tests live in its own worktree). No network: every test is offline and writes only under pytest's tmp_path."""

from __future__ import annotations

import ast
import json
import re
import socket
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from sandbox_store import canonical
from sandbox_store import generator as gen
from sandbox_store import plan as pl
from store_connector import shopify_models as m
from store_connector.translate import translate

SERVICE = Path(__file__).resolve().parents[1]
CLI = SERVICE / "devtools" / "sandbox_store.py"
SHOP = "ra4p-patbtc-gs.myshopify.com"


def _load(directory: Path) -> tuple[dict, dict, dict]:
    def read(name: str) -> dict:
        return json.loads((directory / name).read_text(), parse_float=_no_float)
    return read("store.json"), read("history.json"), read("manifest.json")


def _no_float(text: str) -> None:
    raise AssertionError(f"float in generated JSON: {text}")


@pytest.fixture(scope="module")
def store_dir(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("store")
    assert gen_cli("generate", "--seed", "4242", "--out", str(out)) == 0
    return out


def gen_cli(*argv: str) -> int:
    from importlib import util
    spec = util.spec_from_file_location("sandbox_store_cli", CLI)
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.main(list(argv))


# ---- determinism --------------------------------------------------------------------------------------------------

def test_same_seed_gives_byte_identical_files(tmp_path):
    for name in ("a", "b"):
        assert gen_cli("generate", "--seed", "77", "--out", str(tmp_path / name)) == 0
    for file in ("store.json", "history.json", "manifest.json", "orders.json"):
        assert (tmp_path / "a" / file).read_bytes() == (tmp_path / "b" / file).read_bytes()


def test_other_seed_gives_other_store():
    one, two = gen.generate(gen.GeneratorConfig(seed=1)), gen.generate(gen.GeneratorConfig(seed=2))
    assert one.store_json != two.store_json and one.manifest_json != two.manifest_json


def test_manifest_records_the_hashes_of_store_and_history(store_dir):
    _, _, manifest = _load(store_dir)
    assert manifest["store_sha256"] == canonical.sha256_hex((store_dir / "store.json").read_bytes())
    assert manifest["history_sha256"] == canonical.sha256_hex((store_dir / "history.json").read_bytes())


# ---- an independent oracle: scan the store with the leak rules and compare with the manifest -----------------------

def _sold_out(variant: dict) -> bool:
    return variant["inventoryItem"]["tracked"] and variant["inventoryQuantity"] <= 0 \
        and variant["inventoryPolicy"] == "DENY"


def _oracle(store: dict) -> set[tuple[str, str, str]]:
    """(kind, subtype-family, key id) for every broken flow the rules find in the store, read as a detector would."""
    products = {p["id"]: p for p in store["products"]}
    colls = {c["id"]: c for c in store["collections"]}
    main_items = [i for menu in store["menus"] for i in menu["items"]]
    linked = {n["id"] for c in colls.values() if c["publishedOnOnlineStore"] for n in c["products"]["nodes"]}
    linked |= {i["resourceId"] for i in main_items if i["type"] == "PRODUCT"}
    found = set()
    for p in products.values():
        live = p["status"] == "ACTIVE" and p["publishedOnOnlineStore"]
        if live and p["id"] in linked and all(_sold_out(v) for v in p["variants"]):
            found.add(("no_purchasable_variant", "sold_out", p["id"]))
        if live:
            for v in p["variants"]:
                if Decimal(v["price"]) == 0:
                    found.add(("zero_or_missing_price", "zero", v["id"]))
        if live and p["requiresSellingPlan"] and p["sellingPlanGroupsCount"]["count"] == 0:
            found.add(("unaddable_to_cart", "selling_plan", p["id"]))
    for item in main_items:
        if item["type"] == "PRODUCT":
            target = products.get(item["resourceId"])
            if target is None:
                found.add(("dead_link", "deleted", item["id"]))
            elif target["status"] != "ACTIVE" or not target["publishedOnOnlineStore"]:
                found.add(("dead_link", "unpublished_product", item["id"]))
        if item["type"] == "COLLECTION" and not colls[item["resourceId"]]["publishedOnOnlineStore"]:
            found.add(("dead_link", "unpublished_collection", item["id"]))
    for c in colls.values():
        for node in c["products"]["nodes"] if c["publishedOnOnlineStore"] else []:
            p = products[node["id"]]
            if p["status"] == "ACTIVE" and not p["publishedOnOnlineStore"]:
                found.add(("dead_link", "collection_unpublished_product", p["id"]))
    return found


def _manifest_keys(manifest: dict) -> set[tuple[str, str, str]]:
    family = {"single_variant_sold_out": "sold_out", "all_variants_sold_out": "sold_out",
              "only_variant_zero_price": "zero", "one_of_many_variants_zero_price": "zero",
              "menu_item_to_deleted_product": "deleted", "menu_item_to_draft_product": "unpublished_product",
              "menu_item_to_unpublished_collection": "unpublished_collection",
              "collection_lists_unpublished_product": "collection_unpublished_product",
              "requires_selling_plan_without_plan": "selling_plan"}
    keys = set()
    for leak in manifest["leaks"]:
        wanted = {"sold_out": "Product", "zero": "ProductVariant", "selling_plan": "Product",
                  "collection_unpublished_product": "Product"}.get(family[leak["subtype"]], "MenuItem")
        ids = [e["id"] for e in leak["entities"] if e["type"] == wanted]
        assert len(ids) == 1, leak
        keys.add((leak["kind"], family[leak["subtype"]], ids[0]))
    return keys


@pytest.mark.parametrize("seed", [0, 1, 4242, 99991, 2**32 - 1])
def test_oracle_finds_exactly_the_planted_leaks(seed):
    g = gen.generate(gen.GeneratorConfig(seed=seed, clean_products=60, orders=10))
    store, manifest = json.loads(g.store_json), json.loads(g.manifest_json)
    assert _oracle(store) == _manifest_keys(manifest)
    assert len(manifest["leaks"]) == 9 and len(manifest["controls"]) == len(gen.CONTROL_SUBTYPES)


def test_controls_are_present_and_not_flagged(store_dir):
    store, _, manifest = _load(store_dir)
    flagged = {key[2] for key in _oracle(store)}
    by_id = {p["id"]: p for p in store["products"]}
    for control in manifest["controls"]:
        for entity in control["entities"]:
            assert entity["id"] not in flagged, control
            if entity["type"] == "Product":
                assert entity["id"] in by_id
    subtypes = {c["subtype"] for c in manifest["controls"]}
    assert subtypes == set(gen.CONTROL_SUBTYPES)


def test_deleted_product_is_only_in_history_and_the_menu_still_names_it(store_dir):
    store, history, manifest = _load(store_dir)
    deleted = {p["id"] for p in history["deletedProducts"]}
    assert deleted and not deleted & {p["id"] for p in store["products"]}
    menu_targets = {i["resourceId"] for menu in store["menus"] for i in menu["items"]}
    assert deleted <= menu_targets
    leak = next(x for x in manifest["leaks"] if x["subtype"] == "menu_item_to_deleted_product")
    assert {e["id"] for e in leak["entities"] if e["type"] == "Product"} == deleted


def test_zero_price_leaks_carry_the_price_they_sold_at(store_dir):
    store, _, manifest = _load(store_dir)
    for leak in (x for x in manifest["leaks"] if x["kind"] == "zero_or_missing_price"):
        sku = leak["affected_skus"][0]
        prices = {li["originalUnitPriceSet"]["shopMoney"]["amount"] for o in store["orders"]
                  for li in o["lineItems"]["nodes"] if li["sku"] == sku}
        assert all(Decimal(p) > 0 for p in prices)
        revenue = sum((Decimal(li["originalUnitPriceSet"]["shopMoney"]["amount"]) * li["quantity"]
                       for o in store["orders"] for li in o["lineItems"]["nodes"] if li["sku"] == sku), Decimal(0))
        assert Decimal(leak["historic_revenue_usd"]) == revenue


# ---- orders are what the store connector reads ---------------------------------------------------------------------

def test_orders_are_connector_order_nodes_and_all_are_analysed(store_dir):
    store, _, manifest = _load(store_dir)
    nodes = [m.OrderNode.model_validate_json(json.dumps(o)) for o in store["orders"]]
    orders, counts = translate(nodes)
    assert counts["orders_read"] == counts["orders_analysed"] == manifest["counts"]["orders"] == 40
    assert counts["orders_excluded"] == {}
    created = [o["createdAt"] for o in store["orders"]]
    assert created == sorted(created, reverse=True)
    skus = {v["sku"] for p in store["products"] for v in p["variants"]}
    skus |= {v["sku"] for p in _load(store_dir)[1]["deletedProducts"] for v in p["variants"]}
    assert {li.sku for o in orders for li in o.line_items} <= skus


# ---- fake data only ------------------------------------------------------------------------------------------------

def test_only_fake_contact_data(store_dir):
    text = "".join((store_dir / f).read_text() for f in ("store.json", "history.json", "manifest.json"))
    emails = re.findall(r"[\w.+-]+@[\w.-]+", text)
    assert emails and all(e.endswith(".example.com") or e.endswith("@example.com") for e in emails)
    phones = re.findall(r"\d{3}-\d{4}\b", text)
    assert phones and all(p.startswith("555-01") for p in phones)
    hosts = re.findall(r"https?://([^/\"]+)", text)
    assert all(h == "example.com" or h.endswith(".example.com") for h in hosts)
    assert "myshopify" not in text
    store, _, _ = _load(store_dir)
    assert all(p["title"].startswith("FAKE ") and "zbm-fake" in p["tags"] for p in store["products"])


def test_money_is_two_decimal_strings(store_dir):
    store, _, manifest = _load(store_dir)
    money = re.compile(r"^(0|[1-9][0-9]*)\.[0-9]{2}$")
    for p in store["products"]:
        for v in p["variants"]:
            assert money.match(v["price"]) and (v["compareAtPrice"] is None or money.match(v["compareAtPrice"]))
    assert all(money.match(x["historic_revenue_usd"]) for x in manifest["leaks"])


def test_canonical_refuses_floats():
    with pytest.raises(canonical.CanonicalError):
        canonical.dumps({"price": 1.5})


# ---- configuration -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("config", [
    gen.GeneratorConfig(seed=-1), gen.GeneratorConfig(seed=2**32), gen.GeneratorConfig(seed=True),
    gen.GeneratorConfig(seed=1, clean_products=501), gen.GeneratorConfig(seed=1, orders=-1),
    gen.GeneratorConfig(seed=1, leaks={"bogus": 1}), gen.GeneratorConfig(seed=1, leaks={"dead_link": 51}),
    gen.GeneratorConfig(seed=1, clean_products=0, orders=5, leaks={}, controls=False),
])
def test_bad_config_is_refused(config):
    with pytest.raises(gen.ConfigError):
        gen.generate(config)


def test_leak_counts_are_configurable(tmp_path):
    assert gen_cli("generate", "--seed", "5", "--out", str(tmp_path / "x"), "--leak", "all=0",
                   "--leak", "dead_link=6", "--no-controls") == 0
    store, _, manifest = _load(tmp_path / "x")
    assert manifest["counts"]["leaks"] == manifest["counts"]["leaks_dead_link"] == 6 and not manifest["controls"]
    assert [x["subtype"] for x in manifest["leaks"]] == [gen.SUBTYPES["dead_link"][i % 4] for i in range(6)]
    assert _oracle(store) == _manifest_keys(manifest)


@pytest.mark.parametrize("argv", [["--leak", "dead_link"], ["--leak", "nope=1"], ["--leak", "dead_link=-1"],
                                  ["--seed", "-3"], ["--products", "100000"]])
def test_cli_refuses_bad_generate_args(tmp_path, argv, capsys):
    base = ["generate", "--seed", "1", "--out", str(tmp_path / "o")]
    assert gen_cli(*(base + argv)) == 2
    assert "refused" in capsys.readouterr().err
    assert not (tmp_path / "o" / "store.json").exists()


# ---- the sandbox load plan -----------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def plan(store_dir) -> dict:
    out = store_dir.parent / "plan-4242.json"
    assert gen_cli("plan", "--store", str(store_dir), "--shop", SHOP, "--out", str(out)) == 0
    return json.loads(out.read_text())


@pytest.mark.parametrize("shop", [
    "", "ra4p-patbtc-gs", "RA4P-PATBTC-GS.myshopify.com", " ra4p-patbtc-gs.myshopify.com",
    "ra4p-patbtc-gs.myshopify.com ", "ra4p-patbtc-gs.myshopify.com.", "other-shop.myshopify.com",
    "ra4p-patbtc-gs.myshopify.com.example.com", "https://ra4p-patbtc-gs.myshopify.com",
    "ra4p-patbtc-gs.myshopify.com/admin", "ra4p-patbtc-gs.myshopify.com:443", "xn--ra4p-patbtc-gs.myshopify.com",
    "fake-store-4242.example.com", "ra4p‐patbtc-gs.myshopify.com",
])
def test_plan_refuses_every_other_shop(store_dir, tmp_path, shop, capsys):
    out = tmp_path / "plan.json"
    assert gen_cli("plan", "--store", str(store_dir), "--shop", shop, "--out", str(out)) == 2
    assert "refused" in capsys.readouterr().err and not out.exists()


@pytest.mark.parametrize("shop", [None, 7, b"ra4p-patbtc-gs.myshopify.com", ["ra4p-patbtc-gs.myshopify.com"]])
def test_check_target_refuses_non_strings(shop):
    with pytest.raises(pl.PlanRefused):
        pl.check_target(shop)


def test_plan_is_inert_and_targets_only_the_sandbox(plan):
    assert plan["target_shop"] == SHOP and plan["executes"] is False and plan["requires_human_approval"] is True
    assert plan["api_version"] == "2026-10"
    pl.validate_plan(plan)
    text = json.dumps(plan)
    assert set(re.findall(r"[a-z0-9-]+\.myshopify\.com", text)) == {SHOP}
    assert {s["operation"] for s in plan["steps"]} <= set(pl.DOCUMENTS)
    for step in plan["steps"]:
        assert step["document"] == pl.DOCUMENTS[step["operation"]]
        assert re.fullmatch(r"[0-9a-f]{32}", step["idempotency_key"])
    assert len({s["idempotency_key"] for s in plan["steps"]}) == len(plan["steps"])


def test_plan_bytes_are_deterministic(store_dir, tmp_path):
    for name in ("p1.json", "p2.json"):
        assert gen_cli("plan", "--store", str(store_dir), "--shop", SHOP, "--out", str(tmp_path / name)) == 0
    assert (tmp_path / "p1.json").read_bytes() == (tmp_path / "p2.json").read_bytes()


def _steps(plan: dict, operation: str) -> list[dict]:
    return [s for s in plan["steps"] if s["operation"] == operation]


def test_plan_reproduces_every_planted_leak(store_dir, plan):
    store, history, manifest = _load(store_dir)
    by_key = {s["key"]: s for s in plan["steps"]}
    for leak in manifest["leaks"]:
        product = next((e for e in leak["entities"] if e["type"] == "Product"), None)
        if leak["subtype"] == "menu_item_to_deleted_product":
            delete = by_key[f"product.delete:{product['handle']}"]
            assert delete["step"] > max(s["step"] for s in _steps(plan, "menuCreate"))
        if leak["kind"] == "unaddable_to_cart":
            create = by_key[f"product.create:{product['handle']}"]
            assert create["variables"]["product"]["requiresSellingPlan"] is True
        if leak["kind"] == "zero_or_missing_price":
            variants = by_key[f"variants.create:{product['handle']}"]["variables"]["variants"]
            assert leak["affected_skus"][0] in {v["inventoryItem"]["sku"] for v in variants if v["price"] == "0.00"}
        if leak["kind"] == "no_purchasable_variant":
            variants = by_key[f"variants.create:{product['handle']}"]["variables"]["variants"]
            assert all(v["inventoryPolicy"] == "DENY" and v["inventoryQuantities"][0]["availableQuantity"] == 0
                       for v in variants)
    for p in [*store["products"], *history["deletedProducts"]]:
        assert f"{'publish' if p['publishedOnOnlineStore'] else 'unpublish'}:product:{p['handle']}" in by_key
    for c in store["collections"]:
        assert f"{'publish' if c['publishedOnOnlineStore'] else 'unpublish'}:collection:{c['handle']}" in by_key


def test_plan_menu_items_reference_created_objects(plan):
    for step in _steps(plan, "menuCreate"):
        for item in step["variables"]["items"]:
            if item["type"] == "HTTP":
                assert item["url"].startswith("https://www.example.com/") and "resourceId" not in item
            else:
                prefix = "product:" if item["type"] == "PRODUCT" else "collection:"
                assert item["resourceId"]["$ref"].startswith(prefix)


def _rehash(plan: dict) -> dict:
    body = {k: v for k, v in plan.items() if k != "plan_sha256"}
    return {**body, "plan_sha256": canonical.sha256_hex(canonical.dumps(body))}


def test_validate_plan_catches_tampering(plan):
    tampered = json.loads(json.dumps(plan))
    first_create = next(s for s in tampered["steps"] if s["operation"] == "productCreate")
    first_create["variables"]["product"]["title"] = "changed"
    with pytest.raises(pl.PlanInvalid, match="plan_sha256"):
        pl.validate_plan(tampered)
    cases = []
    altered = json.loads(json.dumps(plan))
    altered["steps"][2]["document"] = "mutation { shopUpdate }"
    cases.append((altered, pl.PlanInvalid))
    dangling = json.loads(json.dumps(plan))
    dangling["steps"][0]["captures"] = {}
    cases.append((dangling, pl.PlanInvalid))
    live = json.loads(json.dumps(plan))
    live["executes"] = True
    cases.append((live, pl.PlanInvalid))
    other = json.loads(json.dumps(plan))
    other["target_shop"] = "other-shop.myshopify.com"
    cases.append((other, pl.PlanRefused))
    for bad, error in cases:
        with pytest.raises(error):
            pl.validate_plan(_rehash(bad))


def test_plan_refuses_an_edited_store(store_dir, tmp_path):
    work = tmp_path / "edited"
    work.mkdir()
    for name in ("store.json", "history.json", "manifest.json"):
        (work / name).write_bytes((store_dir / name).read_bytes())
    store = json.loads((work / "store.json").read_text())
    store["products"][0]["title"] = "A Real Client Product"
    (work / "store.json").write_bytes(canonical.dumps(store))
    with pytest.raises(pl.PlanRefused, match="manifest"):
        pl.write_plan(work, SHOP, tmp_path / "p.json")
    (work / "manifest.json").unlink()
    with pytest.raises(pl.PlanRefused, match="not generator fake data"):
        pl.write_plan(work, SHOP, tmp_path / "p.json")
    assert not (tmp_path / "p.json").exists()


def test_plan_refuses_missing_inputs(tmp_path, capsys):
    assert gen_cli("plan", "--store", str(tmp_path), "--shop", SHOP, "--out", str(tmp_path / "p.json")) == 2
    assert "missing" in capsys.readouterr().err


# ---- no network ----------------------------------------------------------------------------------------------------

_NET_MODULES = {"socket", "ssl", "http", "urllib", "httpx", "requests", "aiohttp", "subprocess", "asyncio",
                "ftplib", "smtplib", "store_connector.shopify_client", "store_connector.net",
                "store_connector.service"}


def test_no_network_imports_in_lane_d_code():
    files = sorted((SERVICE / "src" / "sandbox_store").glob("*.py")) + [CLI]
    for path in files:
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                assert name not in _NET_MODULES and name.split(".")[0] not in _NET_MODULES, (path, name)


def test_importing_lane_d_loads_no_http_client():
    code = ("import sys; import sandbox_store.generator, sandbox_store.plan; "
            "bad = [m for m in ('httpx', 'requests', 'http.client', 'urllib.request', 'store_connector.net') "
            "if m in sys.modules]; print(bad); sys.exit(1 if bad else 0)")
    done = subprocess.run([sys.executable, "-c", code], cwd=SERVICE, env={"PYTHONPATH": str(SERVICE / "src")},
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr


def test_generate_and_plan_work_with_sockets_disabled(tmp_path, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("network used")
    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    assert gen_cli("generate", "--seed", "3", "--out", str(tmp_path / "s")) == 0
    assert gen_cli("plan", "--store", str(tmp_path / "s"), "--shop", SHOP, "--out", str(tmp_path / "p.json")) == 0


# ---- end to end from the real entrypoint ---------------------------------------------------------------------------

def test_cli_end_to_end_as_a_process(tmp_path):
    def run(*argv: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(CLI), *argv], cwd=SERVICE, capture_output=True, text=True,
                              timeout=120, env={"PATH": "/usr/bin:/bin"})
    done = run("generate", "--seed", "11", "--out", str(tmp_path / "store"))
    assert done.returncode == 0, done.stderr
    done = run("plan", "--store", str(tmp_path / "store"), "--shop", SHOP, "--out", str(tmp_path / "plan.json"))
    assert done.returncode == 0, done.stderr
    assert "nothing executed" in done.stdout
    plan = json.loads((tmp_path / "plan.json").read_text())
    assert plan["sources"]["store_sha256"] == json.loads((tmp_path / "store" / "manifest.json").read_text())[
        "store_sha256"]
    refused = run("plan", "--store", str(tmp_path / "store"), "--shop", "evil.myshopify.com",
                  "--out", str(tmp_path / "bad.json"))
    assert refused.returncode == 2 and not (tmp_path / "bad.json").exists()


def test_online_store_url_only_on_visible_products(store_dir):
    store, history, _ = _load(store_dir)
    for p in [*store["products"], *history["deletedProducts"]]:
        visible = p["status"] == "ACTIVE" and p["publishedOnOnlineStore"]
        assert (p["onlineStoreUrl"] is not None) == visible, p["handle"]
        if visible:
            assert p["onlineStoreUrl"] == f"https://{store['shop']['primaryDomainHost']}/products/{p['handle']}"


def test_orders_json_loads_through_the_fixture_pool_loader(store_dir, monkeypatch):
    import fixtures_loader
    store, _, manifest = _load(store_dir)
    monkeypatch.setattr(fixtures_loader, "_FIXTURES_DIR", store_dir)
    orders = fixtures_loader.load_orders()
    assert [o.order_id for o in orders] == [f"shopify-order-{o['legacyResourceId']}" for o in store["orders"]]
    assert manifest["orders_sha256"] == canonical.sha256_hex((store_dir / "orders.json").read_bytes())
    for order, node in zip(orders, store["orders"]):
        lines = [(li["sku"], Decimal(li["originalUnitPriceSet"]["shopMoney"]["amount"]), li["quantity"])
                 for li in node["lineItems"]["nodes"]]
        assert [(li.sku, li.unit_price_usd, li.quantity) for li in order.line_items] == lines


@pytest.mark.parametrize("name", ["store.json", "history.json", "manifest.json", "orders.json"])
def test_plan_never_overwrites_a_generator_file(tmp_path, name, capsys):
    assert gen_cli("generate", "--seed", "9", "--out", str(tmp_path / "s")) == 0
    before = (tmp_path / "s" / name).read_bytes()
    target = tmp_path / "s" / "." / name
    assert gen_cli("plan", "--store", str(tmp_path / "s"), "--shop", SHOP, "--out", str(target)) == 2
    assert "output refused" in capsys.readouterr().err
    assert (tmp_path / "s" / name).read_bytes() == before


# ---- AEGIS fix round 1 (Gremlin, bd19bc0): every loaded file is validated; planted evidence exists ----------------

def _copy_store(src: Path, dst: Path, names=("store.json", "history.json", "manifest.json")) -> Path:
    dst.mkdir(parents=True)
    for name in names:
        (dst / name).write_bytes((src / name).read_bytes())
    return dst


def _rewrite(work: Path, store: dict | None = None, history: dict | None = None) -> None:
    """Write an edited store/history and re-record their hashes, so only the models can catch the edit."""
    manifest = json.loads((work / "manifest.json").read_text())
    if store is not None:
        (work / "store.json").write_bytes(canonical.dumps(store))
        manifest["store_sha256"] = canonical.sha256_hex((work / "store.json").read_bytes())
    if history is not None:
        (work / "history.json").write_bytes(canonical.dumps(history))
        manifest["history_sha256"] = canonical.sha256_hex((work / "history.json").read_bytes())
    (work / "manifest.json").write_bytes(canonical.dumps(manifest))


@pytest.mark.parametrize("body", [b"[]", b"null", b"7", b'"x"', b"{", b'{"format": "zbm-sandbox-manifest/v1"}',
                                  b"\xff\xfe"])
def test_plan_refuses_a_manifest_that_is_not_a_manifest(store_dir, tmp_path, body, capsys):
    work = _copy_store(store_dir, tmp_path / "w")
    (work / "manifest.json").write_bytes(body)
    assert gen_cli("plan", "--store", str(work), "--shop", SHOP, "--out", str(tmp_path / "p.json")) == 2
    err = capsys.readouterr().err
    assert err.startswith("refused:") and "manifest.json" in err and "Traceback" not in err
    assert not (tmp_path / "p.json").exists()


def test_plan_requires_the_manifest(store_dir, tmp_path, capsys):
    work = _copy_store(store_dir, tmp_path / "w", names=("store.json", "history.json"))
    assert gen_cli("plan", "--store", str(work), "--shop", SHOP, "--out", str(tmp_path / "p.json")) == 2
    assert "manifest.json is missing" in capsys.readouterr().err and not (tmp_path / "p.json").exists()


def _http_item(store: dict) -> dict:
    return next(i for menu in store["menus"] for i in menu["items"] if i["type"] == "HTTP")


def _edit_js_url(store: dict) -> None:
    _http_item(store)["url"] = "javascript:alert(1)"


def _edit_offsite_url(store: dict) -> None:
    _http_item(store)["url"] = "https://www.example.com.evil.net/x"


def _edit_order_pii(store: dict) -> None:
    store["orders"][0]["email"] = "jane@example.com"


def _edit_order_dict(store: dict) -> None:
    store["orders"].append({"customer_email": "jane@example.com", "card": "4111 1111 1111 1111"})


def _edit_order_sku(store: dict) -> None:
    store["orders"][0]["lineItems"]["nodes"][0]["sku"] = "REAL-SKU-1"


def _edit_client_email(store: dict) -> None:
    store["client"]["email"] = "ceo@notexample.com"


def _edit_option_value(store: dict) -> None:
    store["products"][0]["variants"][0]["selectedOptions"][0]["value"] = "Not An Option"


def _edit_duplicate_combo(store: dict) -> None:
    product = next(p for p in store["products"] if len(p["variants"]) >= 2)
    product["variants"][1]["selectedOptions"] = json.loads(json.dumps(product["variants"][0]["selectedOptions"]))


def _edit_ghost_member(store: dict) -> None:
    store["collections"][0]["products"]["nodes"].append({"id": "gid://shopify/Product/1"})


def _edit_http_with_resource(store: dict) -> None:
    _http_item(store)["resourceId"] = store["products"][0]["id"]


@pytest.mark.parametrize("edit", [_edit_js_url, _edit_offsite_url, _edit_order_pii, _edit_order_dict, _edit_order_sku,
                                  _edit_client_email, _edit_option_value, _edit_duplicate_combo, _edit_ghost_member,
                                  _edit_http_with_resource])
def test_plan_refuses_an_edited_store_even_with_matching_hashes(store_dir, tmp_path, edit, capsys):
    work = _copy_store(store_dir, tmp_path / "w")
    store = json.loads((work / "store.json").read_text())
    edit(store)
    _rewrite(work, store=store)
    assert gen_cli("plan", "--store", str(work), "--shop", SHOP, "--out", str(tmp_path / "p.json")) == 2
    err = capsys.readouterr().err
    assert "store.json is not a valid StoreSnapshot" in err and "Traceback" not in err
    assert not (tmp_path / "p.json").exists()


@pytest.mark.parametrize("email,ok", [
    ("a@example.com", True), ("owner@fake-store-1.example.com", True), ("a@x.y.example.com", True),
    ("ceo@notexample.com", False), ("b@counterexample.com", False), ("x@myexample.com", False),
    ("a@example.com.evil.net", False), ("a@.example.com", False), ("a@example.co", False),
])
def test_fake_email_pattern_is_example_com_or_a_subdomain(email, ok):
    from pydantic import ValidationError
    from sandbox_store import models as sm
    if ok:
        sm.FakeClient(client_id="fake-client-1", owner_name="n", email=email, phone="+1-202-555-0101")
    else:
        with pytest.raises(ValidationError):
            sm.FakeClient(client_id="fake-client-1", owner_name="n", email=email, phone="+1-202-555-0101")


def _zero_price_claims(why: str) -> tuple[int, str, list[str]]:
    found = re.fullmatch(r"variant priced 0\.00 on an ACTIVE, published, linked product; ([0-9]+) earlier orders? "
                         r"in this store bought SKU (\S+) at ([0-9., ]+)", why)
    assert found, why
    return int(found.group(1)), found.group(2), found.group(3).split(", ")


@pytest.mark.parametrize("seeds", [range(0, 100), range(100, 210)])
def test_every_planted_zero_price_has_an_earlier_sale_and_its_why_matches_the_orders(seeds):
    for seed in seeds:
        g = gen.generate(gen.GeneratorConfig(seed=seed))
        store, manifest = json.loads(g.store_json), json.loads(g.manifest_json)
        for leak in (x for x in manifest["leaks"] if x["kind"] == "zero_or_missing_price"):
            (sku,) = leak["affected_skus"]
            lines = [(o["legacyResourceId"], li["originalUnitPriceSet"]["shopMoney"]["amount"])
                     for o in store["orders"] for li in o["lineItems"]["nodes"] if li["sku"] == sku]
            assert lines and leak["orders_with_affected_skus"] >= 1, (seed, leak["leak_id"])
            hits, named, prices = _zero_price_claims(leak["why"])
            assert hits == len({order for order, _ in lines}) == leak["orders_with_affected_skus"], seed
            assert named == sku and sorted(prices) == sorted({p for _, p in lines}), seed
            assert all(Decimal(p) > 0 for p in prices), seed


def test_zero_price_leaks_without_enough_orders_are_refused(capsys, tmp_path):
    with pytest.raises(gen.ConfigError, match="zero_or_missing_price"):
        gen.generate(gen.GeneratorConfig(seed=1, orders=1))
    with pytest.raises(gen.ConfigError, match="zero_or_missing_price"):
        gen.generate(gen.GeneratorConfig(seed=1, orders=0))
    gen.generate(gen.GeneratorConfig(seed=1, orders=0, leaks={"zero_or_missing_price": 0}))
    assert gen_cli("generate", "--seed", "1", "--orders", "1", "--out", str(tmp_path / "o")) == 2
    assert "refused" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["--seed", "١٠"], ["--seed", "1_0"], ["--seed", " 10 "], ["--seed", "+5"],
                                  ["--leak", "dead_link=١"], ["--leak", "all=50"], ["--orders", "1001"],
                                  ["--products", "٣"], ["--out", ""], ["--out", "   "]])
def test_cli_generate_limits(tmp_path, argv, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    args = {"--seed": "1", "--out": str(tmp_path / "o")}
    extra: list[str] = []
    for key, value in zip(argv[::2], argv[1::2]):
        if key in args:
            args[key] = value
        else:
            extra += [key, value]
    assert gen_cli("generate", *[x for kv in args.items() for x in kv], *extra) == 2
    err = capsys.readouterr().err
    assert err.startswith("refused:") and "Traceback" not in err
    assert not list(tmp_path.rglob("*.json"))


def test_every_config_the_cli_accepts_at_the_limits_generates_and_plans(tmp_path):
    fits = {"dead_link": 50, "zero_or_missing_price": 50, "no_purchasable_variant": 12, "unaddable_to_cart": 1}
    assert gen.planted_menu_items(fits) <= 50
    assert gen_cli("generate", "--seed", str(gen.MAX_SEED), "--products", str(gen.MAX_CLEAN_PRODUCTS), "--orders",
                   str(gen.MAX_ORDERS), *[x for k, v in fits.items() for x in ("--leak", f"{k}={v}")],
                   "--out", str(tmp_path / "s")) == 0
    assert gen_cli("plan", "--store", str(tmp_path / "s"), "--shop", SHOP, "--out", str(tmp_path / "p.json")) == 0
    store = json.loads((tmp_path / "s" / "store.json").read_text())
    assert all(len(menu["items"]) <= 50 for menu in store["menus"])
    for products in (300, 400, 500):
        gen.generate(gen.GeneratorConfig(seed=products, clean_products=products))


def test_orders_are_capped_at_one_detection_batch():
    tree = ast.parse((SERVICE / "src" / "api.py").read_text())
    batch = [n.value.value for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
             and any(isinstance(t, ast.Name) and t.id == "MAX_BATCH_ITEMS" for t in n.targets)]
    assert batch == [1000] and gen.MAX_ORDERS == batch[0]
    with pytest.raises(gen.ConfigError):
        gen.generate(gen.GeneratorConfig(seed=1, orders=1001))


def test_plan_out_to_a_directory_leaves_nothing_behind(store_dir, tmp_path, capsys):
    target = tmp_path / "dir"
    target.mkdir()
    assert gen_cli("plan", "--store", str(store_dir), "--shop", SHOP, "--out", str(target)) == 2
    assert "directory" in capsys.readouterr().err
    assert not [p for p in tmp_path.rglob("*") if p.name.endswith(".partial")]
    with pytest.raises(IsADirectoryError):
        canonical.write_atomic(target, b"x")
    assert not [p for p in tmp_path.rglob("*") if p.name.endswith(".partial")]


def test_plan_never_overwrites_any_manifest(store_dir, tmp_path, capsys):
    other = tmp_path / "other"
    assert gen_cli("generate", "--seed", "8", "--out", str(other)) == 0
    before = (other / "manifest.json").read_bytes()
    assert gen_cli("plan", "--store", str(store_dir), "--shop", SHOP, "--out", str(other / "manifest.json")) == 2
    assert "output refused" in capsys.readouterr().err and (other / "manifest.json").read_bytes() == before
    link = tmp_path / "innocent.json"
    link.symlink_to(other / "manifest.json")
    assert gen_cli("plan", "--store", str(store_dir), "--shop", SHOP, "--out", str(link)) == 2
    assert (other / "manifest.json").read_bytes() == before


def test_write_atomic_never_follows_a_planted_partial_symlink(tmp_path):
    victim = tmp_path / "victim.txt"
    target = tmp_path / "out.json"
    (tmp_path / ".out.json.partial").symlink_to(victim)
    canonical.write_atomic(target, b"data\n")
    assert target.read_bytes() == b"data\n" and not target.is_symlink()
    assert not victim.exists()
    assert (tmp_path / ".out.json.partial").is_symlink()


# ---- AEGIS fix round 2 (Gremlin, 8c9e661): plan accepts only what the generator itself produces --------------------

def _unsold_variant(store: dict) -> dict:
    sold = {li["sku"] for o in store["orders"] for li in o["lineItems"]["nodes"]}
    return next(v for p in store["products"] for v in p["variants"] if v["sku"] not in sold)


def _r2_vendor(store: dict) -> None:
    store["products"][0]["vendor"] = "Jane Doe, 1600 Main St, Los Angeles CA, +1 310 867 5309"


def _r2_unsold_sku_email(store: dict) -> None:
    _unsold_variant(store)["sku"] = "jane.doe@gmail.com"


def _r2_unsold_sku_card(store: dict) -> None:
    _unsold_variant(store)["sku"] = "4111111111111111"


def _r2_tag_email(store: dict) -> None:
    store["products"][0]["tags"].append("jane@gmail.com")


def _r2_title_phone(store: dict) -> None:
    store["products"][0]["title"] = "FAKE call +1 310 867 5309"


def _r2_title_bidi_nul(store: dict) -> None:
    store["products"][0]["title"] = "FAKE ‮cod\u0000"


def _r2_owner(store: dict) -> None:
    store["client"]["owner_name"] = "Jane Real Person"


def _r2_menu_handle(store: dict) -> None:
    store["menus"][0]["handle"] = "main-menu"


def _r2_price(store: dict) -> None:
    store["products"][0]["variants"][0]["price"] = "1.00"


@pytest.mark.parametrize("edit", [_r2_vendor, _r2_unsold_sku_email, _r2_unsold_sku_card, _r2_tag_email,
                                  _r2_title_phone, _r2_title_bidi_nul, _r2_owner, _r2_menu_handle, _r2_price])
def test_plan_refuses_any_store_the_generator_did_not_produce(store_dir, tmp_path, edit, capsys):
    work = _copy_store(store_dir, tmp_path / "w")
    store = json.loads((work / "store.json").read_text())
    edit(store)
    _rewrite(work, store=store)
    assert gen_cli("plan", "--store", str(work), "--shop", SHOP, "--out", str(tmp_path / "p.json")) == 2
    err = capsys.readouterr().err
    assert err.startswith("refused: input refused:") and "Traceback" not in err, err
    assert not (tmp_path / "p.json").exists()


def test_regeneration_is_what_refuses_a_rehashed_vendor_edit(store_dir, tmp_path):
    work = _copy_store(store_dir, tmp_path / "w")
    store = json.loads((work / "store.json").read_text())
    _r2_vendor(store)
    _rewrite(work, store=store)
    with pytest.raises(pl.PlanRefused, match="store.json is not what the generator produces"):
        pl.write_plan(work, SHOP, tmp_path / "p.json")


def _r2_line_currency(store: dict) -> None:
    store["orders"][0]["lineItems"]["nodes"][0]["originalUnitPriceSet"]["shopMoney"]["currencyCode"] = "EUR"


def _r2_line_negative(store: dict) -> None:
    store["orders"][0]["lineItems"]["nodes"][0]["originalUnitPriceSet"]["shopMoney"]["amount"] = "-5.00"


def _r2_duplicate_collection_id(store: dict) -> None:
    store["collections"].append(dict(store["collections"][0], handle="dup-collection"))


@pytest.mark.parametrize("edit", [_r2_line_currency, _r2_line_negative, _r2_duplicate_collection_id])
def test_store_model_refuses_bad_order_lines_and_duplicate_collections(store_dir, edit):
    from pydantic import ValidationError
    from sandbox_store import models as sm
    store = json.loads((store_dir / "store.json").read_text())
    edit(store)
    with pytest.raises(ValidationError):
        sm.StoreSnapshot.model_validate_json(json.dumps(store))


def test_plan_refuses_an_order_line_for_a_sku_no_variant_has(store_dir, tmp_path):
    work = _copy_store(store_dir, tmp_path / "w")
    store = json.loads((work / "store.json").read_text())
    catalog = {v["sku"] for p in store["products"] for v in p["variants"]}
    store["orders"][0]["lineItems"]["nodes"][0]["sku"] = next(
        f"FAKE-{n:04d}-9" for n in range(9999, 0, -1) if f"FAKE-{n:04d}-9" not in catalog)
    _rewrite(work, store=store)
    with pytest.raises(pl.PlanRefused, match="which no variant has"):
        pl.write_plan(work, SHOP, tmp_path / "p.json")


def _manifest_ghost_entity(manifest: dict) -> None:
    manifest["leaks"].append(dict(manifest["leaks"][0], leak_id="L999", entities=[
        {"type": "Product", "id": "gid://shopify/Product/9101999999", "handle": None, "sku": None}]))


def _manifest_count_lie(manifest: dict) -> None:
    manifest["counts"]["products"] *= 1000


def _manifest_config_lie(manifest: dict) -> None:
    manifest["config"]["orders"] += 1


def _manifest_why_lie(manifest: dict) -> None:
    manifest["leaks"][0]["why"] = "made up"


@pytest.mark.parametrize("edit,reason", [(_manifest_ghost_entity, "which the store does not have"),
                                         (_manifest_count_lie, "counts do not match"),
                                         (_manifest_config_lie, "json is not what the generator produces"),
                                         (_manifest_why_lie, "manifest.json is not what the generator produces")])
def test_plan_refuses_a_manifest_that_lies_about_the_store(store_dir, tmp_path, edit, reason):
    work = _copy_store(store_dir, tmp_path / "w")
    manifest = json.loads((work / "manifest.json").read_text())
    edit(manifest)
    (work / "manifest.json").write_bytes(canonical.dumps(manifest))
    with pytest.raises(pl.PlanRefused, match=reason):
        pl.write_plan(work, SHOP, tmp_path / "p.json")


def test_plan_out_name_check_ignores_case(store_dir, tmp_path, capsys):
    assert gen_cli("plan", "--store", str(store_dir), "--shop", SHOP, "--out", str(tmp_path / "Manifest.JSON")) == 2
    assert "output refused" in capsys.readouterr().err
