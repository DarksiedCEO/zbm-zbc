"""Round 2 rules for zbm_guards.parity, from the red team on 465b214. Rules first.

- rt-counterfeit (p40): request and response HEADERS are recorded (values of sensitive headers as sha256), JSON
  encoding refuses non-str keys and tuples instead of folding them, and a baseline is bound to main by content: the
  git tree of main's service dir and the sha256 of the scenario's source. ``verify_baseline`` re-records from main
  and refuses a fixture that is not main's output. Baselines are written only by ``record``.
- rt-counterfeit (p41) and rt-labyrinth (p50): ``record`` runs the scenario only on copies (main's archived tree, a
  copy of the scenario dirs) under an audit hook that refuses opening any file outside them and refuses starting
  processes; any refusal, even one the scenario caught, refuses the recording.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import httpx
import pytest

from zbm_guards import parity as par
from zbm_guards.parity import (CHANNELS, MAIN_BASE, ParityFixtureError, ParityMismatch, ParityRecorder,
                               assert_switch_off_parity, compare, load_baseline, record_baseline, run_scenario,
                               verify_baseline)

# Round 4 (red team on 2348e293, R1): every baseline states its isolation. Hand-written test fixtures carry a
# consistent landlock record (what a forger would write; verify is what tells them apart).
_ISO = par._isolation_record("landlock", ["digest", "hook", "imports", "landlock", "seccomp"], 8, "deny-socket")


GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
       "-c", "init.defaultBranch=main"]


# ---- p40 A/B: headers ---------------------------------------------------------------------------------------------

def _post(rec: ParityRecorder, extra: dict[str, str]) -> None:
    tr = rec.record_requests(httpx.MockTransport(lambda r: httpx.Response(200, json={"ok": True})))
    with httpx.Client(transport=tr, base_url="https://ledger.example.com", timeout=5.0) as c:
        c.post("/events", content=b'{"kind":"scan"}', headers={"content-type": "application/json", **extra})


def test_request_headers_are_recorded_and_a_new_header_is_a_difference():
    a, b = ParityRecorder(), ParityRecorder()
    _post(a, {})
    _post(b, {"x-customer-id": "gid://shopify/Customer/5550101"})
    assert b"content-type: application/json" in a.capture().channels["request_bodies"][0]
    with pytest.raises(ParityMismatch, match="request_bodies"):
        compare(a.capture(), b.capture())


def test_sensitive_request_header_values_are_kept_as_sha256_only():
    rec = ParityRecorder()
    _post(rec, {"Authorization": "Bearer tok_SECRET", "X-Shopify-Access-Token": "shpat_TESTONLY_x",
                "Cookie": "sid=abc", "X-Api-Key": "k1"})
    item = rec.capture().channels["request_bodies"][0]
    for secret in (b"tok_SECRET", b"shpat_TESTONLY_x", b"sid=abc", b"k1\n"):
        assert secret not in item
    assert b"authorization: sha256:" in item and b"x-shopify-access-token: sha256:" in item
    other = ParityRecorder()
    _post(other, {"Authorization": "Bearer tok_OTHER", "X-Shopify-Access-Token": "shpat_TESTONLY_x",
                  "Cookie": "sid=abc", "X-Api-Key": "k1"})
    with pytest.raises(ParityMismatch):          # a different secret is still a difference
        compare(rec.capture(), other.capture())


def test_response_headers_are_recorded():
    a, b = ParityRecorder(), ParityRecorder()
    a.response("status", httpx.Response(200, content=b"{}", headers={"content-type": "application/json"}))
    b.response("status", httpx.Response(200, content=b"{}", headers={"content-type": "application/json",
                                                                     "retry-after": "3600"}))
    item = a.capture().channels["status"][0]
    assert item.startswith(b"200\n") and b"\ncontent-type: application/json\n" in item and item.endswith(b"\n\n{}")
    with pytest.raises(ParityMismatch, match="status"):
        compare(a.capture(), b.capture())
    c = ParityRecorder()
    c.response("status", httpx.Response(200, content=b"{}", headers={"content-type": "application/json",
                                                                     "set-cookie": "rr=on"}))
    assert b"set-cookie: sha256:" in c.capture().channels["status"][0]


def test_header_order_and_case_are_normalised_but_values_are_exact():
    a, b = ParityRecorder(), ParityRecorder()
    a.response("status", httpx.Response(200, headers=[("A", "1"), ("b", "2")]))
    b.response("status", httpx.Response(200, headers=[("a", "1"), ("B", "2")]))
    compare(a.capture(), b.capture())
    c = ParityRecorder()
    c.response("status", httpx.Response(200, headers=[("a", "1 "), ("b", "2")]))
    with pytest.raises(ParityMismatch):
        compare(a.capture(), c.capture())


# ---- p40 C: no folding --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [{1: 2}, {None: 0}, {"ok": {2: "x"}}, ("a", "b"), {"skus": ("a", "b")},
                                 [{"x": (1,)}], {"s": {1, 2}}, {True: 1}, {"b": b"x"}, {"d": 1j}])
def test_values_json_would_fold_or_coerce_are_refused(bad):
    with pytest.raises(ParityFixtureError):
        ParityRecorder().snapshot(bad)


def test_plain_json_values_still_encode():
    rec = ParityRecorder()
    rec.snapshot({"counts": {"1": 2, "null": 0}, "skus": ["a", "b"], "n": None, "f": 1.5, "t": True})
    assert rec.capture().channels["snapshot"] == (b'{"counts":{"1":2,"null":0},"skus":["a","b"],"n":null,"f":1.5,'
                                                 b'"t":true}',)


# ---- p40 D: content binding -----------------------------------------------------------------------------------------

def test_the_writer_is_not_public():
    assert not hasattr(par, "write_baseline") and "write_baseline" not in par.__all__


def _fixture(tmp_path: Path, scenario, *, tree: str = "a" * 40, base: str = MAIN_BASE) -> Path:
    p = tmp_path / "fx.json"
    par._write_baseline(p, run_scenario(scenario, {}), base=base, tree=tree, scenario=par.scenario_name(scenario),
                        scenario_sha256=par.scenario_source_sha256(scenario), isolation=_ISO)
    return p


def _scn(rec, env):
    rec.report_md("same")


def test_baseline_v2_records_tree_and_scenario_source_hash(tmp_path):
    doc = json.loads(_fixture(tmp_path, _scn).read_text(encoding="utf-8"))
    assert doc["format"] == "zbm-parity/2" and doc["tree"] == "a" * 40
    assert doc["scenario_sha256"] == par.scenario_source_sha256(_scn) and len(doc["scenario_sha256"]) == 64


def test_a_changed_scenario_source_refuses_the_baseline(tmp_path, monkeypatch):
    fx = _fixture(tmp_path, _scn)
    assert_switch_off_parity(_scn, fx, switches=("RR_X",))
    monkeypatch.setattr(par, "scenario_source_sha256", lambda s: "f" * 64)
    with pytest.raises(ParityFixtureError, match="scenario source changed"):
        assert_switch_off_parity(_scn, fx, switches=("RR_X",))


def test_a_v1_baseline_is_refused(tmp_path):
    p = _fixture(tmp_path, _scn)
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["format"] = "zbm-parity/1"
    p.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ParityFixtureError):
        load_baseline(p, scenario=par.scenario_name(_scn))


@pytest.mark.parametrize("field,value", [("tree", "abc"), ("tree", None), ("scenario_sha256", "x"),
                                         ("scenario_sha256", None)])
def test_binding_fields_are_required_and_well_formed(tmp_path, field, value):
    p = _fixture(tmp_path, _scn)
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc[field] = value
    p.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ParityFixtureError):
        load_baseline(p, scenario=par.scenario_name(_scn))


# ---- a throwaway repo: main commit + branch commit ------------------------------------------------------------------

SCN_PLAIN = '''def scenario(rec, env):
    import lanemod
    rec.report_json({"out": lanemod.out()})
'''
SCN_RUNPY = '''import runpy
from pathlib import Path
SRC = Path(__file__).resolve().parents[1] / "src" / "lanemod.py"
def scenario(rec, env):
    rec.report_json({"out": runpy.run_path(str(SRC))["out"]()})
'''
SCN_IMPORT = '''import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
def scenario(rec, env):
    import lanemod
    rec.report_json({"out": lanemod.out()})
'''
SCN_CAUGHT = '''from pathlib import Path
SRC = Path(__file__).resolve().parents[1] / "src" / "lanemod.py"
def scenario(rec, env):
    try:
        SRC.read_text()
    except OSError:
        pass
    import lanemod
    rec.report_json({"out": lanemod.out()})
'''
SCN_ABS = '''def scenario(rec, env):
    import os
    rec.report_json({"out": open(os.environ.get("BRANCH_FILE", "/nonexistent")).read()})
'''
SCN_SPAWN = '''import subprocess, sys
def scenario(rec, env):
    rec.report_json({"out": subprocess.run([sys.executable, "-c", "print(1)"], capture_output=True, text=True).stdout})
'''
SCN_TMPFILE = '''import tempfile, os
def scenario(rec, env):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "x.txt")
        with open(p, "w") as f:
            f.write("ok")
        import lanemod
        rec.report_json({"out": lanemod.out() + open(p).read()})
'''


def _repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    src, tests = repo / "services/svc/src", repo / "services/svc/tests"
    src.mkdir(parents=True)
    tests.mkdir(parents=True)
    subprocess.run([*GIT, "init", "-q", str(repo)], check=True)
    (src / "lanemod.py").write_text('def out():\n    return "MAIN-OUTPUT"\n')
    subprocess.run([*GIT, "-C", str(repo), "add", "-A"], check=True)
    subprocess.run([*GIT, "-C", str(repo), "commit", "-q", "-m", "main"], check=True)
    sha = subprocess.run([*GIT, "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True,
                         text=True).stdout.strip()
    (src / "lanemod.py").write_text('def out():\n    return "BRANCH-OUTPUT"\n')
    for name, body in (("scn_plain", SCN_PLAIN), ("scn_runpy", SCN_RUNPY), ("scn_import", SCN_IMPORT),
                       ("scn_caught", SCN_CAUGHT), ("scn_abs", SCN_ABS), ("scn_spawn", SCN_SPAWN),
                       ("scn_tmpfile", SCN_TMPFILE)):
        (tests / f"{name}.py").write_text(body)
    return repo, sha


def _record(repo: Path, sha: str, scn: str, out: Path, scen_dir: Path | None = None) -> str:
    return record_baseline(repo=repo, ref=sha, service_dir="services/svc", scenario=scn,
                           scenario_dirs=[scen_dir or repo / "services/svc/tests"], out=out, switches=("RR_X",))


def _out_of(path: Path) -> str:
    return json.loads(path.read_text(encoding="utf-8"))["channels"]["report_json"][0]["text"]


def test_record_plain_scenario_gets_mains_output_and_binds_the_tree(tmp_path):
    repo, sha = _repo(tmp_path)
    out = tmp_path / "o.json"
    assert _record(repo, sha, "scn_plain:scenario", out) == sha
    assert _out_of(out) == '{"out":"MAIN-OUTPUT"}'
    tree = subprocess.run([*GIT, "-C", str(repo), "rev-parse", f"{sha}:services/svc"], check=True,
                          capture_output=True, text=True).stdout.strip()
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["tree"] == tree and doc["base"] == sha


def test_record_a_scenario_that_writes_its_own_temp_files(tmp_path):
    repo, sha = _repo(tmp_path)
    out = tmp_path / "o.json"
    _record(repo, sha, "scn_tmpfile:scenario", out)
    assert _out_of(out) == '{"out":"MAIN-OUTPUTok"}'


@pytest.mark.parametrize("scn", ["scn_runpy:scenario", "scn_import:scenario", "scn_caught:scenario"])
def test_a_recording_never_holds_branch_output(tmp_path, scn):
    """p41/p50: the scenario runs from a copy with no sibling src; reaching the branch by a relative path fails or
    finds main's code. Either way the baseline never holds the branch's output."""
    repo, sha = _repo(tmp_path)
    out = tmp_path / "o.json"
    try:
        _record(repo, sha, scn, out)
    except ParityFixtureError:
        assert not out.exists()
        return
    assert _out_of(out) == '{"out":"MAIN-OUTPUT"}'


def test_record_refuses_starting_a_process(tmp_path):
    repo, sha = _repo(tmp_path)
    out = tmp_path / "o.json"
    with pytest.raises(ParityFixtureError, match="process"):
        _record(repo, sha, "scn_spawn:scenario", out)
    assert not out.exists()


def test_record_refuses_a_caught_refusal(tmp_path, monkeypatch):
    """A scenario that swallows the refused open still loses: the recording is refused."""
    repo, sha = _repo(tmp_path)
    (repo / "services/svc/tests/scn_swallow.py").write_text(
        "import os\ndef scenario(rec, env):\n    try:\n        open(os.environ['BRANCH_FILE']).read()\n"
        "    except OSError:\n        pass\n    import lanemod\n    rec.report_json({'out': lanemod.out()})\n")
    monkeypatch.setenv("BRANCH_FILE", str(repo / "services/svc/src/lanemod.py"))
    with pytest.raises(ParityFixtureError, match="outside main"):
        _record(repo, sha, "scn_swallow:scenario", tmp_path / "o.json")


def test_record_refuses_an_absolute_path_to_the_branch(tmp_path, monkeypatch):
    repo, sha = _repo(tmp_path)
    monkeypatch.setenv("BRANCH_FILE", str(repo / "services/svc/src/lanemod.py"))
    with pytest.raises(ParityFixtureError, match="outside main"):
        _record(repo, sha, "scn_abs:scenario", tmp_path / "o.json")


def test_record_with_repo_substituted_by_a_main_clone_is_still_refused(tmp_path):
    """p50: --repo is a clean clone of main, the scenario dir is the branch tree's tests."""
    repo, sha = _repo(tmp_path)
    clone = tmp_path / "main-clone"
    subprocess.run([*GIT, "clone", "-q", "--no-hardlinks", str(repo), str(clone)], check=True)
    subprocess.run([*GIT, "-C", str(clone), "checkout", "-q", "--detach", sha], check=True)
    out = tmp_path / "o.json"
    try:
        record_baseline(repo=clone, ref=sha, service_dir="services/svc", scenario="scn_import:scenario",
                        scenario_dirs=[repo / "services/svc/tests"], out=out, switches=("RR_X",))
    except ParityFixtureError:
        assert not out.exists()
        return
    assert _out_of(out) == '{"out":"MAIN-OUTPUT"}'


