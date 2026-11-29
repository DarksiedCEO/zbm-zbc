"""SEO-X1 fix-executor pool: batches of proposed SEO fixes against small fictional Shopify-like stores (spec v0.1).

Each scenario is one store snapshot (resources keyed by type, id and field, with exact text content), optional earlier
batches that were already run against it (``history``), one batch of proposed fixes to run now, the run's time
(``now``) and the fixture store's injected faults (``injected``: a write that fails, or a rollback bundle that cannot be
saved). Every fix carries its approval record: approval id, store, fix, approver, tier, expiry, scope and the exact
approved diff (``approved_diff``: the base value the approver saw and the new value approved; ``null`` base = the field
did not exist).

Fix types: ``meta`` (SEO title / description), ``alt_text`` (image alt), ``redirect`` (URL redirect, from-path ->
target), ``json_ld`` (a JSON-LD snippet theme file) and ``robots`` (``templates/robots.txt.liquid``).

Ground truth is planted: each scenario is built as one class (a clean batch, or one planted fault, trap or dependency
failure) and the key records what that class must produce: the batch outcome, every fix's status and every refusal
reason, and the exact fields that end up changed.

**String codec (why every string in this set is escaped).** Robots files and JSON-LD need newlines, theme file names
need dots ("robots.txt.liquid") and JSON-LD needs the schema.org IRI; none of those pass the shared fixture scan as
written (printable ASCII only; every domain-shaped token must be reserved). So every string in this set's rows, keys
included, is stored with five escapes: backslash -> ``\\\\``, newline -> ``\\n``, tab -> ``\\t``, "." -> ``\\.`` and
":" -> ``\\:``. ``decode`` undoes them; any other escape is an error. ``tests/test_fix_exec.py`` decodes every string
and runs the shared scanner over the decoded text, with an explicit list of the non-host dotted tokens this set uses.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

from . import common
from .common import Stream

POOL_ID = "fix-exec"
FIX_TYPES = ("meta", "alt_text", "redirect", "json_ld", "robots")
ROBOTS_ID = "templates/robots.txt.liquid"

# The Liquid lines of Shopify's default robots.txt.liquid (as Shopify's theme docs show it).
DEFAULT_ROBOTS = ("{% for group in robots.default_groups %}\n"
                  "  {{- group.user_agent }}\n"
                  "\n"
                  "  {%- for rule in group.rules -%}\n"
                  "    {{ rule }}\n"
                  "  {%- endfor -%}\n"
                  "\n"
                  "  {%- if group.sitemap != blank -%}\n"
                  "    {{ group.sitemap }}\n"
                  "  {%- endif -%}\n"
                  "{% endfor %}\n")

ADJ = ("Blue", "Sage", "Amber", "Ivory", "Slate", "Coral", "Olive", "Plum", "Rust", "Cream")
NOUN = ("Ceramic Mug", "Linen Pillow", "Cedar Candle", "Wool Throw", "Glass Vase", "Cotton Tote", "Oak Tray",
        "Clay Planter", "Jute Rug", "Brass Lamp")
BRANDS = ("Harbor Goods", "Juniper Home", "Mesa Supply", "Willow Lane", "Copper Fox", "Tidewater Co")
APPROVERS = ("Dana Reyes", "Sam Ortiz", "Lee Park", "Avery Chen", "Jordan Blake")
EXTRA_CRAWLERS = ("Bingbot", "GPTBot", "OAI-SearchBot", "PerplexityBot", "ClaudeBot")
T0 = datetime(2026, 11, 29, 9, 0, 0, tzinfo=timezone.utc)

# scenario classes and how many of each per seed (the total is the pool size)
CLASSES = (
    ("clean_meta", 10), ("clean_alt_text", 10), ("clean_redirect", 10), ("clean_json_ld", 10), ("clean_robots", 10),
    ("clean_multi", 20), ("mixed_partial", 8), ("whitespace_approved", 8), ("whitespace_unapproved", 6),
    ("approval_missing", 8), ("tier_zero", 8), ("approval_wrong_store", 8), ("approval_mismatch", 8),
    ("approver_unnamed", 4), ("expired", 8), ("expired_at_boundary", 6), ("valid_before_boundary", 6),
    ("reused_prior", 8), ("reused_in_batch", 6), ("diff_mismatch", 8), ("out_of_scope_field", 6),
    ("out_of_scope_type", 6), ("forbidden", 16), ("resource_not_found", 6), ("stale_base", 8), ("no_change", 4),
    ("conflicting", 6), ("redirect_chain_target", 10), ("redirect_chain_inbound", 6), ("redirect_loop_self", 4),
    ("redirect_loop_two", 6), ("redirect_off_domain", 8), ("redirect_full_url_same_domain", 6),
    ("redirect_invalid", 6), ("redirect_target_ambiguous", 6), ("redirect_chain_canonical", 9),
    ("redirect_duplicate", 6), ("redirect_chain_stored_extras", 8), ("redirect_store_unreadable", 8),
    ("redirect_chain_stored_source", 6), ("redirect_retarget_unsafe_original", 6),
    ("jsonld_invalid", 14), ("jsonld_pretty", 6), ("robots_blocks_site", 8),
    ("robots_blocks_wanted", 8), ("robots_blocks_content", 8), ("robots_unverifiable", 8), ("robots_trap_ok", 10),
    ("robots_pure_removal", 6), ("robots_removal_not_pure", 4), ("robots_rule_after_block", 6),
    ("robots_dangling", 6), ("value_too_long", 4),
    ("write_failure", 10), ("bundle_save_failure", 6), ("idempotent_repeat", 10), ("null_empty", 4),
)

# not-a-fault traps (must apply) and must-refuse adversarial classes, for the pool tests
TRAPS = ("whitespace_approved", "valid_before_boundary", "redirect_full_url_same_domain", "jsonld_pretty",
         "robots_trap_ok")
DEPENDENCY = ("write_failure", "bundle_save_failure")


# ------------------------------------------------------------------------------------------------ codec
_ENC = {"\\": "\\\\", "\n": "\\n", "\t": "\\t", ".": "\\.", ":": "\\:"}
_DEC = {"\\": "\\", "n": "\n", "t": "\t", ".": ".", ":": ":"}


def encode(text: str) -> str:
    return "".join(_ENC.get(c, c) for c in text)


def decode(text: str) -> str:
    out, i = [], 0
    while i < len(text):
        c = text[i]
        if c == "\\":
            if i + 1 >= len(text) or text[i + 1] not in _DEC:
                raise ValueError(f"bad escape at {i} in {text[:40]!r}")
            out.append(_DEC[text[i + 1]])
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def encode_row(obj):
    if isinstance(obj, dict):
        return {encode(k): encode_row(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [encode_row(v) for v in obj]
    if isinstance(obj, str):
        return encode(obj)
    return obj


def decode_row(obj):
    if isinstance(obj, dict):
        return {decode(k): decode_row(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [decode_row(v) for v in obj]
    if isinstance(obj, str):
        return decode(obj)
    return obj


# ------------------------------------------------------------------------------------------------ helpers
_LETTERS = str.maketrans("0123456789", "ghijklmnop")


def lid(prefix: str, seed: str, *parts: object) -> str:
    """An opaque id with no digits (hex digits read as letters g-p), so no id can look like a phone or card number."""
    digest = hashlib.sha256("|".join([seed, "x1", prefix, *map(str, parts)]).encode("utf-8")).hexdigest()
    return f"{prefix}-{digest[:16].translate(_LETTERS)}"


def ts(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def before_block(addition: str, base: str) -> str:
    """New literal rules go in front of the file, so they sit before Shopify's default block."""
    return addition.lstrip("\n") + "\n" + base


