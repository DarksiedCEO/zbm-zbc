#!/usr/bin/env python3
"""Write and verify devtools/release_dates.json, the release dates M41 (devtools/modern_code_check.py) reads.

NETWORK: this is the only harness file that goes online, and only from CI (.github/workflows/release-dates.yml for
``generate``; the hygiene-static job for ``verify``). The checker itself never does.

  generate --repo .        add a date for every pin the tree ships from that neither uv.lock nor the snapshot dates;
                           never changes or drops an existing date (the checker fails such a change, strict mode).
                           Exit 1 when any lookup fails: the snapshot stays incomplete and CI's M41-date-unknown
                           keeps failing closed.
  verify --repo . --base REV
                           re-fetch every date added to the snapshot since REV; exit 1 on a mismatch or a failed
                           lookup (an added date is a claim the change makes; this checks it).

Sources (unverified against the live services on Dec 9 2026: the build box had no network; check before relying):
PyPI JSON API ``/pypi/<name>/<version>/json`` (earliest ``upload_time_iso_8601``), crates.io
``/api/v1/crates/<name>/<version>`` (``version.created_at``), the npm registry document ``time[<version>]``, and the
Go module proxy's ``golang.org/toolchain`` ``.info`` ``Time`` (Go 1.21+ only).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

HERE = Path(__file__).resolve().parent
TIMEOUT_S = 20
MAX_BYTES = 32 * 1024 * 1024
USER_AGENT = "zbm-zbc-release-dates/1 (CI; stdlib urllib)"
Fetch = Callable[[str], dict]


def _checker():
    """The harness's CLI module (loaded by path from this directory; it loads its companions the same way)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("modern_code_check", HERE / "modern_code_check.py")
    if spec is None or spec.loader is None:
        raise SystemExit("release_dates: modern_code_check.py is missing next to this file")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["modern_code_check"] = mod
    spec.loader.exec_module(mod)
    return mod


