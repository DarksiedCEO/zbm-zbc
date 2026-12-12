"""Dry-run change plans for broken-store-flow findings (Lane B; docs/rr/wiring-lane-b.md). Pure: no clock, no network,
no randomness, no store writes. The same finding, catalog, snapshot id and choices always give the same plan, byte for
byte, and the same ``plan_id``.

ADR 0020 keeps ZBM's store access read-only, so a plan never executes: ``executes`` is false,
``requires_human_approval`` is true and ``live_enabled`` is false. A person applies an approved plan in the store's own
admin; the re-check (Lane C) confirms it on a later snapshot.

Why every broken-store-flow finding starts as a human decision. docs/rr/broken-store-flows.md lists, for every check,
a false positive that is a deliberate merchant choice (a product kept unpublished, a placeholder collection, a sold-out
product kept visible, a free sample). So no finding kind has one change that is safe to pick for the merchant. Every
plan's step is a ``decision`` with options. An option is **automatable** only when its change is fully determined by
the snapshot (object, field, current value, proposed value) and exactly reversible from it; a ``choices`` entry turns
that decision into a ``change`` step, which makes a NEW plan (new content, new id). Options that need a value nobody
has given (a price, a link target, stock counts) or that cannot be reversed exactly (removing a menu link: a re-created
link gets a new id) are **manual**: listed with what a person must do, never guessed and never approvable here.

Cases (``case``) and their options:

- ``dead_link_unpublished_product`` (BSF-1, product ACTIVE/UNLISTED but not on the Online Store):
  ``publish_product`` (auto), ``remove_link`` (manual), ``repoint_link`` (manual).
- ``dead_link_inactive_product`` (BSF-1, product DRAFT/ARCHIVED): ``set_status_active`` and ``set_status_unlisted``
  (auto; each also publishes when the product is not on the Online Store), ``remove_link``, ``repoint_link`` (manual).
- ``dead_link_missing_product`` / ``dead_link_missing_collection`` (BSF-1, target not in the store):
  ``repoint_link``, ``remove_link`` (manual) and, for a product, ``recreate_product`` (manual).
- ``empty_collection_link`` (BSF-2): ``add_products``, ``remove_link``, ``repoint_link`` (manual).
- ``unbuyable_product`` (BSF-3): ``allow_backorder`` (auto, only when every variant's inventory policy is DENY),
  ``unpublish_product`` (auto, only when no navigation link targets the product: unpublishing a linked product would
  create a BSF-1 dead link), ``restock`` (manual).
- ``zero_price_variant`` (BSF-4): ``set_price`` (manual: no price is ever proposed), ``keep_as_intended`` (manual).

Shopify operation names: ``publishablePublish`` / ``publishableUnpublish`` are taken from Lane D's
``sandbox_store/plan.py`` (checked against shopify.dev 2026-10 on Dec 8 2026). ``productUpdate`` and
``productVariantsBulkUpdate`` are marked ``verified: false`` ("unverified: needs a docs check"): the plan names them as
a hint for the person applying it; nothing here calls them.

Identity and keys:
- ``plan_sha256`` = SHA-256 of the canonical JSON of the plan without ``plan_sha256`` and ``plan_id``;
  ``plan_id`` = ``rrfp1-`` + its first 40 hex digits.
- ``idempotency_key`` (plan) = SHA-256 over client, finding, kind, parent plan, choices and the touched-object
  snapshot's hash, first 32 hex digits. Same key with a different body is refused by the service (PLAN_KEY_CONFLICT).
- ``idempotency_key`` (change step) = SHA-256 over client and the step's exact mutations (object, field, current and
  proposed value), first 32 hex digits: the same store change has the same key whichever plan carries it.
"""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass

from agents import broken_store_flows as bsf
from zbm_schema import Finding
from zbm_schema.catalog import CatalogProduct, StoreCatalog

