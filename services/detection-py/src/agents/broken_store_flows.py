"""Broken store flows agent (Lane A; docs/rr/broken-store-flows.md).

Single job: find paths a shopper can take on the Online Store that cannot end in a purchase, caused by the store's
own catalog or navigation set-up, from a read-only catalog snapshot (``zbm_schema.catalog.StoreCatalog``). Four
deterministic checks:

  BSF-1 ``bsf_dead_menu_link``        a navigation link to a deleted product/collection, or to a product that is
                                      draft, archived or not on the Online Store (only when the product and
                                      collection lists were read to their end);
  BSF-2 ``bsf_empty_collection`` a navigation link to a collection with exactly zero products;
  BSF-3 ``bsf_unbuyable_product``     a live (or menu-linked UNLISTED) product none of whose variants is available
                                      for sale (only when every variant was read);
  BSF-4 ``bsf_zero_price_variant``    a variant available for sale at $0.00 on a product reachable by link.

No dollar figure (evidence class UNKNOWN): the catalog shows the flow is broken, not how many shoppers hit it. The
same catalog always gives the same findings, in the same order (menu items in read order, products, variants).
Store text (titles, handles) only ever appears inside a finding's cause; renderers escape it.
"""

from __future__ import annotations

from collections import Counter

from zbm_schema import CauseCertainty, EntityType, EvidenceClass, Finding, LeakCategory, new_finding
from zbm_schema.account import SCOPED, Account, OpenAccount, by_question
from zbm_schema.catalog import OWN_LINK, CatalogMenuItem, CatalogProduct, StoreCatalog
from zbm_schema.shown_text import quoted

AGENT_ID = "broken-store-flows-v1"
M_DEAD_LINK = "bsf_dead_menu_link"
M_EMPTY_COLLECTION = "bsf_empty_collection"
M_UNBUYABLE = "bsf_unbuyable_product"
M_ZERO_PRICE = "bsf_zero_price_variant"
METHODOLOGY_IDS = (M_DEAD_LINK, M_EMPTY_COLLECTION, M_UNBUYABLE, M_ZERO_PRICE)

LINK_TYPES = ("PRODUCT", "COLLECTION")
_NO_FIGURE = ("No dollar figure: the catalog shows the flow is broken, not how many shoppers reached it or what they "
              "would have bought.")
METHODOLOGY = {
    M_DEAD_LINK: ("BSF-1: a PRODUCT or COLLECTION navigation link whose target is not among the store's products and "
                  "collections (read to the end of both lists), or is a product that is draft, archived or not "
                  "published to the Online Store. " + _NO_FIGURE),
    M_EMPTY_COLLECTION: ("BSF-2: a COLLECTION navigation link whose collection has exactly zero products (Shopify "
                         "productsCount, precision EXACT). " + _NO_FIGURE),
    M_UNBUYABLE: ("BSF-3: an ACTIVE product published to the Online Store, or an UNLISTED one the store navigation "
                  "links to, every variant read, none available for sale (Shopify availableForSale). " + _NO_FIGURE),
    M_ZERO_PRICE: ("BSF-4: a variant available for sale at a price of exactly $0.00, on a product a link can open "
                   "(ACTIVE or UNLISTED, published to the Online Store). " + _NO_FIGURE),
}


def _finding(client_id: str, entity_type: EntityType, entity_id: str, methodology_id: str, cause: str) -> Finding:
    return new_finding(
        client_id=client_id,
        agent_id=AGENT_ID,
        leak_category=LeakCategory.BROKEN_STORE_FLOW,
        entity_type=entity_type,
        entity_id=entity_id,
        customer_id=client_id,                  # a catalog has no customer; the store owner is the party affected
        cause_certainty=CauseCertainty.NAMED,
        cause_description=cause,
        recoverable_value=None,
        evidence_class=EvidenceClass.UNKNOWN,
        methodology_id=methodology_id,
        methodology=METHODOLOGY[methodology_id],
    )


def _where(item: CatalogMenuItem) -> str:
    menu = item.menu_handle or "(unnamed menu)"
    return f'The navigation link {quoted(item.title)} (menu {menu}, level {item.depth})'


def _product_label(p: CatalogProduct) -> str:
    return f"product {p.handle or p.product_id}"


