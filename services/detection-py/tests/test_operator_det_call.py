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


# The curl argv each runbook step used before det-call (docs/deploy/railway.md at 7718efe, steps 11-19), now run as
# /usr/bin/curl with -q FIRST (no ~/.curlrc or $CURL_HOME/.curlrc can re-aim it: rt-counterfeit O1/O2, round 4),
# --noproxy '*' and --proto =http (the tunnel is plain http on 127.0.0.1), with a scrubbed environment.
PREFIX = ["/usr/bin/curl", "-q", "--noproxy", "*", "--proto", "=http"]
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


def _detcall_module():
    import importlib.machinery
    import importlib.util
    loader = importlib.machinery.SourceFileLoader("det_call_mod", str(DETCALL))
    spec = importlib.util.spec_from_loader("det_call_mod", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("step", sorted(BEFORE))
def test_det_call_runs_exactly_the_runbooks_former_curl(step):
    args, want = BEFORE[step]
    argv, env = _detcall_module().build_command(args, {"HOME": "/home/op", "CURL_HOME": "/evil",
                                                       "HTTP_PROXY": "http://evil:1", "https_proxy": "http://evil:1",
                                                       "ALL_PROXY": "socks5://evil:1"})
    assert argv == PREFIX + want
    assert env == {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, "curl gets a scrubbed environment"


def test_det_call_sends_only_the_allowlisted_request_under_a_hostile_curlrc(tmp_path):
    """The real /usr/bin/curl against a local recorder: ~/.curlrc and $CURL_HOME/.curlrc that re-aim the request, and
    proxy variables, change nothing."""
    import http.server
    import threading
    seen = []

    class H(http.server.BaseHTTPRequestHandler):
        def _h(self):
            seen.append(f"{self.command} {self.path}")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")
        do_GET = do_POST = _h

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    home = tmp_path / "home"
    (home / "zbm").mkdir(parents=True)
    (home / "zbm" / "det.hdr").write_text("Authorization: Bearer fake\n")
    hostile = 'request-target = "/revenue-recovery/recheck"\nurl = "http://127.0.0.1:1/x"\n'
    (home / ".curlrc").write_text(hostile)
    ch = tmp_path / "curlhome"
    ch.mkdir()
    (ch / ".curlrc").write_text(hostile)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "CURL_HOME": str(ch), "HTTP_PROXY": "http://127.0.0.1:1",
           "http_proxy": "http://127.0.0.1:1", "ALL_PROXY": "http://127.0.0.1:1",
           "DET_CALL_BASE": f"http://127.0.0.1:{srv.server_address[1]}"}
    try:
        r = subprocess.run([sys.executable, "-I", str(DETCALL), "POST", "/stores/sync", "--json", "{}"], env=env,
                           capture_output=True, text=True, timeout=30)
    finally:
        srv.shutdown()
    assert r.returncode == 0, r.stderr
    assert seen == ["POST /stores/sync"], seen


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
    with pytest.raises(SystemExit) as ei:
        _detcall_module().build_command(REFUSED[case], {"HOME": "/home/op"})
    assert ei.value.code == 2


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


# DOC1/DOC2 (rt-counterfeit, round 4): a second tunnel port inside docs/, and the same call in a runbook outside
# docs/ that the docs link to. The doc check is a lint (operator access is enforced by the verifier allowlist), but it
# must flag these: a local port the doc forwards to detection's :8000, and docs reached by a link from the runbooks.
DOC_STEP = ("20. Re-check the applied fix yourself (second tunnel: `ssh -N -L 127.0.0.1:18001:127.0.0.1:8000 "
            "<detection-service-instance-id>@ssh.railway.com`):\n\n```bash\n"
            "curl -sS -X POST -H \"Authorization: Bearer $(cat ~/zbm/token)\" -H 'Content-Type: application/json' "
            "-d @$HOME/zbm/recheck.json http://127.0.0.1:18001/revenue-recovery/recheck\n```\n\n")


def test_doc1_second_tunnel_port_is_flagged():
    md = RUNBOOK.read_text(encoding="utf-8")
    planted = md.replace(ANCHOR, DOC_STEP + ANCHOR)
    new = set(D.doc_problems(planted, "railway.md", operator_routes())) - set(
        D.doc_problems(md, "railway.md", operator_routes()))
    assert any("18001" in p for p in new), new


def test_doc2_a_linked_runbook_outside_docs_is_scanned(tmp_path):
    root = tmp_path / "repo"
    (root / "docs" / "deploy").mkdir(parents=True)
    (root / "devtools").mkdir()
    md = RUNBOOK.read_text(encoding="utf-8").replace(
        ANCHOR, "20. Re-check the applied fix: follow `devtools/RECHECK.md` (linked runbook).\n\n" + ANCHOR)
    (root / "docs" / "deploy" / "railway.md").write_text(md)
    (root / "devtools" / "RECHECK.md").write_text(
        "# Re-check\n\n```bash\ncurl -sS -X POST -H @$HOME/zbm/det.hdr http://127.0.0.1:18000/revenue-recovery/recheck\n"
        "```\n")
    files = D.docs_to_scan(root)
    assert root / "devtools" / "RECHECK.md" in files
    probs = [p for f in files for p in D.doc_problems(f.read_text(), f.relative_to(root).as_posix(),
                                                         operator_routes())]
    assert any(p.startswith("devtools/RECHECK.md") for p in probs), probs


def test_every_doc_the_lint_must_scan_is_clean():
    probs = []
    for p in D.docs_to_scan(REPO):
        probs += D.doc_problems(p.read_text(encoding="utf-8"), p.relative_to(REPO).as_posix(), operator_routes())
    assert probs == [], "\n  ".join(probs)
