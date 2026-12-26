"""Round 19, class F (brief gate5-runner2-round19.md): behavioural cases for the entries of the rule tables. A case runs a REAL
function of the code on one input and gives its outcome (a refusal code, "ok", or what it answered). oracle_cases.py holds the
literal outcome of each case and, for each table entry, the case that notices when the entry is no longer enforced (the code
reads the table without it). No expected value lives here. Synthetic values only."""
import contextlib
import copy
import datetime as dt
import hashlib
import json
import re
import signal
import string
import sys
import tempfile
import types
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import export_rows as X  # noqa: E402
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round17_guards as r17  # noqa: E402
import test_gate5_runner2_round18_rehearsal as r18  # noqa: E402
import test_gate5_runner2_round19_ids as ids  # noqa: E402

fp, cp, U = sr.freeze_plan, sr.credential_plan, dt.timezone.utc
AT = "2026-12-23T18:00:00+00:00"


def told(fn, *a, **k):
    """The outcome of a call, as text."""
    try:
        got = fn(*a, **k)
    except (ValueError, RecursionError) as e:
        if not isinstance(e, (sr.Refused, fp.Refused, cp.Refused)) and type(e).__name__ != "Refused":
            return "CRASH:" + type(e).__name__
        return "refused:" + str(e)[:160]
    except Exception as e:  # noqa: BLE001
        return "CRASH:" + type(e).__name__
    return "ok"


def answer(fn, *a, **k):
    try:
        return json.dumps(fn(*a, **k), sort_keys=True, default=lambda o: sorted(o) if isinstance(o, (set, frozenset)) else str(o))
    except Exception as e:  # noqa: BLE001
        return "refused:" + str(e)[:160]


def said(fn):
    """The whole answer (note and facts), without what differs from run to run: ids, digests, instants."""
    got = answer(fn)
    for form, word in ((r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", "<id>"), (r"[0-9a-f]{64}", "<sha>"), (r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+(Z|[+][0-9:]+)", "<t>"),
                       (r"\b[12][0-9]{9}\b", "<seconds>")):
        got = re.sub(form, word, got)
    return got if len(got) < 400 else got[:200] + " ... " + hashlib.sha256(got.encode()).hexdigest()


# ------------------------------------------------------------------ evidence of every step
OPEN = ("converged_export", "end_state_export")  # exports: their own rules are the export rows


def places(o, path=()):
    """Every dict of an evidence object, except an export and all but the first row of a like-shaped set."""
    yield path
    seen = set()
    for k, v in (o.items() if type(o) is dict else enumerate(o) if type(o) is list else ()):
        if type(v) in (dict, list) and k not in OPEN:
            shape = repr(sorted(v)) if type(v) is dict and v else k
            if shape not in seen:
                seen.add(shape)
                yield from places(v, path + (k,))


def instants(o, path=()):
    """The path of every *_at of an evidence object, an export's own included."""
    for k, v in (o.items() if type(o) is dict else ()):
        if k.endswith("_at") and type(v) is str:
            yield path + (k,)
        elif type(v) is dict:
            yield from instants(v, path + (k,))


def at(o, path):
    for k in path:
        o = o[k]
    return o


def wrong(v):
    if type(v) is bool:
        return not v
    if type(v) is int:
        return v + 1
    return "zz" if type(v) is str else None if type(v) in (list, dict) else 7


def evidence_cases(frozen, seen):
    out = {}
    for step, kind, ev, run, now in seen:
        def check(ev, step=step, kind=kind, run=run, now=now):
            return told(sr.verify_facts, kind, ev, run.d, frozen, step=step, ctx=run, evidence_sha="0" * 64, now=now)
        base = step + "|" + kind
        out[base + "|as it is"] = lambda ev=ev, check=check: check(copy.deepcopy(ev))
        out[base + "|what it says"] = lambda ev=ev, step=step, kind=kind, run=run, now=now: said(
            lambda: sr.verify_facts(kind, copy.deepcopy(ev), run.d, frozen, step=step, ctx=run, evidence_sha="0" * 64, now=now))
        out[base + "|step not named"] = lambda ev=ev, kind=kind, run=run, now=now: told(
            sr.verify_facts, kind, copy.deepcopy(ev), run.d, frozen, ctx=run, evidence_sha="0" * 64, now=now)
        for path in instants(ev):
            for how, t in (("two hours old", now - dt.timedelta(hours=2)), ("twenty minutes old, before the step began", now - dt.timedelta(minutes=20)), ("from the future", now + dt.timedelta(minutes=5))):
                def restamped(ev=ev, path=path, t=t, check=check):
                    e = copy.deepcopy(ev)
                    at(e, path[:-1])[path[-1]] = ids.stamp(t)
                    return check(e)
                out["%s|%s %s" % (base, "/".join(map(str, path)), how)] = restamped
        if type(ev) is not dict or kind in ("baseline", "adopt", "converge", "inventory", "writer_export", "commission_export"):
            continue
        for path in places(ev):
            here = at(ev, path)
            where = base + "|" + "/".join(map(str, path))

            def changed(act, ev=ev, path=path, check=check):
                e = copy.deepcopy(ev)
                act(at(e, path))
                return check(e)
            if type(here) is dict:
                out[where + "|one key more"] = lambda changed=changed: changed(lambda d: d.update(zz=1))
                for k in here:
                    out[where + "|without " + str(k)] = lambda changed=changed, k=k: changed(lambda d: d.pop(k))
                    if k not in OPEN:
                        out[where + "|wrong " + str(k)] = lambda changed=changed, k=k: changed(lambda d: d.__setitem__(k, wrong(d[k])))
            elif type(here) is list:
                for i, v in enumerate(here[:40]):
                    out[where + "|without #%d" % i] = lambda changed=changed, i=i: changed(lambda d: d.pop(i))
                out[where + "|one more"] = lambda changed=changed: changed(lambda d: d.append("zz"))
    return out