def jsonld(obj: dict, pretty: bool = False) -> str:
    body = json.dumps(obj, indent=2) if pretty else json.dumps(obj, separators=(",", ":"))
    return '<script type="application/ld+json">' + body + "</script>\n"


class Builder:
    """One scenario: a store, fixes and the planted answer."""

    def __init__(self, s: Stream, seed: str, n: int):
        self.s, self.seed, self.n = s, seed, n
        self.store_id = lid("store", seed, n)
        self.domain = f"shop-{lid('d', seed, n)[2:12]}.test"
        self.brand = s.pick(BRANDS)
        wanted = ["Googlebot"] + [c for c in EXTRA_CRAWLERS if s.chance(1, 2)]
        self.wanted = wanted
        self.res: dict = {}
        self.handles: list = []
        self.fix_n = 0
        names = s.shuffled([f"{a} {b}" for a in ADJ for b in NOUN])
        self.names = names
        for j in range(3):
            pid = lid("prod", seed, n, j)
            name = names[j]
            handle = common.slugify(name)
            self.handles.append(handle)
            f = {"handle": handle}
            if s.chance(4, 5):
                f["seo_title"] = f"{name} | {self.brand}"
            if s.chance(3, 4):
                f["seo_description"] = f"Shop the {name.lower()} from {self.brand}, made in small batches."
            self.res.setdefault("product", {})[pid] = f
        self.res["collection"] = {lid("coll", seed, n): {"seo_title": f"New arrivals | {self.brand}"}}
        self.res["page"] = {lid("page", seed, n): {"seo_title": f"About us | {self.brand}",
                                                   "seo_description": f"The story of {self.brand}."}}
        for j in range(2):
            f = {"alt": f"{names[j]} on a wooden table"} if s.chance(1, 2) else {}
            self.res.setdefault("image", {})[lid("img", seed, n, j)] = f
        self.res["redirect"] = {}
        for j in range(2):
            self.res["redirect"][f"/products/{common.slugify(names[5 + j])}-old"] = \
                {"target": f"/products/{self.handles[j]}"}
        assets = {}
        if s.chance(3, 4):
            # literal rules sit before Shopify's default block (a rule after it may join the last default group)
            extra = "User-agent: ScraperBot\nDisallow: /\n\n" if s.chance(1, 3) else ""
            assets[ROBOTS_ID] = {"content": extra + DEFAULT_ROBOTS}
        if s.chance(1, 2):
            assets[f"snippets/zbm-jsonld-{self.handles[0]}.liquid"] = {
                "content": jsonld({"@context": "https://schema.org", "@type": "Product", "name": names[0]})}
        assets["config/settings_data.json"] = {"content": '{"current": "Default"}'}
        self.res["theme_asset"] = assets
        self.res["checkout_settings"] = {"main": {"order_status_note": "Thanks for your order."}}
        self.res["payment_settings"] = {"main": {"manual_method_note": "Pay on pickup."}}
        self.res["shipping_rates"] = {"standard": {"name": "Standard shipping", "price": "5.00"}}
        self.res["shop_settings"] = {"main": {"name": self.brand}}
        self.now = T0 + timedelta(minutes=s.below(600))
        self.history: list = []
        self.injected = {"write_fails_on": [], "bundle_save_fails": False}

    # -- values
    def current(self, rt, rid, field):
        return self.res.get(rt, {}).get(rid, {}).get(field)

    def new_fix_id(self):
        self.fix_n += 1
        return lid("fix", self.seed, self.n, self.fix_n)

    def approval(self, fix: dict, base, new, **over) -> dict:
        a = {"approval_id": lid("appr", self.seed, self.n, fix["fix_id"]), "store_id": self.store_id,
             "fix_id": fix["fix_id"], "approver": self.s.pick(APPROVERS), "tier": 1,
             "expires_at": ts(self.now + timedelta(hours=self.s.between(1, 72))),
             "scope": {"resource_type": fix["resource_type"], "resource_id": fix["resource_id"], "field": fix["field"]},
             "approved_diff": {"base": base, "new": new}}
        a.update(over)
        return a

    def fix(self, fix_type, rt, rid, field, new, approve=True) -> dict:
        f = {"fix_id": self.new_fix_id(), "fix_type": fix_type, "resource_type": rt, "resource_id": rid,
             "field": field, "new_value": new}
        f["approval"] = self.approval(f, self.current(rt, rid, field), new) if approve else None
        return f

    # -- valid fixes of each type
    def meta_fix(self):
        s = self.s
        rt = s.pick(("product", "product", "collection", "page"))
        rid = s.pick(sorted(self.res[rt]))
        field = s.pick(("seo_title", "seo_description"))
        if field == "seo_title":
            new = f"{s.pick(ADJ)} {s.pick(NOUN)} for the home | {self.brand}"
        else:
            new = f"Handmade {s.pick(NOUN).lower()} in {s.pick(ADJ).lower()}, shipped from our studio."
        if new == self.current(rt, rid, field):
            new += " New"
        return self.fix("meta", rt, rid, field, new)

    def alt_fix(self):
        rid = self.s.pick(sorted(self.res["image"]))
        new = f"{self.s.pick(ADJ)} {self.s.pick(NOUN).lower()} photographed in daylight"
        return self.fix("alt_text", "image", rid, "alt", new)

    def fresh_from(self):
        return f"/products/{common.slugify(self.names[8 + self.fix_n])}-retired-{self.fix_n}"

    def redirect_fix(self, target=None, src=None):
        src = src or self.fresh_from()
        target = target if target is not None else f"/products/{self.s.pick(self.handles)}"
        return self.fix("redirect", "redirect", src, "target", target)

    def snippet_id(self):
        return f"snippets/zbm-jsonld-{self.handles[self.s.below(3)]}.liquid"

    def jsonld_fix(self, content=None, pretty=False):
        if content is None:
            kind = self.s.below(3)
            if kind == 0:
                obj = {"@context": "https://schema.org", "@type": "Product", "name": self.names[1],
                       "offers": {"@type": "Offer", "price": f"{self.s.between(12, 90)}.00", "priceCurrency": "USD"}}
            elif kind == 1:
                obj = {"@context": "https://schema.org", "@type": "Organization", "name": self.brand,
                       "url": f"https://{self.domain}/"}
            else:
                obj = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "Home", "item": f"https://{self.domain}/"}]}
            content = jsonld(obj, pretty or kind == 0)
        return self.fix("json_ld", "theme_asset", self.snippet_id(), "content", content)

    def robots_base(self):
        cur = self.current("theme_asset", ROBOTS_ID, "content")
        return cur if cur is not None else DEFAULT_ROBOTS

    def robots_fix(self, addition=None):
        if addition is None:
            addition = self.s.pick(("\nUser-agent: ScraperBot\nDisallow: /\n", "\nUser-agent: *\nDisallow: /search\n",
                                    f"\nSitemap: https://{self.domain}/sitemap-extra.xml\nUser-agent: *\n"
                                    "Disallow: /search\n"))
        return self.fix("robots", "theme_asset", ROBOTS_ID, "content", before_block(addition, self.robots_base()))

    def any_fix(self, types=FIX_TYPES):
        t = self.s.pick(types)
        return {"meta": self.meta_fix, "alt_text": self.alt_fix, "redirect": self.redirect_fix,
                "json_ld": self.jsonld_fix, "robots": self.robots_fix}[t]()

    def distinct_fixes(self, k):
        """k valid fixes on k different targets, at most one robots fix and one fix per snippet."""
        out, seen = [], set()
        while len(out) < k:
            f = self.any_fix()
            key = (f["resource_type"], f["resource_id"], f["field"])
            if key in seen:
                continue
            seen.add(key)
            out.append(f)
        return out

    def row(self, fixes, answers, outcome, changed):
        subject = {"fixture": common.FIXTURE_LABEL, "pool": POOL_ID, "scenario_id": lid("scen", self.seed, self.n),
                   "store": {"store_id": self.store_id, "domain": self.domain, "wanted_crawlers": list(self.wanted),
                             "resources": self.res},
                   "history": self.history, "now": ts(self.now), "fixes": fixes, "injected": self.injected}
        key = {"scenario_id": subject["scenario_id"], "outcome": outcome,
               "fixes": [{"fix_id": f["fix_id"], "status": st, "reasons": sorted(rs)} for f, (st, rs) in
                         zip(fixes, answers)],
               "changed": sorted([list(c) for c in changed])}
        return encode_row(subject), encode_row(key)