def _link_findings(catalog: StoreCatalog, client_id: str) -> list[Finding]:
    """BSF-1 and BSF-2, one per menu item, in read order."""
    products = {p.product_id: p for p in catalog.products}
    collections = {c.collection_id: c for c in catalog.collections}
    lists_complete = catalog.products_complete and catalog.collections_complete
    out: list[Finding] = []
    for item in catalog.menu_items:
        target = item.target_id
        if target is None or item.type not in LINK_TYPES:
            continue
        is_product = target.startswith("shopify-product-")
        if target in catalog.refused:
            continue                            # it is there, and we could not read it: told as not judged
        if item.target_kind_mismatch:
            continue                            # never from the connector; the detect route refuses it (R3)
        if is_product:
            p = products.get(target)
            if p is None:
                if lists_complete:
                    out.append(_finding(client_id, EntityType.MENU_ITEM, item.menu_item_id, M_DEAD_LINK,
                                        f"{_where(item)} points to product {target}, which is not in the store's "
                                        f"product list: shoppers who click it get a page with nothing to buy."))
            elif not p.reachable_by_link and lists_complete:
                state = "not published to the Online Store" if p.status in ("ACTIVE", "UNLISTED") else p.status
                out.append(_finding(client_id, EntityType.MENU_ITEM, item.menu_item_id, M_DEAD_LINK,
                                    f"{_where(item)} points to {_product_label(p)}, which is {state}: shoppers "
                                    f"who click it cannot reach the product page."))
            continue
        c = collections.get(target)
        if c is None:
            if lists_complete:
                out.append(_finding(client_id, EntityType.MENU_ITEM, item.menu_item_id, M_DEAD_LINK,
                                    f"{_where(item)} points to collection {target}, which is not in the store's "
                                    f"collection list: shoppers who click it get a page with nothing to buy."))
        elif c.products_count == 0 and c.products_count_exact:
            out.append(_finding(client_id, EntityType.MENU_ITEM, item.menu_item_id, M_EMPTY_COLLECTION,
                                f"{_where(item)} points to collection {c.handle or c.collection_id}, which has no "
                                f"products: shoppers who click it find nothing to buy."))
    return out


def _product_findings(catalog: StoreCatalog, client_id: str) -> list[Finding]:
    """BSF-3 per product, then BSF-4 per variant, in read order. BSF-3 covers live products and (LA-03) UNLISTED
    products the store's own navigation links to: both are pages shoppers are sent to."""
    linked = catalog.linked_product_ids()
    unbuyable: list[Finding] = []
    zero_price: list[Finding] = []
    for p in catalog.products:
        # a shown product with no variant is not judged here; StoreCatalog.unchecked_counts discloses it (R4)
        shown = catalog.shown_to_shoppers(p, linked)
        if shown and p.variants_complete and p.variants and not any(v.available_for_sale for v in p.variants):
            why = ("every variant is sold out with continue-selling off"
                   if all(v.inventory_policy == "DENY" for v in p.variants)
                   else "no variant is available for sale")
            where = "live on the Online Store" if p.live else "linked from the store navigation"
            unbuyable.append(_finding(client_id, EntityType.PRODUCT, p.product_id, M_UNBUYABLE,
                                      f"{_product_label(p).capitalize()} is {where} but cannot be "
                                      f"added to a cart: {why} ({len(p.variants)} variant(s))."))
        if not p.reachable_by_link:
            continue
        for v in p.variants:
            if v.available_for_sale and v.price_usd == 0:
                zero_price.append(_finding(client_id, EntityType.PRODUCT_VARIANT, v.variant_id, M_ZERO_PRICE,
                                           f"Variant {v.variant_id} of {_product_label(p)} is available for sale "
                                           f"at $0.00: every unit checked out is given away."))
    return unbuyable + zero_price


def detect(catalogs: list[StoreCatalog], *, client_id: str) -> list[Finding]:
    """Findings for the scanned client's catalog. Takes a list for the route's per-item runner; a scan sends exactly
    one catalog (the client's snapshot), and more than one is refused: links must resolve against one store."""
    if len(catalogs) != 1:
        raise ValueError("exactly one store catalog per request")
    catalog = catalogs[0].resolved()
    return _link_findings(catalog, client_id) + _product_findings(catalog, client_id)


# --- the accounts (docs/rr/contracts/check-account.md) ---------------------------------------------------------------

