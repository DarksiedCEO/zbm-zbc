"""Trust boundary of the 2026 code harness (Lane G): what a change may NOT do to the harness's own inputs.

``check --strict-allowlist`` compares three committed files with their BASE versions (``git show <base>:<path>``):

* ``devtools/modern_code_allowlist.json``: any widening is a violation unless approved by an approver named in the
  BASE approvers file: a new entry, a larger count, an entry whose rule/path/line text changed (it is a new key), an
  ``approved_by`` added or changed, and ``release_date_floor`` removed (null) or lowered (that one needs
  ``release_date_floor_approved_by``).
* ``devtools/modern_code_approvers.json``: any approver added since the base is a violation. Approvers therefore
  change only by a commit a human lands on the protected branch over a red check (docs/ci.md).
* ``devtools/release_dates.json``: a date changed or removed since the base is a violation; an added date is
  allowed offline (``release_dates.py verify`` re-fetches added dates in CI, where there is network).

``approved_by`` is ``"<approver id>: <where the approval was given>"``. This binds approvals to a short list a PR
cannot extend; it does NOT prove who typed the string (anyone can write an approver's id): that needs signed
approvals or CODEOWNERS review, proposed in docs/ci.md. Without an approvers file at the base, approvals are
honoured as free text (the pre-Dec-9 behaviour) except in CI mode, where none is honoured (fail closed).

Round harness-4 (AEGIS rr-supply-chain-a1805e2):

* The three trust files are read only as REGULAR files at their fixed repo paths, at HEAD (``lstat`` of every path
  component, before anything resolves) and at the base (``git ls-tree`` mode 100644/100755). A symlink, directory,
  gitlink or other non-regular entry fails closed: a symlink could point the comparison at a file the base never had.
* ``workflow_gate_problems``: once the BASE ``.github/workflows/ci.yml`` carries the pinned ``code-harness`` block
  (between GATE_BEGIN and GATE_END), the HEAD ci.yml must carry the identical block, the identical top-level ``on:``,
  ``env:``, ``defaults:`` and ``permissions:`` blocks, and a ``required`` job that needs ``code-harness`` and fails
  unless it succeeded; no other workflow may define a job keyed or named ``required`` / ``code-harness`` /
  ``harness-gate``. ``.github/workflows/harness-gate.yml`` (``pull_request_target``: GitHub runs the BASE branch's
  copy, so the run that judges a change is not the change's) must stay byte-identical once the base has it. A change
  to the gate therefore lands only by a commit a human merges over the red check (like an approver).
"""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
from collections import Counter
from pathlib import Path

APPROVERS_REL = "devtools/modern_code_approvers.json"
TAG = "HYGIENE M9x-allowlist"
TRUST_TAG = "HYGIENE M9x-trust"
CI_REL = ".github/workflows/ci.yml"
GATE_BEGIN = "  # >>> code-harness gate (pinned: the base checker fails a change to anything up to the end marker)"
GATE_END = "  # <<< code-harness gate"
GATE_JOB = "code-harness"
# the `required` job must need the harness job and fail unless it SUCCEEDED (skipped is not enough)
REQUIRED_NEEDS = "      - code-harness"
REQUIRED_CHECK = '          if needs["code-harness"]["result"] != "success":'
PINNED_TOP = ("on", "env", "defaults", "permissions")
# The pull_request_target twin: GitHub runs it from the BASE branch, so a change cannot edit the run that judges it.
GATE_WF_REL = ".github/workflows/harness-gate.yml"
GATE_WF_JOB = "harness-gate"
CHECK_NAMES = {"required", GATE_JOB, GATE_WF_JOB}


class TrustFileError(Exception):
    """A trust file is a symlink or not a regular file (HEAD or base): the check fails closed (exit 2)."""


