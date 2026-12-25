"""Store catalog and navigation, minimised (docs/rr/broken-store-flows.md "Inputs").

The platform-agnostic shape the broken-store-flows agent reads. The Shopify connector fills it
(store_connector/catalog.py); nothing here is Shopify-specific beyond the status and menu-item vocabularies, which
are kept as the platform reports them. No customer data exists in a catalog; titles are display labels only and are
treated as untrusted text by every renderer.

Every list and string is bounded so the detect route's body limit can be computed (request_limits.py).

One rule set for both ways a catalog enters (AEGIS Gremlin ec2abca R2/R3): the connector's translation and the
detect route's body are the same strict model, so neither can hold what the other would refuse or rewrite:
- types are strict, as in the Shopify models: no "no" for a bool, no "1" for an int;
- a numeric id is canonical (no leading zero), so ``shopify-product-1`` and ``shopify-product-01`` cannot both
  name one product; the connector canonicalises Shopify's digits with ``canonical_numeric_id`` before building ids;
- a menu item title is passed through ``printable_label`` (control, bidi and zero-width characters become spaces).

What the read could not check is counted, never silently dropped (R1/R4): ``CATALOG_GAPS`` is the one list of gap
counters; the connector's coverage reason and the client report's "Not checked" line are both built from it, and
``check_counts_classified`` refuses a counts dict with a key that is neither a gap nor a read statistic.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, model_serializer, model_validator

from .limits import HANDLE_PATTERN, Id
from .money import ExactBool, ExactInt, Money

MAX_CATALOG_PRODUCTS = 500
MAX_VARIANTS_PER_PRODUCT = 50
MAX_CATALOG_COLLECTIONS = 250
MAX_CATALOG_MENUS = 50
MAX_CATALOG_MENU_ITEMS = 500
MENU_ITEM_TITLE_MAX_CHARS = 64
MAX_MENU_DEPTH = 3
MAX_PRODUCTS_COUNT = 10**9
HANDLE_MAX_CHARS = 128

MAX_NUMERIC_ID_DIGITS = 20


def canonical_numeric_id(raw: str) -> str | None:
    """Shopify's decimal id digits in canonical form (no leading zero), or None when ``raw`` is not 1-20 ASCII
    digits naming a positive number. ``"0001"`` and ``"1"`` are one id; Shopify ids are never zero."""
    if not (1 <= len(raw) <= MAX_NUMERIC_ID_DIGITS and raw.isascii() and raw.isdigit()):
        return None
    canonical = raw.lstrip("0")
    return canonical or None


def printable_label(raw: Any) -> Any:
    """A display label: every non-printable character (control, bidi override, zero-width, line/paragraph
    separator: ``str.isprintable`` false) becomes a space. The one normaliser for store text titles, used by the
    connector and by the model itself. A non-string is returned unchanged so strict validation refuses it."""
    if not isinstance(raw, str):
        return raw
    return "".join(ch if ch.isprintable() else " " for ch in raw)


Handle = Annotated[str, StringConstraints(min_length=1, max_length=HANDLE_MAX_CHARS, pattern=HANDLE_PATTERN)]
MenuItemTitle = Annotated[str, BeforeValidator(printable_label),
                          StringConstraints(max_length=MENU_ITEM_TITLE_MAX_CHARS)]
ProductStatus = Literal["ACTIVE", "ARCHIVED", "DRAFT", "UNLISTED"]
InventoryPolicy = Literal["CONTINUE", "DENY"]
MenuItemType = Literal["ARTICLE", "BLOG", "CATALOG", "COLLECTION", "COLLECTIONS", "CUSTOMER_ACCOUNT_PAGE",
                       "FRONTPAGE", "HTTP", "METAOBJECT", "PAGE", "PRODUCT", "SEARCH", "SHOP_POLICY"]

# Where a link typed in as an address leads (store_connector/typed_link.py). The address itself is never kept.
LeadsTo = Literal["outside", "own_collection", "own_other", "own_product", "unknown"]

# Canonical numeric ids only: a leading zero is refused (R2), so string equality is numeric equality.
PRODUCT_ID_PATTERN = r"^shopify-product-[1-9][0-9]{0,19}$"
VARIANT_ID_PATTERN = r"^shopify-variant-[1-9][0-9]{0,19}$"
COLLECTION_ID_PATTERN = r"^shopify-collection-[1-9][0-9]{0,19}$"
MENU_ITEM_ID_PATTERN = r"^shopify-menu-item-[1-9][0-9]{0,19}$"
TARGET_ID_PATTERN = r"^shopify-(product|collection)-[1-9][0-9]{0,19}$"
PRODUCT_PREFIX = "shopify-product-"
COLLECTION_PREFIX = "shopify-collection-"


def _id(prefix: str, pattern: str):
    """An Id with its own prefix pattern and its exact longest length (prefix + 20 digits), so the detect route's
    body limit is not sized for 64-character ids that cannot occur."""
    return Annotated[Id, StringConstraints(max_length=len(prefix) + 20, pattern=pattern)]


ProductId = _id("shopify-product-", PRODUCT_ID_PATTERN)
VariantId = _id("shopify-variant-", VARIANT_ID_PATTERN)
CollectionId = _id("shopify-collection-", COLLECTION_ID_PATTERN)
MenuItemId = _id("shopify-menu-item-", MENU_ITEM_ID_PATTERN)
TargetId = _id("shopify-collection-", TARGET_ID_PATTERN)


class _Strict(BaseModel):
    # strict=True like store_connector.shopify_models: a bool is a bool and an int an int, on every way in (R3)
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class CatalogVariant(_Strict):
    """One variant: whether the storefront sells it, at what price, and what happens when it is out of stock."""

    variant_id: VariantId
    available_for_sale: ExactBool
    price_usd: Money
    inventory_policy: InventoryPolicy


class CatalogProduct(_Strict):
    """One product. ``variants_complete`` is false when the product has more variants than were read."""

    product_id: ProductId
    handle: Handle | None = None
    status: ProductStatus
    online_store_published: ExactBool
    variants_complete: ExactBool
    variants: list[CatalogVariant] = Field(max_length=MAX_VARIANTS_PER_PRODUCT)

    @property
    def live(self) -> bool:
        """Browsable on the Online Store: ACTIVE and published there."""
        return self.status == "ACTIVE" and self.online_store_published

    @property
    def reachable_by_link(self) -> bool:
        """A direct link opens it: ACTIVE or UNLISTED, and published to the Online Store."""
        return self.status in ("ACTIVE", "UNLISTED") and self.online_store_published


class CatalogCollection(_Strict):
    collection_id: CollectionId
    handle: Handle | None = None
    products_count: ExactInt = Field(ge=0, le=MAX_PRODUCTS_COUNT)
    products_count_exact: ExactBool


class CatalogMenuItem(_Strict):
    """One navigation link, flattened from its menu (``depth`` 1 is a top-level item)."""

    menu_item_id: MenuItemId
    menu_handle: Handle | None = None
    title: MenuItemTitle
    type: MenuItemType
    depth: ExactInt = Field(ge=1, le=MAX_MENU_DEPTH)
    # shopify-product-<n> / shopify-collection-<n> for PRODUCT / COLLECTION items whose resourceId parsed; else None
    target_id: TargetId | None = None
    # HTTP items only, and never written when there is none: the word, and the handle beside own_product/own_collection
    leads_to: LeadsTo | None = None
    leads_to_handle: Handle | None = None

    @model_serializer(mode="wrap")
    def _omit_unset(self, handler):
        out = handler(self)
        return {k: v for k, v in out.items() if v is not None or k not in ("leads_to", "leads_to_handle")}

    @model_validator(mode="after")
    def _word_fits(self):
        if self.leads_to is not None and self.type != "HTTP":
            raise ValueError("only a typed link leads to a word")
        if (self.leads_to_handle is not None) != (self.leads_to in ("own_product", "own_collection")):
            raise ValueError("a handle belongs to a product or a collection of the shop's own")
        return self

    @property
    def target_kind_mismatch(self) -> bool:
        """A PRODUCT item whose target is not a product, or a COLLECTION item whose target is not a collection.
        The connector never produces one (a wrong-kind resourceId becomes null and is counted unresolved); the
        detect route refuses one (R3), because the checks would otherwise skip the link without a word."""
        if self.target_id is None:
            return False
        if self.type == "PRODUCT":
            return not self.target_id.startswith(PRODUCT_PREFIX)
        if self.type == "COLLECTION":
            return not self.target_id.startswith(COLLECTION_PREFIX)
        return False


OWN_LINK = {"own_product": "PRODUCT", "own_collection": "COLLECTION"}      # leads_to -> the item type it really is


class StoreCatalog(_Strict):
    """What was read of one store's catalog and navigation, and whether each part was read to its end."""

    products_complete: ExactBool
    collections_complete: ExactBool
    menus_complete: ExactBool
    products: list[CatalogProduct] = Field(max_length=MAX_CATALOG_PRODUCTS)
    collections: list[CatalogCollection] = Field(max_length=MAX_CATALOG_COLLECTIONS)
    menu_items: list[CatalogMenuItem] = Field(max_length=MAX_CATALOG_MENU_ITEMS)
    # In the store, with a record that could not be read: nothing is judged about them, and a link to one is no dead
    # link. Never written when there is none.
    products_refused: list[ProductId] = Field(default_factory=list, max_length=MAX_CATALOG_PRODUCTS)
    collections_refused: list[CollectionId] = Field(default_factory=list, max_length=MAX_CATALOG_COLLECTIONS)

    @model_serializer(mode="wrap")
    def _omit_none_refused(self, handler):
        return {k: v for k, v in handler(self).items() if v or k not in ("products_refused", "collections_refused")}

    @property
    def refused(self) -> frozenset[str]:
        return frozenset((*self.products_refused, *self.collections_refused))

    @model_validator(mode="after")
    def _ids_are_unique(self):
        """Two rows under one id would make a link's target ambiguous: refused, never resolved to either."""
        for label, ids in (("product", [*(p.product_id for p in self.products), *self.products_refused]),
                           ("variant", [v.variant_id for p in self.products for v in p.variants]),
                           ("collection", [*(c.collection_id for c in self.collections), *self.collections_refused]),
                           ("menu item", [i.menu_item_id for i in self.menu_items])):
            if len(ids) != len(set(ids)):
                raise ValueError(f"a {label} id appears twice in the catalog")
        return self

    def resolved(self) -> "StoreCatalog":
        """This catalog with every typed address to a product or collection it holds turned into the link it is. An
        address whose handle is not here, or is here twice, stays as it was typed."""
        ids: dict[tuple[str, str], list[str]] = {}
        for kind, handle, target in [*(("PRODUCT", p.handle, p.product_id) for p in self.products),
                                     *(("COLLECTION", c.handle, c.collection_id) for c in self.collections)]:
            if handle is not None:
                ids.setdefault((kind, handle), []).append(target)
        items = []
        for i in self.menu_items:
            kind = OWN_LINK.get(i.leads_to or "")
            hits = ids.get((kind, i.leads_to_handle), []) if kind else []
            items.append(i.model_copy(update={"type": kind, "target_id": hits[0], "leads_to": None,
                                              "leads_to_handle": None}) if len(hits) == 1 else i)
        return self.model_copy(update={"menu_items": items})

    def linked_product_ids(self) -> frozenset[str]:
        """Products a navigation PRODUCT item points at."""
        return frozenset(i.target_id for i in self.menu_items if i.type == "PRODUCT" and i.target_id)

    def shown_to_shoppers(self, product: CatalogProduct, linked: frozenset[str]) -> bool:
        """BSF-3's scope: live, or reachable by link and linked from the store navigation (LA-03)."""
        return product.live or (product.reachable_by_link and product.product_id in linked)

    def unchecked_counts(self) -> dict[str, int]:
        """The gaps visible in the catalog itself (R1, R4): parts a check needs but the read did not give.

        - ``collection_links_without_count``: COLLECTION links to a read collection whose product count is not
          known to be exactly zero or more (Shopify productsCount null, or 0 with precision AT_LEAST): BSF-2 cannot
          say whether the page is empty.
        - ``products_without_variants``: products BSF-3 would judge, every variant read, but none there: nothing
          to judge (Shopify products always have one), so the product is not checked for being unbuyable.
        """
        collections = {c.collection_id: c for c in self.collections}
        no_count = 0
        for item in self.menu_items:
            c = collections.get(item.target_id or "") if item.type == "COLLECTION" else None
            if c is not None and c.products_count == 0 and not c.products_count_exact:
                no_count += 1
        linked = self.linked_product_ids()
        no_variants = sum(1 for p in self.products
                          if self.shown_to_shoppers(p, linked) and p.variants_complete and not p.variants)
        return {"collection_links_without_count": no_count, "products_without_variants": no_variants}


