"""ADR 0020 and its amendment about the product catalog and the menus (accepted Dec 25 2026) say what the code does:
which read rights, that every write right is refused, that both switches are off by default, and what is still a
draft."""

import re
from pathlib import Path

import pytest

from store_connector import config, shopify_client, shopify_models
from store_connector.reasons import StoreError

ROOT = Path(__file__).resolve().parents[3]
ADR = ROOT / "docs/adr"
AMENDMENT = "0020-amendment-draft-read-catalog.md"
SHIPPING = "0020-amendment-draft-shipping-fee-fields.md"


def words(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def adr() -> str:
    return words(ADR / "0020-revenue-recovery-shopify-store-connector.md")


def test_the_amendment_is_accepted_with_name_and_date_and_the_adr_says_so():
    said = words(ADR / AMENDMENT)
    assert "Status: **ACCEPTED by Andre, Dec 25 2026**" in said and "PROPOSED" not in said
    assert "Amended Dec 25 2026** (accepted by Andre)" in adr() and AMENDMENT in adr()


def test_the_shipping_fee_amendment_is_still_a_draft():
    said = words(ADR / SHIPPING)
    assert "(DRAFT)" in said and "Status: **PROPOSED" in said and SHIPPING not in adr()


def test_no_document_still_calls_the_catalog_amendment_a_proposal():
    stale = re.compile(r"(PROPOSED|needs (your|Andre's) approval|\(DRAFT\))", re.I)
    found = []
    for path in sorted((ROOT / "docs").rglob("*.md")):
        text = words(path)
        for hit in re.finditer(re.escape(AMENDMENT), text):
            if stale.search(text[max(0, hit.start() - 90):hit.end() + 90]):
                found.append(str(path.relative_to(ROOT)))
    for folder in ("detection-py/src", "orchestrator-go/internal"):         # nor does a comment in the code
        for path in sorted((ROOT / "services" / folder).rglob("*")):
            if path.suffix in (".py", ".go") and re.search(
                    r"PROPOSED[^.]{0,30}catalog|catalog[^.]{0,40}PROPOSED|PROPOSED amendment|"
                    r"read-catalog.md\W+PROPOSED",
                    words(path)):
                found.append(str(path.relative_to(ROOT)))
    assert found == []


def test_the_adr_names_exactly_the_scopes_the_code_allows():
    said = adr()
    part = said[said.index("**Catalog scopes**"):said.index("**Host and SSRF:**")]
    required = part[:part.index("**required**")]
    assert set(re.findall(r"`(read_\w+)`", required)) == shopify_client.CATALOG_SCOPES
    orders = said[said.index("**Minimum scopes (orders):**"):said.index("The preflight reads")]
    assert set(re.findall(r"`(read_\w+)`", orders)) == shopify_client.ALLOWED_SCOPES


@pytest.mark.parametrize("catalog", [False, True])
@pytest.mark.parametrize("scope", ["write_products", "write_online_store_navigation", "write_orders", "write_new"])
def test_every_write_right_is_refused_in_both_modes_as_written(catalog, scope):
    assert "any `write_*` scope is `STORE_TOKEN_HAS_WRITE_SCOPE` in every mode" in adr()
    good = shopify_client.REQUIRED_SCOPES | (shopify_client.CATALOG_SCOPES if catalog else set())
    shopify_client.check_scopes(set(good), catalog=catalog)
    with pytest.raises(StoreError) as e:
        shopify_client.check_scopes({*good, scope}, catalog=catalog)
    assert e.value.code == "STORE_TOKEN_HAS_WRITE_SCOPE"


def test_both_switches_are_off_by_default_as_written():
    assert "**Catalog reads: two switches, both default OFF**" in adr()
    assert config.catalog_reads_enabled({}) is False
    assert config.Connection.model_fields["catalog_reads"].default is False
    row = next(x for x in (ROOT / "docs/deploy/railway.md").read_text(encoding="utf-8").splitlines()
               if x.startswith("| `RR_STORE_CATALOG_READS_ENABLED` |"))
    assert "**catalog reads are OFF**" in row and '"catalog_reads": true' in row


def test_the_adr_names_every_field_the_catalog_queries_ask_for():
    said = adr()
    part = said[said.index("**Catalog queries**"):said.index("**Minimum scopes (orders):**")]
    asked = set(re.findall(r"[A-Za-z]+", " ".join(shopify_models.CATALOG_QUERIES)))
    frame = {"query", "first", "after", "Int", "String", "nodes", "pageInfo", "hasNextPage", "endCursor", "products",
             "collections", "menus", "variants"}
    assert {w for w in asked - frame if not re.search(rf"\b{w}\b", part)} == set()
