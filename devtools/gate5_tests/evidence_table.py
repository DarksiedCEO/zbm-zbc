"""Round 20 (rt-inquisitor p5_doc_table.py: five rows of the checklist named fewer keys than the runner asks for): the table of the evidence
files, key by key, for docs/deploy/gate5-sitting-checklist.md, written from the evidence of the rehearsal's own walk, which the real begin
and close checks have just accepted. By hand, after a reviewed change:  python3 devtools/gate5_tests/evidence_table.py
test_gate5_runner2_round20_docs compares the checklist with it, and shows that the runner refuses a file without any one of these keys."""
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent
CHECKLIST = TESTS.parents[1] / "docs/deploy/gate5-sitting-checklist.md"
BEGIN, END = "<!-- evidence table: begin -->\n", "<!-- evidence table: end -->\n"
EXPORT = "a full export"


def keys(ev):
    """The keys of an evidence object in words; rows by service in brackets."""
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
        elif type(v) is dict and k != "live_variable_names" and k != "stores":
            out.append("`%s` (%s)" % (k, ", ".join("`%s`" % x for x in sorted(v))))
        else:
            out.append("`%s`" % k)
    return ", ".join(out)


def table(seen, steps):
    """seen: what test_gate5_runner2_round19_ids.walk gives; steps: the runner's STEPS."""
    lines = ["| Step | File | Keys |", "|---|---|---|"]
    for s in steps:
        if s["name"] == "admission":
            continue
        for slot, kind in (("begin `--evidence`", s["pre"]), ("begin `--production-export`", s["pre_export"]), ("close `--evidence`", s["evidence"])):
            if kind in (None, "decisions", "writer_state"):
                continue
            lines.append("| %s | %s | %s |" % (s["name"], slot, keys(next(ev for step, k, ev, _, _ in seen if (step, k) == (s["name"], kind)))))
    # Round 21 (rt-inquisitor J8): the admission run, whose capacity takes no export and whose attestation names the run.
    first = {(step, kind): ev for step, kind, ev, _, _ in reversed(seen)}
    capacity = {k: v for k, v in first["capacity", "capacity"].items() if k != "end_state_export"}
    for name, ev in (("baseline", first["baseline", "baseline"]), ("capacity", capacity), ("admission", {**first["backup-proof", "attest"], "admission_run_id": ""})):
        lines.append("| %s (admission run) | close `--evidence` | %s |" % (name, keys(ev)))
    return "\n".join(lines) + "\n"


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
    new, text = table(ids.walk()[1], sr.STEPS), CHECKLIST.read_text()
    CHECKLIST.write_text(text[:text.index(BEGIN) + len(BEGIN)] + new + text[text.index(END):])
    print(new)