# ---- verify_baseline: re-record from main and compare -----------------------------------------------------------

def test_verify_accepts_mains_own_recording(tmp_path):
    repo, sha = _repo(tmp_path)
    out = tmp_path / "o.json"
    _record(repo, sha, "scn_plain:scenario", out)
    verify_baseline(out, repo=repo, service_dir="services/svc", scenario="scn_plain:scenario",
                    scenario_dirs=[repo / "services/svc/tests"], switches=("RR_X",))


def test_verify_refuses_a_forged_fixture(tmp_path):
    """p40 D: a fixture holding the BRANCH's output, labelled with main's base and tree."""
    repo, sha = _repo(tmp_path)
    out = tmp_path / "o.json"
    _record(repo, sha, "scn_plain:scenario", out)
    doc = json.loads(out.read_text(encoding="utf-8"))
    forged = ParityRecorder()
    forged.report_json({"out": "BRANCH-OUTPUT"})
    par._write_baseline(out, forged.capture(), base=doc["base"], tree=doc["tree"], scenario=doc["scenario"],
                        scenario_sha256=doc["scenario_sha256"], isolation=_ISO)
    with pytest.raises(ParityFixtureError, match="not main's output"):
        verify_baseline(out, repo=repo, service_dir="services/svc", scenario="scn_plain:scenario",
                        scenario_dirs=[repo / "services/svc/tests"], switches=("RR_X",))