PLAN_FORMAT = "zbm-rr-fix-plan/v1"
PLAN_ID_PREFIX = "rrfp1-"
API_VERSION = "2026-10"
APPLIES_BY = ("A person, in the store's own Shopify admin. ZBM holds no write access to the store (ADR 0020); this "
              "plan is data and executes nothing.")
_LANE_D = "Lane D sandbox_store/plan.py, checked against shopify.dev (Admin GraphQL 2026-10) on 2026-12-08"
_UNVERIFIED = "unverified: needs a docs check"

# action -> the Admin GraphQL operation a person (or a future reviewed write path) would use, and its provenance
OPERATIONS: dict[str, dict] = {
    "publish_product": {"name": "publishablePublish", "verified": True, "source": _LANE_D},
    "unpublish_product": {"name": "publishableUnpublish", "verified": True, "source": _LANE_D},
    "set_product_status": {"name": "productUpdate", "verified": False, "source": _UNVERIFIED},
    "set_variant_inventory_policy": {"name": "productVariantsBulkUpdate", "verified": False, "source": _UNVERIFIED},
}
REVERSE_ACTION = {"publish_product": "unpublish_product", "unpublish_product": "publish_product",
                  "set_product_status": "set_product_status",
                  "set_variant_inventory_policy": "set_variant_inventory_policy"}


def canonical(obj: object) -> bytes:
    """Canonical JSON bytes: sorted keys, no spaces, ASCII only."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def sha256_hex(data: bytes) -> str:
    """Hex SHA-256 of ``data``."""
    return hashlib.sha256(data).hexdigest()


def finding_sha256(finding: Finding) -> str:
    """The finding's content hash, its ``detected_at`` aside (two detections of one leak are one finding)."""
    return sha256_hex(canonical(finding.model_dump(mode="json", exclude={"detected_at"})))