# ------------------------------------------------------------------ the record store
def signed(o, key=b"k" * 32):
    o = {k: v for k, v in o.items() if k != "hmac"}
    o["hmac"] = sr.mac(key, o)
    return o


def store_cases():
    out, key = {}, b"k" * 32
    m = {"schema": sr.MANIFEST_SCHEMA, "run_id": "11111111-1111-4111-8111-111111111111", "created_at": AT, "run_dir": "/r", "run_dir_dev": 1,
         "run_dir_ino": 2, "plan_sha256": "1" * 64, "code": {"a": "2" * 64}, "target": {}, "kind": "sitting", "sitting1": None}
    s1 = {"run_dir": "/s", "run_id": "x", "dir_id": "y", "head_seq": 1, "head_sha256": "z"}

    def manifest(o):
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "manifest.json").write_bytes(sr.canonical(o))
            return told(sr._load_manifest, Path(t))
    out["manifest|as it is"] = lambda: manifest(signed(m))
    for k in (*m, "hmac"):
        out["manifest|without " + k] = lambda k=k: manifest({a: b for a, b in signed(m).items() if a != k})
    adm = {**m, "kind": "admission", "sitting1": s1}
    out["manifest|admission"] = lambda: manifest(signed(adm))
    for k in s1:
        out["manifest|admission without sitting1." + k] = lambda k=k: manifest(signed({**adm, "sitting1": {a: b for a, b in s1.items() if a != k}}))
    out["manifest|unknown kind"] = lambda: manifest(signed({**m, "kind": "other"}))

    def rec(**kw):
        return {"schema": sr.RECORD_SCHEMA, "run_id": m["run_id"], "plan_sha256": m["plan_sha256"], "code_sha256": sr.sha(sr.canonical(m["code"])),
                "seq": 1, "step": "baseline", "status": "UNKNOWN", "evidence_sha256": None, "note": None, "facts": None, "at": AT,
                "prev_record_sha256": "0" * 64, **kw}

    def read(o, kind="sitting", state=None, stopped=False):
        return told(sr.read_record, sr.canonical(o), {**m, "kind": kind}, key, 1, "0" * 64, state or {}, stopped, set())
    for k in (*rec(), "hmac"):
        out["record|without " + k] = lambda k=k: read({a: b for a, b in signed(rec()).items() if a != k})
    out["record|one key more"] = lambda: read(signed(rec(zz=1)))
    for status, state, stopped in (("UNKNOWN", {}, False), ("PASS", {"baseline": "UNKNOWN"}, False), ("FAIL", {"baseline": "UNKNOWN"}, True),
                                   ("STOP", {}, False), ("DONE", {}, False)):
        out["record|status " + status] = lambda s=status, st=state, x=stopped: read(signed(rec(status=s)), state=st, stopped=x)
    for kind in ("sitting", "admission"):
        for step in NAMES:
            out["record|%s %s" % (kind, step)] = lambda kind=kind, step=step: read(signed(rec(step=step)), kind)

    def listed(name):
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / name).touch()
            return told(sr.entries, Path(t))
    for n in ("manifest.json", "STOP", "writer-state.json", "plan.json", "rec-0001.json", ".DS_Store"):
        out["entry|" + n] = lambda n=n: listed(n)
    for v in ("INIT", "UNKNOWN", "PASS", "FAIL", "STOP", "DONE"):
        out["head|" + v] = lambda v=v: told(sr.parse_head, "3:" + "0" * 64 + ":" + v)
    return out


# ------------------------------------------------------------------ the rules of the steps
NAMES = [s["name"] for s in sr.STEPS]  # which steps there are is pinned (oracle_tables); here they are only inputs


def chain(kind, *passed, at=AT, facts=None):
    rows = [{"step": n, "status": s, "at": at, "facts": (facts or {}).get(n), "evidence_sha256": None} for n in passed for s in ("UNKNOWN", "PASS")]
    return types.SimpleNamespace(chain=sr.Chain(rows, "0" * 64, False), m={"kind": kind, "target": {"project_id": "p", "environment_id": "e"}, "run_id": "r"},
                                 ks=types.SimpleNamespace(get_onetime=lambda i: "another"), status=lambda n: None)


