"""Why a later catalog cannot show a broken-store-flow leak ABSENT (Lane H, AEGIS fix rounds 1-2, Dec 9 2026).

A re-check reads ``fixed`` only when the detector EVALUATED every entity the finding depends on and did not find the
leak. An entity the detector skipped, for any reason, is unseen, never repaired. The reasons are Lane A's gap registry,
``zbm_schema.catalog.CATALOG_GAP_SPECS`` (the one registry the coverage note and the client report's "Not checked" line
use; each gap declares the checks it ``skips``):

- whole-part gaps (``WHOLE_PART_GAPS``): a list or menu not read to its end, or a menu item dropped for a bad id.
  They clear a ``*_complete`` flag, or leave a refused id in the catalog (``StoreCatalog.refused``), so every
  broken-store-flow re-check on that catalog is ``catalog_incomplete``;
- per-entity gaps (``ENTITY_GAP_REASONS``): the counter's items are named here, per entity, from the catalog itself
  (``entity_gaps``), so a gap touching the finding's entity makes the re-check ``inconclusive`` with that gap's
  reason when the gap skips the finding's check (``CatalogGap.skips``); a gap that could hide the finding's entity
  (an unresolved PRODUCT link for an UNLISTED product, a product with unread or missing variants for a vanished
  variant) does too, under the same rule.

Every ``CATALOG_GAP_SPECS`` key must be in exactly one of the two sets: a new counter Lane A adds stops this module
from importing until it is classified here (fail closed, never silently ignored).
"""

from __future__ import annotations

from agents import broken_store_flows as bsf
from zbm_schema import Finding
from zbm_schema.catalog import CATALOG_GAP_SPECS, OWN_LINK, CatalogMenuItem, StoreCatalog

WHOLE_PART_GAPS = frozenset({"products_truncated_by", "collections_truncated_by", "menus_truncated_by",
                             "menu_items_capped", "menu_items_bad_id", "products_unreadable", "collections_unreadable"})
# gap counter -> the re-check's inconclusive reason when it touches the finding's entity
ENTITY_GAP_REASONS = {
    "menu_items_unresolved": "menu_link_not_evaluated",
    "collection_links_without_count": "collection_count_unknown",
    "products_variants_over_cap": "catalog_incomplete",
    "products_without_variants": "product_variants_missing",
}
if set(CATALOG_GAP_SPECS) != WHOLE_PART_GAPS | set(ENTITY_GAP_REASONS) or WHOLE_PART_GAPS & set(ENTITY_GAP_REASONS):
    raise RuntimeError("a CATALOG_GAPS counter is not classified for the re-check (rr_recheck_catalog)")

def _link_unresolved(item: CatalogMenuItem) -> bool:
    """A PRODUCT or COLLECTION link BSF-1/BSF-2 skip: no target the read could resolve, or one of the other kind."""
    if item.leads_to in ("unknown", *OWN_LINK):        # of a resolved catalog: an address nobody can place
        return True
    return item.type in ("PRODUCT", "COLLECTION") and (item.target_id is None or item.target_kind_mismatch)


def entity_gaps(catalog: StoreCatalog) -> dict[str, frozenset[str]]:
    """Entity id -> the ``CATALOG_GAPS`` counters that entity is counted in (only entities with a gap)."""
    catalog = catalog.resolved()
    out: dict[str, set[str]] = {}
    collections = {c.collection_id: c for c in catalog.collections}
    for item in catalog.menu_items:
        if _link_unresolved(item):
            out.setdefault(item.menu_item_id, set()).add("menu_items_unresolved")
        elif item.type == "COLLECTION":
            c = collections.get(item.target_id or "")
            if c is not None and c.products_count == 0 and not c.products_count_exact:
                out.setdefault(item.menu_item_id, set()).add("collection_links_without_count")
    linked = catalog.linked_product_ids()
    for p in catalog.products:
        if not p.variants_complete:
            out.setdefault(p.product_id, set()).add("products_variants_over_cap")
        elif not p.variants and catalog.shown_to_shoppers(p, linked):
            out.setdefault(p.product_id, set()).add("products_without_variants")
    return {k: frozenset(v) for k, v in out.items()}


def _first_reason(gaps: frozenset[str], methodology_id: str) -> str | None:
    """The reason of the first gap (registry order) that skips the finding's check, or None."""
    return next((ENTITY_GAP_REASONS[k] for k in ENTITY_GAP_REASONS
                 if k in gaps and methodology_id in CATALOG_GAP_SPECS[k].skips), None)


def _hiding_gap(catalog: StoreCatalog, finding: Finding, gaps: dict[str, frozenset[str]]) -> str | None:
    """A gap elsewhere in the catalog that could hide the finding's entity, or None."""
    if finding.methodology_id == bsf.M_UNBUYABLE:
        product = next((p for p in catalog.products if p.product_id == finding.entity_id), None)
        if product is not None and not product.live and product.reachable_by_link \
                and product.product_id not in catalog.linked_product_ids() \
                and any(i.type == "PRODUCT" and _link_unresolved(i) for i in catalog.menu_items):
            return "menu_link_not_evaluated"     # BSF-3 judges an UNLISTED product only when a menu links it
    if finding.methodology_id == bsf.M_ZERO_PRICE:
        owned = any(v.variant_id == finding.entity_id for p in catalog.products for v in p.variants)
        product_gaps = [g for p in catalog.products for g in gaps.get(p.product_id, ())]
        if not owned and product_gaps:
            return _first_reason(frozenset(product_gaps), bsf.M_ZERO_PRICE)   # it may be among those not read
    return None


def catalog_gap(catalog: StoreCatalog, finding: Finding) -> str | None:
    """Why this catalog cannot show the finding's leak ABSENT (the inconclusive reason), or None."""
    if catalog.refused or not (catalog.products_complete and catalog.collections_complete and catalog.menus_complete):
        return "catalog_incomplete"
    gaps = entity_gaps(catalog)
    own = gaps.get(finding.entity_id)
    if own:
        reason = _first_reason(own, finding.methodology_id)
        if reason is not None:
            return reason
    return _hiding_gap(catalog, finding, gaps)