def regular_head_text(repo: Path, rel: str) -> str | None:
    """The text of ``repo/rel`` read as a regular file, every path component checked with ``lstat`` first (no
    symlink anywhere on the way, no directory or device at the end). None: the file does not exist (or is not
    UTF-8: the parsers then report it). Raises TrustFileError otherwise."""
    cur = repo
    parts = rel.split("/")
    for i, part in enumerate(parts):
        cur = cur / part
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            return None
        except OSError as e:
            raise TrustFileError(f"{TRUST_TAG} {rel}: cannot lstat {'/'.join(parts[:i + 1])}: {e}") from e
        if stat.S_ISLNK(st.st_mode):
            raise TrustFileError(f"{TRUST_TAG} {rel}: {'/'.join(parts[:i + 1])} is a symlink; trust files are read "
                                 "only as regular files at their fixed path")
        last = i == len(parts) - 1
        if (last and not stat.S_ISREG(st.st_mode)) or (not last and not stat.S_ISDIR(st.st_mode)):
            raise TrustFileError(f"{TRUST_TAG} {rel}: {'/'.join(parts[:i + 1])} is not a regular "
                                 f"{'file' if last else 'directory'}")
    try:
        fd = os.open(cur, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as e:
        raise TrustFileError(f"{TRUST_TAG} {rel}: cannot open without following links: {e}") from e
    with os.fdopen(fd, "rb") as fh:
        data = fh.read()
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def base_entry_mode(repo: Path, base: str, rel: str) -> str | None:
    """The git mode of ``rel`` at ``base`` (``100644`` ...), or None when absent. Raises TrustFileError when git
    fails or a parent component is not a tree."""
    try:
        r = subprocess.run(["git", "-c", "core.quotepath=off", "ls-tree", "-z", base, "--", rel], cwd=repo,
                           capture_output=True, timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise TrustFileError(f"{TRUST_TAG} {rel}: git ls-tree at the base failed: {e}") from e
    if r.returncode != 0:
        raise TrustFileError(f"{TRUST_TAG} {rel}: git ls-tree at the base failed: "
                             f"{r.stderr.decode('utf-8', 'replace').strip()}")
    for item in r.stdout.split(b"\0"):
        if item:
            meta, _, path = item.partition(b"\t")
            if path.decode("utf-8", "surrogateescape") == rel:
                return meta.split(b" ")[0].decode("ascii", "replace")
    return None


def check_base_regular(repo: Path, base: str, rel: str) -> None:
    """Raise TrustFileError when ``rel`` exists at ``base`` as anything but a regular blob (symlink 120000, gitlink
    160000, a tree)."""
    mode = base_entry_mode(repo, base, rel)
    if mode is not None and mode not in ("100644", "100755"):
        raise TrustFileError(f"{TRUST_TAG} {rel}: is git mode {mode} at the base {base[:12]}, not a regular file; "
                             "refusing to read it")


# ================================================================================================== workflow gate

def _top_blocks(text: str) -> dict[str, list[str]]:
    """Top-level key -> its lines (key line included, trailing blank/comment lines dropped). Duplicate keys map to
    the concatenation, which then never equals a single base block."""
    out: dict[str, list[str]] = {}
    cur: str | None = None
    for ln in text.split("\n"):
        m = re.match(r"^([A-Za-z\"'][^:#]*?):(?:\s|$)", ln)
        if m and not ln.startswith((" ", "#")):
            cur = m.group(1).strip("\"'")
            out.setdefault(cur, []).append(ln.rstrip())
        elif cur is not None and (ln.startswith((" ", "\t")) or not ln.strip()):
            out[cur].append(ln.rstrip())
        elif ln.startswith("#") and cur is not None:
            out[cur].append(ln.rstrip())          # a column-0 comment does not end a YAML block
    for k, v in out.items():
        while v and (not v[-1].strip() or v[-1].lstrip().startswith("#")):
            v.pop()
    return out


def gate_block(text: str) -> tuple[str | None, int]:
    """(the pinned block from GATE_BEGIN to GATE_END inclusive, how many GATE_BEGIN lines there are)."""
    lines = text.split("\n")
    starts = [i for i, ln in enumerate(lines) if ln.rstrip() == GATE_BEGIN]
    if len(starts) != 1:
        return None, len(starts)
    ends = [i for i, ln in enumerate(lines) if ln.rstrip() == GATE_END and i > starts[0]]
    if not ends:
        return None, 1
    return "\n".join(ln.rstrip() for ln in lines[starts[0]:ends[0] + 1]), 1


def _job_blocks(text: str) -> dict[str, list[str]]:
    """Job key -> its lines, for the `jobs:` mapping of a workflow read as text (two-space job keys)."""
    out: dict[str, list[str]] = {}
    in_jobs, cur = False, None
    for ln in text.split("\n"):
        if not ln.startswith((" ", "#")) and ln.strip():
            in_jobs = ln.rstrip() == "jobs:"
            cur = None
            continue
        if not in_jobs:
            continue
        m = re.match(r"^  ([^\s#][^:]*):\s*(?:#.*)?$", ln)
        if m:
            cur = m.group(1).strip("\"'")
            out.setdefault(cur, [])
            out[cur].append(ln)
        elif cur is not None:
            out[cur].append(ln)
    return out


def _job_names(text: str) -> set[str]:
    """Every job key and every job-level `name:` value of a workflow."""
    names: set[str] = set()
    for key, lines in _job_blocks(text).items():
        names.add(key)
        for ln in lines:
            m = re.match(r"^    name:\s*(.+?)\s*$", ln)
            if m:
                names.add(m.group(1).strip("\"'"))
    return names


def gate_workflow_problems(base_wf: str | None, head_wf: str | None) -> list[str]:
    """The pull_request_target gate workflow, once at the base, must stay byte-identical (and a regular file)."""
    if base_wf is None:
        return []
    if head_wf != base_wf:
        return [f"{TRUST_TAG} {GATE_WF_REL}: {'removed' if head_wf is None else 'changed'} since the base; the gate "
                "workflow changes only by a commit a human lands over this red check"]
    return []


def workflow_gate_problems(base_ci: str | None, head_ci: str | None,
                           other_workflows: dict[str, str]) -> tuple[list[str], str | None]:
    """(violations, note). See the module docstring. ``other_workflows``: HEAD's other .github/workflows files
    (the gate workflow excluded)."""
    if base_ci is None or gate_block(base_ci)[0] is None:
        return [], (f"{CI_REL} at the base carries no pinned {GATE_JOB} block (bootstrap): the workflow gate is not "
                    "compared")
    tag = f"{TRUST_TAG} {CI_REL}"
    if head_ci is None:
        return [f"{tag}: removed or unreadable; the base runs the {GATE_JOB} gate"], None
    out: list[str] = []
    want, _ = gate_block(base_ci)
    have, n = gate_block(head_ci)
    if have is None:
        out.append(f"{tag}: the pinned {GATE_JOB} block is missing or broken ({n} begin marker(s)); a change may not "
                   "remove or edit its own gate")
    elif have != want:
        out.append(f"{tag}: the pinned {GATE_JOB} block differs from the base; a change may not weaken or edit its own "
                   "gate (a human lands gate changes over this red check)")
    b_top, h_top = _top_blocks(base_ci), _top_blocks(head_ci)
    for key in PINNED_TOP:
        if b_top.get(key) != h_top.get(key):
            out.append(f"{tag}: top-level `{key}:` differs from the base (it reaches the {GATE_JOB} job)")
    jobs = _job_blocks(head_ci)
    req = jobs.get("required")
    if req is None:
        out.append(f"{tag}: no `required` job")
    else:
        body = [ln.rstrip() for ln in req]
        if REQUIRED_NEEDS not in body:
            out.append(f"{tag}: the `required` job does not need `{GATE_JOB}`")
        if REQUIRED_CHECK not in body:
            out.append(f"{tag}: the `required` job does not fail unless `{GATE_JOB}` succeeded (line "
                       f"{REQUIRED_CHECK.strip()!r} is missing)")
        if "    if: always()" not in body:
            out.append(f"{tag}: the `required` job is not `if: always()`")
        if any("continue-on-error" in ln for ln in body):
            out.append(f"{tag}: the `required` job has continue-on-error")
    keys = [m.group(1) for m in re.finditer(r"(?m)^([A-Za-z\"'][^:#\s]*):", head_ci)]
    for k in sorted({k for k in keys if keys.count(k) > 1}):
        out.append(f"{tag}: duplicate top-level key {k!r}")
    for name in ("required", GATE_JOB, GATE_WF_JOB):
        named = [k for k, lines in jobs.items() if name in _job_names("jobs:\n" + "\n".join(lines))]
        if len(named) != (0 if name == GATE_WF_JOB else 1):
            out.append(f"{tag}: {len(named)} jobs keyed or named `{name}` "
                       f"({'none: that check is ' + GATE_WF_REL + ' only' if name == GATE_WF_JOB else 'exactly one'})")
    if have is not None:
        job = "\n".join(ln.rstrip() for ln in jobs.get(GATE_JOB, []))
        if not job.startswith(have.split("\n", 1)[1]):
            out.append(f"{tag}: the pinned block is not the `{GATE_JOB}` job under `jobs:`")
    for path, text in sorted(other_workflows.items()):
        clash = _job_names(text) & CHECK_NAMES
        if clash:
            out.append(f"{TRUST_TAG} {path}: defines a job keyed or named {sorted(clash)}: only {CI_REL} may report "
                       "the checks branch protection requires")
    return out, None


class ApproversError(Exception):
    """The approvers file is malformed: the check fails closed (exit 2)."""


def parse_approvers(text: str, where: str) -> set[str]:
    """Approver ids from ``{"approvers": [{"id": "...", "name": "...", ...}]}``."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ApproversError(f"{where}: {e}") from e
    items = data.get("approvers") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ApproversError(f"{where}: needs an 'approvers' list")
    ids: set[str] = set()
    for i, a in enumerate(items):
        if not (isinstance(a, dict) and isinstance(a.get("id"), str) and a["id"].strip()
                and ":" not in a["id"] and isinstance(a.get("name"), str) and a["name"].strip()):
            raise ApproversError(f"{where}: approver {i} needs a non-empty id (no ':') and a name: {a!r}")
        ids.add(a["id"].strip())
    return ids


def approver_of(approved_by: object) -> str | None:
    """The approver id an ``approved_by`` string names (text before the first ':'), or None."""
    if not isinstance(approved_by, str) or ":" not in approved_by:
        return None
    who = approved_by.split(":", 1)[0].strip()
    return who or None


def is_approved(approved_by: object, approvers: set[str] | None) -> bool:
    """Whether ``approved_by`` counts. ``approvers`` None means no approvers file at the base (legacy: any
    non-empty string counts; CI mode passes an empty set instead, so nothing counts)."""
    if not isinstance(approved_by, str) or not approved_by.strip():
        return False
    if approvers is None:
        return True
    return approver_of(approved_by) in approvers


def honoured(entries: list[dict], approvers: set[str] | None) -> tuple[list[dict], list[str]]:
    """The entries with every ``approved_by`` that does not count removed (an unapproved entry is still recorded
    debt; it just cannot cover a changed line), and one note per removal."""
    out, notes = [], []
    for e in entries:
        by = e.get("approved_by")
        if by and not is_approved(by, approvers):
            e = {k: v for k, v in e.items() if k != "approved_by"}
            notes.append(f"{e['rule']} {e['path']} {e['contains']!r}: approved_by {by!r} does not name an approver "
                         f"of {APPROVERS_REL} at the base; not honoured")
        out.append(e)
    return out, notes


def _entries(data: dict) -> tuple[Counter, dict[tuple[str, str, str], set[str]]]:
    count: Counter = Counter()
    by: dict[tuple[str, str, str], set[str]] = {}
    for e in data.get("allow", []):
        key = (e["rule"], e["path"], e["contains"])
        count[key] += e["count"]
        if e.get("approved_by"):
            by.setdefault(key, set()).add(e["approved_by"])
    return count, by


def allowlist_widening(base: dict | None, head: dict, approvers: set[str] | None, allow_rel: str) -> list[str]:
    """Violations: the allowlist widened since the base without a counting approval. ``base`` None: the base has
    no allowlist (bootstrap): nothing to compare, the caller prints a note."""
    if base is None:
        return []
    out: list[str] = []
    bf, hf = base.get("release_date_floor"), head.get("release_date_floor")
    if bf and (not hf or hf < bf) and not is_approved(head.get("release_date_floor_approved_by"), approvers):
        out.append(f"{TAG} {allow_rel}: release_date_floor {bf} -> {hf} since the base: removing or lowering the "
                   "floor needs release_date_floor_approved_by naming a base approver")
    before, before_by = _entries(base)
    now, now_by = _entries(head)
    for key, n in sorted(now.items()):
        grew = n > before.get(key, 0)
        new_approvals = now_by.get(key, set()) - before_by.get(key, set())
        if not (grew or new_approvals):
            continue
        bad = [a for a in new_approvals if not is_approved(a, approvers)]
        if grew and now_by.get(key) and not any(is_approved(a, approvers) for a in now_by[key]):
            bad = sorted(now_by[key])
        for a in bad:
            out.append(f"{TAG} {allow_rel}: {key[0]} {key[1]} {key[2]!r}: widened since the base (count "
                       f"{before.get(key, 0)} -> {n}) with approved_by {a!r}, which does not name an approver of "
                       f"{APPROVERS_REL} at the base")
    return out


def approvers_widening(base: set[str] | None, head: set[str] | None) -> list[str]:
    """Violations: approvers added since the base (removing one narrows and is fine)."""
    added = sorted((head or set()) - (base or set()))
    return [f"{TAG} {APPROVERS_REL}: approver {a!r} added since the base: approvers are added only by a commit a "
            "human lands on the protected branch, never by the change that uses them" for a in added]


def snapshot_widening(base: dict[str, dict[str, str]] | None, head: dict[str, dict[str, str]],
                      snapshot_rel: str) -> tuple[list[str], int]:
    """(violations, number of added dates): a date changed or removed since the base is a violation."""
    if base is None:
        return [], sum(len(v) for v in head.values())
    out: list[str] = []
    added = 0
    for eco in sorted(set(base) | set(head)):
        b, h = base.get(eco, {}), head.get(eco, {})
        for k in sorted(set(b) | set(h)):
            if k not in h:
                out.append(f"{TAG} {snapshot_rel}: {eco} {k} date removed since the base")
            elif k not in b:
                added += 1
            elif b[k] != h[k]:
                out.append(f"{TAG} {snapshot_rel}: {eco} {k} date changed {b[k]} -> {h[k]} since the base")
    return out, added


def workflow_gate(m, repo: Path, base: str) -> list[str]:
    """``workflow_gate_problems`` (``m``: the checker module) over the base and HEAD ci.yml and HEAD's other
    workflow files; a symlinked or non-regular ci.yml is a violation."""
    try:
        check_base_regular(repo, base, CI_REL)
        head = regular_head_text(repo, CI_REL)
    except TrustFileError as e:
        return [str(e)]
    others = {rel: m._read_text(repo, rel) or "" for rel in m.tree_files(repo)
              if m.supply.kind_of(rel) == "workflow" and rel != CI_REL}
    others.pop(GATE_WF_REL, None)
    problems, note = workflow_gate_problems(m._base_reader(repo, base)(CI_REL), head, others)
    try:
        check_base_regular(repo, base, GATE_WF_REL)
        head_wf = regular_head_text(repo, GATE_WF_REL)
        problems += gate_workflow_problems(m._base_reader(repo, base)(GATE_WF_REL), head_wf)
    except TrustFileError as e:
        problems.append(str(e))
    if note:
        print(f"modern_code_check: note: {note}")
    return problems