class PlanInputError(ValueError):
    """The plan cannot be built from these inputs; ``code`` is a fixer reason code (rr_fix.errors)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# ---------------------------------------------------------------------------------------------- changes and options
@dataclass(frozen=True)
class Change:
    """One field change on one store object: exact data, never prose."""

    object_type: str            # "product" or "product_variant"
    object_id: str
    field: str                  # a StoreCatalog field: status / online_store_published / inventory_policy
    current_value: object       # from the snapshot
    proposed_value: object
    action: str                 # an OPERATIONS key
    reason: str

    def as_dict(self) -> dict:
        """The change as plan data, with its operation hint."""
        return {"object_type": self.object_type, "object_id": self.object_id, "field": self.field,
                "current_value": self.current_value, "proposed_value": self.proposed_value, "action": self.action,
                "operation": dict(OPERATIONS[self.action]), "reason": self.reason}


def _auto(option_id: str, label: str, changes: list[Change], risk: str | None) -> dict:
    return {"option_id": option_id, "label": label, "automatable": True, "reversible": True,
            "changes": [c.as_dict() for c in changes], "risk": risk, "needs_input": [], "manual_steps": None}


def _manual(option_id: str, label: str, steps: str, needs_input: list[str], why: str) -> dict:
    return {"option_id": option_id, "label": label, "automatable": False, "reversible": False, "changes": [],
            "risk": None, "needs_input": needs_input, "manual_steps": steps, "why_not_automatable": why}


_WHY_INPUT = "needs a value only the merchant can give; ZBM never guesses it"
_WHY_IRREVERSIBLE = "not exactly reversible: a re-created navigation link gets a new id"


def _remove_link(item_id: str) -> dict:
    return _manual("remove_link", "Remove the navigation link",
                   f"In the store admin's navigation, delete menu item {item_id}.", [], _WHY_IRREVERSIBLE)


def _repoint_link(item_id: str) -> dict:
    return _manual("repoint_link", "Point the navigation link at another product or collection",
                   f"In the store admin's navigation, edit menu item {item_id} to link to a live product or a "
                   "collection with products.", ["the new link target"], _WHY_INPUT)


def _publish(p: CatalogProduct, why: str) -> Change:
    return Change("product", p.product_id, "online_store_published", p.online_store_published, True,
                  "publish_product", why)


def _status(p: CatalogProduct, status: str, why: str) -> Change:
    return Change("product", p.product_id, "status", p.status, status, "set_product_status", why)


# ---------------------------------------------------------------------------------------------- the cases
@dataclass(frozen=True)
class _Case:
    case: str
    question: str
    options: list[dict]
    objects: list[dict]         # pre-change snapshot of every object the finding or any option touches


def _obj(object_type: str, object_id: str, state: dict) -> dict:
    return {"object_type": object_type, "object_id": object_id, "state": state}


def _product_obj(p: CatalogProduct) -> dict:
    return _obj("product", p.product_id, p.model_dump(mode="json"))


def _menu_case(catalog: StoreCatalog, item_id: str, methodology_id: str) -> _Case:
    item = next((i for i in catalog.menu_items if i.menu_item_id == item_id), None)
    if item is None or item.target_id is None:
        raise PlanInputError("FINDING_NOT_IN_SNAPSHOT")
    objects = [_obj("menu_item", item.menu_item_id, item.model_dump(mode="json"))]
    target = item.target_id
    q = f"Menu item {item_id} sends shoppers to a page that cannot sell. What should change?"
    if methodology_id == bsf.M_EMPTY_COLLECTION:
        coll = next((c for c in catalog.collections if c.collection_id == target), None)
        if coll is None:
            raise PlanInputError("FINDING_NOT_IN_SNAPSHOT")
        objects.append(_obj("collection", coll.collection_id, coll.model_dump(mode="json")))
        add = _manual("add_products", "Add products to the collection",
                      f"In the store admin, add live products to collection {target}.",
                      ["which products belong in the collection"], _WHY_INPUT)
        return _Case("empty_collection_link", q, [add, _remove_link(item_id), _repoint_link(item_id)], objects)
    if target.startswith("shopify-collection-"):
        return _Case("dead_link_missing_collection", q, [_repoint_link(item_id), _remove_link(item_id)], objects)
    product = next((p for p in catalog.products if p.product_id == target), None)
    if product is None:
        recreate = _manual("recreate_product", "Re-create the product",
                           f"In the store admin, create the product again and re-link menu item {item_id} to it "
                           "(a new product gets a new id).", ["the product's details"], _WHY_INPUT)
        return _Case("dead_link_missing_product", q,
                     [_repoint_link(item_id), _remove_link(item_id), recreate], objects)
    objects.append(_product_obj(product))
    why = f"menu item {item_id} links to this product"
    if product.status in ("ACTIVE", "UNLISTED"):
        publish = _auto("publish_product", "Publish the product to the Online Store", [_publish(product, why)],
                        "the product becomes visible on the Online Store; if it was hidden on purpose, remove the "
                        "link instead")
        return _Case("dead_link_unpublished_product", q,
                     [publish, _remove_link(item_id), _repoint_link(item_id)], objects)
    options = []
    for status, label in (("ACTIVE", "Make the product active"), ("UNLISTED", "Make the product unlisted")):
        changes = [_status(product, status, why)]
        if not product.online_store_published:
            changes.append(_publish(product, why))
        options.append(_auto(f"set_status_{status.lower()}", label, changes,
                             f"a {product.status} product becomes {status} and reachable from the link"))
    return _Case("dead_link_inactive_product", q, options + [_remove_link(item_id), _repoint_link(item_id)], objects)


def _unbuyable_case(catalog: StoreCatalog, product_id: str) -> _Case:
    p = next((x for x in catalog.products if x.product_id == product_id), None)
    if p is None:
        raise PlanInputError("FINDING_NOT_IN_SNAPSHOT")
    options = []
    if p.variants and all(v.inventory_policy == "DENY" for v in p.variants):
        changes = [Change("product_variant", v.variant_id, "inventory_policy", "DENY", "CONTINUE",
                          "set_variant_inventory_policy", "every variant is sold out with continue-selling off")
                   for v in p.variants]
        options.append(_auto("allow_backorder", "Keep selling when out of stock (continue selling)", changes,
                             "orders can be taken for stock the store does not have; assumes availableForSale turns "
                             "true once the policy is CONTINUE (Shopify computes it; not verified on a store)"))
    # the links decide whether unpublishing is offered, so they are part of the snapshot (and of the plan's key)
    links = [i for i in catalog.menu_items if i.type == "PRODUCT" and i.target_id == product_id]
    if not links:
        options.append(_auto("unpublish_product", "Take the product off the Online Store until it can be sold",
                             [Change("product", p.product_id, "online_store_published", p.online_store_published,
                                     False, "unpublish_product", "the product page is live but nothing can be "
                                     "added to a cart")],
                             "the page leaves the Online Store, its collections and search until re-published"))
    options.append(_manual("restock", "Restock the product", f"In the store admin, receive stock for {product_id}.",
                           ["stock quantities per variant and location"], _WHY_INPUT))
    q = f"Product {product_id} is shown to shoppers but cannot be added to a cart. What should change?"
    objects = [_product_obj(p)] + [_obj("menu_item", i.menu_item_id, i.model_dump(mode="json")) for i in links]
    return _Case("unbuyable_product", q, options, objects)


def _zero_price_case(catalog: StoreCatalog, variant_id: str) -> _Case:
    p = next((x for x in catalog.products if any(v.variant_id == variant_id for v in x.variants)), None)
    if p is None:
        raise PlanInputError("FINDING_NOT_IN_SNAPSHOT")
    options = [_manual("set_price", "Set the variant's price", f"In the store admin, set a price on {variant_id}.",
                       ["the price"], _WHY_INPUT),
               _manual("keep_as_intended", "Keep it free on purpose (a sample or gift)",
                       "No store change. Tell ZBM the free price is intended so it is not reported again.", [],
                       "a business decision, not a store change")]
    q = f"Variant {variant_id} sells for $0.00. What should change?"
    return _Case("zero_price_variant", q, options, [_product_obj(p)])


def _case_for(finding: Finding, catalog: StoreCatalog) -> _Case:
    mid = finding.methodology_id
    if mid in (bsf.M_DEAD_LINK, bsf.M_EMPTY_COLLECTION):
        return _menu_case(catalog, finding.entity_id, mid)
    if mid == bsf.M_UNBUYABLE:
        return _unbuyable_case(catalog, finding.entity_id)
    if mid == bsf.M_ZERO_PRICE:
        return _zero_price_case(catalog, finding.entity_id)
    raise PlanInputError("FINDING_NOT_IN_SNAPSHOT")


# ---------------------------------------------------------------------------------------------- steps and keys
def step_key(client_id: str, changes: list[dict]) -> str:
    """The idempotency key of one change step: the client and its exact mutations (reason text aside)."""
    mutations = [[c["object_type"], c["object_id"], c["field"], c["current_value"], c["proposed_value"]]
                 for c in changes]
    return sha256_hex(canonical({"v": 1, "client_id": client_id, "mutations": mutations}))[:32]


def _change_step(client_id: str, step_id: str, option: dict) -> dict:
    return {"step_id": step_id, "kind": "change", "chosen_option": option["option_id"], "label": option["label"],
            "changes": option["changes"], "risk": option["risk"],
            "idempotency_key": step_key(client_id, option["changes"])}


def _steps(client_id: str, case: _Case, choices: dict[str, str]) -> list[dict]:
    decision = {"step_id": "s1", "kind": "decision", "question": case.question, "options": case.options}
    unknown = set(choices) - {"s1"}
    if unknown:
        raise PlanInputError("CHOICE_UNKNOWN_STEP")
    if "s1" not in choices:
        return [decision]
    option = next((o for o in case.options if o["option_id"] == choices["s1"]), None)
    if option is None:
        raise PlanInputError("CHOICE_UNKNOWN_OPTION")
    if not option["automatable"]:
        raise PlanInputError("CHOICE_NOT_AUTOMATABLE")
    return [_change_step(client_id, "s1", option)]


def _plan_key(client_id: str, finding_id: str, kind: str, parent: str | None, choices: dict,
              snapshot_sha: str) -> str:
    return sha256_hex(canonical({"v": 1, "client_id": client_id, "finding_id": finding_id, "kind": kind,
                                 "parent_plan_id": parent, "choices": choices, "snapshot": snapshot_sha}))[:32]


def seal(body: dict) -> dict:
    """The plan with its ``plan_sha256`` and ``plan_id`` (computed over everything else)."""
    unsealed = {k: v for k, v in body.items() if k not in ("plan_sha256", "plan_id")}
    digest = sha256_hex(canonical(unsealed))
    return {**unsealed, "plan_sha256": digest, "plan_id": PLAN_ID_PREFIX + digest[:40]}


def is_sealed(plan: dict) -> bool:
    """True when the plan still hashes to its own ``plan_sha256`` and ``plan_id``."""
    try:
        return seal(plan) == plan
    except (TypeError, ValueError):
        return False


def change_steps(plan: dict) -> list[dict]:
    """The plan's change steps, in order."""
    return [s for s in plan["steps"] if s["kind"] == "change"]


