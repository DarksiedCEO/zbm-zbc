"""zbm_guards C4 rules (falcon doctrine, Dec 11 2026): with the switch off, every output is byte-identical to main.

Written before the implementation (falcon section 1). The checker itself is tested here: that it passes on equal
bytes, that a single changed byte in ANY of the six channels fails it (C7), that a baseline not recorded from main
is refused, and that ``record`` really runs a scenario on another commit's tree. The worked example at the end runs
the real store -> scan -> report path against the committed main baseline.
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from collections.abc import Mapping
from pathlib import Path

import httpx
import pytest

import parity_example_rr_store as example
from zbm_guards import parity as par
from zbm_guards.parity import (CHANNELS, MAIN_BASE, ParityCapture, ParityFixtureError, ParityMismatch,
                               ParityRecorder, assert_switch_off_parity, compare, load_baseline, record_baseline,
                               run_scenario)

# Round 4 (red team on 2348e293, R1): every baseline states its isolation. Hand-written test fixtures carry a
# consistent landlock record (what a forger would write; verify is what tells them apart).
_ISO = par._isolation_record("landlock", ["digest", "hook", "imports", "landlock", "seccomp"], 8, "deny-socket")


TESTS = Path(__file__).resolve().parent
FIXTURE = TESTS / "fixtures" / "parity" / "rr_store_report.main.json"
SW = "RR_DEMO_ENABLED"
TREE = "a" * 40
SRC_SHA = par.scenario_source_sha256(lambda rec, env: None)      # this file's source: its scenarios share it


def write_baseline(path, capture, *, base, scenario):
    """Round 2 made the writer private (baselines come from record); the round-1 rules use it through this."""
    par._write_baseline(path, capture, base=base, tree=TREE, scenario=scenario, scenario_sha256=SRC_SHA, isolation=_ISO)


_VALS = {"status": b'200\n{"ok":true}', "snapshot": b'{"orders":[]}', "report_json": '{\n  "a": 1\n}',
         "report_md": "# Report\n\n| a | b |\n", "ledger_events": {"event_type": "x", "n": 1},
         "request_bodies": b"POST http://store.example.com/graphql\n{}"}


def _full(rec: ParityRecorder, tweak: str | None = None) -> None:
    """Fill every channel; ``tweak`` flips one bit of the last byte in that channel (a one-byte change)."""
    for ch in CHANNELS:
        v = _VALS[ch]
        if ch == tweak:
            b = par.encode(v)
            v = b[:-1] + bytes([b[-1] ^ 0x01])
        rec.add(ch, v)


def _cap(tweak: str | None = None) -> ParityCapture:
    rec = ParityRecorder()
    _full(rec, tweak)
    return rec.capture()


# ---- rule 1: the recorder keeps exact bytes ----------------------------------------------------------------------

def test_channels_are_the_six_named_outputs():
    assert CHANNELS == ("status", "snapshot", "report_json", "report_md", "ledger_events", "request_bodies")


def test_encoding_is_exact_and_order_preserving():
    rec = ParityRecorder()
    rec.add("status", b"\x00\xffraw")
    rec.add("status", bytearray(b"ba"))
    rec.add("report_md", "café\n")
    rec.add("ledger_events", {"b": 1, "a": [1.5, None, True]})      # insertion order kept: key moves are caught
    rec.add("ledger_events", [{"z": "é"}])
    cap = rec.capture()
    assert cap.channels["status"] == (b"\x00\xffraw", b"ba")
    assert cap.channels["report_md"] == ("café\n".encode(),)
    assert cap.channels["ledger_events"] == (b'{"b":1,"a":[1.5,null,true]}', '[{"z":"é"}]'.encode())
    assert cap.channels["snapshot"] == ()


@pytest.mark.parametrize("bad", [1, 1.0, None, True, object(), {"x": float("nan")}, {"x": float("inf")}])
def test_unencodable_values_are_refused(bad):
    with pytest.raises(ParityFixtureError):
        ParityRecorder().add("status", bad)


def test_unknown_channel_is_refused():
    with pytest.raises(ParityFixtureError):
        ParityRecorder().add("logs", b"x")


def test_convenience_methods_fill_their_channel():
    rec = ParityRecorder()
    rec.status(b"s")
    rec.snapshot(b"n")
    rec.report_json("j")
    rec.report_md("m")
    rec.ledger_event({"e": 1})
    rec.request_body(b"r")
    rec.response("status", httpx.Response(409, content=b'{"detail":"x"}'))
    assert rec.capture().channels == {"status": (b"s", b'409\ncontent-length: 14\n\n{"detail":"x"}'),
                                      "snapshot": (b"n",),
                                      "report_json": (b"j",), "report_md": (b"m",),
                                      "ledger_events": (b'{"e":1}',), "request_bodies": (b"r",)}


def test_record_requests_captures_method_url_and_exact_body_and_delegates():
    rec = ParityRecorder()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"pong:" + request.content)
    with httpx.Client(transport=rec.record_requests(httpx.MockTransport(handler)), timeout=5.0) as c:
        r1 = c.post("http://store.example.com/graphql?x=1", content=b'{"q": 1}')
        r2 = c.get("http://store.example.com/ping")
    assert r1.content == b'pong:{"q": 1}' and r2.content == b"pong:"
    first, second = rec.capture().channels["request_bodies"]
    assert first.startswith(b"POST http://store.example.com/graphql?x=1\n") and first.endswith(b'\n\n{"q": 1}')
    assert b"content-length: 8\n" in first and b"host: store.example.com\n" in first
    assert second.startswith(b"GET http://store.example.com/ping\n") and second.endswith(b"\n\n")


def test_capture_is_a_frozen_snapshot():
    rec = ParityRecorder()
    rec.add("status", b"a")
    cap = rec.capture()
    rec.add("status", b"b")
    assert cap.channels["status"] == (b"a",)
    with pytest.raises(TypeError):
        cap.channels["status"] = ()    # type: ignore[index]


# ---- rule 2: compare is byte equality on all six channels --------------------------------------------------------

def test_equal_captures_pass():
    compare(_cap(), _cap())


@pytest.mark.parametrize("channel", CHANNELS)
def test_one_changed_byte_in_any_channel_fails(channel):
    assert _cap(channel).channels[channel] != _cap().channels[channel]
    with pytest.raises(ParityMismatch) as e:
        compare(_cap(), _cap(channel), label="absent")
    msg = str(e.value)
    assert f"channel {channel!r}" in msg and "item 0" in msg and "absent" in msg and "byte " in msg


def test_extra_or_missing_items_fail():
    a, b = ParityRecorder(), ParityRecorder()
    a.add("ledger_events", b"e1")
    b.add("ledger_events", b"e1")
    b.add("ledger_events", b"e2")
    with pytest.raises(ParityMismatch, match="1 item.* 2 item"):
        compare(a.capture(), b.capture())
    with pytest.raises(ParityMismatch):
        compare(b.capture(), a.capture())


def test_prefix_and_length_differences_report_the_offset():
    a, b = ParityRecorder(), ParityRecorder()
    a.add("report_md", b"abcdef")
    b.add("report_md", b"abcdefg")
    with pytest.raises(ParityMismatch, match="byte 6"):
        compare(a.capture(), b.capture())


def test_mismatch_message_is_bounded():
    a, b = ParityRecorder(), ParityRecorder()
    a.add("snapshot", b"x" * 100_000 + b"A" + b"y" * 100_000)
    b.add("snapshot", b"x" * 100_000 + b"B" + b"y" * 100_000)
    with pytest.raises(ParityMismatch) as e:
        compare(a.capture(), b.capture())
    assert len(str(e.value)) < 1000 and "byte 100000" in str(e.value)


# ---- rule 3: baselines are recorded from main, verified, and never empty -----------------------------------------

def test_baseline_roundtrip_keeps_exact_bytes(tmp_path):
    rec = ParityRecorder()
    _full(rec)
    rec.add("snapshot", b"\x00\xff\xfe not utf-8")
    cap = rec.capture()
    p = tmp_path / "b.json"
    write_baseline(p, cap, base=MAIN_BASE, scenario="m:s")
    assert load_baseline(p, scenario="m:s") == cap
    doc = json.loads(p.read_text(encoding="utf-8"))
    assert doc["format"] == "zbm-parity/2" and doc["base"] == MAIN_BASE and doc["scenario"] == "m:s"
    assert list(doc["channels"]) == list(CHANNELS)
    kinds = {k for items in doc["channels"].values() for it in items for k in it if k != "sha256"}
    assert kinds == {"text", "b64"}


def _write_doc(tmp_path, mutate) -> Path:
    p = tmp_path / "b.json"
    write_baseline(p, _cap(), base=MAIN_BASE, scenario="m:s")
    doc = json.loads(p.read_text(encoding="utf-8"))
    mutate(doc)
    p.write_text(json.dumps(doc), encoding="utf-8")
    return p


@pytest.mark.parametrize("mutate", [
    lambda d: d.update(format="zbm-parity/0"),
    lambda d: d.update(base="0" * 40),
    lambda d: d.update(scenario="other:s"),
    lambda d: d["channels"].pop("report_md"),
    lambda d: d["channels"].update(logs=[]),
    lambda d: d["channels"]["status"][0].update(sha256="0" * 64),
    lambda d: d["channels"]["status"][0].update(text="tampered"),
    lambda d: d["channels"]["status"][0].pop("text"),
    lambda d: d["channels"]["status"][0].update(b64="AA=="),
    lambda d: d["channels"].update(status="x"),
    lambda d: d["channels"].update(status=["x"]),
], ids=["format", "base", "scenario", "missing-channel", "extra-channel", "sha", "text-tamper", "no-payload",
        "two-payloads", "channel-not-list", "item-not-object"])
def test_a_bad_or_foreign_baseline_is_refused(tmp_path, mutate):
    with pytest.raises(ParityFixtureError):
        load_baseline(_write_doc(tmp_path, mutate), scenario="m:s")


def test_baseline_for_another_base_is_refused_unless_named(tmp_path):
    p = tmp_path / "b.json"
    write_baseline(p, _cap(), base="1" * 40, scenario="m:s")
    with pytest.raises(ParityFixtureError, match="not recorded from"):
        load_baseline(p, scenario="m:s")
    assert load_baseline(p, scenario="m:s", expected_base="1" * 40) == _cap()


def test_unreadable_baseline_is_a_fixture_error(tmp_path):
    with pytest.raises(ParityFixtureError):
        load_baseline(tmp_path / "missing.json", scenario="m:s")
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(ParityFixtureError):
        load_baseline(tmp_path / "bad.json", scenario="m:s")
    (tmp_path / "list.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ParityFixtureError):
        load_baseline(tmp_path / "list.json", scenario="m:s")


def test_an_empty_capture_cannot_be_written_or_loaded(tmp_path):
    """C7: a parity check over nothing cannot fail, so it is refused."""
    empty = ParityRecorder().capture()
    with pytest.raises(ParityFixtureError, match="captured nothing"):
        write_baseline(tmp_path / "e.json", empty, base=MAIN_BASE, scenario="m:s")
    p = _write_doc(tmp_path, lambda d: d.update(channels={c: [] for c in CHANNELS}))
    with pytest.raises(ParityFixtureError, match="captured nothing"):
        load_baseline(p, scenario="m:s")


@pytest.mark.parametrize("base", ["abc", "g" * 40, "A" * 40, ""])
def test_write_baseline_needs_a_full_commit_sha(tmp_path, base):
    with pytest.raises(ParityFixtureError):
        write_baseline(tmp_path / "x.json", _cap(), base=base, scenario="m:s")


# ---- rule 4: assert_switch_off_parity runs every off form against the baseline -----------------------------------

def _demo(rec: ParityRecorder, env: Mapping[str, str]) -> None:
    _full(rec)


def _baseline_for(tmp_path, scenario) -> Path:
    p = tmp_path / "base.json"
    write_baseline(p, _cap(), base=MAIN_BASE, scenario=par.scenario_name(scenario))
    return p


def test_scenario_name_is_module_and_qualname():
    assert par.scenario_name(_demo) == f"{__name__}:_demo"
    assert par.scenario_name(example.scenario) == "parity_example_rr_store:scenario"


def test_parity_passes_and_every_off_form_is_run(tmp_path):
    seen: list[dict] = []

    def spy(rec, env):
        seen.append(dict(env))
        _full(rec)
    spy.__qualname__ = "_demo"
    base_env = {"OTHER": "1", SW: "1"}
    assert_switch_off_parity(spy, _baseline_for(tmp_path, _demo), switches=(SW,), base_env=base_env)
    assert seen == [{"OTHER": "1"}, {"OTHER": "1"}, {"OTHER": "1", SW: "0"}]      # first form twice
    assert base_env == {"OTHER": "1", SW: "1"}          # caller's mapping untouched


def test_custom_off_forms(tmp_path):
    seen: list[dict] = []

    def spy(rec, env):
        seen.append(dict(env))
        _full(rec)
    spy.__qualname__ = "_demo"
    assert_switch_off_parity(spy, _baseline_for(tmp_path, _demo), switches=(SW, "B"), off_forms=("false",))
    assert seen == [{SW: "false", "B": "false"}, {SW: "false", "B": "false"}]


@pytest.mark.parametrize("kw", [{"switches": ()}, {"switches": ("",)}, {"switches": ("A", "A")}, {"switches": "AB"},
                                {"switches": {"A"}}, {"switches": ("A", 1)},
                                {"switches": (SW,), "off_forms": ()}, {"switches": (SW,), "off_forms": (0,)},
                                {"switches": (SW,), "off_forms": (None, None)}, {"switches": "RR_X"}])
def test_bad_arguments_are_refused(tmp_path, kw):
    with pytest.raises(ParityFixtureError):
        assert_switch_off_parity(_demo, _baseline_for(tmp_path, _demo), **kw)


def test_a_fixture_for_another_scenario_is_refused(tmp_path):
    def other(rec, env):
        _full(rec)
    with pytest.raises(ParityFixtureError, match="scenario"):
        assert_switch_off_parity(other, _baseline_for(tmp_path, _demo), switches=(SW,))


def test_scenario_errors_propagate(tmp_path):
    def boom(rec, env):
        raise RuntimeError("scenario broke")
    boom.__qualname__ = "_demo"
    with pytest.raises(RuntimeError, match="scenario broke"):
        assert_switch_off_parity(boom, _baseline_for(tmp_path, _demo), switches=(SW,))


def _counter_scenario():
    calls = []

    def flaky(rec, env):
        calls.append(1)
        _full(rec)
        rec.add("snapshot", f"run {len(calls)}")
    flaky.__qualname__ = "_demo"
    return flaky


def test_a_non_deterministic_scenario_is_refused_not_blamed_on_main(tmp_path):
    with pytest.raises(ParityFixtureError, match="not deterministic.*snapshot"):
        assert_switch_off_parity(_counter_scenario(), _baseline_for(tmp_path, _demo), switches=(SW,))


def test_run_scenario_returns_the_capture():
    assert run_scenario(_demo, {}) == _cap()


def test_planted_truthy_switch_bug_is_caught_on_the_explicit_off_form(tmp_path):
    """C1 x C4: ``if env.get(SWITCH):`` treats "0" as on. Absent passes; the explicit off form "0" must fail."""
    def truthy(rec, env):
        _full(rec)
        if env.get(SW):
            rec.add("report_md", b"feature section\n")
    truthy.__qualname__ = "_demo"
    with pytest.raises(ParityMismatch, match=f"{SW}=0"):
        assert_switch_off_parity(truthy, _baseline_for(tmp_path, _demo), switches=(SW,))


@pytest.mark.parametrize("channel", CHANNELS)
def test_planted_switch_off_leak_in_any_channel_is_caught(tmp_path, channel):
    def leaky(rec, env):
        _full(rec, channel)
    leaky.__qualname__ = "_demo"
    with pytest.raises(ParityMismatch, match=channel):
        assert_switch_off_parity(leaky, _baseline_for(tmp_path, _demo), switches=(SW,))


# ---- rule 5: record runs the scenario on the BASE commit's tree, not the branch's --------------------------------

def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                           *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _mini_repo(tmp_path: Path) -> tuple[Path, str, Path]:
    repo = tmp_path / "repo"
    (repo / "svc" / "src").mkdir(parents=True)
    (repo / "svc" / "src" / "demo_mod.py").write_text("VALUE = 'main-output'\n", encoding="utf-8")
    _git(repo, "init", "-q")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "main")
    sha = _git(repo, "rev-parse", "HEAD")
    # the branch changes the module after the base commit: record must still see main's value
    (repo / "svc" / "src" / "demo_mod.py").write_text("VALUE = 'branch-output'\n", encoding="utf-8")
    scen = tmp_path / "scen"
    scen.mkdir()
    (scen / "demo_scenario.py").write_text(textwrap.dedent("""
        import os
        NOT_CALLABLE = 1
        def scenario(rec, env):
            import demo_mod
            rec.report_md(demo_mod.VALUE + "|" + env.get("RR_DEMO_ENABLED", "<absent>") + "|"
                          + os.environ.get("RR_DEMO_ENABLED", "<scrubbed>"))
    """), encoding="utf-8")
    return repo, sha, scen


def test_record_runs_on_the_base_tree_and_scrubs_the_switch(tmp_path, monkeypatch):
    repo, sha, scen = _mini_repo(tmp_path)
    out = tmp_path / "fx" / "demo.json"
    monkeypatch.setenv("RR_DEMO_ENABLED", "true")        # must not reach the recording run
    got = record_baseline(repo=repo, ref="HEAD", service_dir="svc", scenario="demo_scenario:scenario",
                          scenario_dirs=[scen], out=out, switches=("RR_DEMO_ENABLED",))
    assert got == sha
    cap = load_baseline(out, scenario="demo_scenario:scenario", expected_base=sha)
    assert cap.channels["report_md"] == (b"main-output|<absent>|<scrubbed>",)


def test_record_refuses_a_run_that_imported_branch_code(tmp_path):
    repo, sha, scen = _mini_repo(tmp_path)
    (scen / "demo_scenario.py").write_text(textwrap.dedent(f"""
        import sys
        sys.path.insert(0, {str(repo / "svc" / "src")!r})
        def scenario(rec, env):
            import demo_mod
            rec.report_md(demo_mod.VALUE)
    """), encoding="utf-8")
    with pytest.raises(ParityFixtureError, match="outside main"):
        record_baseline(repo=repo, ref="HEAD", service_dir="svc", scenario="demo_scenario:scenario",
                        scenario_dirs=[scen], out=tmp_path / "o.json", switches=("RR_DEMO_ENABLED",))
    assert not (tmp_path / "o.json").exists()


def test_record_refuses_a_non_deterministic_scenario(tmp_path):
    repo, sha, scen = _mini_repo(tmp_path)
    (scen / "demo_scenario.py").write_text(textwrap.dedent("""
        import itertools
        _n = itertools.count()
        def scenario(rec, env):
            rec.report_md(f"run {next(_n)}")
    """), encoding="utf-8")
    with pytest.raises(ParityFixtureError, match="not deterministic"):
        record_baseline(repo=repo, ref="HEAD", service_dir="svc", scenario="demo_scenario:scenario",
                        scenario_dirs=[scen], out=tmp_path / "o.json", switches=("RR_DEMO_ENABLED",))
    assert not (tmp_path / "o.json").exists()


def test_record_refuses_an_unknown_ref_and_a_bad_scenario(tmp_path):
    repo, sha, scen = _mini_repo(tmp_path)
    with pytest.raises(ParityFixtureError):
        record_baseline(repo=repo, ref="no-such-ref", service_dir="svc", scenario="demo_scenario:scenario",
                        scenario_dirs=[scen], out=tmp_path / "o.json", switches=("RR_DEMO_ENABLED",))
    with pytest.raises(ParityFixtureError):
        record_baseline(repo=repo, ref="HEAD", service_dir="svc", scenario="demo_scenario",
                        scenario_dirs=[scen], out=tmp_path / "o.json", switches=("RR_DEMO_ENABLED",))
    with pytest.raises(ParityFixtureError):
        record_baseline(repo=repo, ref="HEAD", service_dir="svc", scenario="demo_scenario:missing",
                        scenario_dirs=[scen], out=tmp_path / "o.json", switches=("RR_DEMO_ENABLED",))
    assert not (tmp_path / "o.json").exists()


def test_record_cli(tmp_path):
    repo, sha, scen = _mini_repo(tmp_path)
    out = tmp_path / "cli.json"
    src = Path(par.__file__).resolve().parents[1]
    r = subprocess.run([sys.executable, "-m", "zbm_guards.parity", "record", "--repo", str(repo), "--ref", sha,
                        "--service-dir", "svc", "--scenario", "demo_scenario:scenario", "--scenario-dir", str(scen),
                        "--switch", "RR_DEMO_ENABLED", "--out", str(out)],
                       cwd=src, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert sha in r.stdout
    assert load_baseline(out, scenario="demo_scenario:scenario", expected_base=sha).channels["report_md"] == (
        b"main-output|<absent>|<scrubbed>",)
    bad = subprocess.run([sys.executable, "-m", "zbm_guards.parity", "record", "--repo", str(repo), "--ref", "nope",
                          "--service-dir", "svc", "--scenario", "demo_scenario:scenario", "--scenario-dir", str(scen),
                          "--switch", "RR_DEMO_ENABLED", "--out", str(tmp_path / "bad.json")],
                         cwd=src, capture_output=True, text=True, timeout=120)
    assert bad.returncode == 2 and "refused" in bad.stderr


# ---- worked example: the real store -> scan -> report path vs the committed main baseline ------------------------

def test_worked_example_switch_off_is_byte_identical_to_main():
    assert_switch_off_parity(example.scenario, FIXTURE, switches=(example.SWITCH,))


def test_worked_example_baseline_covers_all_six_channels():
    cap = load_baseline(FIXTURE, scenario=par.scenario_name(example.scenario))
    assert all(cap.channels[c] for c in CHANNELS), {c: len(v) for c, v in cap.channels.items()}


def test_worked_example_switch_on_differs_so_the_check_can_fail():
    on = run_scenario(example.scenario, {example.SWITCH: "1"})
    with pytest.raises(ParityMismatch, match="report_md"):
        compare(load_baseline(FIXTURE, scenario=par.scenario_name(example.scenario)), on, label="on")


# ---- added after mutation round 1: each kills a surviving mutant that marked a real gap --------------------------

def test_mismatch_message_is_exact():
    a, b = ParityRecorder(), ParityRecorder()
    a.add("report_md", b"0123456789" * 5)
    b.add("report_md", b"0123456789" * 2 + b"X" + b"123456789" + b"0123456789" * 2)
    with pytest.raises(ParityMismatch) as e:
        compare(a.capture(), b.capture(), label="absent")
    msg = str(e.value)
    assert msg.startswith("switch-off parity broken [absent]: channel 'report_md' item 0: first difference at byte 20 "
                          "(main 50 bytes, branch 50 bytes): ")
    want_main = (b"0123456789" * 5)[0:44]
    want_branch = (b"0123456789" * 2 + b"X" + b"123456789" + b"0123456789" * 2)[0:44]
    assert msg.endswith(f"main {want_main!r} branch {want_branch!r}")


def test_mismatch_context_window_is_24_bytes_each_side():
    a, b = ParityRecorder(), ParityRecorder()
    base = bytes(range(65, 91)) * 4             # 104 bytes, no repeats within 26
    a.add("snapshot", base)
    b.add("snapshot", base[:50] + b"!" + base[51:])
    with pytest.raises(ParityMismatch) as e:
        compare(a.capture(), b.capture())
    assert str(e.value).endswith(f"main {base[26:74]!r} branch {(base[:50] + b'!' + base[51:])[26:74]!r}")
    assert "switch-off parity broken: channel" in str(e.value)        # no label: no brackets


def test_encode_names_the_json_problem():
    with pytest.raises(ParityFixtureError, match="not JSON-encodable"):
        par.encode({"x": float("nan")})
    with pytest.raises(ParityFixtureError, match="not JSON-encodable"):
        par.encode({"x": object()})


def test_capture_is_immutable_and_slotted():
    cap = ParityRecorder().capture()
    with pytest.raises(AttributeError):
        cap.channels = {}       # type: ignore[misc]
    assert not hasattr(cap, "__dict__")


@pytest.mark.parametrize("item", [{"b64": "!!!not base64", "sha256": "0" * 64}, {"text": 5, "sha256": "0" * 64},
                                  {"b64": 5, "sha256": "0" * 64}])
def test_undecodable_items_are_fixture_errors(item):
    with pytest.raises(ParityFixtureError, match="does not decode"):
        par._item_in(item)


def test_write_baseline_makes_parent_dirs_and_pins_the_file_format(tmp_path):
    rec = ParityRecorder()
    rec.add("report_md", "caf\u00e9")
    p = tmp_path / "a" / "b" / "x.json"
    write_baseline(p, rec.capture(), base=MAIN_BASE, scenario="m:s")
    h = __import__("hashlib").sha256("caf\u00e9".encode()).hexdigest()
    items = {c: [] for c in CHANNELS}
    items["report_md"] = [{"text": "caf\u00e9", "sha256": h}]
    # round 4 (R1): the file format gains "isolation" between scenario_sha256 and channels
    want = json.dumps({"format": "zbm-parity/2", "base": MAIN_BASE, "tree": TREE, "scenario": "m:s",
                       "scenario_sha256": SRC_SHA, "isolation": _ISO, "channels": items}, indent=1,
                      ensure_ascii=False) + "\n"
    assert p.read_text(encoding="utf-8") == want
    write_baseline(p, rec.capture(), base=MAIN_BASE, scenario="m:s")      # rewriting in place is fine


def test_an_empty_string_channel_is_refused(tmp_path):
    p = _write_doc(tmp_path, lambda d: d["channels"].update(snapshot=""))
    with pytest.raises(ParityFixtureError, match="not a list"):
        load_baseline(p, scenario="m:s")


def test_timeouts_are_pinned():
    assert par.GIT_TIMEOUT_S == 300 and par.RECORD_TIMEOUT_S == 600


def test_record_checks_the_scenario_format_before_touching_git(tmp_path):
    with pytest.raises(ParityFixtureError, match="module:qualname"):
        record_baseline(repo=tmp_path, ref="HEAD", service_dir="svc", scenario="no_colon", scenario_dirs=[tmp_path],
                        out=tmp_path / "o.json", switches=("S",))


def test_record_into_a_new_nested_dir_and_messages_are_text(tmp_path):
    repo, sha, scen = _mini_repo(tmp_path)
    out = tmp_path / "x" / "y" / "z.json"
    record_baseline(repo=repo, ref="HEAD", service_dir="svc", scenario="demo_scenario:scenario",
                    scenario_dirs=[scen], out=out, switches=("RR_DEMO_ENABLED",))
    assert out.exists()
    with pytest.raises(ParityFixtureError) as e:
        record_baseline(repo=repo, ref="HEAD", service_dir="svc", scenario="demo_scenario:missing",
                        scenario_dirs=[scen], out=tmp_path / "o.json", switches=("RR_DEMO_ENABLED",))
    msg = str(e.value)
    assert "exit 2" in msg and "refused: scenario 'demo_scenario:missing' not found: AttributeError" in msg
    assert "b'" not in msg and "b\"" not in msg


def test_record_reports_a_non_callable_scenario(tmp_path):
    repo, sha, scen = _mini_repo(tmp_path)
    with pytest.raises(ParityFixtureError, match="refused: scenario 'demo_scenario:NOT_CALLABLE' is not callable"):
        record_baseline(repo=repo, ref="HEAD", service_dir="svc", scenario="demo_scenario:NOT_CALLABLE",
                        scenario_dirs=[scen], out=tmp_path / "o.json", switches=("RR_DEMO_ENABLED",))
    with pytest.raises(ParityFixtureError, match="not found: ModuleNotFoundError"):
        record_baseline(repo=repo, ref="HEAD", service_dir="svc", scenario="no_such_module:scenario",
                        scenario_dirs=[scen], out=tmp_path / "o.json", switches=("RR_DEMO_ENABLED",))


def test_record_times_out(tmp_path):
    repo, sha, scen = _mini_repo(tmp_path)
    (scen / "demo_scenario.py").write_text("import time\ndef scenario(rec, env):\n    time.sleep(30)\n",
                                           encoding="utf-8")
    with pytest.raises(ParityFixtureError, match="did not finish within 1.5s"):
        record_baseline(repo=repo, ref="HEAD", service_dir="svc", scenario="demo_scenario:scenario",
                        scenario_dirs=[scen], out=tmp_path / "o.json", switches=("RR_DEMO_ENABLED",), timeout_s=1.5)


def test_main_in_process(tmp_path, capsys):
    repo, sha, scen = _mini_repo(tmp_path)
    out = tmp_path / "m.json"
    base = ["record", "--repo", str(repo), "--ref", sha, "--service-dir", "svc", "--scenario",
            "demo_scenario:scenario", "--scenario-dir", str(scen), "--switch", "RR_DEMO_ENABLED", "--out", str(out)]
    assert par.main(base) == 0
    assert f"recorded {out} from {sha}" in capsys.readouterr().out
    assert par.main([*base[:3], "--ref", "nope", *base[5:]]) == 2
    assert "refused:" in capsys.readouterr().err


@pytest.mark.parametrize("drop", ["--repo", "--service-dir", "--scenario", "--scenario-dir", "--switch", "--out"])
def test_main_requires_every_record_argument(tmp_path, drop):
    args = {"--repo": "r", "--service-dir": "s", "--scenario": "m:f", "--scenario-dir": "d", "--switch": "S",
            "--out": "o.json"}
    argv = ["record"] + [x for k, v in args.items() if k != drop for x in (k, v)]
    with pytest.raises(SystemExit) as e:
        par.main(argv)
    assert e.value.code == 2


def test_main_needs_a_command_and_has_help(capsys):
    with pytest.raises(SystemExit) as e:
        par.main([])
    assert e.value.code == 2
    with pytest.raises(SystemExit) as e:
        par.main(["--help"])
    assert e.value.code == 0
    first_line = " ".join(par.__doc__.split("\n")[0].split())
    assert first_line and first_line in " ".join(capsys.readouterr().out.split())


def test_base64_with_junk_characters_is_refused_even_when_the_rest_decodes():
    import hashlib
    item = {"b64": "QU*JD", "sha256": hashlib.sha256(b"ABC").hexdigest()}      # "QUJD" is b"ABC"
    with pytest.raises(ParityFixtureError, match="does not decode"):
        par._item_in(item)