def step_cases(frozen):
    out = {}
    later = dt.datetime.fromisoformat(AT) + dt.timedelta(hours=7)
    soon = dt.datetime.fromisoformat(AT) + dt.timedelta(minutes=5)
    for kind in ("sitting", "admission"):
        plan = {**frozen, "kind": kind}
        steps = [n for n in NAMES if n in sr.KIND_STEPS[kind]] if kind == "sitting" else ["baseline", "decisions", "capacity", "admission"]
        for i, n in enumerate(steps):
            out["order|%s %s after all before it" % (kind, n)] = lambda n=n, i=i, kind=kind, plan=plan, steps=steps: told(
                sr.step_ready, chain(kind, *steps[:i], facts={"closed-configuration": {"first_due_utc_seconds": 2_000_000_000}}), plan, kind, n, soon)
            if i:
                out["order|%s %s without the one before" % (kind, n)] = lambda n=n, i=i, kind=kind, plan=plan, steps=steps: told(
                    sr.step_ready, chain(kind, *steps[:i - 1], facts={"closed-configuration": {"first_due_utc_seconds": 2_000_000_000}}), plan, kind, n, soon)
            out["unpinned|%s %s" % (kind, n)] = lambda n=n, i=i, kind=kind, plan=plan, steps=steps: told(
                sr.step_ready, chain(kind, *steps[:i], facts={"closed-configuration": {"first_due_utc_seconds": 2_000_000_000}}),
                {**plan, "reviewed_head_commit": None if kind == "sitting" else "0" * 40}, kind, n, soon)
            out["seven hours|%s %s" % (kind, n)] = lambda n=n, i=i, kind=kind, plan=plan, steps=steps: told(
                sr.step_in_time, chain(kind, *steps[:i], facts={"closed-configuration": {"first_due_utc_seconds": 3_000_000_000}}), n, later)
            out["six hour rule|%s %s" % (kind, n)] = lambda n=n, i=i, kind=kind, steps=steps: told(sr.six_hour_rule, chain(kind, *steps[:i]), n, later)
            out["first due gone|%s %s" % (kind, n)] = lambda n=n, i=i, kind=kind, plan=plan, steps=steps: told(
                sr.step_in_time, chain(kind, *steps[:i], facts={"closed-configuration": {"first_due_utc_seconds": 1_000_000_000}}), n, soon)
            out["one time|%s %s" % (kind, n)] = lambda n=n, kind=kind: told(sr.onetime_free, chain(kind), n)
        def latest(kind=kind, steps=steps):
            run = chain(kind, *steps)
            for i, r in enumerate(run.chain):
                r["at"] = "2026-12-23T%02d:%02d:00+00:00" % divmod(i, 60)
            return str(sr.last_full_comparison(run))
        out["latest full comparison|" + kind] = latest
    for code in ("PASS", "UNKNOWN", "FAIL", "OTHER"):
        out["exit|" + code] = lambda code=code: answer(lambda: sr.EXIT[code])
    out["steps|kinds"] = lambda: answer(lambda: {k: list(v) for k, v in sr.KIND_STEPS.items()})
    for n in NAMES:
        for kind in ("sitting", "admission"):
            if n in (("baseline", "decisions", "capacity", "admission") if kind == "admission" else NAMES[:-1]):
                out["needs|%s %s" % (kind, n)] = lambda n=n, kind=kind: answer(sr.step_needs, kind, n)
                out["begin shows|%s %s" % (kind, n)] = lambda n=n, kind=kind: at_noon(answer, sr.begin_screen, n, kind, "00000000", None)
        out["step|" + n] = lambda n=n: answer(lambda: {k: v for k, v in sr.BY_NAME[n].items() if k not in ("actions", "rollback")})
        out["statement|" + n] = lambda n=n: told(sr.attest_step, {"result": "PASS", "checked": rs.att(n)["checked"]} if n in ATTESTED else {"result": "PASS", "checked": ["x"]}, n)
    return out


def at_noon(f, *a):
    """The begin screen of closed-configuration shows the first due of its own day: always the same day here (round 28: the pinned outcome changed at every midnight in Los Angeles)."""
    real = sr.first_due_shown
    with patch.object(sr, "first_due_shown", lambda now: real(dt.datetime(2026, 12, 25, 20, tzinfo=dt.timezone.utc))):
        return f(*a)


ATTESTED = ("backup-proof", "schedule-removal", "portal", "admission")