# ---- read statistics and gaps (the one list; R1, round 2) ------------------------------------------------------

# The checks a gap can disable, keyed by methodology id (agents/broken_store_flows.METHODOLOGY_IDS; a test keeps the
# two equal). Each phrase completes "not checked for ...".
CATALOG_CHECKS: dict[str, tuple[str, str]] = {
    "bsf_dead_menu_link": ("BSF-1", "being a dead link"),
    "bsf_empty_collection": ("BSF-2", "being empty"),
    "bsf_unbuyable_product": ("BSF-3", "being unbuyable"),
    "bsf_zero_price_variant": ("BSF-4", "a buyable $0.00 variant"),
}

GapKind = Literal["count", "flag", "reason"]


@dataclass(frozen=True)
class CatalogGap:
    """One gap counter: the kind of value it holds, what was missed (``{n}`` is a count's value), and the checks it
    disables. The client sentence is built from ``skips``, so it cannot name fewer checks than the gap skips."""

    kind: GapKind
    what: str
    skips: tuple[str, ...]

    @property
    def template(self) -> str:
        """The "Not checked" sentence, ``{n}`` still to fill (a count's value)."""
        checks = " or ".join(f"{CATALOG_CHECKS[c][1]} ({CATALOG_CHECKS[c][0]})" for c in self.skips)
        who = "they were" if self.kind == "count" else "some items were"
        return f"{self.what}, so {who} not checked for {checks}"

    def sentence(self, n: int) -> str:
        """The "Not checked" sentence for ``n`` (> 0) of this gap."""
        return self.template.format(n=n)