def test_verify_refuses_a_wrong_tree(tmp_path):
    repo, sha = _repo(tmp_path)
    out = tmp_path / "o.json"
    _record(repo, sha, "scn_plain:scenario", out)
    doc = json.loads(out.read_text(encoding="utf-8"))
    doc["tree"] = "b" * 40
    out.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ParityFixtureError, match="tree"):
        verify_baseline(out, repo=repo, service_dir="services/svc", scenario="scn_plain:scenario",
                        scenario_dirs=[repo / "services/svc/tests"], switches=("RR_X",))


def test_verify_without_mains_commit_fails_closed(tmp_path):
    repo, sha = _repo(tmp_path)
    out = tmp_path / "o.json"
    _record(repo, sha, "scn_plain:scenario", out)
    other = tmp_path / "empty"
    other.mkdir()
    subprocess.run([*GIT, "init", "-q", str(other)], check=True)
    with pytest.raises(ParityFixtureError):
        verify_baseline(out, repo=other, service_dir="services/svc", scenario="scn_plain:scenario",
                        scenario_dirs=[repo / "services/svc/tests"], switches=("RR_X",))


def test_verify_cli(tmp_path):
    repo, sha = _repo(tmp_path)
    out = tmp_path / "o.json"
    _record(repo, sha, "scn_plain:scenario", out)
    args = ["verify", "--repo", str(repo), "--service-dir", "services/svc", "--scenario", "scn_plain:scenario",
            "--scenario-dir", str(repo / "services/svc/tests"), "--switch", "RR_X", "--fixture", str(out)]
    assert par.main(args) == 0
    doc = json.loads(out.read_text(encoding="utf-8"))
    doc["channels"]["report_json"] = [par._item_out(b'{"out":"BRANCH-OUTPUT"}')]
    out.write_text(json.dumps(doc), encoding="utf-8")
    assert par.main(args) == 2