# ------------------------------------------------------------------ guard texts, files, small answers
def text_cases():
    out = {}
    good = {"compliance_deployments": [{"deployment_status": "CRASHED", "stopped_at": "config.load"}],
            "compliance_variable_names": ["A"], "railway_config_apply_used": False, "captured_at": "2026-12-23T18:00:00Z"}
    more = {**good, "staged_on_compliance": {}, "unrelated_staged_changes": 0}
    for name, g, extra in (("guard", good, frozenset()), ("commission guard", more, None)):
        ex = lambda extra=extra: sr.GUARD_KINDS["commission_guard"] if extra is None else sr.GUARD_KINDS["compliance_guard"]  # noqa: E731
        out[name + "|as it is"] = lambda g=g, ex=ex: told(lambda: sr.guard_fatal_first(copy.deepcopy(g), ex()))
        for k in g:
            out["%s|without %s" % (name, k)] = lambda g=g, k=k, ex=ex: told(lambda: sr.guard_fatal_first({a: b for a, b in g.items() if a != k}, ex()))
        for status in ("CRASHED", "FAILED", "REMOVED", "SUCCESS", "BUILDING", "DEPLOYING", "INITIALIZING", "QUEUED", "WAITING"):
            out["%s|deployment %s" % (name, status)] = lambda g=g, s=status, ex=ex: told(
                lambda: sr.guard_fatal_first({**g, "compliance_deployments": [{"deployment_status": s, "stopped_at": "config.load"}]}, ex()))
    for k in ("COMPLIANCE_LEGAL_TOKEN", "COMPLIANCE_LEGAL_CALLER_TOKEN"):
        both = ["COMPLIANCE_LEGAL_TOKEN", "COMPLIANCE_LEGAL_CALLER_TOKEN"]
        out["legal tokens|without " + k] = lambda k=k, both=both: told(sr.compliance_guard, {**good, "compliance_variable_names": [n for n in both if n != k]})
    keys = ("compliance_deployments", "compliance_variable_names", "railway_config_apply_used", "captured_at", "deployment_status", "stopped_at",
            "staged_on_compliance", "unrelated_staged_changes")
    for k in keys:
        out["marks a guard|" + k] = lambda k=k: answer(sr.names_guard_key, {"a": [{k.upper(): 1}]})
        out["named in text|" + k] = lambda k=k: answer(sr.guard_key_named, "{'%s': 1, x" % k.title())
    for n, t in (("apply", '{"railway_config_apply_used": true, '), ("stopped", '{"stopped_at": "past config.load", ')):  # round 26: never judged
        out["cut off text|" + n] = lambda t=t: answer(lambda: str(sr.guard_in_form(t.encode(), "compliance_guard")[1]))
    # round 21: what only the reader by pairs sees: a key behind a word, a key in the other kind of quotes
    out["read by pairs|double"] = lambda: answer(lambda t: [k for k, _ in sr.paired_keys(t)], '{"a": 1 word "stopped_at": "listener", x')
    out["read by pairs|single"] = lambda: answer(lambda t: [k for k, _ in sr.paired_keys(t)], "{\"a\": 1 word 'stopped_at': 'listener', x")
    for status, places in sr.GUARD_TABLE.items():
        for place in places:
            out["guard row|%s|%s" % (status, place)] = lambda s=status, p=place: answer(sr.row_answer, {"deployment_status": s, "stopped_at": p})
    for e, c in (("b", "\b"), ("f", "\f"), ("n", "\n"), ("r", "\r"), ("t", "\t")):
        out["escape|" + e] = lambda e=e: answer(lambda: [ord(x) for x in sr.json_unescaped("\\" + e)])
    def a_guard(status="CRASHED", place="config.load", used=False):
        return {"compliance_deployments": [{"deployment_status": status, "stopped_at": place}], "compliance_variable_names": [], "railway_config_apply_used": used, "captured_at": "2026-12-24T01:00:00Z"}

    def judged(guard, answered):
        """guard_first of a file: its outcome, what was asked, and what ended the run. (the guard rule, round 25)"""
        asked, halted, run = [], [], types.SimpleNamespace(wrote=[], d=Path("/nowhere"), m={"run_id": "r"}, key=b"k")

        def ask(prompt):
            asked.append(re.search('"([^"]+)"', prompt).group(1))
            return asked[-1] if answered else "no"
        with tempfile.TemporaryDirectory() as d, patch.multiple(sr, names_in=lambda d: [], write_doubt=lambda *a: "guard-doubt-0001.json", say=lambda *a: None, ask=ask, halt=lambda run, name, why, *a: halted.append(why)):
            f = Path(d) / "guard.json"
            f.write_text(json.dumps(guard))
            with sr.signals_blocked():  # as in the real begin: the question puts that mask back, not another
                return told(sr.guard_first, run, "secret-commit", str(f), "compliance_guard") + "|asked:" + ",".join(asked) + "|halted:" + ",".join(halted)
    for code, guard in (("COMPLIANCE_STARTED_PAST_CONFIG_LOAD", a_guard("SUCCESS", "past config.load")), ("RAILWAY_CONFIG_APPLY_USED", a_guard(used=True))):
        for answered in (True, False):
            out["the guard says|%s %s" % (code, "typed" if answered else "not typed")] = lambda guard=guard, answered=answered: judged(guard, answered)
    for s in STATUS:
        out["never started|" + s] = lambda s=s: judged(a_guard(s, "never started"), False)
    commits = ("commitHash", "deployment_commit", "branch_head_commit", "main_merge_commit", "reviewed_head_commit", "other")
    for k in commits:
        out["a commit may stand at|" + k] = lambda k=k: answer(sr._allowed_digest, k, "a" * 40)
    for code in ("KEYSTORE_READ_FAILED", "SITTING1_LOCKED", "SITTING1_STOPPED", "SITTING1_CHANGED"):
        out["sitting 1 answered|" + code] = lambda code=code: answer(sr.sitting1_stops, code)
    out["image sources"] = lambda: told(sr.image_source_check)
    out["writer flags"] = lambda: answer(writer_line)
    for c in ("MEASUREMENT_SCHEMA", "FRESH_MEASUREMENT_REQUIRED", "ALL_FIVE_STORES_REQUIRED", "STORE_MEASUREMENT_SCHEMA", "NONNEGATIVE_BYTE_COUNTS_REQUIRED"):
        out["capacity|" + c] = lambda c=c: capacity(c)
    for reason, change in HOLDS.items():
        out["capacity holds|" + reason] = lambda change=change: capacity_hold(change)
    out["the export inside"] = lambda: answer(lambda: [len(sr.nested_exports("staged", {"converged_export": {"a": 1}})),
                                                       len(sr.nested_exports("capacity", {"end_state_export": {"a": 1}}))])
    out["signals trapped"] = lambda: answer(trapped)
    for c in string.ascii_letters + string.digits + "+.-_":
        out["url scheme|" + c] = lambda c=c: answer(sr.freeze_plan.url_credential, "run " + c + "://u:p@h")
    out["the end state"] = lambda: answer(lambda: sorted(sr.END_STATE_KEYS))
    for k in ("n", "run_id", "step", "prev"):
        out["registry marker|without " + k] = lambda k=k: marker(k)
    out["registry marker|as it is"] = lambda: marker(None)
    return out


def writer_line():
    run = types.SimpleNamespace(m={"code": sr.code_manifest()}, d=Path("/r"))
    return [a for a in sr.writer_argv(run, "/b", "0" * 64) if a.startswith("--confirm")]