_LINKS = ("bsf_dead_menu_link", "bsf_empty_collection", "bsf_unbuyable_product")   # a link feeds BSF-3's LA-03 scope
_VARIANTS = ("bsf_unbuyable_product", "bsf_zero_price_variant")

# Counts that describe what was read and limit no check. Rendered in the report's "Catalog read" line.
CATALOG_READ_STATS = frozenset({"products_read", "collections_read", "collections_without_count", "menus_read",
                                "menu_items_read"})

# Every counter that means "some part could not be checked". kind: "count" is an int >= 0 (gap when > 0); "flag" a
# bool or an int >= 0 (gap when true / > 0); "reason" None, the int 0, or a non-blank string naming why a list was
# cut short (gap when a string). Anything else is refused (CatalogCountsError).
CATALOG_GAP_SPECS: dict[str, CatalogGap] = {
    "products_truncated_by": CatalogGap("reason", "the product list was not read to its end",
                                        ("bsf_dead_menu_link", *_VARIANTS)),
    "collections_truncated_by": CatalogGap("reason", "the collection list was not read to its end",
                                           ("bsf_dead_menu_link", "bsf_empty_collection")),
    "menus_truncated_by": CatalogGap("reason", "not every navigation menu was read", _LINKS),
    "menu_items_capped": CatalogGap("flag", "not every navigation link was read", _LINKS),
    "menu_items_bad_id": CatalogGap("count", "{n} navigation links had an id we could not read and were left out",
                                    _LINKS),
    "menu_items_unresolved": CatalogGap("count", "{n} product/collection links name no target we could read",
                                        _LINKS),
    "products_unreadable": CatalogGap("count", "{n} products came with a record we could not read and were left out",
                                      ("bsf_dead_menu_link", *_VARIANTS)),
    "collections_unreadable": CatalogGap(
        "count", "{n} collections came with a record we could not read and were left out",
        ("bsf_dead_menu_link", "bsf_empty_collection")),
    "products_variants_over_cap": CatalogGap("count", "{n} products have more variants than were read", _VARIANTS),
    "collection_links_without_count": CatalogGap(
        "count", "{n} navigation links go to a collection whose product count the store did not report exactly",
        ("bsf_empty_collection",)),
    "products_without_variants": CatalogGap("count", "{n} products shown to shoppers came back with no variants",
                                            _VARIANTS),
}
# The sentence templates, built from the specs (the checks named are exactly each gap's ``skips``).
CATALOG_GAPS: dict[str, str] = {key: gap.template for key, gap in CATALOG_GAP_SPECS.items()}
UNRECOGNISED_GAP = "{n} other read gaps were reported that this version does not recognise; treat them as not checked"