def approvable(plan: dict) -> bool:
    """A plan can be approved only when it has at least one change step and no open decision."""
    return bool(plan["steps"]) and all(s["kind"] == "change" for s in plan["steps"])


def _snapshot(objects: list[dict]) -> dict:
    return {"objects": objects, "sha256": sha256_hex(canonical(objects))}


def build_fix_plan(finding: Finding, catalog: StoreCatalog, choices: dict[str, str]) -> dict:
    """The fix plan for one broken-store-flow finding the detector reproduced on ``catalog``. Pure.

    The snapshot id the catalog came from is NOT part of the plan (every sync has a new id even when the store did
    not change, and the plan must not change with it); the service records it next to the plan and on the ledger.

    The caller (the service) has already checked that ``detect`` on ``catalog`` yields ``finding``; this function
    still refuses a finding from another detector or whose entity is not in the catalog (FINDING_NOT_IN_SNAPSHOT)."""
    if finding.agent_id != bsf.AGENT_ID:
        raise PlanInputError("FINDING_NOT_IN_SNAPSHOT")
    case = _case_for(finding, catalog)
    choices = dict(sorted(choices.items()))
    snap = _snapshot(case.objects)
    steps = _steps(finding.client_id, case, choices)
    body = {
        "format": PLAN_FORMAT, "kind": "fix", "client_id": finding.client_id, "finding_id": finding.finding_id,
        "agent_id": finding.agent_id, "methodology_id": finding.methodology_id, "case": case.case,
        "finding_sha256": finding_sha256(finding), "parent_plan_id": None,
        "api_version": API_VERSION, "executes": False, "requires_human_approval": True, "live_enabled": False,
        "applies_by": APPLIES_BY, "choices": choices, "snapshot": snap, "steps": steps,
        "idempotency_key": _plan_key(finding.client_id, finding.finding_id, "fix", None, choices, snap["sha256"]),
    }
    body["approvable"] = approvable(body)
    return seal(body)


