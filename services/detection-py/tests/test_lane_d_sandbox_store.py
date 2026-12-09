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
from pathlib import Path

import pytest

from _lane_d_graphql import GraphQLSyntaxError, parse_executable
from _lane_d_privacy import scan_text, scan_tree

SERVICE = Path(__file__).resolve().parents[1]
SANDBOX_SHOP = "ra4p-patbtc-gs.myshopify.com"

# ---- CLI binding (the only builder-specific part) ------------------------------------------------------------
CLI_MODULE = "sandbox_store"


def gen_argv(seed: int, out: Path) -> list[str]:
    return ["generate", "--seed", str(seed), "--out", str(out)]


def plan_argv(data: Path, shop: str, out: Path) -> list[str]:
    return ["plan", "--data", str(data), "--shop", shop, "--out", str(out)]


MANIFEST_NAME = "manifest.json"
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
    runpy.run_module(sys.argv[0], run_name="__main__", alter_sys=True)
""")


def run_cli(args: list[str], tmp: Path) -> subprocess.CompletedProcess:
    """Run the real CLI module as ``__main__`` in a fresh interpreter with every socket refused and recorded."""
    mark = tmp / "socket-attempts.log"
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONPATH": str(SERVICE / "src"),
           "PYTHONHASHSEED": "random", "LANG": "C.UTF-8", "HOME": str(tmp)}
    proc = subprocess.run([sys.executable, "-I", "-c", _GUARD, str(mark), CLI_MODULE, *args], cwd=SERVICE,
                          env={**env, "PYTHONSAFEPATH": "1"}, capture_output=True, text=True, timeout=120)
    assert not mark.exists(), f"the CLI tried to open a socket: {args}\n{proc.stderr}"
    return proc


def generate(seed: int, out: Path, tmp: Path) -> Path:
    proc = run_cli(gen_argv(seed, out), tmp)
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
                lk = str(k).lower()
                is_money = ("price" in lk or "amount" in lk or lk.endswith("_usd")) and not isinstance(v, (dict, list))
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

def test_lane_d_privacy_scanner_is_not_vacuous():
    for planted, rule in (("buyer@gmail.com", "email_domain"), ("310-867-5309", "phone"),
                          ("4111 1111 1111 1111", "card"), ("1600 Pennsylvania Avenue", "street_address")):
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


def plan_operations(plan_file: Path) -> list[tuple[str, dict]]:
    """(document text, variables) for every planned operation. Binding: adjusted to the builder's plan format."""
    raw = plan_file.read_text(encoding="utf-8")
    obj = json.loads(raw)
    steps = obj["operations"] if isinstance(obj, dict) else obj
    return [(s["mutation"] if "mutation" in s else s["query"], s.get("variables", {})) for s in steps]


def test_lane_d_plan_parses_as_graphql_and_is_mutations_only(plan42):
    ops = plan_operations(plan42)
    assert ops, "empty plan"
    for text, variables in ops:
        try:
            parsed = parse_executable(text)
        except GraphQLSyntaxError as e:
            pytest.fail(f"plan step is not valid GraphQL: {e}\n{text[:400]}")
        assert len(parsed) == 1 and parsed[0].kind == "mutation", text[:200]
        declared = set(re.findall(r"\$([_A-Za-z][_0-9A-Za-z]*)\s*:", text.split("{", 1)[0]))
        used = set(re.findall(r"\$([_A-Za-z][_0-9A-Za-z]*)", text.split("{", 1)[1]))
        assert used <= declared, f"undeclared variables {used - declared}"
        assert set(variables) <= declared, f"variables not declared by the operation: {set(variables) - declared}"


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