def capacity(code):
    now = dt.datetime.fromisoformat(AT)
    good = {"measured_at": "2026-12-23T18:00:00Z", "stores": {m: {"source_bytes": 1, "source_files": 1, "available_bytes": 2 ** 32} for m in ("ledger", "legal", "compliance", "finance", "seo")}}
    bad = {"MEASUREMENT_SCHEMA": {**good, "x": 1}, "FRESH_MEASUREMENT_REQUIRED": {**good, "measured_at": "2026-12-22T18:00:00Z"},
           "ALL_FIVE_STORES_REQUIRED": {**good, "stores": {k: v for k, v in good["stores"].items() if k != "seo"}},
           "STORE_MEASUREMENT_SCHEMA": {**good, "stores": {**good["stores"], "seo": {}}},
           "NONNEGATIVE_BYTE_COUNTS_REQUIRED": {**good, "stores": {**good["stores"], "seo": {"source_bytes": -1, "source_files": 1, "available_bytes": 2 ** 32}}}}[code]
    return told(sr.verify_facts, "capacity", bad, None, {}, step="capacity", ctx=types.SimpleNamespace(chain=[], m={"kind": "admission"}), now=now)


HOLDS = {"HALF_OF_THE_BYTE_LIMIT_REACHED": {"source_bytes": 262144}, "HALF_OF_THE_FILE_LIMIT_REACHED": {"source_files": 16},
         "NOT_ENOUGH_FREE_SPACE_FOR_A_BACKUP": {"available_bytes": 1}, "GROWTH_IS_NOT_MEASURED_HERE": {"one_client_growth_bytes": 7}, "nothing": {}}


def capacity_hold(change):
    """The refusal of one store and what it tells the operator."""
    stores = {m: {"source_bytes": 1, "source_files": 1, "available_bytes": 2 ** 32} for m in ("ledger", "legal", "compliance", "finance", "seo")}
    ev = {"measured_at": "2026-12-23T18:00:00Z", "stores": {**stores, "legal": {**stores["legal"], **change}}}
    try:
        return "ok:" + sr.verify_facts("capacity", ev, None, {}, step="capacity", ctx=types.SimpleNamespace(
            chain=[{"step": "capacity", "status": "UNKNOWN", "at": "2026-12-23T17:59:59+00:00"}], m={"kind": "admission"}), now=dt.datetime.fromisoformat(AT))[0]
    except sr.Refused as e:
        return "refused:" + str(e) + "|" + json.dumps(getattr(e, "more", []), sort_keys=True)
    except Exception as e:  # noqa: BLE001
        return "CRASH:" + type(e).__name__


def marker(without):
    """registry_state over one marker (its anchor agrees), a key left out."""
    with tempfile.TemporaryDirectory() as t:
        mk = {k: v for k, v in {"n": 1, "run_id": "r", "step": "s", "prev": "0" * 64}.items() if k != without}
        (Path(t) / ("a" * 64)).write_text(json.dumps(mk))
        anchor = "1:" + hashlib.sha256(("0" * 64 + ":" + "a" * 64).encode()).hexdigest()
        real = sr.registry_dir
        sr.registry_dir = lambda: Path(t)
        try:
            return told(sr.registry_state, types.SimpleNamespace(get_registry=lambda i: anchor))
        finally:
            sr.registry_dir = real


# ------------------------------------------------------------------ decisions and freeze
def trapped():
    before = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)}
    with sr.signals_trapped():
        inside = {s.name: signal.getsignal(s) is not before[s] for s in before}
    return inside


def decision_cases():
    out = {}
    row = {"id": "D01-a", "status": "RESOLVED", "blocks": []}
    check = lambda r, **top: told(fp.check_decisions, {"decisions": [r], **top})  # noqa: E731
    out["decision|as it is"] = lambda: check(row)
    for k in row:
        out["decision|without " + k] = lambda k=k: check({a: b for a, b in row.items() if a != k})
    for k in ("question", "resolution", "decided_by"):
        out["decision|with " + k] = lambda k=k: check({**row, k: "yes"})
        out["decision|bad text in " + k] = lambda k=k: check({**row, k: "a\u202eb"})
    change = {"service": "seo", "field": "source", "value": "x"}
    out["decision|with admission_changes"] = lambda: check({**row, "admission_changes": [change]})
    for k in change:
        out["decision|admission change without " + k] = lambda k=k: check({**row, "admission_changes": [{a: b for a, b in change.items() if a != k}]})
    for k in ("schema", "status", "rule", "other"):
        out["decision|top key " + k] = lambda k=k: check(row, **{k: "x"})
    out["decision|no decisions key"] = lambda: told(fp.check_decisions, {})
    for s in ("RESOLVED", "OPEN", "DEFERRED", "RECOMMENDED", "FOUNDER_CONFIRMATION_REQUIRED", "RECOMMENDED_NOT_APPROVED", "DONE"):
        out["decision|status " + s] = lambda s=s: check({**row, "status": s, "blocks": ["admission"]})
        out["decision|status %s blocks nothing" % s] = lambda s=s: check({**row, "status": s})
    for n in [*NAMES, "owner-activation", "nowhere"]:
        out["decision|blocks " + n] = lambda n=n: check({**row, "blocks": [n]})
    for n in (*sr.freeze_plan.ALL_SERVICES, *("volume:" + v for v in sr.freeze_plan.ALL_VOLUMES), "nobody"):
        out["decision|admission change of " + n] = lambda n=n: check({**row, "admission_changes": [{**change, "service": n}]})
    return out