# ---------------------------------------------------------------------------------------------- undo
def _reverse(change: dict) -> dict:
    action = REVERSE_ACTION[change["action"]]
    return {"object_type": change["object_type"], "object_id": change["object_id"], "field": change["field"],
            "current_value": change["proposed_value"], "proposed_value": change["current_value"], "action": action,
            "operation": dict(OPERATIONS[action]), "reason": "undo: restore the value recorded before the fix"}


def _apply_to_objects(objects: list[dict], changes: list[dict]) -> list[dict]:
    """The snapshot objects after ``changes`` (the forward plan's post-change state)."""
    out = copy.deepcopy(objects)
    by_id = {(o["object_type"], o["object_id"]): o for o in out}
    variant_owner = {v["variant_id"]: o for o in out if o["object_type"] == "product"
                     for v in o["state"]["variants"]}
    for c in changes:
        if c["object_type"] == "product_variant":
            owner = variant_owner[c["object_id"]]
            variant = next(v for v in owner["state"]["variants"] if v["variant_id"] == c["object_id"])
            variant[c["field"]] = c["proposed_value"]
        else:
            by_id[(c["object_type"], c["object_id"])]["state"][c["field"]] = c["proposed_value"]
    return out


def build_undo_plan(forward: dict) -> dict:
    """The exact reverse of an applied forward plan: every change reversed, newest first, from the values its
    snapshot recorded. Its own snapshot is the forward plan's post-change state. Inert and approval-gated like any
    plan."""
    if forward["kind"] != "fix" or not approvable(forward):
        raise ValueError("only an approvable fix plan has an undo")
    steps = []
    for n, step in enumerate(reversed(change_steps(forward)), 1):
        changes = [_reverse(c) for c in reversed(step["changes"])]
        steps.append({"step_id": f"s{n}", "kind": "change", "chosen_option": "undo",
                      "label": f"Undo: {step['label']}", "changes": changes, "risk": None,
                      "idempotency_key": step_key(forward["client_id"], changes)})
    all_changes = [c for s in change_steps(forward) for c in s["changes"]]
    snap = _snapshot(_apply_to_objects(forward["snapshot"]["objects"], all_changes))
    body = {
        "format": PLAN_FORMAT, "kind": "undo", "client_id": forward["client_id"],
        "finding_id": forward["finding_id"], "agent_id": forward["agent_id"],
        "methodology_id": forward["methodology_id"], "case": forward["case"],
        "finding_sha256": forward["finding_sha256"], "parent_plan_id": forward["plan_id"],
        "api_version": API_VERSION, "executes": False,
        "requires_human_approval": True, "live_enabled": False, "applies_by": APPLIES_BY, "choices": {},
        "snapshot": snap, "steps": steps,
        "idempotency_key": _plan_key(forward["client_id"], forward["finding_id"], "undo", forward["plan_id"], {},
                                     snap["sha256"]),
    }
    body["approvable"] = approvable(body)
    return seal(body)