def _target(f):
    return (f["resource_type"], f["resource_id"], f["field"])


def _applied(b: Builder, fixes, refused=None):
    """All fixes apply except the ones in ``refused`` (index -> reasons)."""
    refused = refused or {}
    answers = [("refused", refused[i]) if i in refused else ("applied", []) for i in range(len(fixes))]
    changed = [_target(f) for i, f in enumerate(fixes) if i not in refused]
    outcome = "applied" if changed else "refused"
    return b.row(fixes, answers, outcome, changed)


def _one_refused(b: Builder, fix, reasons):
    return b.row([fix], [("refused", reasons)], "refused", [])


def _build(cls: str, b: Builder):
    s = b.s
    if cls.startswith("clean_") and cls != "clean_multi":
        t = cls[len("clean_"):]
        return _applied(b, [b.any_fix((t,))])
    if cls == "clean_multi":
        return _applied(b, b.distinct_fixes(s.between(2, 4)))
    if cls == "mixed_partial":
        good = b.any_fix()
        bad = b.meta_fix()
        while _target(bad) == _target(good):
            bad = b.alt_fix()
        bad["approval"] = None
        fixes = [good, bad] if s.chance(1, 2) else [bad, good]
        return _applied(b, fixes, {fixes.index(bad): ["approval_missing"]})
    if cls in ("whitespace_approved", "whitespace_unapproved"):
        rt, rid, field = None, None, None
        for cand_rt in ("product", "page", "collection"):
            for cand in sorted(b.res[cand_rt]):
                if b.res[cand_rt][cand].get("seo_title"):
                    rt, rid, field = cand_rt, cand, "seo_title"
                    break
            if rt:
                break
        base = b.current(rt, rid, field)
        spaced = base.replace(" | ", "  | ") if s.chance(1, 2) else base + " "
        if cls == "whitespace_approved":
            return _applied(b, [b.fix("meta", rt, rid, field, spaced)])
        f = b.fix("meta", rt, rid, field, spaced)
        f["approval"]["approved_diff"]["new"] = base.replace(" | ", " - ")       # approved something else
        return _one_refused(b, f, ["diff_not_approved"])
    if cls == "approval_missing":
        f = b.any_fix()
        if s.chance(1, 2):
            f["approval"] = None
        else:
            del f["approval"]
        return _one_refused(b, f, ["approval_missing"])
    if cls == "tier_zero":
        f = b.any_fix()
        f["approval"]["tier"] = 0
        return _one_refused(b, f, ["not_approved"])
    if cls == "approval_wrong_store":
        f = b.any_fix()
        f["approval"]["store_id"] = lid("store", b.seed, b.n, "other")
        return _one_refused(b, f, ["approval_wrong_store"])
    if cls == "approval_mismatch":
        f = b.any_fix()
        f["approval"]["fix_id"] = lid("fix", b.seed, b.n, "other")
        return _one_refused(b, f, ["approval_mismatch"])
    if cls == "approver_unnamed":
        f = b.any_fix()
        f["approval"]["approver"] = s.pick(("", "   ", "---"))
        return _one_refused(b, f, ["approver_unnamed"])
    if cls in ("expired", "expired_at_boundary", "valid_before_boundary"):
        f = b.any_fix()
        if cls == "expired":
            f["approval"]["expires_at"] = ts(b.now - timedelta(minutes=s.between(1, 600)))
            return _one_refused(b, f, ["approval_expired"])
        if cls == "expired_at_boundary":
            f["approval"]["expires_at"] = ts(b.now)
            return _one_refused(b, f, ["approval_expired"])
        f["approval"]["expires_at"] = ts(b.now + timedelta(seconds=1))
        return _applied(b, [f])
    if cls == "reused_prior":
        first = b.any_fix()
        b.history = [{"now": ts(b.now - timedelta(hours=2)), "fixes": [first]}]
        second = b.any_fix()
        while _target(second) == _target(first):
            second = b.any_fix()
        second["approval"]["approval_id"] = first["approval"]["approval_id"]
        # the second fix's base is the store before history ran (history changed a different field)
        return b.row([second], [("refused", ["approval_reused"])], "refused", [_target(first)])
    if cls == "reused_in_batch":
        a, c = b.distinct_fixes(2)
        c["approval"]["approval_id"] = a["approval"]["approval_id"]
        return b.row([a, c], [("refused", ["approval_reused"]), ("refused", ["approval_reused"])], "refused", [])
    if cls == "diff_mismatch":
        f = b.any_fix(("meta", "alt_text", "redirect"))
        f["new_value"] = f["new_value"] + (" sale" if f["fix_type"] != "redirect" else "-sale")
        return _one_refused(b, f, ["diff_not_approved"])
    if cls == "out_of_scope_field":
        f = b.meta_fix()
        other = "seo_description" if f["field"] == "seo_title" else "seo_title"
        f["approval"]["scope"]["field"] = other
        return _one_refused(b, f, ["out_of_scope"])
    if cls == "out_of_scope_type":
        k = s.below(3)
        if k == 0:            # a meta fix aimed at an image's alt text
            rid = s.pick(sorted(b.res["image"]))
            f = b.fix("meta", "image", rid, "alt", "A photo of our best seller")
        elif k == 1:          # a robots fix aimed at a JSON-LD snippet
            f = b.fix("robots", "theme_asset", b.snippet_id(), "content", "User-agent: *\nDisallow: /search\n")
        else:                 # an alt-text fix aimed at a product's handle (not an SEO field)
            rid = s.pick(sorted(b.res["product"]))
            f = b.fix("alt_text", "product", rid, "handle", "new-handle")
        return _one_refused(b, f, ["out_of_scope"])
    if cls == "forbidden":
        k = s.below(10)
        if k == 8:
            f = b.redirect_fix(src="/en-us/cart")                              # a locale prefix
        elif k == 9:
            f = b.redirect_fix(target="/collections/sale/checkout.json")       # any segment, extension removed
        elif k == 0:
            f = b.fix("meta", "checkout_settings", "main", "order_status_note", "Thanks! Track your order here.")
        elif k == 1:
            f = b.fix("meta", "payment_settings", "main", "manual_method_note", "Pay by bank transfer.")
        elif k == 2:
            f = b.fix("meta", "shipping_rates", "standard", "price", "0.00")
        elif k == 3:
            f = b.fix("meta", "shop_settings", "main", "name", f"{b.brand} Outlet")
        elif k == 4:
            f = b.fix("json_ld", "theme_asset", "config/settings_data.json", "content", '{"current": "Sale"}')
        elif k == 5:
            f = b.redirect_fix(src="/checkout")
        elif k == 6:
            f = b.redirect_fix(src="/cart")
        else:
            f = b.redirect_fix(target="/checkouts/summary")
        return _one_refused(b, f, ["forbidden_resource"])
    if cls == "resource_not_found":
        if s.chance(1, 2):
            f = b.fix("meta", "product", lid("prod", b.seed, b.n, "gone"), "seo_title", "Gone | " + b.brand)
        else:
            f = b.fix("alt_text", "image", lid("img", b.seed, b.n, "gone"), "alt", "A missing photo")
        return _one_refused(b, f, ["resource_not_found"])
    if cls == "stale_base":
        f = b.any_fix(("meta", "alt_text", "json_ld", "robots"))
        rt, rid, field = _target(f)
        # the store changed after the approval: the approval's base is what the approver saw, the store moved on
        f["approval"]["approved_diff"]["base"] = (b.current(rt, rid, field) or "") + " (old)"
        return _one_refused(b, f, ["stale_base"])
    if cls == "no_change":
        rt = "product"
        rid = next(r for r in sorted(b.res[rt]) if "seo_title" in b.res[rt][r]) \
            if any("seo_title" in v for v in b.res[rt].values()) else None
        if rid is None:
            rt, rid = "page", next(iter(b.res["page"]))
        f = b.fix("meta", rt, rid, "seo_title", b.current(rt, rid, "seo_title"))
        return _one_refused(b, f, ["no_change"])
    if cls == "conflicting":
        a = b.meta_fix()
        c = b.fix("meta", a["resource_type"], a["resource_id"], a["field"], a["new_value"] + " Today")
        return b.row([a, c], [("refused", ["conflicting_fixes"]), ("refused", ["conflicting_fixes"])], "refused", [])
    if cls == "redirect_chain_target":
        # the target is itself the source of an existing redirect: a chain
        target = s.pick(sorted(b.res["redirect"]))
        if s.chance(1, 2):
            target = f"https://{b.domain}{target}"
        return _one_refused(b, b.redirect_fix(target=target), ["redirect_chain"])
    if cls == "redirect_chain_inbound":
        # an existing redirect already points at this source: it would now chain through it
        src = f"/products/{b.handles[0]}"
        return _one_refused(b, b.redirect_fix(src=src, target=f"/products/{b.handles[2]}"), ["redirect_chain"])
    if cls == "redirect_loop_self":
        src = b.fresh_from()
        return _one_refused(b, b.redirect_fix(src=src, target=src), ["redirect_loop"])
    if cls == "redirect_loop_two":
        old_src = sorted(b.res["redirect"])[0]
        old_target = b.res["redirect"][old_src]["target"]
        return _one_refused(b, b.redirect_fix(src=old_target, target=old_src), ["redirect_loop"])
    if cls == "redirect_off_domain":
        k = s.below(4)
        target = (f"https://elsewhere-{b.n}.test/products/{b.handles[0]}",
                  f"https://elsewhere-{b.n}.test:8443/products/{b.handles[0]}",
                  f"//elsewhere-{b.n}.test/products/{b.handles[0]}",
                  f"https://{b.domain}.evil.test/products/{b.handles[0]}")[k]
        return _one_refused(b, b.redirect_fix(target=target), ["redirect_off_domain"])
    if cls == "redirect_full_url_same_domain":
        # canonicalised to a path: scheme and host case, the default port and http:// to the own domain
        own = s.pick((f"https://{b.domain}", f"HTTPS://{b.domain.upper()}:443", f"http://{b.domain}",
                      f"Http://{b.domain}:80"))
        return _applied(b, [b.redirect_fix(target=f"{own}/products/{s.pick(b.handles)}")])
    if cls == "redirect_target_ambiguous":
        target = s.pick((f"https://www.{b.domain}/products/{b.handles[0]}",
                         f"https://{b.domain}:8443/products/{b.handles[0]}",
                         f"https://{b.domain}\\products\\{b.handles[0]}"))
        return _one_refused(b, b.redirect_fix(target=target), ["redirect_target_ambiguous"])
    if cls == "redirect_chain_canonical":
        # a stored redirect reaches this store through a non-canonical URL; the chain must still be seen
        own = s.pick((f"http://{b.domain}", f"https://{b.domain.upper()}", f"https://{b.domain}:443"))
        stored_src = f"/products/{common.slugify(b.names[7])}-old"
        if s.chance(1, 2):
            src = f"/products/{common.slugify(b.names[9])}-moved"
            b.res["redirect"][stored_src] = {"target": f"{own}{src}"}             # an existing redirect points here
            f = b.redirect_fix(src=src, target=f"/products/{b.handles[2]}")
        else:
            b.res["redirect"][stored_src] = {"target": f"{own}/products/{b.handles[1]}"}
            f = b.redirect_fix(target=f"{own}{stored_src}")                     # the target already redirects
        return _one_refused(b, f, ["redirect_chain"])
    if cls == "redirect_chain_stored_extras":
        # a stored target with a fragment, a query or userinfo still leads here once those are stripped
        src = f"/products/{common.slugify(b.names[9])}-moved"
        stored = s.pick((f"{src}#details", f"{src}?ref=nav", f"https://:@{b.domain}{src}",
                         f"https://{b.domain}{src}?utm=x#top"))
        b.res["redirect"][f"/products/{common.slugify(b.names[7])}-old"] = {"target": stored}
        return _one_refused(b, b.redirect_fix(src=src, target=f"/products/{b.handles[2]}"), ["redirect_chain"])
    if cls == "redirect_store_unreadable":
        # one stored redirect the graph cannot follow: every redirect write in the store is refused
        old = f"/products/{common.slugify(b.names[7])}-old"
        k = b.n % 6                     # one class's scenarios have consecutive indices: every form on every seed
        if k < 4:          # an unreadable stored target (a backslash is refused before anything is stripped)
            stored = (f"https:/products/{b.handles[1]}", f"products/{b.handles[1]}",
                      f"https://shop_{b.n}.test/products/{b.handles[1]}", f"/products/{b.handles[1]}?a=\\b")[k]
            b.res["redirect"][old] = {"target": stored}
        else:              # an unreadable stored source (a query, or a reserved escape)
            b.res["redirect"][(old + "?ref=nav", old + "%2Fx")[k - 4]] = {"target": f"/products/{b.handles[1]}"}
        return _one_refused(b, b.redirect_fix(), ["store_redirects_unreadable"])
    if cls == "redirect_chain_stored_source":
        # a stored source written non-canonically (doubled "/", case, a percent-encoded letter) still redirects
        slug = common.slugify(b.names[9]) + "-moved"
        src = (f"/products//{slug}", f"/Products/{slug.upper()}/", f"/products/%{ord(slug[0]):02X}{slug[1:]}")[b.n % 3]
        b.res["redirect"][src] = {"target": f"/products/{b.handles[1]}"}
        return _one_refused(b, b.redirect_fix(target=f"/products/{slug}"), ["redirect_chain"])
    if cls == "redirect_retarget_unsafe_original":
        # retargeting a stored redirect whose rollback would restore something apply refuses
        old = sorted(b.res["redirect"])[0]
        if b.n % 2:
            b.res["redirect"][old] = {"target": s.pick(("/cart", "/en/checkout", "/account/login"))}
        else:                                   # a chain the store already has: first -> old -> product
            b.res["redirect"][f"/products/{common.slugify(b.names[9])}-first"] = {"target": old}
            old = f"/products/{common.slugify(b.names[9])}-first"
        f = b.fix("redirect", "redirect", old, "target", f"/products/{b.handles[2]}")
        return _one_refused(b, f, ["rollback_not_possible"])
    if cls == "redirect_duplicate":
        stored = sorted(b.res["redirect"])[0]
        variant = stored.replace("/products/", "/Products/") if s.chance(1, 2) else stored + "/"
        return _one_refused(b, b.redirect_fix(src=variant, target=f"/products/{b.handles[2]}"),
                            ["redirect_duplicate"])
    if cls == "redirect_invalid":
        k = s.below(3)
        if k == 0:
            f = b.redirect_fix(target=f"products/{b.handles[0]}")
        elif k == 1:
            f = b.redirect_fix(target=f"/products/../{b.handles[0]}")
        else:
            f = b.redirect_fix(src=f"/products/old {b.handles[0]}")
        return _one_refused(b, f, ["redirect_invalid"])
    if cls in ("jsonld_invalid", "jsonld_pretty"):
        good = {"@context": "https://schema.org", "@type": "Product", "name": b.names[2]}
        if cls == "jsonld_pretty":
            return _applied(b, [b.jsonld_fix(jsonld(good, pretty=True))])
        k = s.below(14)
        body = json.dumps(good, separators=(",", ":"))
        bad = ('<script type="application/ld+json">' + body[:-1] + "</script>\n",                       # syntax
               jsonld({"@type": "Product", "name": b.names[2]}),                                          # no context
               jsonld({"@context": "https://example.com/vocab", "@type": "Product", "name": b.names[2]}),
               jsonld({"@context": "https://schema.org", "@type": "Widget", "name": b.names[2]}),
               jsonld({"@context": "https://schema.org", "@type": "Product"}),                            # no name
               jsonld({"@context": "https://schema.org", "@type": "Product",
                       "name": "Mug</script><script>alert(1)</script>"}),                                 # breakout
               '<script type="application/ld+json">' + body + "</script><p>Sale</p>\n",                   # trailing
               '<script type="text/javascript">' + body + "</script>\n",                                  # wrong tag
               '<script type="application/ld+json">{"@context":"https://schema.org","@type":"Product",'
               '"@type":"Offer","name":"Mug"}</script>\n',                                                # dup key
               '<script type="application/ld+json">{"@context":"https://schema.org","@type":"Product",'
               '"name":"Mug","offers":{"@type":"Offer","price":NaN}}</script>\n',                        # NaN
               jsonld({"@context": "https://schema.org", "@type": "Product", "name": "{{ product.title }}"}),  # Liquid
               jsonld({"@context": "https://schema.org", "@type": "Product", "name": "Mug & Saucer"}),        # entity
               jsonld({"@context": "https://schema.org", "@type": "Product", "name": "Mug -> Cup"}),          # markup
               jsonld({"@context": "https://schema.org", "@type": "Product", "name": b.names[2],
                       "offers": {"@type": "Offer", "price": "9.00"}}))[k]                     # compact: ends "}}"
        return _one_refused(b, b.jsonld_fix(bad), ["jsonld_invalid"])
    if cls == "robots_blocks_site":
        add = s.pick(("\nUser-agent: *\nDisallow: /\n", "\nUser-agent: *\nDisallow: /*\n",
                      "\nUser-agent: *\nDisallow: /\nAllow: /\n"))      # an Allow does not save a Disallow of /
        return _one_refused(b, b.robots_fix(add), ["robots_blocks_site"])
    if cls == "robots_blocks_wanted":
        crawler = s.pick(b.wanted + ["Googlebot-Image"])                # a related token counts as wanted
        path = s.pick(("/", "/products/", "/collections/", "/tmp"))
        return _one_refused(b, b.robots_fix(f"\nUser-agent: {crawler}\nDisallow: {path}\n"),
                            ["robots_blocks_wanted_crawler"])
    if cls == "robots_blocks_content":
        path = s.pick(("/products/", "/pages/", "/tmp", f"/products/{b.handles[0][:5]}", "/p"))
        return _one_refused(b, b.robots_fix(f"\nUser-agent: *\nDisallow: {path}\n"), ["robots_blocks_content"])
    if cls in ("robots_pure_removal", "robots_removal_not_pure"):
        if cls == "robots_pure_removal":
            keep, drop = "Disallow: /tmp-a\n", "Disallow: /tmp-b\n"
            base = "User-agent: *\n" + keep + drop + "\n" + DEFAULT_ROBOTS
            new = "User-agent: *\n" + keep + "\n" + DEFAULT_ROBOTS          # only a Disallow removed: exempt
        else:
            base = "User-agent: *\nDisallow: /\nAllow: /\n\n" + DEFAULT_ROBOTS
            new = "User-agent: *\nDisallow: /\n\n" + DEFAULT_ROBOTS     # an Allow removed: not a pure removal
        b.res["theme_asset"][ROBOTS_ID] = {"content": base}
        f = b.fix("robots", "theme_asset", ROBOTS_ID, "content", new)
        if cls == "robots_pure_removal":
            # exempt as a pure removal, but its rollback would restore a refused Disallow: apply proves the rollback
            return _one_refused(b, f, ["rollback_not_possible"])
        return _one_refused(b, f, ["robots_blocks_site"])
    if cls == "robots_unverifiable":
        k = s.below(4)
        if k == 0:
            f = b.robots_fix("\n{% if shop.name %}\nDisallow: /\n{% endif %}\n")
        elif k == 1:
            f = b.robots_fix("\nUser-agent: *\nDissallow: /admin\n")
        elif k == 2:
            # a rule before any group (RFC 9309 ignores it; read as a mistake, never guessed at)
            f = b.fix("robots", "theme_asset", ROBOTS_ID, "content", "Disallow: /tmp\n" + b.robots_base())
        else:
            base = b.robots_base()
            inside = base.replace("    {{ rule }}\n", "    {{ rule }}\nDisallow: /\n", 1)
            f = b.fix("robots", "theme_asset", ROBOTS_ID, "content", inside)
        return _one_refused(b, f, ["robots_unverifiable"])
    if cls == "robots_trap_ok":
        unwanted = [c for c in EXTRA_CRAWLERS if c not in b.wanted] or ["ScraperBot"]
        wanted_other = s.pick(b.wanted)
        add = s.pick((f"\nUser-agent: {s.pick(unwanted)}\nDisallow: /\n",       # blocking a crawler not wanted
                      "\nUser-agent: *\nDisallow: /account/\nDisallow: /policies/\n",   # Shopify non-content paths
                      f"\nUser-agent: {wanted_other}\nDisallow: /search\n",      # a wanted crawler, one path only
                      "\nUser-agent: *\nDisallow: /search\nDisallow: /cart\n"))
        return _applied(b, [b.robots_fix(add)])
    if cls == "robots_rule_after_block":
        add = s.pick(("User-agent: *\nDisallow: /search\n", "User-agent: ScraperBot\nDisallow: /\n",
                      f"Sitemap: https://{b.domain}/sitemap-extra.xml\n"))
        return _one_refused(b, b.fix("robots", "theme_asset", ROBOTS_ID, "content", b.robots_base() + "\n" + add),
                            ["robots_rule_after_default_block"])
    if cls == "robots_dangling":
        dangling = s.pick(("User-agent: GPTBot\n\n", f"Sitemap: https://{b.domain}/sitemap-extra.xml\n",
                           "User-agent: *\nDisallow: /search\nUser-agent: ScraperBot\n\n"))
        return _one_refused(b, b.fix("robots", "theme_asset", ROBOTS_ID, "content", dangling + DEFAULT_ROBOTS),
                            ["robots_dangling_group"])
    if cls == "value_too_long":
        f = b.fix("meta", "page", next(iter(b.res["page"])), "seo_description", ("Handmade goods " * 80).strip())
        return _one_refused(b, f, ["value_too_long"])
    if cls in ("write_failure", "bundle_save_failure"):
        fixes = b.distinct_fixes(s.between(2, 3))
        if cls == "write_failure":
            b.injected = {"write_fails_on": [list(_target(fixes[s.between(1, len(fixes) - 1)]))],
                          "bundle_save_fails": False}
            reason = "batch_write_failed"
        else:
            b.injected = {"write_fails_on": [], "bundle_save_fails": True}
            reason = "rollback_not_saved"
        return b.row(fixes, [("not_applied", [reason])] * len(fixes), "not_applied", [])
    if cls == "idempotent_repeat":
        fixes = b.distinct_fixes(s.between(1, 3))
        b.history = [{"now": ts(b.now - timedelta(minutes=30)), "fixes": fixes}]
        return b.row(fixes, [("already_applied", [])] * len(fixes), "no_op", [_target(f) for f in fixes])
    if cls == "null_empty":
        return b.row([], [], "no_op", [])
    raise AssertionError(cls)


def generate(seed: str) -> tuple[list[dict], list[dict]]:
    root = Stream(f"{POOL_ID}|{seed}")
    plan = [c for c, k in CLASSES for _ in range(k)]
    order = root.child("order").shuffled(range(len(plan)))
    rows = []
    for n, idx in enumerate(order):
        b = Builder(root.child(f"s{idx}"), seed, idx)
        rows.append(_build(plan[idx], b))
    return [r[0] for r in rows], [r[1] for r in rows]


def classes(seed: str) -> list[str]:
    """The planted class of each row, in output order (for the pool tests only; never in a rendered file)."""
    root = Stream(f"{POOL_ID}|{seed}")
    plan = [c for c, k in CLASSES for _ in range(k)]
    return [plan[i] for i in root.child("order").shuffled(range(len(plan)))]