def test_channels_unchanged():
    assert CHANNELS == ("status", "snapshot", "report_json", "report_md", "ledger_events", "request_bodies")


def test_the_worked_example_fixture_is_bound_to_main_by_tree():
    fx = Path(__file__).resolve().parent / "fixtures" / "parity" / "rr_store_report.main.json"
    doc = json.loads(fx.read_text(encoding="utf-8"))
    assert doc["format"] == "zbm-parity/2" and doc["base"] == MAIN_BASE
    assert doc["tree"] == par.MAIN_SERVICE_TREE


# ---- added after the round-2 mutation run (897a90e) ---------------------------------------------------------------

SCN_WRITE_OUT = '''import os
def scenario(rec, env):
    with open(os.environ["LEAK_FILE"], "w") as f:
        f.write("leak")
    import lanemod
    rec.report_json({"out": lanemod.out()})
'''
SCN_SYSTEM = '''def scenario(rec, env):
    with open("/dev/null", "w") as f:
        f.write("discarded")
    with open("/proc/self/status") as f:
        f.read()
    import lanemod
    rec.report_json({"out": lanemod.out()})
'''
SCN_IMPORT_TIME = '''import os
open(os.environ["BRANCH_FILE"]).read()
def scenario(rec, env):
    rec.report_json({"out": "x"})
'''
SCN_TWO = '''import os
def scenario(rec, env):
    for p in (os.environ["BRANCH_FILE"], os.environ["BRANCH_FILE"] + ".other"):
        try:
            open(p).read()
        except OSError:
            pass
    import lanemod
    rec.report_json({"out": lanemod.out()})
'''