def freeze_cases():
    base, _ = rs.live_shape_export("sitting", captured="2026-12-22T18:00:00Z")
    raw, head = json.dumps(base), rs.reviewed_head()
    adm, _ = rs.live_shape_export("admission", captured="2026-12-22T18:00:00Z")
    out = {"freeze|sitting": lambda: answer(lambda: digest(fp.freeze(raw, head))),
           "freeze|admission": lambda: answer(lambda: digest(fp.freeze(json.dumps(adm), kind="admission", sitting1=lambda t: {}))),
           "freeze|the plan's inputs": lambda: answer(lambda: sorted(fp.freeze(raw, head)["input_sha256"]))}
    return out


def digest(plan):
    """What the plan says, without the ids and hashes that differ from run to run."""
    plan = {k: v for k, v in plan.items() if k not in ("target", "preserve", "input_sha256", "baseline_sha256")}
    text = re.sub(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", "<id>", json.dumps(plan, sort_keys=True))
    text = re.sub(r"\b[0-9a-f]{40}\b", "<commit>", text)  # the reviewed head is the commit these tests run at
    return hashlib.sha256(text.encode()).hexdigest()


# ------------------------------------------------------------------ exports and the comparison
def export_cases():
    out = {}
    for name, mutate, _ in X.rows():
        out["export|" + name] = lambda mutate=mutate: str(r17.outcome(fp, mutate))
    for v in ("NIXPACKS", "DOCKERFILE", "RAILPACK", "HEROKU", "PAKETO", "OTHER"):
        out["export|builder " + v] = lambda v=v: str(r17.outcome(fp, lambda b: X.cfg(b, "detection")["build"].update(builder=v)))
    for v in ("ON_FAILURE", "ALWAYS", "NEVER", "OTHER"):
        out["export|restart policy " + v] = lambda v=v: str(r17.outcome(fp, lambda b: X.cfg(b, "detection")["deploy"].update(restartPolicyType=v)))
    base, _ = rs.live_shape_export("admission", captured="2026-12-22T18:00:00Z")
    model = fp.check_baseline(copy.deepcopy(base), "admission")
    out["export admission|what is recorded"] = lambda: said(lambda: sr.comparable(model))
    for name, mutate, _ in X.admission_rows():
        out["export admission|" + name] = lambda mutate=mutate: str(r17.outcome(fp, mutate, "admission", base))
    return out


def compare_cases():
    """comparison() on one entity of each scope, one field changed or not reported."""
    svc = {"source": {"image": "a"}, "build": {"builder": "X"}, "deploy": {"runtime": "V2"}, "variableNames": ["A"], "domains": {"serviceDomains": []}, "tcpProxies": [],
           "mounts": {}, "state": "ACTIVE", "latestDeployment": {"id": "i"}}
    vol = {"id": "v", "serviceId": "s", "mountPath": "/d", "sizeMB": 1, "region": "r", "name": "n", "state": "READY"}
    env = {"region": "r", "buckets": [], "sharedVariableNames": [], "workspaceName": "w", "isEphemeral": False}
    whole = {"services": {"a": svc}, "volumes": {"o": vol}, "env": env}
    out = {"compare|equal": lambda: answer(sr.comparison, copy.deepcopy(whole), copy.deepcopy(whole))}
    for scope, e in (("services", svc), ("volumes", vol), ("env", env)):
        for f in e:
            for how, v in (("differs", {"zz": 1} if type(e[f]) is dict else ["ZZ"] if type(e[f]) is list else "zz"), ("null", None)):
                if how == "null" and f in ("source", "build", "deploy", "variableNames", "domains", "tcpProxies", "mounts", "latestDeployment"):
                    continue
                m = copy.deepcopy(whole)
                (m["env"] if scope == "env" else next(iter(m[scope].values())))[f] = v
                out["compare|%s %s %s" % (scope, f, how)] = lambda m=m: answer(sr.compare, copy.deepcopy(m), copy.deepcopy(whole))
    return out


# ------------------------------------------------------------------ credentials
def value(role):
    return hashlib.sha256((".".join(role)).encode()).hexdigest()


def inventory():
    """A complete, consistent set of values for every slot (None at the forbidden ones), built from the pinned tables."""
    from table_pins import K
    c = K.credential_plan
    raw = {tuple(k): None for k in c.REQUIRED}
    dests = {tuple(d): tuple(r) for r, ds in c.DIRECT.items() for d in ds}
    for k in raw:
        if k not in {tuple(x) for x in c.FORBIDDEN}:
            raw[k] = value(dests.get(k, k))
    for k, callers in c.CALLERS.items():
        raw[tuple(k)] = json.dumps({n: value(tuple(r)) for n, r in callers.items()})
    raw[tuple(c.LEDGER_MAP)] = json.dumps({hashlib.sha256(value(tuple(r)).encode()).hexdigest(): {"caller": g[0], "departments": [g[1]], "scope": "write"}
                                           for r, g in c.LEDGER.items()})
    return raw


def credential_cases():
    out, whole = {}, inventory()

    def planned(change):
        raw = dict(whole)
        change(raw)
        return answer(lambda: cp.plan({k: cp.Cell.absent() if v is None else cp.Cell.supplied(v) for k, v in raw.items()}).summary())

    def names(drop=(), add=()):
        have = ({k for k, v in whole.items() if v is not None} - set(drop)) | set(add)
        by = {}
        for s, n in sorted(have):
            by.setdefault(s, []).append(n)
        return by
    out["credentials|complete"] = lambda: planned(lambda r: None)
    out["credential names|complete"] = lambda: answer(cp.names_precheck, names())
    out["credential asks|complete"] = lambda: answer(cp.writer_asks, names())
    for k in sorted(whole):
        n = ".".join(k)
        if whole[k] is None:
            out["credentials|%s present" % n] = lambda k=k: planned(lambda r: r.__setitem__(k, "a" * 64))
            out["credential names|%s present" % n] = lambda k=k: answer(cp.names_precheck, names(add=[k]))
        else:
            out["credentials|%s absent" % n] = lambda k=k: planned(lambda r: r.__setitem__(k, None))
            out["credentials|%s another value" % n] = lambda k=k: planned(lambda r: r.__setitem__(k, "a" * 64))
            out["credential names|%s absent" % n] = lambda k=k: answer(cp.names_precheck, names(drop=[k]))
            out["credential entry|" + n] = lambda k=k: told(cp.check_entry, k, whole[k])
    from table_pins import K
    for role in sorted(K.credential_plan.ROLES):
        role = tuple(role)
        slots = {role, *(tuple(d) for d in K.credential_plan.DIRECT.get(role, ()))}

        def gone(r, role=role, slots=slots):
            for s in slots:
                r[s] = None
            for mk, callers in K.credential_plan.CALLERS.items():
                m = json.loads(r[tuple(mk)])
                r[tuple(mk)] = json.dumps({n: v for n, v in m.items() if tuple(callers[n]) != role})
            lm = tuple(K.credential_plan.LEDGER_MAP)
            r[lm] = json.dumps({d: g for d, g in json.loads(r[lm]).items() if d != hashlib.sha256(value(role).encode()).hexdigest()})
        out["credentials|role %s nowhere" % ".".join(role)] = lambda gone=gone: planned(gone)
        out["credential names|role %s nowhere" % ".".join(role)] = lambda slots=slots: answer(cp.names_precheck, names(drop=slots))
        out["credential asks|role %s nowhere" % ".".join(role)] = lambda slots=slots: answer(cp.writer_asks, names(drop=slots))
        out["credential role|" + ".".join(role)] = lambda slots=slots: answer(lambda: sorted(".".join(cp.role_of(s)) for s in slots))
    return out


def named_way(code):
    """Whether a refusal of the registry comes with what to do about it."""
    try:
        sr.registry_guard(lambda: sr.need(False, code), types.SimpleNamespace(get_registry=lambda i: None))
    except sr.Refused as e:
        raise sr.Refused(str(e) + "|says what to do:%s" % bool(getattr(e, "more", ()))) from None


class Ends(types.SimpleNamespace):
    """A run whose first use after halt accepted the cause says so."""
    @property
    def m(self):
        raise sr.Refused("ENDED")


CAUSES = ("STOP_SEEN", "STOP_COMMAND", "OPERATOR_FAIL", "SIGNAL", "SITTING1_STOPPED", "RAILWAY_CONFIG_APPLY_USED", "COMPLIANCE_STARTED_PAST_CONFIG_LOAD",
          "RECORD_UNCERTAIN", "WRITER_UNFINISHED", "KEYSTORE_READ_FAILED")
REGISTRY = ("EVIDENCE_REGISTRY", "EVIDENCE_REGISTRY_BROKEN", "EVIDENCE_REGISTRY_MISSING", "EVIDENCE_REGISTRY_UNANCHORED", "EVIDENCE_REGISTRY_ANCHOR_INVALID",
            "JSON_TOO_DEEP", *("EVIDENCE_MARKER_" + x for x in ("NOT_A_REGULAR_FILE", "TOO_LARGE", "NOT_UTF8", "MALFORMED", "DUPLICATE_KEY", "NON_FINITE_NUMBER",
                                                                "NOT_AN_OBJECT", "TOO_MANY_VALUES", "BAD_CHARACTER", "UNREADABLE")),
            "EVIDENCE_REGISTRY_CONFLICT", "EVIDENCE_ALREADY_USED", "KEYSTORE_READ_FAILED", "EVIDENCE_REGISTRY_BUSY")
STATUS = ("SUCCESS", "SLEEPING", "FAILED", "CRASHED", "REMOVED", "REMOVING", "SKIPPED", "BUILDING", "DEPLOYING", "INITIALIZING", "QUEUED", "WAITING", "NEEDS_APPROVAL", "COMPLETED")


def listed(name):
    """What the runner makes of a run directory with this one entry."""
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / name).touch()
        return sr.entries(d)


