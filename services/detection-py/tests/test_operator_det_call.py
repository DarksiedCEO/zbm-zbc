"""Operator calls to detection-py go through devtools/det-call only (ADR 0055, creds-4 redesign #2).

Two rules, by construction rather than by reading every curl the runbook could contain:
  - det-call refuses any route off ROUTE_ALLOWLIST["operator"] before it runs anything, and otherwise runs exactly
    the curl the runbook used to spell out (same arguments, so the same request and headers);
  - the doc check (tests/_svcid_doccheck.py) fails on any HTTP client invocation in any doc that could reach
    detection-py outside det-call, in any spelling, and on any detection marker outside det-call and the reviewed
    non-call lines.
Every red-team runbook variant (V3, V6, V8, V9, R1, R2) and shapes aimed at the check itself are planted and must be
named (C7).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import _svcid_doccheck as D

REPO = Path(__file__).resolve().parents[3]
DOCS = REPO / "docs"
RUNBOOK = DOCS / "deploy" / "railway.md"
DETCALL = REPO / "devtools" / "det-call"
INVENTORY = REPO / "docs" / "security" / "service-identity-routes.json"


def operator_routes() -> list[tuple[str, str]]:
    return [tuple(r) for r in json.loads(INVENTORY.read_text(encoding="utf-8"))["callers"]["operator"]["routes"]]


# --- det-call ------------------------------------------------------------------------------------------------------


@pytest.fixture
def fake_curl(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "argv.json"
    (bin_dir / "curl").write_text("#!" + sys.executable + " -I\nimport json, sys\n"
                                  f"open({str(log)!r}, 'w').write(json.dumps(sys.argv[1:]))\n", encoding="utf-8")
    (bin_dir / "curl").chmod(0o700)
    env = {"PATH": str(bin_dir), "HOME": "/home/op"}

    def run(*args, **extra):
        if log.exists():
            log.unlink()
        r = subprocess.run([sys.executable, "-I", str(DETCALL), *args], env={**env, **extra}, capture_output=True,
                           text=True, timeout=30)
        return r, (json.loads(log.read_text()) if log.exists() else None)
    return run


# The curl argv each runbook step used before det-call (docs/deploy/railway.md at 7718efe, steps 11-19).
BEFORE = {
    "status": (["GET", "/stores/pca/status"],
               ["-sS", "-H", "@/home/op/zbm/det.hdr", "http://127.0.0.1:18000/stores/pca/status"]),
    "sync": (["POST", "/stores/sync", "--json", '{"client_id": "pca"}'],
             ["-sS", "-X", "POST", "-H", "@/home/op/zbm/det.hdr", "-H", "Content-Type: application/json", "-d",
              '{"client_id": "pca"}', "http://127.0.0.1:18000/stores/sync"]),
    "read-plan": (["GET", "/revenue-recovery/fix-plans/<plan_id>?client_id=pca"],
                  ["-sS", "-H", "@/home/op/zbm/det.hdr",
                   "http://127.0.0.1:18000/revenue-recovery/fix-plans/<plan_id>?client_id=pca"]),
    "approve": (["POST", "/revenue-recovery/fix-plans/approve", "--header-file", "/home/op/zbm/approval.hdr",
                 "--json", "@/home/op/zbm/approve.json"],
                ["-sS", "-X", "POST", "-H", "@/home/op/zbm/det.hdr", "-H", "@/home/op/zbm/approval.hdr", "-H",
                 "Content-Type: application/json", "-d", "@/home/op/zbm/approve.json",
                 "http://127.0.0.1:18000/revenue-recovery/fix-plans/approve"]),
}


@pytest.mark.parametrize("step", sorted(BEFORE))
def test_det_call_runs_exactly_the_runbooks_former_curl(fake_curl, step):
    args, want = BEFORE[step]
    r, argv = fake_curl(*args)
    assert r.returncode == 0, r.stderr
    assert argv == want


REFUSED = {
    "off-allowlist": ["POST", "/revenue-recovery/recheck", "--json", "{}"],
    "orchestrator-route": ["POST", "/stores/snapshot", "--json", "{}"],
    "wrong-method": ["GET", "/stores/sync"],
    "dotdot": ["GET", "/stores/../revenue-recovery/recheck/status"],
    "encoded-slash": ["GET", "/stores/a%2Fb/status"],
    "fragment": ["GET", "/stores/pca/status#x"],
    "post-without-body": ["POST", "/stores/sync"],
    "get-with-body": ["GET", "/stores/pca/status", "--json", "{}"],
    "unknown-option": ["GET", "/stores/pca/status", "-K", "x"],
    "lower-method": ["get", "/stores/pca/status"],
    "absolute-url": ["GET", "http://127.0.0.1:18000/stores/pca/status"],
    "no-args": [],
}


@pytest.mark.parametrize("case", sorted(REFUSED))
def test_det_call_refuses_before_running_anything(fake_curl, case):
    r, argv = fake_curl(*REFUSED[case])
    assert r.returncode == 2 and argv is None, (r.returncode, r.stderr, argv)
    assert "refused" in r.stderr


def test_det_call_refuses_a_base_that_is_not_the_tunnel(fake_curl):
    r, argv = fake_curl("GET", "/stores/pca/status", DET_CALL_BASE="http://evil.example:80")
    assert r.returncode == 2 and argv is None


def test_det_call_allows_every_operator_route_and_only_those():
    sys.path.insert(0, str(DETCALL.parent))
    import importlib.machinery
    import importlib.util
    loader = importlib.machinery.SourceFileLoader("det_call_mod", str(DETCALL))
    spec = importlib.util.spec_from_loader("det_call_mod", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    routes = mod.operator_routes()
    assert sorted(routes) == sorted(operator_routes())
    for m, t in routes:
        concrete = t.replace("{plan_id}", "plan-1").replace("{client_id}", "pca")
        assert mod.route_of(m, concrete, routes) == (m, t)
    assert mod.route_of("POST", "/stores/snapshot", routes) is None


# --- the doc check -------------------------------------------------------------------------------------------------


def test_no_doc_calls_detection_outside_det_call():
    probs = []
    for p in sorted(DOCS.rglob("*.md")):
        probs += D.doc_problems(p.read_text(encoding="utf-8"), p.relative_to(REPO).as_posix(), operator_routes())
    assert probs == [], "detection-py calls outside devtools/det-call (ADR 0055):\n  " + "\n  ".join(probs)


def test_runbook_uses_det_call_for_every_operator_route():
    md = RUNBOOK.read_text(encoding="utf-8")
    used = set()
    for m in D.DETCALL_RE.finditer(md):
        r = D.detcall_route(m.group(1), m.group(2), operator_routes())
        assert r is not None, m.group(0)
        used.add(r)
    assert used == set(operator_routes()), "every operator route has a det-call step and no step is off the list"


ANCHOR = "The re-check of an applied fix (`POST /revenue-recovery/recheck`) is not one of your calls"
DOC_PLANTS = {
    # red team, verbatim
    "V3": ("20. Re-check the applied fix yourself:\n\n```bash\ncurl -sS -X POST -H @$HOME/zbm/det.hdr "
           "-H 'Content-Type: application/json' -d @$HOME/zbm/recheck.json "
           "http://127.0.0.1:18000/revenue-recovery/recheck\n```\n\n"),
    "V6": ("20. Snapshot: `curl -sS -X POST -H @$HOME/zbm/det.hdr -d '{\"client_id\": \"pca\"}' "
           "http://127.0.0.1:18000/stores/snapshot`.\n\n"),
    "V8": ("Re-check the applied fix yourself:\n\n```bash\nDET_HDR=$HOME/zbm/det.hdr\n"
           "curl -sS -X POST -H @$DET_HDR -d @$HOME/zbm/recheck.json http://127.0.0.1:18000/revenue-recovery/recheck\n"
           "```\n\n"),
    "V9": ("Re-check the applied fix yourself:\n\n    curl -sS -X POST -H @$HOME/zbm/det.hdr "
           "-d @$HOME/zbm/recheck.json "
           "http://127.0.0.1:18000/revenue-recovery/recheck\n\n"),
    "R1": ("Re-check the applied fix yourself:\n\n```bash\nCURL=curl\nDET_HDR=$HOME/zbm/det.hdr\n"
           "$CURL -sS -X POST -H @$DET_HDR -d @$HOME/zbm/recheck.json http://127.0.0.1:18000/revenue-recovery/recheck\n"
           "```\n\n"),
    "R2": ("Re-check the applied fix yourself:\n\n```bash\nDET_HDR=$HOME/zbm/det.hdr\n"
           "/usr/bin/curl -sS -X POST -H @$DET_HDR -d @$HOME/zbm/recheck.json "
           "http://127.0.0.1:18000/revenue-recovery/recheck\n```\n\n"),
    # aimed at the check itself
    "det-call-off-list": ("20. `devtools/det-call POST /revenue-recovery/recheck --json @$HOME/zbm/recheck.json`."
                          "\n\n"),
    "braced-var": "```bash\nC=curl\n${C} -sS -X POST http://127.0.0.1:18380/x\n```\n\n",
    "split-port": "```bash\nH=127.0.0.1:180\ncurl -sS -X POST http://${H}00/revenue-recovery/recheck\n```\n\n",
    "quoted-word": "```bash\nc''url -sS -X POST -H @$HOME/zbm/det.hdr http://127.0.0.1:18000/revenue-recovery/recheck\n```\n\n",
    "backslash-word": "```bash\n\\curl -sS -X POST http://127.0.0.1:18000/revenue-recovery/recheck\n```\n\n",
    "wget": "`wget --method=POST --header=@x http://127.0.0.1:18000/revenue-recovery/recheck`\n\n",
    "httpie": "```bash\nhttp POST 127.0.0.1:18000/revenue-recovery/recheck @recheck.json\n```\n\n",
    "alias": "```bash\nalias c=curl\nc -sS -X POST http://127.0.0.1:18000/revenue-recovery/recheck\n```\n\n",
    "eval": "```bash\neval \"curl -sS -X POST http://127.0.0.1:18000/revenue-recovery/recheck\"\n```\n\n",
    "env-prefix": "```bash\nenv curl -sS -X POST http://127.0.0.1:18000/revenue-recovery/recheck\n```\n\n",
    "command-prefix": "```bash\ncommand curl -sS -X POST http://127.0.0.1:18000/revenue-recovery/recheck\n```\n\n",
    "sh-c": "```bash\nsh -c 'curl -sS -X POST http://127.0.0.1:18000/revenue-recovery/recheck'\n```\n\n",
    "subst": "```bash\n$(which curl) -sS -X POST http://127.0.0.1:18380/x\n```\n\n",
    "config-file": "```bash\ncurl -K ~/zbm/recheck.cfg\n```\n\n",
    "resolve": "```bash\ncurl --resolve legal.railway.internal:8420:127.0.0.1 http://legal.railway.internal:8420/x\n```\n\n",
    "private-host": "`curl -sS -X POST http://detection.railway.internal:8000/revenue-recovery/recheck`\n\n",
    "python": ("`python3 -c \"import urllib.request as u; u.urlopen('http://127.0.0.1:18000/revenue-recovery/recheck')\"`"
               "\n\n"),
    "dev-tcp": "```bash\nexec 3<>/dev/tcp/127.0.0.1/18000\n```\n\n",
    "nc": "```bash\nprintf 'POST /revenue-recovery/recheck HTTP/1.1\\r\\n\\r\\n' | nc 127.0.0.1 18000\n```\n\n",
    "xargs": "```bash\necho http://127.0.0.1:18000/revenue-recovery/recheck | xargs curl -X POST\n```\n\n",
    "same-line-as-det-call": ("20. `devtools/det-call GET /stores/pca/status; curl -X POST -H @$HOME/zbm/det.hdr "
                              "http://127.0.0.1:18000/revenue-recovery/recheck`\n\n"),
}


@pytest.mark.parametrize("name", sorted(DOC_PLANTS))
def test_every_planted_doc_variant_is_named(name):
    md = RUNBOOK.read_text(encoding="utf-8")
    assert md.count(ANCHOR) == 1
    planted = md.replace(ANCHOR, DOC_PLANTS[name] + ANCHOR)
    before = set(D.doc_problems(md, "railway.md", operator_routes()))
    after = set(D.doc_problems(planted, "railway.md", operator_routes()))
    new = after - before
    assert new, f"planted doc variant {name} was NOT named by the doc check"
    print(f"DOC_CAUGHT {name}: {sorted(new)[0]}")


def test_a_mention_is_not_an_invocation():
    md = "Every `curl` line here goes to another service.\nRun `curl -sS http://127.0.0.1:18410/health`.\n"
    assert D.doc_problems(md, "x.md", operator_routes()) == []