METHOD_OF = {"dead_links": M_DEAD_LINK, "empty_collections": M_EMPTY_COLLECTION, "unbuyable_products": M_UNBUYABLE,
             "free_items": M_ZERO_PRICE}


MAX_LISTED = 500             # findings of one question in one answer; the account has the true total (L23)


def listed(findings: list[Finding]) -> list[Finding]:
    """The first MAX_LISTED findings of each question, in their order. A store has at most 500 links and 500 products,
    so only $0.00 items (up to 25,000) are ever cut: all of them were more than the orchestrator takes."""
    seen: Counter = Counter()
    return [f for f in findings if seen.update([f.methodology_id]) or seen[f.methodology_id] <= MAX_LISTED]


def _elsewhere(item: CatalogMenuItem) -> bool:
    """The store itself says that this link leads to no product and no collection, so no question is about it."""
    return item.leads_to in ("outside", "own_other") if item.type == "HTTP" else item.type not in LINK_TYPES


def _typed(item: CatalogMenuItem, complete: bool) -> str:
    """A typed address that is still one after ``StoreCatalog.resolved``: it can hide a dead product (L4). A handle the
    store does not have is no proof of a dead link, because Shopify can send an old address on to a new page."""
    return "typed_address" if item.leads_to not in OWN_LINK else "typed_not_found" if complete else "lists_cut"


def _not_judged_dead(item: CatalogMenuItem, products: dict, collections: dict, complete: bool,
                     refused: frozenset) -> str | None:
    if item.type == "HTTP":
        return _typed(item, complete and not refused)
    if item.target_id is None or item.target_id in refused:
        return "target_unreadable"
    p = products.get(item.target_id)
    known_good = p.reachable_by_link if p is not None else item.target_id in collections
    return None if complete or known_good else "lists_cut"


def _not_judged_empty(item: CatalogMenuItem, collections: dict, complete: bool, refused: frozenset) -> str | None:
    if item.type == "HTTP":
        return _typed(item, complete and not refused)
    if item.type != "COLLECTION":
        return None                             # a product, so not an empty collection
    if item.target_id is None or item.target_id in refused:
        return "target_unreadable"
    c = collections.get(item.target_id)
    if c is None:
        return None if complete else "lists_cut"    # not there at all: a dead link, told by that question
    return "no_product_count" if c.products_count == 0 and not c.products_count_exact else None


def _not_judged_product(p: CatalogProduct, seen: bool, answered: bool) -> str | None:
    """``seen``: a shopper can get to it. ``answered``: the versions that were read already answer the question."""
    if not seen or answered:
        return None
    return "many_versions" if not p.variants_complete else "no_versions" if not p.variants else None


def close_accounts(catalog: StoreCatalog, findings: list[Finding], opened: list[OpenAccount]) -> list[Account]:
    """The four accounts of the check, closed. ``opened``: what the store reader opened, one for each question."""
    read = len(catalog.menu_items)
    catalog = catalog.resolved()
    links = [i for i in catalog.menu_items if not _elsewhere(i)]
    products = {p.product_id: p for p in catalog.products}
    collections = {c.collection_id: c for c in catalog.collections}
    linked = catalog.linked_product_ids()
    complete = catalog.products_complete and catalog.collections_complete
    why = {"dead_links": [_not_judged_dead(i, products, collections, complete, catalog.refused) for i in links],
           "empty_collections": [_not_judged_empty(i, collections, catalog.collections_complete, catalog.refused)
                                 for i in links],
           "unbuyable_products": [_not_judged_product(p, catalog.shown_to_shoppers(p, linked),
                                                      any(v.available_for_sale for v in p.variants))
                                  for p in catalog.products],
           "free_items": [_not_judged_product(p, p.reachable_by_link, any(
               v.available_for_sale and v.price_usd == 0 for v in p.variants)) for p in catalog.products]}
    accounts = by_question(opened, AGENT_ID)
    out = []
    for question, method in METHOD_OF.items():
        beyond = read - len(links) if question in SCOPED else 0
        if accounts[question].looked_at != len(why[question]) + beyond:
            raise ValueError("the account does not belong to this catalog")
        n = sum(f.methodology_id == method for f in findings)
        left = Counter(w for w in why[question] if w)
        out.append(accounts[question].close(left, found=n, listed=min(n, MAX_LISTED), not_covered=beyond))
    return out
