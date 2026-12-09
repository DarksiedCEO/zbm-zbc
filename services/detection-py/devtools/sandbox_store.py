#!/usr/bin/env python3
"""Lane D devtool: generate a fake store with planted broken-store-flow leaks, or plan its sandbox load.

usage:
  python3 devtools/sandbox_store.py generate --seed N --out DIR [--products N] [--orders N]
                                             [--leak KIND=COUNT ...] [--no-controls] [--repair LEAK_ID ...]
  python3 devtools/sandbox_store.py plan --store DIR --shop ra4p-patbtc-gs.myshopify.com --out PLAN.json
  python3 devtools/sandbox_store.py grade --store DIR --findings FINDINGS.json

``generate`` writes DIR/store.json, history.json, manifest.json and orders.json (fake data; same seed, same bytes).
``plan`` writes a JSON plan of Shopify Admin GraphQL operations for the one approved sandbox shop. Neither command
opens a network connection or executes anything against Shopify. Exit 0 on success, 2 when refused or invalid
(with a one-line reason on stderr, never a traceback). Numbers are plain ASCII digits; limits come from the
generator (``MAX_SEED``, ``MAX_CLEAN_PRODUCTS``, ``MAX_ORDERS``, ``MAX_LEAKS_PER_KIND``, and one menu's capacity).
``grade`` (Lane H) compares broken-store-flow findings (a JSON list, or a scan result with ``findings``) with
DIR/manifest.json and prints the grade as JSON: exit 0 when the findings are exactly the detectable planted leaks
(expected misses listed with their reasons), 1 when they are not, 2 when refused.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pydantic import ValidationError  # noqa: E402

from sandbox_store.canonical import CanonicalError  # noqa: E402
from sandbox_store.generator import MANIFEST_FILE, SUBTYPES, ConfigError, GeneratorConfig, write_store  # noqa: E402
from sandbox_store.grade import GradeInputError, grade  # noqa: E402
from sandbox_store.generator import MAX_CLEAN_PRODUCTS, MAX_LEAKS_PER_KIND, MAX_ORDERS, MAX_SEED  # noqa: E402
from sandbox_store.plan import PlanInvalid, PlanRefused, write_plan  # noqa: E402


class _UsageError(ValueError):
    pass


_ASCII_DIGITS = re.compile(r"[0-9]{1,10}")


def _number(text: str, name: str, top: int) -> int:
    """``text`` as an int in 0..top. Only ASCII digits: no sign, space, underscore, other-script digit or prefix."""
    if _ASCII_DIGITS.fullmatch(text) is None:
        raise _UsageError(f"{name} wants ASCII digits 0-9 only, got {text!r}")
    value = int(text)
    if value > top:
        raise _UsageError(f"{name} must be in 0..{top}, got {value}")
    return value


def _path(text: str, name: str) -> Path:
    if not text.strip():
        raise _UsageError(f"{name} is empty")
    return Path(text)


def _leaks(pairs: list[str] | None) -> dict[str, int]:
    """``KIND=COUNT`` pairs on top of the default (one of each subtype). ``--leak all=0`` clears every kind."""
    leaks = {kind: len(subtypes) for kind, subtypes in SUBTYPES.items()}
    for pair in pairs or []:
        kind, sep, text = pair.partition("=")
        if not sep:
            raise _UsageError(f"--leak wants KIND=COUNT, got {pair!r}")
        count = _number(text, f"--leak {kind}", MAX_LEAKS_PER_KIND)
        if kind == "all":
            leaks = {k: count for k in leaks}
        elif kind in leaks:
            leaks[kind] = count
        else:
            raise _UsageError(f"unknown leak kind {kind!r}; known: all, {', '.join(SUBTYPES)}")
    return leaks


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate", help="write a fake store, its history and its ground-truth manifest")
    gen.add_argument("--seed", required=True, help=f"0..{MAX_SEED}")
    gen.add_argument("--out", required=True)
    gen.add_argument("--products", default="24", help=f"clean products besides planted ones, 0..{MAX_CLEAN_PRODUCTS}")
    gen.add_argument("--orders", default="40", help=f"0..{MAX_ORDERS} (one detection batch)")
    gen.add_argument("--leak", action="append", metavar="KIND=COUNT")
    gen.add_argument("--no-controls", action="store_true", help="plant no look-alike controls")
    gen.add_argument("--repair", action="append", metavar="LEAK_ID",
                     help="the same store after a person repaired this planted leak (manifest leak_id, e.g. L003)")
    pln = sub.add_parser("plan", help="write the sandbox load plan (executes nothing)")
    pln.add_argument("--store", required=True)
    pln.add_argument("--shop", required=True)
    pln.add_argument("--out", required=True)
    grd = sub.add_parser("grade", help="compare broken-store-flow findings with the store's manifest")
    grd.add_argument("--store", required=True)
    grd.add_argument("--findings", required=True)
    return ap


def _grade(store_dir: Path, findings_path: Path) -> int:
    """Print the grade of the findings file against the store's manifest; 0 exact, 1 not exact."""
    manifest = json.loads((store_dir / MANIFEST_FILE).read_text(encoding="utf-8"))
    data = json.loads(findings_path.read_text(encoding="utf-8"))
    findings = data.get("findings") if isinstance(data, dict) else data
    if not isinstance(findings, list) or not all(isinstance(f, dict) for f in findings):
        raise GradeInputError("--findings must hold a list of findings or an object with one under 'findings'")
    result = grade(manifest, findings)
    print(json.dumps(result.as_dict(), indent=2, sort_keys=True))
    return 0 if result.exact else 1


def main(argv: list[str] | None = None) -> int:
    """Run one command. Returns the process exit code."""
    args = _parser().parse_args(argv)
    try:
        if args.command == "generate":
            config = GeneratorConfig(seed=_number(args.seed, "--seed", MAX_SEED),
                                     clean_products=_number(args.products, "--products", MAX_CLEAN_PRODUCTS),
                                     orders=_number(args.orders, "--orders", MAX_ORDERS),
                                     leaks=_leaks(args.leak), controls=not args.no_controls,
                                     repairs=tuple(args.repair or ()))
            write_store(config, _path(args.out, "--out"))
            print(f"fake store written: {args.out} (seed {config.seed})")
            return 0
        if args.command == "grade":
            return _grade(_path(args.store, "--store"), _path(args.findings, "--findings"))
        plan = write_plan(_path(args.store, "--store"), args.shop, _path(args.out, "--out"))
        print(f"plan written: {args.out} ({len(plan['steps'])} steps for {plan['target_shop']}; nothing executed)")
        return 0
    except (_UsageError, ConfigError, PlanRefused, PlanInvalid, CanonicalError, ValidationError, ValueError,
            GradeInputError, KeyError, TypeError, OSError, RecursionError) as exc:
        reason = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        print(f"refused: {reason}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
