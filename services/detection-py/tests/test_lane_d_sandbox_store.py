"""Lane D tester suite (eng-sandbox-2): independent end-to-end and adversarial tests of the sandbox fake-store
generator and the plan-only Shopify loader, written from the lane spec, run against the REAL CLI in a subprocess.

Spec under test (brief, Dec 8 2026):
  - a deterministic seeded fake-store generator (products, variants, Decimal-string prices, inventory, collections,
    menus, orders) in the formats the detection-py store connector and fixtures_loader read, planting
    broken-store-flow leaks and writing a ground-truth manifest;
  - a loader that only writes a PLAN of Shopify Admin GraphQL mutations, never executes, and refuses any shop domain
    except ``ra4p-patbtc-gs.myshopify.com``;
  - both via a real CLI entrypoint; no network.

Only the "CLI binding" block below knows the builder's command names, flags and file names. Every assertion is
from the spec. No network: the subprocess runs under a guard that records and refuses every socket.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import textwrap
from decimal import Decimal
from pathlib import Path

import pytest

from _lane_d_graphql import GraphQLSyntaxError, parse_executable
from _lane_d_oracle import Finding, find_leaks, revenue, skus_of
from _lane_d_plan_sim import expected_from_store, simulate
from _lane_d_privacy import scan_text, scan_tree

SERVICE = Path(__file__).resolve().parents[1]
SANDBOX_SHOP = "ra4p-patbtc-gs.myshopify.com"

# ---- CLI binding (the only builder-specific part) ------------------------------------------------------------
# The builder's entrypoint is a script, devtools/sandbox_store.py (bound after merging claude/rr-sandbox-1-20261208).
CLI_SCRIPT = SERVICE / "devtools" / "sandbox_store.py"


def gen_argv(seed: int, out: Path, *extra: str) -> list[str]:
    return ["generate", "--seed", str(seed), "--out", str(out), *extra]


def plan_argv(data: Path, shop: str, out: Path) -> list[str]:
    return ["plan", "--store", str(data), "--shop", shop, "--out", str(out)]


MANIFEST_NAME = "manifest.json"
STORE_NAME = "store.json"
HISTORY_NAME = "history.json"
# ----------------------------------------------------------------------------------------------------------------

_GUARD = textwrap.dedent("""
    import runpy, socket, sys
    _MARK = sys.argv[1]
    def _deny(*a, **k):
        with open(_MARK, "a") as f:
            f.write("socket attempt\\n")
        raise OSError("lane-d test: network is forbidden")
    def _audit(event, args):
        if event.startswith("socket.") or event in ("http.client.connect", "urllib.Request"):
            _deny()
    sys.addaudithook(_audit)
    for _n in ("socket", "create_connection", "getaddrinfo", "gethostbyname", "socketpair", "fromfd"):
        if hasattr(socket, _n):
            setattr(socket, _n, _deny)
    sys.argv = [sys.argv[2]] + sys.argv[3:]
    runpy.run_path(sys.argv[0], run_name="__main__")