# ---------------------------------------------------------------------------------------------- staleness
def current_value(catalog: StoreCatalog, change: dict) -> object:
    """The catalog's current value of a change's field, or a sentinel string when the object is not there."""
    if change["object_type"] == "product_variant":
        for p in catalog.products:
            for v in p.variants:
                if v.variant_id == change["object_id"]:
                    return v.model_dump(mode="json")[change["field"]]
        return "<missing>"
    for p in catalog.products:
        if p.product_id == change["object_id"]:
            return p.model_dump(mode="json")[change["field"]]
    return "<missing>"


def stale_changes(plan: dict, catalog: StoreCatalog) -> list[str]:
    """Object ids whose current value of a changed field is not the plan's recorded ``current_value``."""
    return [c["object_id"] for s in change_steps(plan) for c in s["changes"]
            if current_value(catalog, c) != c["current_value"]]


def changes_not_in_place(plan: dict, catalog: StoreCatalog) -> list[str]:
    """Object ids whose current value of a changed field is not the plan's ``proposed_value`` (empty: every change
    of the plan is already in the store)."""
    return [c["object_id"] for s in change_steps(plan) for c in s["changes"]
            if current_value(catalog, c) != c["proposed_value"]]


def finding_entity(plan: dict) -> str:
    """The store object id of the plan's finding: the first snapshot object (the menu item of a link case, the
    product of an unbuyable or zero-price case: ``_menu_case``, ``_unbuyable_case``, ``_zero_price_case``)."""
    return plan["snapshot"]["objects"][0]["object_id"]