class CatalogCountsError(ValueError):
    """A counts value of the wrong kind (a negative or non-int count, a non-bool flag, a blank reason): the read's
    gaps cannot be stated, so the counts are refused rather than read as "no gap" (fail closed)."""


def is_blank(raw: str) -> bool:
    """Blank: nothing left once whitespace and every non-printable (control, format such as U+200B/U+FEFF, separator)
    character is removed. The one notion of blank, built on ``printable_label``."""
    return printable_label(raw).strip() == ""


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _gap_size(key: str, value: Any) -> int:
    """How many of a gap ``value`` reports (0: none); a value of the wrong kind raises CatalogCountsError. An
    unknown key is held to the loosest kind (any of the shapes below) and is disclosed when non-zero."""
    gap = CATALOG_GAP_SPECS.get(key)
    kinds = (gap.kind,) if gap is not None else ("count", "flag", "reason")
    if _is_count(value) and ("count" in kinds or "flag" in kinds or value == 0):
        return value if "count" in kinds else min(value, 1)
    if isinstance(value, bool) and "flag" in kinds:
        return int(value)
    if "reason" in kinds and value is None:
        return 0
    if "reason" in kinds and isinstance(value, str) and not is_blank(value):
        return 1
    raise CatalogCountsError(f"catalog counts value of the wrong kind for {key!r}")