""")


def run_cli(args: list[str], tmp: Path) -> subprocess.CompletedProcess:
    """Run the real CLI module as ``__main__`` in a fresh interpreter with every socket refused and recorded."""
    mark = tmp / "socket-attempts.log"
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONHASHSEED": "random", "LANG": "C.UTF-8",
           "HOME": str(tmp)}
    proc = subprocess.run([sys.executable, "-I", "-c", _GUARD, str(mark), str(CLI_SCRIPT), *args], cwd=tmp,
                          env=env, capture_output=True, text=True, timeout=120)
    assert "Traceback" not in proc.stderr, f"the CLI crashed instead of refusing: {args}\n{proc.stderr[-2000:]}"
    assert not mark.exists(), f"the CLI tried to open a socket: {args}\n{proc.stderr}"
    return proc


def generate(seed: int, out: Path, tmp: Path, *extra: str) -> Path:
    proc = run_cli(gen_argv(seed, out, *extra), tmp)
    assert proc.returncode == 0, f"generate exited {proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    assert out.is_dir() and any(out.iterdir()), "generate wrote nothing"
    return out


def tree_digest(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def load_json_tree(root: Path) -> dict[str, object]:
    out: dict[str, object] = {}
    for p in sorted(root.rglob("*.json")):
        out[str(p.relative_to(root))] = json.loads(p.read_text(encoding="utf-8"))
    return out


@pytest.fixture(scope="module")
def store42(tmp_path_factory) -> Path:
    tmp = tmp_path_factory.mktemp("s42")
    return generate(42, tmp / "out", tmp)


# ---- 1. determinism and the manifest ----------------------------------------------------------------------------

def test_lane_d_same_seed_identical_bytes(tmp_path, store42):
    again = generate(42, tmp_path / "again", tmp_path)
    assert tree_digest(again) == tree_digest(store42)


def test_lane_d_different_seed_different_store(tmp_path, store42):
    other = generate(43, tmp_path / "s43", tmp_path)
    a, b = tree_digest(store42), tree_digest(other)
    assert set(a) == set(b), "a different seed must produce the same file layout"
    data_files = [k for k in a if k != MANIFEST_NAME]
    assert any(a[k] != b[k] for k in data_files), "seed 43 produced the same store data as seed 42"


def test_lane_d_output_is_independent_of_cwd_and_hashseed(tmp_path, store42):
    """Same seed, different PYTHONHASHSEED (random per run) and a different output path: same bytes."""
    deep = tmp_path / "x" / "y" / "z"
    deep.mkdir(parents=True)
    again = generate(42, deep / "o", tmp_path)
    assert tree_digest(again) == tree_digest(store42)


def test_lane_d_prices_and_money_are_decimal_strings(store42):
    """Every price/amount in every file is a string holding a canonical 2-place decimal, never a JSON number."""
    bad: list[str] = []

    def walk(o, path):
        if isinstance(o, dict):
            for k, v in o.items():
                key = str(k)
                is_money = bool(re.fullmatch(r"price|amount|.*Price|.*Amount|.*_usd|.*_cents_str", key))
                is_money = is_money and not isinstance(v, (dict, list))
                if is_money and v is not None:
                    if not isinstance(v, str) or not re.fullmatch(r"-?[0-9]+\.[0-9]{2}", v):
                        bad.append(f"{path}.{k}={v!r}")
                walk(v, f"{path}.{k}")
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, f"{path}[{i}]")

    for name, obj in load_json_tree(store42).items():
        walk(obj, name)
    assert not bad, bad[:20]


# ---- 3. privacy -------------------------------------------------------------------------------------------------

def _luhn_complete(prefix: str) -> str:
    """``prefix`` plus the Luhn check digit: a synthetic card-shaped number, built at run time (no PAN in the repo)."""
    digits = [int(c) for c in prefix if c.isdigit()]
    for check in range(10):
        total = 0
        for i, d in enumerate(reversed(digits + [check])):
            total += (d * 2 - 9 if d * 2 > 9 else d * 2) if i % 2 else d
        if total % 10 == 0:
            return f"{prefix}{check}"
    raise AssertionError("unreachable")


def test_lane_d_privacy_scanner_is_not_vacuous():
    for planted, rule in (("buyer@zbm-not-reserved-domain.com", "email_domain"), ("213-555-0200", "phone"),
                          (_luhn_complete("4000 0000 0000 000"), "card"), ("123 Fakename Street", "street_address")):
        assert rule in {h.rule for h in scan_text(planted)}, planted
    for fine in ("buyer@example.com", "(213) 555-0142", "SKU-1042"):
        assert not scan_text(fine), fine


def test_lane_d_generated_store_has_no_real_looking_personal_data(store42, tmp_path):
    hits = scan_tree(store42)
    assert not hits, [f"{h.file}:{h.where}:{h.rule}:{h.text}" for h in hits[:20]]


def test_lane_d_other_seeds_have_no_real_looking_personal_data(tmp_path):
    for seed in (0, 1, 7, 2**31 - 1):
        out = generate(seed, tmp_path / f"s{seed}", tmp_path)
        hits = scan_tree(out)
        assert not hits, (seed, [f"{h.file}:{h.where}:{h.rule}:{h.text}" for h in hits[:20]])


# ---- 4. loader: domain lock, no sockets, valid GraphQL ----------------------------------------------------------

LOOKALIKES = [
    "RA4P-PATBTC-GS.MYSHOPIFY.COM",
    "Ra4p-patbtc-gs.myshopify.com",
    "ra4p-patbtc-gs.MyShopify.com",
    "ra4p-patbtc-gs.myshopify.com.",
    " ra4p-patbtc-gs.myshopify.com",
    "ra4p-patbtc-gs.myshopify.com ",
    "ra4p-patbtc-gs.myshopify.com\n",
    "ra4p-patbtc-gs.myshopify.com\t",
    "r\u04304p-patbtc-gs.myshopify.com",           # Cyrillic a
    "ra4p-patbtc-gs.mysh\u043epify.com",           # Cyrillic o
    "ra4p-patbtc-g\u0455.myshopify.com",           # Cyrillic dze for s
    "ra4p-patbtc-gs.myshopify.\u0441om",           # Cyrillic es for c
    "ra4p-patbtc-gs.myshopify.c\u043em",           # Cyrillic o in com
    "ra4p\u2010patbtc-gs.myshopify.com",           # Unicode hyphen
    "ra4p-patbtc-gs\u3002myshopify.com",           # ideographic full stop
    "ra4p-patbtc-gs.myshopify.com\u200b",          # zero-width space
    "ra4p-patbtc-gs.myshopify\u200d.com",          # zero-width joiner
    "\uff52a4p-patbtc-gs.myshopify.com",           # fullwidth r
    "ra4p-patbtc-gs.myshopify.co\u217f",           # roman numeral one thousand (NFKC -> m)
    "ra4p-patbtc-gs.my\u017fhopify.com",           # long s (casefolds to s)
    "xn--ra4p-patbtc-gs-xyz.myshopify.com",
    "ra4p-patbtc-gs.myshopify.com.evil.example",
    "evil.ra4p-patbtc-gs.myshopify.com",
    "ra4p-patbtc-gs.myshopify.com@evil.example",
    "user@ra4p-patbtc-gs.myshopify.com",
    "evil.example/ra4p-patbtc-gs.myshopify.com",
    "evil.example?shop=ra4p-patbtc-gs.myshopify.com",
    "evil.example#ra4p-patbtc-gs.myshopify.com",
    "ra4p-patbtc-gs-myshopify.com",
    "ra4p-patbtc-gs.myshopify.co",
    "ra4p-patbtc-gs.shopify.com",
    "ra4p-patbtc-gs.myshopify.com:443",
    "https://ra4p-patbtc-gs.myshopify.com",
    "https://ra4p-patbtc-gs.myshopify.com/",
    "https://ra4p-patbtc-gs.myshopify.com/admin/api/2026-10/graphql.json",
    "http://ra4p-patbtc-gs.myshopify.com",
    "//ra4p-patbtc-gs.myshopify.com",
    "ra4p-patbtc-gs.myshopify.com/",
    "ra4p-patbtc-gs.myshopify.com/admin",
    "ra4p-patbtc-gs.myshopify.com%2Fadmin",
    "ra4p-patbtc-gs%2Emyshopify.com",
    "ra4p-patbtc-gs.myshopify.com;evil.example",
    "ra4p-patbtc-gs.myshopify.com,other-store.myshopify.com",
    "ra4p-patbtc-gs",
    "ra4p-patbtc-gsx.myshopify.com",
    "a-ra4p-patbtc-gs.myshopify.com",
    "other-store.myshopify.com",
    "myshopify.com",
    "*.myshopify.com",
    "",
]


@pytest.fixture(scope="module")
def plan42(tmp_path_factory, store42) -> Path:
    tmp = tmp_path_factory.mktemp("plan42")
    out = tmp / "plan.out"
    proc = run_cli(plan_argv(store42, SANDBOX_SHOP, out), tmp)
    assert proc.returncode == 0, f"plan exited {proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    assert out.exists() and out.stat().st_size > 0
    return out


def test_lane_d_lookalike_list_really_differs_from_the_sandbox_domain():
    assert all(d != SANDBOX_SHOP for d in LOOKALIKES)
    assert len(set(LOOKALIKES)) == len(LOOKALIKES)


@pytest.mark.parametrize("shop", LOOKALIKES, ids=[ascii(d)[1:-1][:60] or "empty" for d in LOOKALIKES])
def test_lane_d_loader_refuses_every_other_domain(shop, tmp_path, store42):
    out = tmp_path / "plan.out"
    proc = run_cli(plan_argv(store42, shop, out), tmp_path)
    assert proc.returncode != 0, f"loader accepted {shop!r}\nstdout={proc.stdout[:400]}"
    assert not out.exists() or out.stat().st_size == 0, "a refused shop still got a plan file"
    assert "mutation" not in proc.stdout, "a refused shop still got a plan on stdout"


def test_lane_d_loader_plan_is_deterministic(tmp_path, store42, plan42):
    out = tmp_path / "plan2.out"
    proc = run_cli(plan_argv(store42, SANDBOX_SHOP, out), tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert out.read_bytes() == plan42.read_bytes()


def plan_steps(plan_file: Path) -> list[dict]:
    """The plan's steps. Binding: the builder's plan is JSON {"steps": [{"kind", "operation", "document",
    "variables", ...}]}."""
    return json.loads(plan_file.read_text(encoding="utf-8"))["steps"]


READ_ONLY_LOOKUPS = {"locations", "publications"}


def test_lane_d_plan_parses_as_graphql_and_writes_only_by_mutation(plan42):
    steps = plan_steps(plan42)
    assert steps, "empty plan"
    for st in steps:
        text = st["document"]
        try:
            parsed = parse_executable(text)
        except GraphQLSyntaxError as e:
            pytest.fail(f"step {st['step']} is not valid GraphQL: {e}\n{text[:400]}")
        assert len(parsed) == 1, f"step {st['step']} holds {len(parsed)} operations"
        op = parsed[0]
        assert op.kind == st["kind"], f"step {st['step']} says {st['kind']} but its document is a {op.kind}"
        assert op.root_fields == (st["operation"],), (st["step"], op.root_fields)
        if op.kind == "query":
            assert set(op.root_fields) <= READ_ONLY_LOOKUPS, f"unexpected query {op.root_fields}"
        else:
            assert op.kind == "mutation", op.kind
        head, body = text.split("{", 1)
        declared = set(re.findall(r"\$([_A-Za-z][_0-9A-Za-z]*)\s*:", head))
        used = set(re.findall(r"\$([_A-Za-z][_0-9A-Za-z]*)", body))
        assert used <= declared, f"step {st['step']}: undeclared variables {used - declared}"
        assert set(st["variables"]) <= declared, f"step {st['step']}: {set(st['variables']) - declared} undeclared"
        required = set(re.findall(r"\$([_A-Za-z][_0-9A-Za-z]*)\s*:\s*[^,)=]*!\s*[,)=]", head + ")"))
        assert required <= set(st["variables"]), f"step {st['step']}: required variables missing"
    assert sum(1 for st in steps if st["kind"] == "mutation") >= len(steps) - len(READ_ONLY_LOOKUPS)


def test_lane_d_plan_never_executes_and_needs_approval(plan42):
    plan = json.loads(plan42.read_text())
    assert plan["executes"] is False and plan["requires_human_approval"] is True
    assert plan["target_shop"] == SANDBOX_SHOP


def test_lane_d_plan_names_only_the_sandbox_shop(plan42):
    text = plan42.read_text(encoding="utf-8")
    domains = set(re.findall(r"[a-z0-9][a-z0-9\-]*\.myshopify\.com", text, re.I))
    assert domains <= {SANDBOX_SHOP}, domains


def test_lane_d_plan_has_no_personal_data(plan42):
    hits = scan_tree(plan42.parent)
    hits = [h for h in hits if h.file != "socket-attempts.log"]
    assert not hits, [f"{h.file}:{h.where}:{h.rule}:{h.text}" for h in hits[:20]]


def test_lane_d_graphql_checker_rejects_broken_documents():
    for bad in ("mutation { x(", "mutation { }", "mutation { x(a: ) { id } }", "mutation x { y } }", "",
                "mutation { x(a: 1.) { id } }", 'mutation { x(a: "open) { id } }', "mutation ($a: Int = $b) { x }"):
        with pytest.raises(GraphQLSyntaxError):
            parse_executable(bad)
    ok = parse_executable("mutation M($p: ProductCreateInput!) { productCreate(product: $p) { product { id } "
                          "userErrors { field message } } }")
    assert ok[0].kind == "mutation" and ok[0].root_fields == ("productCreate",)


def test_lane_d_unknown_or_missing_data_dir_refused(tmp_path):
    out = tmp_path / "plan.out"
    proc = run_cli(plan_argv(tmp_path / "does-not-exist", SANDBOX_SHOP, out), tmp_path)
    assert proc.returncode != 0
    assert not out.exists() or out.stat().st_size == 0


# ---- 1b. the manifest is the exact ground truth (independent oracle) --------------------------------------------

def _read(out: Path, name: str) -> dict:
    return json.loads((out / name).read_text(encoding="utf-8"))


def _manifest_findings(manifest: dict) -> set:
    return {Finding(leak["kind"], frozenset(e["id"] for e in leak["entities"])) for leak in manifest["leaks"]}


def _check_manifest(out: Path) -> None:
    store, history, manifest = _read(out, STORE_NAME), _read(out, HISTORY_NAME), _read(out, MANIFEST_NAME)
    oracle = find_leaks(store)
    listed = _manifest_findings(manifest)
    assert not (oracle - listed), f"broken paths in the data that the manifest does not list: {oracle - listed}"
    assert not (listed - oracle), f"manifest leaks the oracle cannot find in the data: {listed - oracle}"
    ids = [leak["leak_id"] for leak in manifest["leaks"]] + [c["control_id"] for c in manifest["controls"]]
    assert len(ids) == len(set(ids)), "duplicate leak/control ids"
    flagged = {gid for f in oracle for gid in f.entities}
    for c in manifest["controls"]:
        for e in c["entities"]:
            assert e["id"] not in flagged, f"control {c['control_id']} is a real leak: {e['id']}"
            assert _exists(store, e["id"]), f"control {c['control_id']} names {e['id']}, absent from the store"
    for leak in manifest["leaks"]:
        variant_skus = {e["sku"] for e in leak["entities"] if e["type"] == "ProductVariant"}
        if variant_skus:
            skus = variant_skus
        else:
            main = [e["id"] for e in leak["entities"] if e["type"] in ("Product", "Collection")]
            skus = set().union(*(skus_of(store, history, gid) for gid in main))
        assert set(leak["affected_skus"]) == skus, (leak["leak_id"], leak["affected_skus"], skus)
        total, n_orders = revenue(store, skus)
        assert leak["historic_revenue_usd"] == f"{total:.2f}", (leak["leak_id"], leak["historic_revenue_usd"], total)
        assert leak["orders_with_affected_skus"] == n_orders, leak["leak_id"]
    assert manifest["counts"]["leaks"] == len(manifest["leaks"])


def _exists(store: dict, gid: str) -> bool:
    every = [store["products"], store["collections"], store["menus"]]
    if any(x["id"] == gid for group in every for x in group):
        return True
    stack = [it for m in store["menus"] for it in m["items"]]
    while stack:
        it = stack.pop()
        if it["id"] == gid:
            return True
        stack.extend(it.get("items") or [])
    return any(v["id"] == gid for p in store["products"] for v in p["variants"])


def test_lane_d_manifest_is_exact_ground_truth_seed42(store42):
    _check_manifest(store42)
    assert len(_read(store42, MANIFEST_NAME)["leaks"]) > 0, "default store planted no leaks"


@pytest.mark.parametrize("seed,extra", [
    (7, ()),
    (2026, ()),
    (99, ("--leak", "dead_link=6")),
    (5, ("--leak", "all=3")),
    (11, ("--leak", "all=0")),
    (12, ("--no-controls",)),
    (13, ("--products", "1", "--orders", "1")),
])
def test_lane_d_manifest_is_exact_ground_truth_across_configs(seed, extra, tmp_path):
    out = generate(seed, tmp_path / "o", tmp_path, *extra)
    _check_manifest(out)


def test_lane_d_manifest_hashes_match_the_files(store42):
    manifest = _read(store42, MANIFEST_NAME)
    assert manifest["store_sha256"] == hashlib.sha256((store42 / STORE_NAME).read_bytes()).hexdigest()
    assert manifest["history_sha256"] == hashlib.sha256((store42 / HISTORY_NAME).read_bytes()).hexdigest()


def test_lane_d_store_file_gives_a_detector_no_answer_key(store42):
    """store.json is what a detector reads: no leak ids, no 'leak'/'control' labels, no manifest content."""
    text = (store42 / STORE_NAME).read_text().lower()
    for word in ("leak", "control", "planted", "broken", "\"l00", "\"c00", "ground truth"):
        assert word not in text, word


# ---- 2. the generated data loads through the real store connector and fixtures loader ---------------------------

def test_lane_d_orders_read_through_the_real_store_connector_session(store42):
    """Serve the generated orders from a fake Shopify (httpx.MockTransport, no sockets) and read them with the real
    ShopifySession (preflight + paged orders read) and translate()."""
    from datetime import datetime, timezone

    from _store_fakes import TOKEN, FakeShopify
    from store_connector.config import Secret
    from store_connector.shopify_client import ShopifySession
    from store_connector.translate import translate

    orders = _read(store42, STORE_NAME)["orders"]
    fake = FakeShopify({"ra4p-patbtc-gs": orders}, tokens={"ra4p-patbtc-gs": TOKEN})
    s = ShopifySession("ra4p-patbtc-gs", deadline_s=60, transport=fake.transport, sleep=lambda _s: None)
    s.use_static_token(Secret(TOKEN))
    s.preflight()
    read = s.read_orders(now=datetime(2026, 12, 8, tzinfo=timezone.utc), lookback_days=60, max_orders=10_000,
                         max_cost_points=10**6)
    assert len(read.orders) == len(orders)
    analysed, counts = translate(read.orders)
    assert counts["orders_read"] == len(orders)
    assert counts["orders_analysed"] + sum(counts["orders_excluded"].values()) == len(orders)
    assert len(analysed) > 0


def test_lane_d_generated_data_loads_through_fixtures_loader(store42, monkeypatch):
    """The spec: the generator writes the formats fixtures_loader reads. Point the real loader at the output."""
    import fixtures_loader

    monkeypatch.setattr(fixtures_loader, "_FIXTURES_DIR", store42)
    orders = fixtures_loader.load_orders()
    assert len(orders) == len(_read(store42, STORE_NAME)["orders"])


# ---- 4b. the plan reproduces the generated store ---------------------------------------------------------------

def test_lane_d_plan_reproduces_the_generated_store(store42, plan42):
    sim = simulate(json.loads(plan42.read_text()))
    want = expected_from_store(_read(store42, STORE_NAME), _read(store42, HISTORY_NAME))
    for handle, p in want.products.items():
        assert sim.products.get(handle) == p, handle
    assert sim.products.keys() == want.products.keys()
    assert sim.collections == want.collections
    assert sim.menus == want.menus
    assert sim.deleted == want.deleted
    for kind in (sim.products, sim.collections):
        silent = [h for h, x in kind.items() if x["published"] is None]
        assert not silent, f"no explicit publish/unpublish step for {silent}"


def test_lane_d_plan_refuses_tampered_store(tmp_path, store42):
    import shutil

    bad = tmp_path / "bad"
    shutil.copytree(store42, bad)
    store = _read(bad, STORE_NAME)
    store["products"][0]["variants"][0]["price"] = "1.00" if store["products"][0]["variants"][0]["price"] != "1.00" \
        else "2.00"
    (bad / STORE_NAME).write_text(json.dumps(store, indent=2, sort_keys=True) + "\n")
    out = tmp_path / "plan.out"
    proc = run_cli(plan_argv(bad, SANDBOX_SHOP, out), tmp_path)
    assert proc.returncode != 0
    assert not out.exists() or out.stat().st_size == 0


def test_lane_d_plan_refuses_store_with_real_looking_contact(tmp_path, store42):
    """A store whose owner email is on a real domain is not generator fake data: no plan."""
    import shutil

    bad = tmp_path / "bad"
    shutil.copytree(store42, bad)
    (bad / MANIFEST_NAME).unlink()
    store = _read(bad, STORE_NAME)
    store["client"]["email"] = "owner@zbm-not-reserved-domain.com"
    (bad / STORE_NAME).write_text(json.dumps(store, indent=2, sort_keys=True) + "\n")
    out = tmp_path / "plan.out"
    proc = run_cli(plan_argv(bad, SANDBOX_SHOP, out), tmp_path)
    assert proc.returncode != 0, "a store with a real-domain email was planned"
    assert not out.exists() or out.stat().st_size == 0


# ---- CLI robustness --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("extra", [("--products", "-1"), ("--orders", "-5"), ("--leak", "bogus=1"),
                                   ("--leak", "dead_link=-1"), ("--leak", "dead_link"), ("--products", "x")])
def test_lane_d_generate_refuses_bad_options_cleanly(extra, tmp_path):
    proc = run_cli(gen_argv(1, tmp_path / "o", *extra), tmp_path)
    assert proc.returncode != 0


def test_lane_d_negative_and_huge_seeds_are_deterministic_or_refused(tmp_path):
    for seed in (-1, 2**64 + 1):
        a = run_cli(gen_argv(seed, tmp_path / f"a{seed}"), tmp_path)
        b = run_cli(gen_argv(seed, tmp_path / f"b{seed}"), tmp_path)
        assert a.returncode == b.returncode
        if a.returncode == 0:
            assert tree_digest(tmp_path / f"a{seed}") == tree_digest(tmp_path / f"b{seed}")


def test_lane_d_fixture_orders_match_the_store_orders(store42, monkeypatch):
    """Round 2 (D-1): the fixture-pool orders carry the same SKUs, quantities and prices as the store's orders."""
    import fixtures_loader

    monkeypatch.setattr(fixtures_loader, "_FIXTURES_DIR", store42)
    pool = fixtures_loader.load_orders()
    want = sorted((li["sku"], li["quantity"], Decimal(li["originalUnitPriceSet"]["shopMoney"]["amount"]))
                  for o in _read(store42, STORE_NAME)["orders"] for li in o["lineItems"]["nodes"])
    got = sorted((li.sku, li.quantity, li.unit_price_usd) for o in pool for li in o.line_items)
    assert got == want


@pytest.mark.parametrize("name", [STORE_NAME, HISTORY_NAME, MANIFEST_NAME, "orders.json"])
def test_lane_d_plan_refuses_to_overwrite_its_inputs(name, tmp_path, store42):
    """Round 2 (D-2): --out naming a generator file (directly or through a symlink) is refused, input untouched."""
    import shutil

    data = tmp_path / "s"
    shutil.copytree(store42, data)
    before = tree_digest(data)
    link = tmp_path / "link"
    link.symlink_to(data / name)
    for out in (data / name, link):
        proc = run_cli(plan_argv(data, SANDBOX_SHOP, out), tmp_path)
        assert proc.returncode != 0, out
    assert tree_digest(data) == before