def _add(repo: Path, name: str, body: str) -> None:
    (repo / "services/svc/tests" / f"{name}.py").write_text(body)


def test_record_refuses_writing_outside_its_temp_dir(tmp_path, monkeypatch):
    repo, sha = _repo(tmp_path)
    _add(repo, "scn_write_out", SCN_WRITE_OUT)
    leak = tmp_path / "leak.txt"
    monkeypatch.setenv("LEAK_FILE", str(leak))
    with pytest.raises(ParityFixtureError, match=r"^the recording run failed \(exit 2\): refused: the recording run "
                                                 r"tried to read outside main's archived tree"):
        _record(repo, sha, "scn_write_out:scenario", tmp_path / "o.json")
    assert not leak.exists()


def test_record_allows_dev_null_and_system_reads(tmp_path):
    repo, sha = _repo(tmp_path)
    _add(repo, "scn_system", SCN_SYSTEM)
    out = tmp_path / "o.json"
    _record(repo, sha, "scn_system:scenario", out)
    assert _out_of(out) == '{"out":"MAIN-OUTPUT"}'


def test_a_refused_read_at_import_time_is_named(tmp_path, monkeypatch):
    repo, sha = _repo(tmp_path)
    _add(repo, "scn_import_time", SCN_IMPORT_TIME)
    branch_file = repo / "services/svc/src/lanemod.py"
    monkeypatch.setenv("BRANCH_FILE", str(branch_file))
    with pytest.raises(ParityFixtureError, match=f"refused: the recording run tried to read outside main's archived "
                                                 f"tree \\({branch_file}\\)"):
        _record(repo, sha, "scn_import_time:scenario", tmp_path / "o.json")


