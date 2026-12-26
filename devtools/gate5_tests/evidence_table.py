"""Round 20 (rt-inquisitor p5_doc_table.py: five rows of the checklist named fewer keys than the runner asks for): the table of the evidence
files, key by key, for docs/deploy/gate5-sitting-checklist.md, written from the evidence of the rehearsal's own walk, which the real begin
and close checks have just accepted. By hand, after a reviewed change:  python3 devtools/gate5_tests/evidence_table.py
test_gate5_runner2_round20_docs compares the checklist with it, and shows that the runner refuses a file without any one of these keys."""
import datetime as dt
import json
import re
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent
CHECKLIST = TESTS.parents[1] / "docs/deploy/gate5-sitting-checklist.md"
FIXED = ("569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a", "bc6d371aa2703a231e03180b1c09907fc25a20dc09f44cdeb5a82f854df070f5")  # production's commit (D07); the seed: the same in every sitting
A_DAY = dt.datetime(2026, 12, 28, 17, 0, tzinfo=dt.timezone.utc)  # of the examples
INSTANT = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z")
FORMS = {re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"): "00000000-0000-4000-8000-%012d", re.compile("[0-9a-f]{64}"): "%064d", re.compile("[0-9a-f]{40}"): "%040d"}
BEGIN, END = "<!-- evidence table: begin -->\n", "<!-- evidence table: end -->\n"
EXPORT = "a full export"
BY_NAME = {"live_variable_names": "by service", "stores": "by owner", "roles": "by service"}  # their keys are names of production, not keys of the file
EXAMPLES = TESTS.parents[1] / "docs/deploy/gate5-examples"
THE_EXPORT = "full-export.json"  # one example for every full export
THE_WORDS = "guard-words-for-stopped_at.json"  # round 26: no example of a file, the list of the accepted words
SEE = "<a full export: see " + THE_EXPORT + ">"


def keys(ev):
    """The keys of an evidence object in words, at any depth (round 22, K6); rows by service in brackets."""
    if "environment" in ev:
        return EXPORT
    out = []
    for k in sorted(ev):
        v = ev[k]
        if type(v) is dict and "environment" in v:
            out.append("`%s` (%s)" % (k, EXPORT))
        elif k == "services":
            rows = {}
            for name in sorted(v):
                rows.setdefault(", ".join("`%s`" % x + (" (%s)" % keys(y) if type(y) is dict else "") for x, y in sorted(v[name].items())), []).append(name)
            out.append("`services`: " + "; ".join("%s (%s)" % (", ".join(names), row) for row, names in rows.items()))
        elif k in BY_NAME:
            row = next(iter(v.values()))
            out.append("`%s` (%s: %s)" % (k, BY_NAME[k], keys(row) if type(row) is dict and k == "stores" else "names" if type(row) is list else "name and value"))
        elif type(v) is dict:
            out.append("`%s` (%s)" % (k, keys(v)))
        elif type(v) is list and v and type(v[0]) is dict:
            out.append("`%s` (a list; each row: %s)" % (k, keys(v[0])))
        else:
            out.append("`%s`" % k)
    return ", ".join(out)


def files_of(seen, steps):
    """[(step, slot, evidence)] of a sitting, in order."""
    for s in steps:
        if s["name"] == "admission":
            continue
        for slot, kind in zip(SLOTS, (s["pre"], s["pre_export"], s["evidence"])):
            if kind not in (None, "decisions", "writer_state"):
                yield s["name"], slot, next(ev for step, k, ev, _, _ in seen if (step, k) == (s["name"], kind))


def table(seen, steps):
    """seen: what test_gate5_runner2_round19_ids.walk gives; steps: the runner's STEPS."""
    lines = ["| Step | File | Keys |", "|---|---|---|"]
    takes_a_second = {step for step, kind, _, _, _ in seen if kind == "close_export"}  # round 30
    rows = []
    for step, slot, ev in files_of(seen, steps):
        rows += [(step, slot, ev), *([(step, "close `--production-export`", next(e for s, k, e, _, _ in seen if (s, k) == (step, "close_export")))] if step in takes_a_second and slot.startswith("close") else [])]
    for step, slot, ev in rows:
        lines.append("| %s | %s | %s |" % (step, slot, keys(ev)))
    # Round 21 (rt-inquisitor J8): the admission run, whose capacity takes no export and whose attestation names the run.
    first = {(step, kind): ev for step, kind, ev, _, _ in reversed(seen)}
    capacity = admission_capacity(seen)
    for name, ev in (("baseline", first["baseline", "baseline"]), ("capacity", capacity), ("admission", {**first["backup-proof", "attest"], "admission_run_id": ""})):
        lines.append("| %s (admission run) | close `--evidence` | %s |" % (name, keys(ev)))
    return "\n".join(lines) + "\n"


def admission_capacity(seen):
    """The close file of capacity in an admission run (round 27: it has an example of its own)."""
    ev = next(ev for step, kind, ev, _, _ in seen if (step, kind) == ("capacity", "capacity"))
    return {k: ev[k] for k in ("measured_at", "stores")}


ADMISSION_CAPACITY = "admission.capacity.close.json"
SLOTS = {"begin `--evidence`": "begin", "begin `--production-export`": "production-export", "close `--evidence`": "close"}


def examples(seen, steps):
    """{file name: what it holds}: one example of every evidence file, from the same honest walk. A full export stands once; elsewhere SEE names it. Ids and digests
    are numbered, so that nobody takes one for a real one."""
    numbers = {}

    def plain(x):
        if type(x) is dict:
            return SEE if "environment" in x and "schema" in x else {plain(k): plain(x[k]) for k in sorted(x)}
        if type(x) is list:
            return [plain(v) for v in x]
        form = next((f for f in FORMS if type(x) is str and f.fullmatch(x)), None)
        if form is None or x in FIXED:
            return x
        return FORMS[form] % numbers.setdefault(x, 1 + sum(1 for y in numbers if form.fullmatch(y)))
    out = {}
    for step, slot, ev in files_of(seen, steps):
        if "environment" not in ev:
            out[name_of(step, slot)] = plain(ev)
        elif THE_EXPORT not in out:
            out[THE_EXPORT] = {k: plain(v) for k, v in ev.items()}
    out[ADMISSION_CAPACITY] = plain(admission_capacity(seen))
    import sitting_runner as sr
    out[THE_WORDS] = {"what_this_is": "no evidence file: the four words that stopped_at takes in a row of the Compliance guard, and what each says. Look for the first one first",
                      "stopped_at": dict(sr.GUARD_PLACES), "a_row_that_says_what_must_not_be": {"deployment_status": "CRASHED", "stopped_at": sr.PAST}}
    return out


def name_of(step, slot):
    return "%s.%s.json" % (step.replace(":", "-"), SLOTS[slot])


def filled(example, real):
    """The example with what is another one in every sitting (ids, digests, times) as `real` has it. Another key, another number of rows: ValueError."""
    if example == SEE and type(real) is dict and "environment" in real:
        return real
    if type(example) is not type(real) or (type(real) in (dict, list) and len(example) != len(real)) or (type(real) is dict and set(example) != set(real)):
        raise ValueError("the example has another form: %s / %s" % (str(example)[:200], str(real)[:200]))
    if type(real) is dict:
        return {k: filled(example[k], real[k]) for k in real}
    if type(real) is list:
        return [filled(a, b) for a, b in zip(example, real)]
    if type(real) is str and example not in FIXED and any(f.fullmatch(example) and f.fullmatch(real) for f in (INSTANT, *FORMS)):
        return real
    return example


def written():
    text = CHECKLIST.read_text()
    return text[text.index(BEGIN) + len(BEGIN):text.index(END)]


if __name__ == "__main__":
    sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
    import runner2_support as rs
    import sitting_runner as sr
    import test_gate5_runner2_round19_ids as ids
    for p in rs.merge_patches():
        p.start()
    seen = ids.walk(A_DAY)[1]
    new, text = table(seen, sr.STEPS), CHECKLIST.read_text()
    EXAMPLES.mkdir(exist_ok=True)
    for old in EXAMPLES.glob("*.json"):
        old.unlink()
    for name, x in examples(seen, sr.STEPS).items():
        (EXAMPLES / name).write_text(json.dumps(x, indent=1) + "\n")
    CHECKLIST.write_text(text[:text.index(BEGIN) + len(BEGIN)] + new + text[text.index(END):])
    print(new)