def synced(name):
    """What credential_plan.to_disk does on a platform with F_FULLFSYNC whose file system answers this error (names as on that platform)."""
    cp, done = sr.credential_plan, []

    def full(fd, cmd):
        raise OSError(999, "x")
    fake = types.SimpleNamespace(fcntl=full, F_FULLFSYNC=51), types.SimpleNamespace(errorcode={999: name}), types.SimpleNamespace(fsync=done.append)
    with patch.object(cp, "fcntl", fake[0]), patch.object(cp, "errno", fake[1]), patch.object(cp, "os", fake[2]):
        try:
            cp.to_disk(7)
        except OSError:
            return "raised"
    return "fsync %s" % done


def refusal_after(landed):
    e = sr.Command(Path("/x"), "merge").how_it_stands(types.SimpleNamespace(d=Path("/x"), key="0" * 64, m={"kind": "sitting"}, halted=False, accepted=False, wrote=[], landed=landed, chain=sr.Chain([], "0" * 64, False), status=lambda n: None), sr.Refused("X"))
    return str(e), [sorted(m) for m in getattr(e, "more", ())]


def round20_cases(frozen, seen):
    out = {}
    for c in CAUSES:
        out["ends|" + c] = lambda c=c: told(sr.halt, Ends(), "merge", c)
    for c in REGISTRY:
        out["registry says|" + c] = lambda c=c: told(named_way, c)
    capacity, run, now = next((ev, run, now) for step, _, ev, run, now in seen if step == "capacity")
    for s in STATUS:
        def ends(s=s):
            ev = copy.deepcopy(capacity["end_state_export"])
            next(x for x in ev["services"] if x["service"]["name"] == "legal")["latestDeployment"]["status"] = s
            return told(sr.runs_the_plan, ev, frozen, run) if s != "COMPLETED" else told(sr.export_for, ev, frozen, None, now, "END_STATE")
        out["the end state runs|" + s] = ends
    begun = [i for i, r in enumerate(run.chain) if r["status"] == "UNKNOWN" and r["step"] not in ("baseline", "decisions")]
    for i in begun:
        part = types.SimpleNamespace(chain=run.chain[:i + 1])
        out["changed last|" + run.chain[i]["step"]] = lambda part=part: answer(lambda: {n: s for n, (s, _) in sr.last_changes(frozen, part).items()})
    for step in [r["step"] for r in run.chain if r["status"] == "UNKNOWN"]:
        out["must run at|" + step] = lambda step=step: answer(sr.must_run, step, ["backup-trigger", "detection", "legal"])
    for c in ("STOPPED", "CHANGED", "NOT_A_SITTING_RUN", "NOT_COMPLETE", "TARGET_MISMATCH", "END_STATE_NOT_RECORDED", "RUN_LOCKED"):
        out["sitting 1 says|" + c] = lambda c="SITTING1_" + c: answer(sr.sitting1_stops, c)
    def late(code):
        with patch.object(sr, "in_time", side_effect=sr.Refused(code + ":AND_MORE")):
            return sr.too_late(None, "merge")
    for c in ("BASELINE_STALE", "ADMISSION_BASELINE_STALE", "ADMISSION_CAPACITY_STALE", "FIRST_DUE_IN_PAST", "FIRST_DUE_TOO_SOON", "TOO_LITTLE_TIME_FOR_THE_STEPS_AHEAD", "PREVIOUS_STEP_NOT_PASS"):
        out["it is too late|" + c] = lambda c=c: answer(late, c)
    for step in ("secret-commit", "compliance-commission", "owner-activation:compliance"):
        def is_known(word, ends, step=step):
            ld = {"id": "a", "at": "2026-12-28T17:00:00.000000Z", "status": word, **({"log_ends_at": ends} if ends else {})}
            return (fp.compliance_unfit(ld, sr.compliance_place(types.SimpleNamespace(chain=[{"step": step}]), {"kind": "sitting"})) or ("known",))[0]
        for s in (x for x in STATUS if x != "COMPLETED"):
            for ends in (None, "config.load"):
                out["compliance shows|%s %s %s" % (s, ends, step)] = lambda s=s, ends=ends, is_known=is_known: answer(is_known, s, ends)
    for name in ("manifest.json", "STOP", "writer-state.json", "plan.json", "something-else"):
        out["in the run directory|" + name] = lambda name=name: answer(listed, name)
    for e in ("ENOTSUP", "EOPNOTSUPP", "ENOTTY", "EINVAL", "ENOSYS", "EIO", "ENOSPC"):
        out["the full sync is refused with|" + e] = lambda e=e: synced(e)
    for landed in ("PASS", "UNKNOWN", None):
        out["refused after a record landed|%s" % landed] = lambda landed=landed: answer(refusal_after, landed)
    for service in ("seo", "observer", "coordinator", "backup-trigger", "volume:legal", "environment"):
        for field in ("id", "serviceId", "mountPath", "sizeMB", "region", "isEphemeral", "mounts", "deploy:startCommand", "source"):
            out["no decision can allow|%s %s" % (service, field)] = lambda s=service, f=field: answer(fp.never_passes, s, f)
    return out