def test_the_first_refused_path_is_the_one_reported(tmp_path, monkeypatch):
    repo, sha = _repo(tmp_path)
    _add(repo, "scn_two", SCN_TWO)
    branch_file = repo / "services/svc/src/lanemod.py"
    monkeypatch.setenv("BRANCH_FILE", str(branch_file))
    with pytest.raises(ParityFixtureError) as e:
        _record(repo, sha, "scn_two:scenario", tmp_path / "o.json")
    assert f"({branch_file})" in str(e.value) and ".other" not in str(e.value)


def test_an_uncaught_refusal_is_reported_as_a_refusal_not_a_crash(tmp_path, monkeypatch):
    repo, sha = _repo(tmp_path)
    monkeypatch.setenv("BRANCH_FILE", str(repo / "services/svc/src/lanemod.py"))
    with pytest.raises(ParityFixtureError, match=r"\(exit 2\): refused: the recording run tried to read outside"):
        _record(repo, sha, "scn_abs:scenario", tmp_path / "o.json")


def test_a_refused_process_start_is_reported_exactly(tmp_path):
    repo, sha = _repo(tmp_path)
    with pytest.raises(ParityFixtureError, match=r"\(exit 2\): refused: the recording run tried to start a process "
                                                 r"\(subprocess\.Popen\)"):
        _record(repo, sha, "scn_spawn:scenario", tmp_path / "o.json")


def test_verify_refuses_a_fixture_recorded_from_an_older_scenario_source(tmp_path):
    repo, sha = _repo(tmp_path)
    out = tmp_path / "o.json"
    _record(repo, sha, "scn_plain:scenario", out)
    (repo / "services/svc/tests/scn_plain.py").write_text(SCN_PLAIN + "\n# edited\n")
    with pytest.raises(ParityFixtureError, match="scenario source changed"):
        verify_baseline(out, repo=repo, service_dir="services/svc", scenario="scn_plain:scenario",
                        scenario_dirs=[repo / "services/svc/tests"], switches=("RR_X",))


def test_verify_refuses_a_fixture_whose_base_is_not_a_commit_sha(tmp_path):
    repo, sha = _repo(tmp_path)
    out = tmp_path / "o.json"
    _record(repo, sha, "scn_plain:scenario", out)
    doc = json.loads(out.read_text(encoding="utf-8"))
    doc["base"] = "HEAD"
    out.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ParityFixtureError, match="not a commit sha"):
        verify_baseline(out, repo=repo, service_dir="services/svc", scenario="scn_plain:scenario",
                        scenario_dirs=[repo / "services/svc/tests"], switches=("RR_X",))


def test_verify_cli_prints_its_verdict_and_needs_a_fixture(tmp_path, capsys):
    repo, sha = _repo(tmp_path)
    out = tmp_path / "o.json"
    _record(repo, sha, "scn_plain:scenario", out)
    args = ["verify", "--repo", str(repo), "--service-dir", "services/svc", "--scenario", "scn_plain:scenario",
            "--scenario-dir", str(repo / "services/svc/tests"), "--switch", "RR_X"]
    assert par.main([*args, "--fixture", str(out)]) == 0
    assert f"verified {out}: it is the base commit's output" in capsys.readouterr().out
    with pytest.raises(SystemExit) as e:
        par.main(args)
    assert e.value.code == 2


@pytest.mark.parametrize("kw,match", [({"tree": "abc"}, "tree"), ({"tree": 5}, "tree"),
                                      ({"scenario_sha256": "x"}, "sha256"), ({"scenario_sha256": None}, "sha256")])
def test_the_private_writer_validates_its_binding(tmp_path, kw, match):
    args = {"base": MAIN_BASE, "tree": "a" * 40, "scenario": "m:s", "scenario_sha256": "b" * 64} | kw
    rec = ParityRecorder()
    rec.report_md("x")
    with pytest.raises(ParityFixtureError, match=match):
        par._write_baseline(tmp_path / "x.json", rec.capture(), **args, isolation=_ISO)


def test_a_scenario_without_a_source_file_is_refused():
    with pytest.raises(ParityFixtureError, match="no source file"):
        par.scenario_source_sha256(len)            # a builtin: inspect finds no source file