def fetch_json(url: str) -> dict:
    """GET ``url`` as JSON with a deadline, certificate verification on (urllib's default) and a size cap."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        body = resp.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError(f"{url}: response over {MAX_BYTES} bytes")
    return json.loads(body)


def lookup(eco: str, name: str, version: str, fetch: Fetch = fetch_json) -> str:
    """The first-release date (YYYY-MM-DD) of ``name==version`` in ``eco``; raises on any failure."""
    q = urllib.parse.quote
    if eco == "pypi":
        doc = fetch(f"https://pypi.org/pypi/{q(name)}/{q(version)}/json")
        stamps = sorted(u["upload_time_iso_8601"][:10] for u in doc.get("urls", []) if u.get("upload_time_iso_8601"))
        if not stamps:
            raise ValueError(f"pypi {name}=={version}: no uploaded files")
        return stamps[0]
    if eco == "crates":
        return str(fetch(f"https://crates.io/api/v1/crates/{q(name)}/{q(version)}")["version"]["created_at"])[:10]
    if eco == "npm":
        return str(fetch(f"https://registry.npmjs.org/{q(name, safe='@')}")["time"][version])[:10]
    if eco == "go":
        full = version if version.count(".") == 2 else f"{version}.0"
        if tuple(int(x) for x in full.split(".")[:2]) < (1, 21):
            raise ValueError(f"go {version}: before 1.21 there is no golang.org/toolchain module to date it")
        return str(fetch(f"https://proxy.golang.org/golang.org/toolchain/@v/v0.0.1-go{full}.linux-amd64.info")
                   ["Time"])[:10]
    raise ValueError(f"unknown ecosystem {eco}")


def undated_pins(repo: Path) -> dict[str, set[tuple[str, str]]]:
    """{ecosystem: {(name, version)}} for every pin in the tree that uv.lock does not date."""
    mcc = _checker()
    pins, uv_dates = [], {}
    for rel in mcc.tree_files(repo):
        kind = mcc._kind(rel)
        text = mcc._read_text(repo, rel) if kind else None
        if text is None:
            continue
        if kind == "uv.lock":
            uv_dates.update(mcc.uv_lock_dates(rel, text)[0])
        else:
            pins += mcc.check_text(rel, kind, text, lambda r: mcc._read_text(repo, r))[1]
    out: dict[str, set[tuple[str, str]]] = {"pypi": set(), "crates": set(), "npm": set(), "go": set()}
    for p in pins:
        if (p.name, p.version) in uv_dates:
            continue
        eco, _, name = p.name.partition(":") if ":" in p.name else ("go" if p.name == "go" else "pypi", "", p.name)
        out[eco].add((name, p.version))
    return out


def entry_key(eco: str, name: str, version: str) -> str:
    """The snapshot key: ``name==version``, or the bare version for Go."""
    return version if eco == "go" else f"{name}=={version}"


def generate(repo: Path, snapshot: dict, fetch: Fetch = fetch_json) -> list[str]:
    """Add missing dates to ``snapshot`` in place; return the lookups that failed."""
    errors = []
    for eco, items in undated_pins(repo).items():
        dates = snapshot["dates"].setdefault(eco, {})
        for name, version in sorted(items):
            key = entry_key(eco, name, version)
            if key in dates:
                continue
            try:
                dates[key] = lookup(eco, name, version, fetch)
            except (OSError, ValueError, KeyError, TypeError) as e:
                errors.append(f"{eco} {key}: {type(e).__name__}: {e}")
    return errors


def verify(base_dates: dict, head_dates: dict, fetch: Fetch = fetch_json) -> list[str]:
    """Re-fetch every date in ``head_dates`` absent from ``base_dates``; return mismatches and failures."""
    errors = []
    for eco, entries in head_dates.items():
        for key, claimed in sorted(entries.items()):
            if key in base_dates.get(eco, {}):
                continue
            name, _, version = key.partition("==") if eco != "go" else ("go", "", key)
            try:
                actual = lookup(eco, name, version, fetch)
            except (OSError, ValueError, KeyError, TypeError) as e:
                errors.append(f"{eco} {key}: lookup failed: {type(e).__name__}: {e}")
                continue
            if actual != claimed:
                errors.append(f"{eco} {key}: the snapshot claims {claimed}, the registry says {actual}")
    return errors


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint: ``generate`` and ``verify`` (see the module docstring)."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("cmd", choices=("generate", "verify"))
    ap.add_argument("--repo", default=str(HERE.parent))
    ap.add_argument("--base", help="verify: the commit whose snapshot is trusted")
    ap.add_argument("--out", help="generate: where to write (default: <repo>/devtools/release_dates.json)")
    a = ap.parse_args(argv)
    repo = Path(a.repo).resolve()
    mcc = _checker()
    path = repo / mcc.supply.SNAPSHOT_REL
    try:   # a regular file at its fixed path, HEAD and base (harness-4, AEGIS rr-supply-chain-a1805e2)
        text = mcc.guard.regular_head_text(repo, mcc.supply.SNAPSHOT_REL)
        if a.cmd == "verify" and a.base:
            mcc.guard.check_base_regular(repo, mcc._resolve_base(repo, a.base), mcc.supply.SNAPSHOT_REL)
    except mcc.guard.TrustFileError as e:
        print(f"release_dates: {e}; failing closed", file=sys.stderr)
        return 2
    try:
        head = json.loads(text) if text else {"dates": {}}
        mcc.supply.parse_snapshot(json.dumps(head), str(path))
    except (json.JSONDecodeError, mcc.supply.SnapshotError) as e:
        print(f"release_dates: {e}", file=sys.stderr)
        return 2
    if a.cmd == "generate":
        errors = generate(repo, head)
        head["generated"] = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "by": "release_dates.py generate",
                             "complete": not errors}
        Path(a.out or path).write_text(json.dumps(head, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    else:
        if not a.base:
            ap.error("verify needs --base")
        base_text = mcc._base_reader(repo, mcc._resolve_base(repo, a.base))(mcc.supply.SNAPSHOT_REL)
        base = json.loads(base_text).get("dates", {}) if base_text else {}
        errors = verify(base, head["dates"])
    for e in errors:
        print(f"release_dates: {e}")
    print(f"release_dates {a.cmd}: {len(errors)} problem(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