def with_change_values(catalog: StoreCatalog, plan: dict, which: str) -> StoreCatalog:
    """The catalog with every field the plan changes set to each change's ``which`` value (``"proposed_value"``: the
    store after the plan; ``"current_value"``: before it). Objects the catalog does not hold are left out (the
    staleness checks refuse those plans). Pure: the catalog is not modified."""
    if which not in ("proposed_value", "current_value"):
        raise ValueError("which must be proposed_value or current_value")
    data = catalog.model_dump(mode="json")
    products = {p["product_id"]: p for p in data["products"]}
    variants = {v["variant_id"]: v for p in data["products"] for v in p["variants"]}
    for c in (c for s in change_steps(plan) for c in s["changes"]):
        target = (variants if c["object_type"] == "product_variant" else products).get(c["object_id"])
        if target is not None:
            target[c["field"]] = c[which]
    return StoreCatalog.model_validate_json(canonical(data))


RECHECK_MAX_PLAN_STEPS = 32        # Lane C's FixRecord.plan_steps bound (rr_recheck.MAX_PLAN_STEPS)
RECHECK_MAX_PLAN_STEP_CHARS = 500  # Lane C's bound per line (rr_recheck.MAX_PLAN_STEP_CHARS)
# Both are checked equal to Lane C's own constants, and every answer against Lane C's FixRecord, on the Lane H merge
# (tests/test_rr_fix_recheck_seam.py; contract docs/rr/contracts/b-to-c-fixrecord.md).


def human_steps(plan: dict) -> list[str]:
    """Lines for Lane C's ``FixRecord.plan_steps`` (each at most ``RECHECK_MAX_PLAN_STEP_CHARS``, at most
    ``RECHECK_MAX_PLAN_STEPS``): one line per product change, and ONE line per product for its variants' changes
    (same field, values and operation), with the variant count. So the line count is bounded by the plan's shape
    (at most two per change step), never by a product's variant count (AEGIS Inquisitor r3, Lane H seam B->C: an
    ``allow_backorder`` plan for a 33+ variant product could never be re-checked). The exact variants stay in the
    plan, and each line carries its step's idempotency key, which hashes every mutation. At the schema's longest ids
    a line is under 300 characters; the cut at the bound is a last guard that never fires (tested)."""
    owner = {v["variant_id"]: o["object_id"] for o in plan["snapshot"]["objects"] if o["object_type"] == "product"
             for v in o["state"]["variants"]}
    out: list[str] = []
    for s in change_steps(plan):
        variants: dict[tuple[str, str, str], list] = {}     # (product, values, operation) -> [line index, count]
        for c in s["changes"]:
            op = c["operation"]
            how = op["name"] + ("" if op["verified"] else ", operation name unverified")
            values = f"{c['field']} {json.dumps(c['current_value'])} -> {json.dumps(c['proposed_value'])}"
            head = f"{s['step_id']} {s['idempotency_key']}:"
            if c["object_type"] != "product_variant":
                out.append(f"{head} {c['object_type']} {c['object_id']} {values} ({how})"[:RECHECK_MAX_PLAN_STEP_CHARS])
                continue
            group = (owner.get(c["object_id"], "<unknown product>"), values, how)
            if group not in variants:
                variants[group] = [len(out), 0]
                out.append("")
            variants[group][1] += 1
            at, count = variants[group]
            out[at] = (f"{head} product_variant x{count} of product {group[0]} {values} ({how})"
                       [:RECHECK_MAX_PLAN_STEP_CHARS])
    return out