def catalog_gaps(counts: Mapping[str, Any] | None) -> list[str]:
    """The "Not checked" sentences for a catalog read's counts, in ``CATALOG_GAPS`` order. A key that is neither a
    gap nor a read statistic and is non-zero is disclosed as an unrecognised gap, never ignored. Raises
    CatalogCountsError for a value of the wrong kind, including a read statistic that is not a count."""
    if not counts:
        return []
    bad_stats = [k for k in CATALOG_READ_STATS if k in counts and not _is_count(counts[k])]
    if bad_stats:
        raise CatalogCountsError(f"catalog read statistics that are not counts: {sorted(bad_stats)}")
    out: list[str] = []
    for key, gap in CATALOG_GAP_SPECS.items():
        n = _gap_size(key, counts.get(key, 0))
        if n:
            out.append(gap.sentence(n))
    unknown = sum(1 for k, v in counts.items()
                  if k not in CATALOG_GAPS and k not in CATALOG_READ_STATS and _gap_size(k, v))
    if unknown:
        out.append(UNRECOGNISED_GAP.format(n=unknown))
    return out


def check_counts_classified(counts: Mapping[str, Any]) -> None:
    """Raise when a counts key is neither a read statistic nor a gap (a new counter must be classified, and so
    disclosed, before the connector can emit it), or when a value is of the wrong kind."""
    unknown = sorted(set(counts) - CATALOG_READ_STATS - set(CATALOG_GAP_SPECS))
    if unknown:
        raise RuntimeError(f"catalog counts not classified as gap or read statistic: {unknown}")
    catalog_gaps(counts)