def whole_cases(frozen):
    """The rehearsal of the whole sitting, and what the runner says it wants."""
    def go():
        with rs.before_the_merge():
            return answer(lambda: [r["step"] for r in sr.rehearse(copy.deepcopy(frozen), git=sr.PlannedMerge(rs.reviewed_head()),
                                                                  now=dt.datetime(2026, 12, 23, 18, tzinfo=U)).chain if r["status"] == "PASS"])
    return {"rehearsal|a good plan": go, "target|converge": lambda: answer(sr.converge_target),
            "targets|authorized": lambda: answer(lambda: rs.live_shape_export("sitting")[0]["environment"]["project"]["id"] == sr.provision_operator.AUTHORIZED_TARGET["project_id"])}


def all_cases(now=None):
    """{name: callable}. rs.merge_patches() must be active. now: the clock of the sitting whose evidence is judged."""
    frozen, seen = ids.walk(now)
    out = {}
    for group in (evidence_cases(frozen, seen), store_cases(), step_cases(frozen), text_cases(), decision_cases(), freeze_cases(), compare_cases(),
                  export_cases(), credential_cases(), whole_cases(frozen), round20_cases(frozen, seen)):
        assert not set(group) & set(out)
        out.update(group)
    return out


@contextlib.contextmanager
def without(module, name, *place):
    """The code reads this table without one entry (table_pins.deleted); the table in the file is untouched."""
    import table_pins as P
    real, changed = getattr(module, name), P.deleted(getattr(module, name), *place)
    # STEPS is read through BY_NAME (the same dicts by name)
    patched = {name: changed, **({"BY_NAME": {s["name"]: s for s in changed if "name" in s}} if name == "STEPS" else {})}
    before = {n: getattr(module, n) for n in patched}
    for n, v in patched.items():
        setattr(module, n, v)
    try:
        yield
    finally:
        for n, v in before.items():
            setattr(module, n, v)
