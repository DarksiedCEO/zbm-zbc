#!/usr/bin/env python3
"""Gate 5 sitting runner — guarded, dormant by default. Do not run before the sitting.

Every sitting step is begun once and closed once, each behind a typed approval
on a terminal. A run directory is bound once (manifest.json, written O_EXCL by
'init' or the first 'begin') to one run id, the sha256 of the exact frozen-plan
bytes, the sha256 of every file under deploy/gate5 the plan was frozen from, the
frozen target IDs and the directory itself. Every begin and close re-verifies all
of that. Each step transition is one atomic record in a hash chain bound to the
run and plan; a record copied from another run, edited, reordered or removed
refuses. Evidence is single-use. An exclusive lock on the run directory is held
across a whole begin or close; STOP is re-checked under it before every record.
A FAIL writes STOP, which refuses every later PASS until a newly approved run
directory is prepared. There is no retry.

Round 4: every record is committed intent-first (the key store's chain head is
anchored to the record before the record file is written); a crash in between
leaves the run stopped, never repairable. The key store also anchors the run
directory itself, so a wiped or replaced directory refuses. Launch only as
`python3 -I -B -P deploy/gate5/sitting_runner.py ...`; any other launch refuses.

This runner makes no provider calls. Live actions are performed by the operator
under separate approval; the runner checks their names-only evidence offline.
The only Railway-touching path it can start is the reviewed provision_operator.py,
re-hashed against the manifest immediately before launch, which prompts for
secrets itself. Output is step names, service names and status.
"""
import sys
# Launch isolation (round 4): the only supported launch is `python3 -I -B -P deploy/gate5/sitting_runner.py ...`.
# -I ignores PYTHON* variables and the user site and (with -P) never puts deploy/gate5 or the current directory on
# sys.path, so no file planted next to this one can stand in for a stdlib module; -B writes no bytecode (a
# __pycache__ entry under deploy/gate5 refuses as unlisted code). This check runs before any import that could be
# shadowed (sys is built in) and refuses any launch that is not isolated with -B (`-I -B` passes too: -I implies -P).
if __name__ == '__main__' and not (sys.flags.isolated and getattr(sys.flags, 'safe_path', False)
                                   and sys.flags.dont_write_bytecode):
    sys.stderr.write('{"how": "nothing was done: the program was not started as it must be. Give the command again, beginning exactly as the line below shows"}\n')
    sys.stderr.write('SITTING_REFUSED: LAUNCH_NOT_ISOLATED (launch: python3 -I -B -P deploy/gate5/sitting_runner.py)\n')
    raise SystemExit(2)
import os  # noqa: E402
_SELF_PATH = os.path.realpath(__file__)
with open(_SELF_PATH, 'rb') as _self_file:
    _SELF_BYTES = _self_file.read(4_000_001)
# Every stdlib module this runner uses is imported here, at the top, before arguments are parsed (round 4: no lazy
# import, e.g. zoneinfo, can resolve a module after the code manifest was checked).
import argparse, copy, datetime as dt, errno, fcntl, hashlib, hmac, json, math, re, shutil  # noqa: E402,F401
import importlib.abc, importlib.util, secrets, select, signal, stat, subprocess, threading, time, types, unicodedata, uuid  # noqa: E402
import contextlib, difflib, itertools, posixpath, textwrap  # noqa: E402
from pathlib import Path  # noqa: E402
from zoneinfo import ZoneInfo  # noqa: E402
# Codec lookups import encodings.* lazily: resolve the one safe_text uses now, before arguments are parsed.
'\n'.encode('unicode_escape').decode('ascii')

ROOT = Path(_SELF_PATH).parent
SELF_SHA256 = hashlib.sha256(_SELF_BYTES).hexdigest()

PRIVATE_ROOT = Path.home() / '.codex' / 'private'
DECISIONS = ROOT / 'open_decisions.json'
OWNER_ORDER = ('ledger', 'legal', 'compliance', 'finance', 'seo')
THE_LINES = 'every line with ZBM_BACKUP in the log of that deployment, from its start on, the oldest first, each copied whole, with the time and zone that stand before it (all lines with a time, or none)'
ADMIN_COMMAND = '/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py'
# Round 36 (round 8 of the programs): a deployment breaks a backup or a reopening that goes on. While one goes on the coordinator writes no other line; when it has ended it says how it stands.
UNDER_WAY_FIRST = ('Before you deploy an owner or the coordinator once the five were opened, look at the last line in the log of the coordinator. BACKUP_BEGINS, REOPEN_BY_, NO_ANSWER_FOR_15_MINUTES_ or OPENED_BUT_NOT_YET_WRITTEN there: that work still goes on, and a deployment would break it. '
                   'Wait until the last line is none of these')
# The one way out of every shut state (docs/runbooks/cold-backup.md). A refusal of it shuts nobody, so it can be given again.
REOPEN = ('one command opens all five again: in the container of the coordinator ' + ADMIN_COMMAND + ' repair reopen. Exit 0: all five are open. Otherwise the line before says why: OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST with a member: deploy that '
          'service once more (each of them, if several are named), then the same command; so also for every other word that ends with DEPLOY_IT_AGAIN_FIRST. A word that ends with TRY_AGAIN_IN_A_FEW_MINUTES: wait, then the same command. comes_first with a command: a backup had broken off; contact the coordinator of this project before you give that one. Any other word: change nothing, contact the coordinator of this project. ' + UNDER_WAY_FIRST)
# Round 17 (class G): the credential filter (SECRETISH, url_credential, secretish) lives in freeze_plan and is the same
# object here: what the freeze refuses in an export, the runner refuses in evidence, and the reverse.
# Public digests: only under the documented digest keys (see _allowed_digest). DIGEST is the raw-text form of the
# same rule, kept for tests and reviewers.
DIGEST = re.compile(r'"[A-Za-z_]*(?:sha256|[Dd]igest)"\s*:\s*"(?:sha256:)?[0-9a-f]{64}"')
SEED_SHA256 = 'bc6d371aa2703a231e03180b1c09907fc25a20dc09f44cdeb5a82f854df070f5'
# D16: engaged by env in authenticated /seo/v1/status, read through the coordinator at control-activation: before that no application of the five runs (r30/TEXTS-B.md, part 2: the text of D16 still says owner-activation:seo).
SEO_KILLED = frozenset({'audit', 'fetch', 'render', 'ai_probe'})
# D07: the production branch head, in full. Readbacks after the repoint (merge, secret-commit, routing) must show
# this exact 40-hex commit; it is public and is the only 40-hex string the secret filter lets through.
PRODUCTION_COMMIT_FULL = '569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a'
HEX64 = re.compile('[0-9a-f]{64}')
SERVICE_NAME = re.compile('[a-z][a-z0-9-]{0,63}')
VARIABLE_NAME = re.compile('[A-Z][A-Z0-9_]{0,127}')
WRITER_NAME = re.compile('[a-z][a-z0-9-]{0,63}\\.[A-Z][A-Z0-9_]{0,127}')
LEDGER_PATH = re.compile('/data/[A-Za-z0-9._/-]{1,255}')
# NUL, other C0/C1 controls (tab, newline and carriage return excepted), zero-width, bidi and BOM characters are
# refused anywhere in plan or evidence; names, variables and paths must also match their own grammar.
# Bidi: every Unicode Bidi_Control character (U+061C, U+200E/F, U+202A-E, U+2066-9). Also lone surrogates and tag
# characters.
# Round 4: also EVERY Unicode format character (general category Cf: soft hyphen U+00AD, U+180E, U+206A-F,
# U+FFF9-B, ...), checked by bad_text() through unicodedata (re has no \p{Cf}).
BAD_CHARS = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff'
                       '\ud800-\udfff\U000e0000-\U000e007f]')

def bad_text(s):
    return BAD_CHARS.search(s) is not None or (not s.isascii() and any(unicodedata.category(c) == 'Cf' for c in s))

PLAN_LIMIT = 4_000_000
EVIDENCE_LIMIT = 2_000_000
RECORD_LIMIT = 1_000_000
# Round 4: writer-state.json is bounded well below RECORD_LIMIT, because its names are copied into the PASS record's
# facts (each name <= 192 characters; 1000 names stay far under the record limit).
WRITER_STATE_LIMIT = 256_000
WRITER_NAMES_LIMIT = 1000
CODE_LIMIT = 4_000_000
# Round 14 (rt-nemesis unowned-surface:110): the writer's timeout is a computed budget, printed at begin: time for the
# hidden entries + the writer's worst-case CLI calls (provision_operator.call_budget) at an assumed average per call +
# a margin. The per-call figure is an assumption to confirm at the dry run (time one `railway variable list --json`).
WRITER_ENTRY_SECONDS = 1800
WRITER_CALL_SECONDS = 5
WRITER_MARGIN_SECONDS = 600
WRITER_TIMEOUT_SECONDS = None  # a test may set a fixed timeout; None = the computed budget
# Round 15 (rt-blackout partial-write-left:3654, brief item 3): the write phase has its OWN deadline, started when GO
# is answered: the write phase's worst case for the planned writes (a full re-read of every service before the first
# write and after the last, plus read/write/read per write) at the assumed seconds per call, plus the margin. So a
# slow preflight (hidden entries) can never leave the writes too little time. A test may set a fixed value.
WRITER_SERVICES = 12
WRITER_WRITE_TIMEOUT_SECONDS = None

def writer_write_seconds(writes):
    """The write-phase deadline (seconds after GO) for `writes` planned writes."""
    if WRITER_WRITE_TIMEOUT_SECONDS is not None:
        return WRITER_WRITE_TIMEOUT_SECONDS
    return (2 * WRITER_SERVICES + 3 * writes) * WRITER_CALL_SECONDS + WRITER_MARGIN_SECONDS

def inventory_max_age_at_ready():
    """Round 17 (rt-revenant p2_inventory_expired): how old the inventory export may be when the writer reports READY:
    the begin window plus the whole printed preflight budget, so an operator inside the budget is never refused after
    typing every value. Drift in that time is refused at begin of secret-commit (a fresh full export)."""
    return CAPTURE_WINDOW + dt.timedelta(seconds=writer_budget()['timeout_seconds'])

def writer_budget():
    b = provision_operator.call_budget()
    computed = WRITER_ENTRY_SECONDS + b['max_cli_calls'] * WRITER_CALL_SECONDS + WRITER_MARGIN_SECONDS
    return {**b, 'assumed_seconds_per_cli_call': WRITER_CALL_SECONDS, 'entry_seconds': WRITER_ENTRY_SECONDS,
            'timeout_seconds': computed if WRITER_TIMEOUT_SECONDS is None else WRITER_TIMEOUT_SECONDS,
            'write_phase_seconds_at_most': writer_write_seconds(b['max_writes']),
            'write_phase_note': 'timeout_seconds runs from launch to READY (preflight and hidden entries); the write '
                                'phase gets its own deadline from GO: (24 + 3 x planned writes) calls x '
                                + str(WRITER_CALL_SECONDS) + ' s + ' + str(WRITER_MARGIN_SECONDS) + ' s'}
LA = 'America/Los_Angeles'
try:  # resolved at import (tzdata lookups may import), never lazily after argument parsing
    LA_TZ = ZoneInfo(LA)
except Exception:  # noqa: BLE001 - refused where it is needed (TZDATA_UNAVAILABLE)
    LA_TZ = None
# compliance_README.md one-shot command, joined to one line (a test pins it to the README block).
COMMISSION_ONE_SHOT = ('/usr/local/bin/zbm-entrypoint --port-var COMPLIANCE_PORT --state-dir-var COMPLIANCE_DATA_DIR '
                       '-- '
                       '/opt/venv/bin/python -B /app/deploy/gate5/compliance_commission.py --store /data/compliance '
                       '--execute --confirm-empty-store --confirm-ingress-closed --ledger-phase legacy-pre-supervisor')
# Until commissioning, a normal Compliance start must stop in config.load, before the flock: the Legal triple is
# incomplete (tokens written, COMPLIANCE_LEGAL_URL only at routing). Keep it that way and prove it.
LEGAL_TOKENS = ('COMPLIANCE_LEGAL_TOKEN', 'COMPLIANCE_LEGAL_CALLER_TOKEN')
GUARD_KEYS = frozenset({'compliance_deployments', 'compliance_variable_names', 'railway_config_apply_used',
                        'captured_at'})  # round 7: captured_at (freshness, see fresh_capture)
# Round 17 (class C): captured_at on every staged readback: the instant of the readback taken AFTER the commit (it can be
# taken again at any time, so a slow step never strands the operator).
STAGED_KEYS = frozenset({'staged_services', 'unrelated_staged_changes', 'readback_matches_frozen_plan', 'captured_at'})
DEPLOYMENT_ROW = frozenset({'deployment_commit', 'image_sha256', 'deployment_id', 'deployment_created_at'})  # one deployment as Railway's page shows it
REPOINT_FIELDS = DEPLOYMENT_ROW | {'source_repo', 'source_branch', 'branch_head_commit', 'before'}  # round 21: before = the row of the deployment that ran at the begin
READBACK_FIELDS = frozenset({'source_repo', 'source_branch', 'deployment_commit', 'image_sha256', 'deployment_id',
                             'deployment_created_at', 'captured_at'})  # round 7: deployment_id, captured_at; round 19: when it was created
LEDGER_FIELDS = frozenset({'volume_id', 'volume_mount_path', 'ledger_log_path', 'variable_names',
                           'restart_policy_before', 'restart_policy_after', 'settings_changed'})
# A pre-check finding that the store may already be dirty, or that the IaC was applied, ends the run.
# Round 22 (Q-b, Andre 2026-12-24 13:51 PT): a guard of a wrong shape is not among them: it is refused, corrected and given again.
GUARD_MALFORMED = 'GUARD_EVIDENCE_MALFORMED:NOTHING_BEGUN_CORRECT_THE_FILE_AND_GIVE_IT_AGAIN'
# Sitting-start image source check, enforced at baseline close: these files in the checkout the runner runs from
# must be byte-identical to their f5fa44b6 versions (the pinned Compliance image's source commit). The image
# filesystem itself is not inspected offline.
# Round 6b: EVERY file the Compliance Dockerfile COPYs into the image (as at f5fa44b6), plus the Dockerfile itself:
# these files, and every file under these directories (__pycache__ ignored). The one exception is the vendored
# restic binary (deploy/docker/maintenance/vendor): the Dockerfile pins its sha256 and the build checks it.
IMAGE_SOURCE_FILES = ('services/compliance-py/Dockerfile', 'deploy/python/requirements.lock.txt',
                      'deploy/docker/zbm-entrypoint.sh', 'deploy/docker/maintenance/launcher.py',
                      'deploy/docker/maintenance/backup_config.py', 'deploy/docker/maintenance/app_env_names.json',
                      'deploy/docker/maintenance/cold_config.py',
                      'deploy/docker/maintenance/application-prerequisites.json',
                      'deploy/docker/maintenance/binary-manifest.json', 'deploy/gate5/compliance_commission.py')
IMAGE_SOURCE_DIRS = ('deploy/docker/maintenance/cold', 'services/compliance-py/src', 'services/compliance-py/seed')
# sha256 of the canonical JSON {path: sha256 of the file} for all 126 files at f5fa44b6 (public digests).
IMAGE_SOURCE_COUNT = 126
IMAGE_SOURCE_DIGEST = '8c0d147b5b42c54651e78ca39f9440884215d2723808fdcd3a1e55a8e02eb243'
REPO_ROOT = ROOT.parent.parent
FORBIDDEN_DURING_SITTING = ('railway config apply', 'accept-deploy beyond the current step\'s reviewed staged diff',
                            'deploying detection, ledger, orchestrator or stripe-gateway from main')
MANIFEST = 'manifest.json'
RECORD_FILE = re.compile(r'rec-([0-9]{4})\.json')
# Nothing else may exist in a run directory (no sub-directory); a crash leftover .tmp-* is a stop condition (round 7).
PLAN_COPY = 'plan.json'  # round 22 (K33): the exact plan file, kept beside the records; no command trusts it, a refusal names it
DOUBT_ASIDE = re.compile(r'\.doubt-[0-9a-f]{32}')  # Round 26: the bytes of a doubt before it has its name; one left behind by a kill says nothing
DOUBT_FILE = re.compile(r'guard-doubt-([0-9]{4})\.json')  # Round 25 (Andre, 2026-12-25): what a guard file said that must not be, and the answer
RUN_DIR_FIXED = frozenset({MANIFEST, 'STOP', 'writer-state.json', PLAN_COPY})
MANIFEST_SCHEMA = 'gate5-run-manifest-v4'  # round 10: kind and sitting1
RECORD_SCHEMA = 'gate5-run-record-v3'
RECORD_KEYS = frozenset({'schema', 'run_id', 'plan_sha256', 'code_sha256', 'seq', 'step', 'status', 'evidence_sha256',
                         'note', 'facts', 'at', 'prev_record_sha256', 'hmac'})
MANIFEST_KEYS = frozenset({'schema', 'run_id', 'created_at', 'run_dir', 'run_dir_dev', 'run_dir_ino', 'plan_sha256',
                           'code', 'target', 'kind', 'sitting1', 'hmac'})
SITTING1_KEYS = frozenset({'run_dir', 'run_id', 'dir_id', 'head_seq', 'head_sha256'})
RECORD_STATUSES = ('UNKNOWN', 'PASS', 'FAIL', 'STOP')
ZERO = '0' * 64
# Chain-end anchor (round 3, intent-first in round 4): the manifest and every record carry an HMAC-SHA256 over their
# canonical bytes under a per-sitting key generated at init and kept ONLY in the OS key store (macOS keychain), never
# on disk, in logs, the environment, argv or stdout. The key store also holds the chain head (seq, record sha256 and
# status), written BEFORE each record, and a create-only anchor per run directory (run id and manifest sha256). On any
# OS without a supported key store the runner refuses unless a backend is injected: by tests through this module
# attribute, or for an end-to-end test of the __main__ path through runpy's init_globals (never argv, env or disk).
KEYSTORE = globals().get('KEYSTORE')
# D12/D16 round 3: at most this long between the baseline PASS and the begin of closed-configuration; later refuses
# BASELINE_STALE. Round 11b (D12 updated by Andre 2026-12-22: sitting 1 is ONE continuous session): there is no
# fresh-run recovery once production-branch-repoint has passed (its readback is single-use evidence): stop and contact
# the coordinator.
BASELINE_MAX_GAP = dt.timedelta(hours=6)
# Round 12 (rt-puppeteer): the refusal itself carries the advice (it is shown when begin or close refuses, which is
# exactly when the action text is not printed).
BASELINE_STALE = 'BASELINE_STALE:STOP_AND_CONTACT_THE_COORDINATOR_NO_FRESH_RUN_RECOVERY'
COMMISSION_KEYS = frozenset({'state', 'seed_sha256', 'passes', 'log_sha256', 'seed_approved', 'listener_started',
                             'scheduler_started'})
PASS_KEYS = frozenset({'existing_store', 'proposal_id', 'log_records'})
PROPOSAL_ID = re.compile('[A-Za-z0-9][A-Za-z0-9:._-]{0,127}')
RECEIPT_ID = re.compile('[A-Za-z0-9][A-Za-z0-9:._@-]{7,127}')
OWNER_LOG_KEYS = frozenset({'supervisor_logs'})  # {service: {deployment_id, deployment_created_at, captured_at, lines}}: option B, r30/INTERFACE.md
CONTROL_KEYS = frozenset({'supervisor_logs', 'through_the_coordinator', 'seo_capabilities_by_env', 'alert_delivery_receipt_id'})
# TO BE REMOVED with r30/TEXTS-B.md, part 3: the old form of the file of owner-activation:seo. Only the frozen test test_sitting_runner.py still gives it, straight to verify() and without a step; no close takes it.
OWNER_HEALTH_KEYS = frozenset({'native_health', 'control_authentication'})
# Keys whose values may legitimately carry public digests or commit hashes in evidence (exactly these, by key):
# *_sha256 / *sha256 -> 64 hex; image -> <registry ref>@sha256:<64 hex>; commitHash / deployment_commit /
# branch_head_commit -> 40 hex.
IMAGE_REF = re.compile(r'[a-z0-9][a-z0-9._/:-]{0,254}@sha256:[0-9a-f]{64}')
COMMIT_KEYS = frozenset({'commitHash', 'deployment_commit', 'branch_head_commit', 'main_merge_commit',
                         'reviewed_head_commit'})
CAPACITY_CODES = frozenset({'MEASUREMENT_SCHEMA', 'FRESH_MEASUREMENT_REQUIRED', 'ALL_FIVE_STORES_REQUIRED',
                            'STORE_MEASUREMENT_SCHEMA', 'NONNEGATIVE_BYTE_COUNTS_REQUIRED'})
# The writer is started by a tiny bootstrap under `python -I -B`: -I ignores PYTHON* variables, the user site and
# the current directory; -B writes no bytecode. The bootstrap reads provision_operator.py and credential_plan.py
# ONCE, checks each against the sha256 the runner passes (the run manifest's), loads credential_plan from those
# exact bytes and executes provision_operator from those exact bytes. Nothing is imported from disk by path.
# Supervision (round 3): the bootstrap first arranges to die with its parent (Linux: PR_SET_PDEATHSIG=SIGTERM via
# prctl; elsewhere a SIGALRM poll of the parent pid every 0.5 s), and exits at once if the runner is already gone.
# SIGTERM reaches provision_operator's handler, which kills its in-flight CLI call's process group and stops.
WRITER_BOOTSTRAP = (
    "import hashlib,os,signal,sys,types\n"
    "d,ws,cs,pp=sys.argv[1:5];pp=int(pp)\n"
    "if sys.platform.startswith('linux'):\n"
    " import ctypes\n"
    " if ctypes.CDLL(None,use_errno=True).prctl(1,signal.SIGTERM,0,0,0)!=0:raise SystemExit(2)\n"
    "else:\n"
    " signal.signal(signal.SIGALRM,lambda s,f:os.getppid()!=pp and os.kill(os.getpid(),signal.SIGTERM))\n"
    " signal.setitimer(signal.ITIMER_REAL,0.5,0.5)\n"
    "if os.getppid()!=pp:raise SystemExit(2)\n"
    "def load(n,h):\n"
    " p=d+'/'+n\n"
    " with open(p,'rb') as f:b=f.read(4000001)\n"
    " if len(b)>4000000 or hashlib.sha256(b).hexdigest()!=h:\n"
    "  sys.stderr.write('STOP: writer code does not match the run manifest; rollout HOLD.\\n');raise SystemExit(2)\n"
    " return p,b\n"
    "cp,cb=load('credential_plan.py',cs)\n"
    "wp,wb=load('provision_operator.py',ws)\n"
    "m=types.ModuleType('credential_plan');m.__file__=cp\n"
    "sys.modules['credential_plan']=m\n"
    "exec(compile(cb,cp,'exec'),m.__dict__)\n"
    "sys.argv=[wp]+sys.argv[5:]\n"
    "g={'__name__':'__main__','__file__':wp,'__builtins__':__builtins__}\n"
    "exec(compile(wb,wp,'exec'),g)\n")
WRITER_FLAGS = ('exclusive-sitting', 'production-branch-pinned', 'manual-sealing', 'presence-manifest-current')

class Refused(ValueError):
    """A refusal: its code, and `more`, the lines for the person who reads it. Round 23 (p5): a refusal that says NOTHING_DURABLE always brings the line that says what that means,
    whoever raises it and whatever is wrapped around it: it is added here and nowhere else."""
    lines = ()
    exit = 2  # round 26: 3 for a `stop` that failed after its phrase was typed (Command.how_it_stands)

    @property
    def more(self):
        return [*self.lines, KEPT_NOWHERE] if NOTHING_DURABLE in str(self) and KEPT_NOWHERE not in self.lines else self.lines

    @more.setter
    def more(self, lines):
        self.lines = lines

def need(ok, code, more=None):
    """more: a function that gives the lines of the refusal."""
    if not ok:
        raise Refused(code) if more is None else refused_with(code, more())

def sha(data):
    return hashlib.sha256(data).hexdigest()

def canonical(obj):
    return (json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True) + '\n').encode()

def refused_with(code, more):
    """A refusal with lines for the operator (JSON objects, printed before it): what to record or correct. However large the file is they speak of, they stay short
    (round 23, N10, rt-siphon commits_echo): what is left out is counted."""
    e = Refused(code)
    e.more = [*[limited(x) for x in more[:MOST_ROWS]], *([{'lines_not_shown': len(more) - MOST_ROWS}] if len(more) > MOST_ROWS else [])]
    return e

MOST_ROWS, MOST_ITEMS, MOST_TEXT, MOST_WORD = 120, 30, 1500, 200  # lines of a refusal; entries of a list or object in it; characters of a text, and of one in a list

class Whole(dict):
    """Round 25 (rt-puppeteer R24-PUP-1): an object the operator is told to copy. It is never shortened: a shortened one would be another object, and refused for ever. The export's own schema
    and the longest value a decision takes (freeze_plan.DECISION_TEXT_MAX) bound it."""

def limited(x, most=MOST_TEXT):
    if type(x) is str:
        return x if len(x) <= most else x[:most - 100] + '...[CUT:%d]...' % (len(x) - most + 20) + x[-80:]
    if type(x) in (list, tuple):
        return [limited(v, MOST_WORD) for v in x[:MOST_ITEMS]] + (['[CUT:%d more]' % (len(x) - MOST_ITEMS)] if len(x) > MOST_ITEMS else [])
    if type(x) is dict:
        return {limited(k, MOST_WORD): limited(v, most) for k, v in list(x.items())[:MOST_ITEMS]} | ({'[CUT]': '%d more' % (len(x) - MOST_ITEMS)} if len(x) > MOST_ITEMS else {})
    return x

# Round 22 (K29, K5): a run directory is opened once, by the lock, and everything of it is then read and written through that descriptor: what
# stands at its path meanwhile (a copy, an empty directory, nothing) never gets a record and never answers for it.
# Round 25 (GATE5-2E): a lock is of the thread that took it. Another thread's descriptor can be closed (and its number given to another directory) between two calls, and
# `status` then told of damage in a run that is whole.
_HELD_DIRS = {}  # lock_of(path) of a run directory this thread has locked -> its descriptors, the newest last
DIR_FD_WORKS = os.listdir in os.supports_fd and all(f in os.supports_dir_fd for f in (os.open, os.link, os.unlink, os.stat))

_BOUND = {}  # lock_of(path) of a locked run directory -> the id of the run that is proven to be bound to it (key_store_first)

def lock_of(d):
    return threading.get_ident(), str(d)

# Round 25 (2e's remark on the merge): no other code touches the two tables; one that asked with another key found nothing, and wrote by path again.
def holds(d):
    """Whether this thread holds the directory open."""
    return lock_of(d) in _HELD_DIRS

def hold(d, fd):
    _HELD_DIRS.setdefault(lock_of(d), []).append(fd)

def let_go(d, fd):
    """The descriptor is closed, and nothing is known of the directory any more once it was the last."""
    fds = _HELD_DIRS[lock_of(d)]
    fds.remove(fd)
    if not fds:
        del _HELD_DIRS[lock_of(d)]
        _BOUND.pop(lock_of(d), None)
    os.close(fd)

def prove_bound(d, who):
    if holds(d):
        _BOUND[lock_of(d)] = who

def proven_bound(d):
    return _BOUND.get(lock_of(d))

def held(d):
    """The descriptor of a run directory this thread has locked, or its path."""
    return _HELD_DIRS.get(lock_of(d), (d,))[-1]

def inside(p):
    """(name, where) of an entry for the calls below: in a locked run directory its name and that directory's descriptor."""
    fds = _HELD_DIRS.get(lock_of(os.path.dirname(os.fspath(p))))
    return (os.path.basename(os.fspath(p)), {'dir_fd': fds[-1]}) if fds else (p, {})

def link(a, b):
    (na, wa), (nb, wb) = inside(a), inside(b)
    os.link(na, nb, **{'src_' + k: v for k, v in wa.items()}, **{'dst_' + k: v for k, v in wb.items()})

def names_in(d):
    """The entries of a run directory: the ONE listing of it. Through a descriptor of its own (round 22, L16): the lock's descriptor has one read position, and two
    listings through it at the same time get half of the names each."""
    fd = held(d)
    if type(fd) is not int:
        return os.listdir(d)
    own = os.open('.', os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
    try:
        return os.listdir(own)
    finally:
        os.close(own)

def bounded_read(path, limit, code):
    """Regular file only, size checked by fstat BEFORE reading, then at most limit+1 bytes read."""
    try:
        name, where = inside(path)
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0), **where)
    except (OSError, TypeError, ValueError):
        raise Refused(code + '_UNREADABLE') from None
    try:
        st = os.fstat(fd)
        need(stat.S_ISREG(st.st_mode), code + '_NOT_A_REGULAR_FILE')
        need(st.st_size <= limit, code + '_TOO_LARGE')
        chunks, left = [], limit + 1
        while left > 0:
            b = os.read(fd, min(left, 1 << 20))
            if not b:
                break
            chunks.append(b); left -= len(b)
        data = b''.join(chunks)
        need(len(data) <= limit, code + '_TOO_LARGE')
        return data
    except OSError:
        raise Refused(code + '_UNREADABLE') from None
    finally:
        os.close(fd)

# ------------------------------------------------------------------------------------------------ code snapshot
# TOCTOU (round 3): every gate5 code and data file is read exactly ONCE per process, into memory. The run manifest's
# hashes, every decision (open decisions, phase templates, release images, capacity profile) and the modules this
# runner executes (credential_plan, phase_templates, freeze_plan, capacity_report) all come from those same bytes.
# Nothing is imported from deploy/gate5 by path and nothing is re-read from disk later in the process.
_SNAP = {}

def snap(path, limit=CODE_LIMIT, code='CODE_FILE'):
    key = str(path)
    if key not in _SNAP:
        _SNAP[key] = bounded_read(path, limit, code)
    return _SNAP[key]

def _reset_snapshot():
    """Test seam only: forget the per-process snapshot, as a new CLI process would (own source stays seeded)."""
    _SNAP.clear()
    _SNAP[str(Path(_SELF_PATH))] = _SELF_BYTES

_reset_snapshot()

class _SnapshotLoader(importlib.abc.SourceLoader):
    """importlib source loader that serves exactly one file's snapshot bytes: no other read, no bytecode cache."""
    def __init__(self, path, data):
        self.path, self.data = path, data
    def get_filename(self, fullname):
        return self.path
    def get_data(self, path):
        need(path == self.path, 'CODE_FILE_UNREADABLE')  # e.g. a __pycache__ .pyc is never read
        return self.data
    def path_stats(self, path):
        raise OSError('no bytecode cache for snapshot modules')

def _module_from_bytes(name, deps):
    """Build deploy/gate5/<name>.py from its snapshot bytes as a private module object (deps are the modules it
    imports, themselves built from snapshot bytes); sys.modules is restored afterwards."""
    path = ROOT / (name + '.py')
    loader = _SnapshotLoader(str(path), snap(path))
    m = importlib.util.module_from_spec(importlib.util.spec_from_file_location(name, str(path), loader=loader))
    saved = {k: sys.modules.get(k) for k in (*deps, name)}
    try:
        sys.modules.update(deps)
        sys.modules[name] = m
        loader.exec_module(m)
    finally:
        for k, old in saved.items():
            if old is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = old
    return m

def _load_snapshot_modules():
    need(len(_SELF_BYTES) <= CODE_LIMIT, 'CODE_FILE_TOO_LARGE')
    cp = _module_from_bytes('credential_plan', {})
    templates_module = _module_from_bytes('phase_templates', {'credential_plan': cp})
    fp = _module_from_bytes('freeze_plan', {'phase_templates': templates_module, 'credential_plan': cp})
    cr = _module_from_bytes('capacity_report', {})
    # R4-Q1 (Andre, 2026-12-21): the writer's own target and binding validator, from the same hashed bytes.
    po = _module_from_bytes('provision_operator', {'credential_plan': cp})
    need(PRODUCTION_COMMIT_FULL.startswith(templates_module.PRODUCTION_COMMIT), 'PRODUCTION_COMMIT_MISMATCH')
    return cp, templates_module, fp, cr, po

# Round 4: a module-load refusal (unreadable, oversize, non-regular or syntactically broken gate5 file) goes through
# the same SITTING_REFUSED / exit 2 path as every other refusal: no traceback.
try:
    credential_plan, pt, freeze_plan, capacity_report, provision_operator = _load_snapshot_modules()
except BaseException as _load_error:  # noqa: BLE001
    if __name__ != '__main__':
        raise
    _gone = [n for n in ('credential_plan', 'phase_templates', 'freeze_plan', 'capacity_report', 'provision_operator') if not os.path.lexists(ROOT / (n + '.py'))]
    _code = ('INTERRUPTED_WHILE_THE_PROGRAM_LOADED' if isinstance(_load_error, KeyboardInterrupt) else 'CODE_FILE_MISSING:' + ','.join(_gone) if _gone else str(_load_error) if isinstance(_load_error, Refused)
             else 'CODE_MODULE_LOAD_FAILED:' + type(_load_error).__name__)
    sys.stderr.write('{"how": "' + ('the program was interrupted (Ctrl-C) while it was loading. Nothing was begun and nothing is wrong with a file: give the same command again' if _code.startswith('INTERRUPTED') else
                                     'a file of the program is not there (its name stands below). Begin nothing, put nothing in its place, and call the coordinator' if _code.startswith('CODE_FILE_MISSING') else
                                     'a file of the program gave no answer when it was read. That says nothing about it: give the same command again and exchange nothing. If it stays so, look whether the disk is connected'
                                     if _code.startswith('CODE_FILE_UNREADABLE') else 'a file of the program is not as it was reviewed. Begin nothing, change nothing, and call the coordinator') + '"}\n')
    sys.stderr.write('SITTING_REFUSED: ' + _code.encode('unicode_escape').decode('ascii')[:300] + '\n')
    raise SystemExit(2) from None

SECRETISH, url_credential, secretish = freeze_plan.SECRETISH, freeze_plan.url_credential, freeze_plan.secretish

def gate5_text(name):
    """A gate5 data file's text, from the snapshot (the bytes the run manifest hashes)."""
    return snap(code_file(name)).decode('utf-8')

def step(name, kind, needs, actions, rollback, evidence=None, pre=None, pre_export=None):
    # pre: evidence checked at 'begin', before anything is recorded; a refusal begins nothing. pre_export (round 18): the
    # kind of the production export begin takes as a second file (--production-export).
    return dict(name=name, kind=kind, needs=tuple(needs), actions=tuple(actions), rollback=rollback, evidence=evidence,
                pre=pre, pre_export=pre_export)

# Round 28 (practice project, 2026-12-25): the one place on Railway that shows what a deployment runs. The settings do not, and so no export does: a Redeploy runs an older start command, a Rollback the old variables too.
THE_PAGE = 'Deployments, View logs, Details, Configuration, Deploy, Start command'

STEPS = [
    step('baseline', 'operator', [], ['Read-only inventory of zbm-zbc/production, every field of the export stated explicitly (round 16: checklist "Export shape"; null where Railway shows none)',
        'Confirm environment created after 2025-10-16 and rollback deployments still redeployable',
        'Read back each service\'s source repo/branch/image; it must equal the frozen plan (D07); detection, ledger, '
        'orchestrator and stripe-gateway deploy commit 569b029; no start command on the four owners (D03); schedules '
        'UNKNOWN stay untouched (D13)',
        'Never run railway config apply (.railway/railway.ts) during the sitting: it would reshape Compliance and '
        're-source services',
        'Close evidence is the raw baseline export: project, environment, service and volume IDs must equal the '
        'frozen plan\'s; variable names, domains and source repo/branch/image per service must equal it; captured '
        'within 2 hours AND after this begin (round 10b: export after `begin baseline`, close within 30 minutes)',
        'Sitting-start image source check (runner, at close): in this checkout every file the Compliance '
        'Dockerfile copies into the image (' + ', '.join(IMAGE_SOURCE_FILES + IMAGE_SOURCE_DIRS) + ') plus the '
        'Dockerfile is byte-identical to f5fa44b6 (one digest pinned in the runner; the vendored restic binary is '
        'pinned by the Dockerfile); the image filesystem itself is not inspected'],
        'None: read-only.', 'baseline'),
    step('decisions', 'local', ['baseline'], ['No open_decisions.json entry is OPEN or RECOMMENDED; DEFERRED and '
                                              'FOUNDER_CONFIRMATION_REQUIRED entries do not block this step but still '
                                              'block every step they list (named by status in the closing note); '
                                              'frozen plan bytes, code manifest and inputs unchanged',
                                              'Founder approval (round 9, round 10): the runner prints EVERY decision '
                                              '(id, status, the steps it blocks, its full text, fp); Andre checks the '
                                              'whole list, then types on this Mac the fp of EVERY decision, whatever '
                                              'its status, one prompt each (zero decisions refuse); the typed fps and '
                                              'the whole decision set are recorded',
                                              'Any change to open_decisions.json on disk refuses '
                                              'CODE_DRIFT:open_decisions.json at the next begin/close (the file is in '
                                              'the run manifest, checked first); after the decisions PASS a second '
                                              'check recomputes the set from the pinned bytes and refuses '
                                              'DECISIONS_CHANGED if it differs from the recorded one'],
        'None.', 'decisions'),
    step('production-branch-repoint', 'operator', ['decisions'], ['Branch production exists on DarksiedCEO/zbm-zbc '
                                                                  'with head 569b029 (D07)',
        'Custody check (round 15), before this first step that cannot be undone: begin lists every value the writer '
        'could ask for at secret-provision (the new backup/alert values and every existing credential: the runner '
        'cannot see which are Sealed) and asks, one by one, HELD <name> <chain head>: you hold a copy in the password '
        'manager. Anything else refuses CUSTODY_NOT_CONFIRMED and nothing is begun',
        'Before begin (round 20): the image digest each of the four services runs now, with its deployment_commit (all 40 '
        'characters), deployment_id and deployment_created_at, in a file of its own (begin --evidence); take each digest from the '
        'page of that service, with its deployment_status (it must be the deployment that RUNS), and the value of LEDGER_LOG_PATH that the service '
        'ledger has now (ledger_log_path)',
        'Stage source branch=production for detection, ledger, orchestrator, stripe-gateway only; nothing else '
        'staged; approve; commit',
        'If the commit started a new build, redeploy each service\'s recorded pre-repoint deployment (same image)',
        'Read back per service: branch production, branch head and deployment commit 569b029, image digest unchanged; '
        'Ledger: same volume at /data, LEDGER_LOG_PATH as ledger-switch sets it, variable names, restart policy and all other '
        'settings unchanged; captured_at = the instant of this readback (after this begin, at most 30 minutes old); '
        'record new rollback deployment IDs: per service deployment_id and deployment_created_at (round 19: Railway\'s own '
        'creation time; either the deployment the baseline export showed or a newer one)',
        'Per service also `before`: the deployment that ran when you read the file of this begin (id, creation time, commit, image digest), read on Railway once more, '
        'not copied from the file of the begin. Where it differs from that file, the close asks about it (round 21): a file copied '
        'wrong at the begin is no obstacle, a changed image is',
        'Begin first rehearses every later step in memory (round 18): the evidence an honest operator would give, built '
        'from the frozen plan and local git, goes through each step\'s own begin and close checks. A refusal there is a '
        'refusal here, before anything is typed: NOT_READY:<step>:<code>. It also refuses when the baseline PASS is more '
        'than 3 h 30 min old (6 h minus 2 h 30 min for the steps up to the next full comparison, new-resources). Fetch '
        'main first: the lane must not be merged yet and main must not have moved past the reviewed head. What cannot be '
        'known early is listed in the checklist (Round 18)'],
        'Stage source branch back to its frozen value for the affected service; redeploy its recorded pre-repoint '
        'deployment; read back commit 569b029.', 'repoint', 'images_before'),
    step('merge', 'operator', ['production-branch-repoint'], ['Approve exact reviewed head and CI; squash merge: main '
                                                              'no longer reaches the four production-branch services '
                                                              '(D07)',
        'Read back: detection, ledger, orchestrator, stripe-gateway still deploy DarksiedCEO/zbm-zbc '
        'production@' + PRODUCTION_COMMIT_FULL + ' with the image digest recorded at the repoint; one deployment id '
        'per service, all different (an id recorded earlier for another service refuses); each row captured after '
        'this begin, at most 30 minutes old; the ids are recorded; each with its deployment_created_at: the deployment the '
        'repoint readback showed, or a newer one if something redeployed the service since (it is named, round 19); operator attestation result PASS'],
        'Revert commit on main; redeploy the recorded post-repoint deployment of any service that left '
        'production@569b029.', 'production_readback'),
    step('new-resources', 'operator', ['merge'], ['ADOPT (round 12, path A): the first sitting (Nov 21) already created '
        'compliance, coordinator, observer, backup-trigger and the EMPTY client-portal, and the compliance/coordinator/'
        'observer volumes. Create nothing, delete nothing, stage nothing',
        'After this begin, export production (the same export as the baseline) and close with it: every service and '
        'volume id must equal the frozen plan\'s; each adopted volume mounted on its role at the plan\'s path '
        '(/data compliance, /volume coordinator and observer), us-west2, 5000 MB; client-portal still empty (D01: no '
        'source, domain or variables); no staged changes. The adopted ids are recorded for every later step'],
        'None: read-only.', 'adopt'),
    step('closed-configuration', 'operator', ['new-resources'], ['Begin and close refuse if the latest full comparison of '
                                                                 'production (the new-resources PASS) is more than 6 hours '
                                                                 'old (BASELINE_STALE). Sitting 1 is one continuous session (D12): '
                                                                 'after production-branch-repoint there is NO fresh-run recovery '
                                                                 '(its readback evidence is single-use); if BASELINE_STALE '
                                                                 'appears, stop and contact the coordinator',
        'At this PASS the runner prints the deadline for control-activation and schedule-activation (one hour before '
        'the first due: 02:00 PST / 03:00 PDT on the next Los Angeles morning); status shows it too',
        'CONVERGE (round 12-14, path A): begin needs a fresh production export (after the last record); the runner '
        'compares it in full with the state the phase must reach. Every difference must be one the frozen plan\'s own '
        'closed-configuration operations remove; any other refuses CONVERGE_BEGIN_DRIFT:<what>, nothing begun (round '
        '17). The table shows exactly those differences, one row each (DELETE only for the frozen plan\'s delete '
        'operations), then every variable to stage (all again: the Nov 22 staging is not trusted)',
        'Stage the frozen plan\'s closed-configuration operations: per-role source/settings/disabled variables '
        '(BACKUP_LAUNCH_ENABLED=0) and the deletes; Ledger is NOT staged (D06); observer BACKUP_FIRST_DUE_UTC_SECONDS = '
        '11:00 UTC on the day after the America/Los_Angeles date of THIS close (D12; the Nov 22 value is not reused). '
        'The staged services must include every role with a difference in the table (recorded at begin)',
        'Compare staged diff to the printed diff and keep it (its old side is what a rollback puts back); separate approval; press Deploy for the staged changes: only that brings a start command alive, never a '
        'Redeploy. Then open the newest deployment of coordinator, observer and backup-trigger, each on its own page (' + THE_PAGE + '): it shows what that deployment runs, the settings do not',
        'Close evidence: the staged readback, own_start_commands (captured_at and, for each of these three, deployment_id and start_command as its own page shows them), the '
        'chosen backup_first_due_utc_seconds (checked and recorded), converged_export (a fresh export after the commit, '
        'compared with the plan by the one comparison: the PASS note names exactly the fields compared and not '
        'compared; checklist "Comparison rules") and converged_values (written '
        'by deploy/gate5/converged_values_readback.py after the commit: the plan\'s non-secret values, read back)'],
        'Before the commit: discard the staged changes, nothing else. After it: first put source, settings and variables of the touched services back to the old side of the kept staged diff, compare, then press Deploy '
        'for that. Never Redeploy an older deployment instead: it takes the new variables.', 'staged', 'converge'),
    step('secret-provision', 'writer', ['closed-configuration'], ['Begin needs the inventory export (R14-Q1): a fresh '
        'production export captured after the closed-configuration PASS, with nothing staged anywhere (D04); the '
        'binding (writer_binding.py, built from that same export) must list exactly its variable names per service',
        'provision_operator.py --apply with four confirmations; hidden input on this terminal only',
        'R14-Q1: the writer first runs a read-only preflight (reads, every names check, every hidden entry, the plan); '
        'nothing is recorded and no one-time latch is taken until it reports READY. If it stops before READY '
        '(refusal, a wrong entry three times, Ctrl-C), begin refuses WRITER_PREFLIGHT_NOTHING_BEGUN and the step can be '
        'begun again',
        'Round 13 (option A): when production has none of a backup/alert value, the writer asks for it and creates '
        'it: coordinator BACKUP_RESTIC_PASSWORD (32-128 characters), BACKUP_B2_KEY_ID (at least 10), BACKUP_B2_APPLICATION_KEY (at least 20) and '
        'observer BACKUP_RESEND_API_KEY (at least 32 characters); begin lists them under writer_will_ask_for. Type '
        'each from the password manager, twice, hidden; never paste it anywhere else; evidence carries names only'],
        'Reconcile names-only state against fresh remote names; never rerun; prepare separately approved continuation.', 'writer_state',
        'inventory'),
    step('secret-commit', 'operator', ['secret-provision'], ['Begin needs Compliance guard evidence: every Compliance '
                                                             'deployment stopped at config.load, one row each with '
                                                             'exactly the keys deployment_status and stopped_at (a file '
                                                             'of another shape is refused: correct it and begin '
                                                             'again); COMPLIANCE_LEGAL_URL '
                                                             'absent and both Legal tokens present; no railway config '
                                                             'apply. And, as its own file (--production-export, '
                                                             'round 18), a fresh full production export, more than 60 s '
                                                             'after the writer PASS and right before or after the '
                                                             'guard (round 21: both must show the same status and '
                                                             'names of Compliance), equal to the closed-configuration '
                                                             'state plus exactly the writer\'s names (all in '
                                                             'variableNames, or all listed as plain names in '
                                                             'stagedChanges if Railway shows them staged)',
        'Staged diff contains exactly the writer names from writer-state.json and nothing else (D04); approve; commit; '
        'close evidence lists those staged names (compared with writer-state.json and with the begin export) and '
        'live_variable_names: after the commit, every variable name each written service has in production (names '
        'only: they do not prove the values), with its own live_names_captured_at after this begin (round 19)',
        'Read back (round 15: the runner checks commit AND deployment ids): legacy Ledger, orchestrator, '
        'stripe-gateway and detection each show repo DarksiedCEO/zbm-zbc, branch production, deployment commit '
        + PRODUCTION_COMMIT_FULL + ', the image digest recorded at the repoint (D06, D07), a deployment id and a '
        'captured_at after this begin and at most 30 minutes old; the four ids must differ, an id recorded earlier '
        'for another service refuses, and each of the four that this commit staged must show a deployment id not '
        'recorded at any earlier step (READBACK_REPLAYED) nor shown by the begin export, created after this begin '
        '(deployment_created_at, round 19); a service the commit did not touch shows the deployment seen last, or a newer one (it is '
        'named); the '
        'ids are recorded; zero staged changes remain'],
        'Do not discard: writes are durable. Reconcile names against writer-state.json; redeploy recorded rollback '
        'deployments if a build changed.', 'secret_commit', 'compliance_guard', 'writer_export'),
    step('compliance-commission', 'operator', ['secret-commit'], [
        'First of all, while nothing is staged: the legacy Ledger runs production@569b029 with the committed compliance-py grant; redeploy its CURRENT '
        'deployment only if the commit did not restart it (D06). Once the one-shot is staged, no Deploy and no Redeploy before the GO of this step',
        'Before begin, staged only (not committed): on Compliance, LEDGER_SERVICE_URL=' + pt.COMMISSION_LEDGER_URL
        + ' and start command = the exact compliance_README one-shot; begin refuses unless the staged readback shows '
        'both and nothing else, plus the Compliance guard (its rows as at secret-commit: exactly deployment_status and stopped_at). And, as its own file (--production-export, round 21), a fresh full production export, taken '
        'after the secret-commit PASS and right before or after the guard: both must show the same status and the same names of Compliance. Take it before '
        'you stage the one-shot, or list the staged name LEDGER_SERVICE_URL in stagedChanges (names only)',
        'Compliance: press Deploy for the staged one-shot and URL: that commit starts it, once (restart NEVER). Do not press Redeploy or Restart, and deploy nothing a second time. Capture the COMMISSIONED_CLOSED output',
        'Then stage the start command back to none and press Deploy for that as well (D11). This new deployment runs the normal command and ends at config.load: that is right, the Legal URL comes at routing. Open it on '
        'Railway: ' + THE_PAGE + ': it must show none. That page shows what this deployment runs; the settings of the service do not. LEDGER_SERVICE_URL stays until ledger-switch',
        'Close evidence is the COMMISSIONED_CLOSED output object exactly as compliance_commission.py prints it (both '
        'passes, same proposal id, log_sha256) plus start_command_readback: null (D11 restored) and its '
        'start_command_captured_at, read after the last commit of this step, and after_the_one_shot: that second deployment: deployment_id, deployment_created_at (after committed_at), start_command null as its own page shows it, log_ends_at "config.load", captured_at; '
        'and committed_at (round 22: it is null before the one-shot too); Railway deployment status is never proof. The guard\'s Compliance names at begin are the WHOLE list (round 19)'],
        'Stop Compliance; leave store untouched for inspection; legacy Ledger unchanged.', 'commission',
        'commission_guard', 'commission_export'),
    step('ledger-switch', 'operator', ['compliance-commission'], ['After COMMISSIONED_CLOSED: stage the Ledger owner '
                                                                  'change and the removal of LEDGER_SERVICE_URL from '
                                                                  'Compliance; compare against frozen plan; keep the '
                                                                  'staged diff, its old side with the values is what a '
                                                                  'rollback puts back; separate approval; press Deploy '
                                                                  'for the staged changes, never commit without deploying: '
                                                                  'only this Deploy starts the owner image, routing repeats it',
        'Close evidence: staged services exactly ledger and compliance (captured_at), plus the names-only Compliance '
        'variable readback after the commit with its own compliance_names_captured_at; LEDGER_SERVICE_URL must be '
        'absent. The export of the close must show the new deployment of the Ledger, and that it runs (look at its health too)'],
        'First way, the fastest, nothing is built: press Rollback on the recorded legacy Ledger deployment (the newest one of before this step). Railway starts it with its old variables and its old start command. Then open the new '
        'deployment on its own page (' + THE_PAGE + ') and look that the Ledger runs and that it answers at its old address. Until you put them back, the settings go on showing the new values, and any Deploy or Redeploy would start '
        'the Ledger with PORT 27001. Then put everything back to the old side of the kept staged diff. Ledger variables: PORT, RAILWAY_RUN_UID and LEDGER_LOG_PATH to their old values, and remove every BACKUP_ variable of this step '
        '(LEDGER_CALLERS and LEDGER_BIND_ADDR stay). Ledger source: DarksiedCEO/zbm-zbc, branch production; its old restart policy, draining and overlap. Compliance: LEDGER_SERVICE_URL as before. Compare, then commit that without '
        'deploying (Alt + Deploy): the right Ledger runs already. Second way: Only if Railway offers no Rollback for that deployment, put the same things back and compare, then press Deploy; that can build anew, so read back '
        'production@569b029, the volume at /data and a healthy Ledger. Never Redeploy the legacy deployment: it would take the new variables. If neither way works: nothing else, contact the coordinator.', 'ledger_switch'),
    step('routing', 'operator', ['ledger-switch'], ['Staged routing phase is the only URL writer (D02); existing public domains stay (D08); compare the raw staged diff, not CLI list output (D05); approve; commit',
        'First the Ledger, which this step changes nothing on: open its newest deployment. It must be the one that the Deploy of ledger-switch made, with the owner image; then press Redeploy on that row. If it is an older one, '
        'press nothing: it would start the legacy Ledger with PORT 27001; contact the coordinator. Look at its health before you go on: the other three ask it',
        'Read back the Ledger: image-sourced, digest equal to the owner image the ledger-switch phase set',
        'Then redeploy CURRENT deployments of orchestrator, stripe-gateway, detection (production@569b029); never rebuild '
        'from main; read back repo DarksiedCEO/zbm-zbc, branch production, deployment commit '
        + PRODUCTION_COMMIT_FULL + ' and the image digest recorded at the repoint (D07)',
        'All four deployments are new: created after this begin (deployment_created_at, round 19), ids never seen before, and all four run (the export of the close shows it)'],
        'First put the recorded URL names back to their pre-sitting references and compare, then press Deploy for that: a Redeploy leaves out what is only staged, and the callers would go on asking the new address. Then read back '
        'orchestrator, stripe-gateway and detection: production@569b029, never a build from main.', 'routing'),
    step('owner-limits', 'operator', ['routing'], ['Stage approved limits on ledger, legal, finance, seo; the operator '
                                                   'reads back effective byte limits (not checked by the runner: '
                                                   'close evidence is the staged-services readback); approve; '
                                                   'press Deploy for the staged limits, never commit without deploying: nobody knows whether a later Redeploy brings limits'],
        'Put the limits back to the old side of the staged diff (recorded at baseline as UNKNOWN unless exposed), then press Deploy for that.', 'staged'),
    *[step('owner-activation:' + o, 'operator', ['owner-limits'] if i == 0 else ['owner-activation:' + OWNER_ORDER[i - 1]],
           [f'Stage BACKUP_LAUNCH_ENABLED=1 on {o}; press Deploy for it (not Redeploy). Now only its supervisor runs; {o} itself starts at control-activation, when the coordinator opens all five. So no caller gets an answer from it, and that is right here. '
            'Its /health answers 200 with "open":false: that proves nothing',
            f'Open the log of that new deployment on Railway. Its last line with ZBM_BACKUP must say: member {o}, phase CLOSED, fenced false, reason NEW. Then the next owner. "phase":"REFUSED": it did not start; the reason stands in that line. '
            f'Put the cause right and press Deploy again: that is allowed here. Any other reason or phase (EARLIER_RUN, fenced true): change nothing, contact the coordinator',
            'Close evidence: staged service ' + o + ' only, plus supervisor_logs: ' + o + ' with the deployment_id and deployment_created_at of that deployment, captured_at (when you read it) and lines: ' + THE_LINES],
           f'Stage BACKUP_LAUNCH_ENABLED=0 on {o}, press Deploy for it; stop activation order. ' + ('It serves again then, at its own address.' if o in ('ledger', 'seo') else
           'It ends by itself then, until routing and ledger-switch are taken back too: it finds no Ledger. That is no new fault.'),
           'seo_activation' if o == 'seo' else 'staged') for i, o in enumerate(OWNER_ORDER)],
    step('control-activation', 'operator', ['owner-activation:seo'], ['Enable coordinator, then observer and alerts; deploy each after this begin (round 20: the end state must show it). The first start of the coordinator opens all five owners: '
        'its log must say phase OPEN, open true, reason OPENED or FOUND_OPEN, and the log of each owner must end with phase OPEN, fenced false. While the observer does not run yet, NO_BACKUP_CAN_BEGIN_CONTROL_OUTCOME_UNAVAILABLE comes after it: that is right then, deploy the observer; '
        'within a minute of its start the log of the coordinator ends with FOUND_OPEN, and only that closes the step',
        'Two ways, and capacity asks for no redeploy after either (round 22): commit both once without deploying, then deploy the coordinator, look at its log, then the observer '
        'with its alerts; or commit and deploy the coordinator, look at its log, then commit and deploy the observer with its alerts, and give committed_at for each: {service: time}',
        'If the coordinator ended before it opened anything: read the reason in its log and put the cause right. An owner whose log says fenced true: deploy that owner once more, first of all. Then deploy the coordinator once more: it begins again by itself. '
        'If it ends a second time: change nothing, contact the coordinator of this project. If it stays up and its log stands still at another reason than OPENED or FOUND_OPEN: ' + REOPEN,
        'Then one authorized request through the coordinator: GET http://coordinator.railway.internal:27001/seo/v1/status, sent from the container of seo (the command stands in the checklist). It must answer 200, and '
        'kill_switches.capabilities_by_env must include audit, fetch, render, ai_probe (D16). End that ssh session afterwards: while one is open an owner is not opened again (ANOTHER_PROCESS_IN_ITS_CONTAINER in the log of the coordinator)',
        'Then the test alert, in the container of the observer: ' + ADMIN_COMMAND + ' test-alert 1. It must say ACCEPTED, and both mails (subject "ZBM backup: TEST") must arrive. PENDING, UNKNOWN or FAILED: the observer '
        'tries that mail again by itself for an hour, so within that hour give the same command again after some minutes: that begins nothing new. Later, or if you are not sure: look at the mail provider, then take the next number (eight in all), because after the hour the same number sends nothing any more. The next number also after the observer was deployed again: one that was accepted before writes no line any more. Any other mail of the observer than TEST: do what that mail says first, another test alert does not end it, and the close names it. End that session too',
        'Close evidence: staged coordinator and observer; supervisor_logs of coordinator, observer and the five owners, each with the deployment_id and deployment_created_at of its newest deployment, captured_at (when you read it) and lines: ' + THE_LINES + '. Take the export first and read the log of the coordinator after it, last of all: only it says whether an owner was lost meanwhile. Then through_the_coordinator 200 and '
        'seo_capabilities_by_env as that request answered; alert_delivery_receipt_id: one of the provider_message_ids of the test alert'],
        'Stage observer alerts and coordinator launch off, then press Deploy for that. From then on no caller reaches the five: the coordinator is their only address.', 'staged'),
    step('crash-notification', 'operator', ['control-activation'], ['Founder confirms effective notification settings; approved synthetic crash on the approved target, backup-trigger (D09); matching email received',
        'Close evidence: service, the crashed deployment_id (not recorded before in this run) and its '
        'deployment_created_at (after this begin, round 19: the crash is made with a new deployment), deployment_status CRASHED, '
        'crashed_at and captured_at (both after this begin), matching_email_received'],
        'First put back whatever made the crash (variable, start command or image), then press Deploy for that. Only if nothing on the service was changed for the crash: Redeploy its recorded healthy deployment.', 'crash'),
    step('schedule-activation', 'operator', ['crash-notification'], ['First put back whatever made the crash of the step before. Stage trigger launch and cron 0 11 * * * and do not deploy yet; read back trigger launch, cron and the observer first due; first due must equal '
        'the value recorded at closed-configuration (D12: 11:00 UTC on the day after the America/Los_Angeles date of '
        'that close); captured_at = the instant of this readback',
        'Then wait two minutes, because the clock of your Mac may be ahead, and press Deploy for these staged changes (round 20): the latest deployment of backup-trigger is the one that crashed, and a Redeploy would repeat the start command of the crash. The end state must '
        'show a deployment created after captured_at (round 21)',
        'Close evidence: the readback, and trigger_runs: that new deployment on its own page (' + THE_PAGE + '): deployment_id, deployment_created_at (after captured_at), start_command as the page shows it, captured_at',
        'Nothing is due yet, so the trigger ends at once, also when the business is shut. If the coordinator or the observer does not answer, it asks again for up to ten minutes and only then ends with an error (exit 2, or 3 with the reason). So take the export 13 minutes after '
        'that deployment was made, not before: the close compares the two times. Railway starts it again only by its cron (restart policy NEVER). If it ended with an error, look at the logs of coordinator and observer: what refused to start or is gone is put '
        'right first, then Redeploy backup-trigger. If its log says BACKUP_TRIGGER_DUE_IS_BLOCKED with a word (exit 3), no backup can begin, and the word says why: change nothing, contact the coordinator of this project',
        'That the business is open is said by the coordinator alone: open its log when the 13 minutes are over and the export is taken. Its last line must say phase OPEN, open true, reason OPENED or FOUND_OPEN. What is wrong although all are open is told by the observer alone: open its log after the export and before that of the coordinator. If it was deployed again since its test alert, give the test alert with the next number first, as in control-activation: only an accepted mail shows that its mails arrive. Close evidence: supervisor_logs of observer and coordinator, each with '
        'deployment_id, deployment_created_at, captured_at (when you read it) and lines: ' + THE_LINES + '. If the coordinator says anything else, ' + REOPEN],
        'Stage the trigger cron cleared and BACKUP_LAUNCH_ENABLED=0 on backup-trigger, then press Deploy for that: without it the running trigger keeps both.', 'schedule'),
    step('backup-proof', 'operator', ['schedule-activation'], ['All-five seal/verify/restart/reopen; B2 snapshots and catalog; restore to approved empty isolated targets; reconcile; delete targets; report cost'],
        'Keep platform backup schedules; delete only approved restore targets; preservation repository untouched.', 'attest'),
    step('schedule-removal', 'operator', ['backup-proof'], ['Separately approved removal of platform backupSchedules on the four owner volumes; read back'],
        'Re-add the recorded schedules if readback differs.', 'attest'),
    step('portal', 'operator', ['schedule-removal'], ['Packages-only session: publish approved portal image; verify digest and anonymous pull; logout',
        'Approved service/domain/cost; settings before first deploy; public health; acceptance flow'],
        'Remove portal domain and service after founder inspection; package deletion only with founder approval.', 'attest'),
    # Capacity gates only admission. N24: it measures today's stores; growth cannot be measured before there is a client (docs/deploy/gate5-cutover.md:
    # the rehearsal before opening, the observer after it). A HOLD leaves the step unclosed and admission closed; nothing else waits on it.
    step('capacity', 'local', ['portal'], ['After this begin measure all five stores: source_bytes, source_files, available_bytes; run capacity_report on the file. No client is needed, and no growth '
        'is written: the record says that growth is not measured in production',
        'Close evidence: measured_at, stores and (round 19) end_state_export, a full production export taken after this begin: it must '
        'equal what the frozen plan leaves; the admission run later compares production with it. portal_health_read_from (round 24): open https://<the portal\'s domain>/health in a browser once more '
        'and copy the address from its address bar: the domain in the export must be that one',
        'The end state must show, for every service, a deployment created after the begin of the last step that changed it (round 20). '
        'NOT_DEPLOYED, NOT_DEPLOYED_SINCE, SERVICE_NOT_RUNNING, DEPLOYMENT_GONE or an OLDER deployment names the service. ' + UNDER_WAY_FIRST + '. Then deploy it once more '
        '(Redeploy on the row of its newest deployment, a removed one too: it takes today\'s variables and that deployment\'s own start command, so look at that command first), look at its health again, take a fresh export and close again; for '
        'SERVICE_NOT_RUNNING_YET only wait and export again. SLEEPING counts as running only where app sleeping is on. '
        'No earlier step is closed again: what it proved is recorded and compares nothing with the later deployment'],
        'None: read-only. Admission stays closed.', 'capacity'),
    step('admission', 'operator', ['capacity'], ['Alert inbox evidence, operator-run report, live Stripe configuration, SOW 4.1 price, capacity report, explicit founder GO'],
        'Admission stays closed.', 'attest'),
]
BY_NAME = {s['name']: s for s in STEPS}

# Round 10 (two-sitting split, Andre approved 2026-12-21 20:28 PT). STEPS stays the whole 25-step list; a run has a
# KIND, fixed by its frozen plan (freeze_plan --kind) and recorded in its manifest:
#   sitting    every step but admission, in STEPS order. When all 24 are PASS the run is SITTING1_COMPLETE (a
#              terminal state: nothing more can be begun; admission refuses ADMISSION_NOT_IN_SITTING1).
#   admission  a separate, short run in its own fresh run directory, bound at init to one SITTING1_COMPLETE run (its
#              run directory anchor and final chain head, re-verified at every begin and close): baseline (a fresh
#              export of production after sitting 1), decisions (Andre types the fp of EVERY row of the then-current
#              open_decisions.json; no row may still block admission), capacity (measured after its begin), admission
#              (the attestation with the explicit founder GO). Nothing in it writes to production; it is not a
#              continuation of sitting 1 (no one-time step is in it).
KINDS = freeze_plan.KINDS
SITTING_STEPS = tuple(s['name'] for s in STEPS if s['name'] != 'admission')
ADMISSION_RUN_STEPS = ('baseline', 'decisions', 'capacity', 'admission')
KIND_STEPS = {'sitting': SITTING_STEPS, 'admission': ADMISSION_RUN_STEPS}
ADMISSION_RUN_NOTE = ('Admission run (round 10): bound to the completed sitting-1 run; this step checks production as '
                      'it is after sitting 1 against the admission plan (frozen with freeze_plan --kind admission). The baseline export of this run is the '
                      'last look at the services (round 21): every one must run in it; one that dies later is not seen by this run')

def step_needs(kind, name):
    """The steps that must be PASS before `name` in a run of `kind`."""
    if kind == 'admission':
        i = ADMISSION_RUN_STEPS.index(name)
        return ADMISSION_RUN_STEPS[:i][-1:]
    return BY_NAME[name]['needs']

# ------------------------------------------------------------------------------------------------ bounded input
def _no_dupes(pairs):
    out = {}
    for k, v in pairs:
        need(k not in out, 'DUPLICATE_KEY')
        out[k] = v
    return out

def _no_constants(name):
    raise Refused('NON_FINITE_NUMBER')

JSON_VALUES_LIMIT = 100_000  # keys, scalars, lists and objects of one JSON input (a full 12-service export has about 2,000)

def strict_json(data, code):
    """UTF-8 JSON object; duplicate keys, NaN/Infinity (also by overflow, e.g. 1e999), bad characters and deep
    nesting refuse."""
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        raise Refused(code + '_NOT_UTF8') from None
    try:
        obj = json.loads(text, object_pairs_hook=_no_dupes, parse_constant=_no_constants)
    except Refused as e:
        raise Refused(code + '_' + str(e)) from None
    except (ValueError, RecursionError, MemoryError):
        raise refused_with(code + '_MALFORMED', freeze_plan.BYTE_ORDER_MARK if text.startswith('\ufeff') else ()) from None
    need(type(obj) is dict, code + '_NOT_AN_OBJECT')
    for n, s in enumerate(nodes(obj)):
        need(n < JSON_VALUES_LIMIT, code + '_TOO_MANY_VALUES')  # round 18: before anything walks it again
        if type(s) is str:
            need(not bad_text(s), code + '_BAD_CHARACTER')
        elif type(s) is float:
            need(math.isfinite(s), code + '_NON_FINITE_NUMBER')
    return text, obj

def nodes(obj):
    """Every key, scalar, list and object of decoded JSON (iterative, depth bounded). Round 19: an empty list counts too."""
    stack = [(obj, 0)]
    while stack:
        o, d = stack.pop()
        need(d <= 64, 'JSON_TOO_DEEP')
        if type(o) is dict:
            for k, v in o.items():
                yield k
                stack.append((v, d + 1))
        elif type(o) is list:
            stack.extend((v, d + 1) for v in o)
        yield o

def leaves(obj):
    """Every key and scalar value of decoded JSON."""
    return (o for o in nodes(obj) if type(o) not in (dict, list))

def strings(obj, depth=0):
    """Every key and string value of decoded JSON."""
    return (s for s in leaves(obj) if type(s) is str)

def is_digest_key(key):
    """The documented digest keys: names ending in sha256 or digest/Digest."""
    return type(key) is str and (key.endswith('sha256') or key.endswith('digest') or key.endswith('Digest'))

def _allowed_digest(key, value):
    """Exactly the documented digest/commit keys may carry long hex (round 4: no exemption by value shape alone):
    *sha256 / *digest / *Digest -> 64 hex or sha256:<64 hex>; image -> <ref>@sha256:<64 hex>; commitHash /
    deployment_commit / branch_head_commit -> 40 hex. The public production commit is allowed under any key."""
    return ((is_digest_key(key) and (HEX64.fullmatch(value) is not None
                                     or re.fullmatch('sha256:[0-9a-f]{64}', value) is not None))
            or (key == 'image' and IMAGE_REF.fullmatch(value) is not None)
            or (key in COMMIT_KEYS and re.fullmatch('[0-9a-f]{40}', value) is not None)
            or value == PRODUCTION_COMMIT_FULL)

# Round 30, option B: the two random numbers a supervisor writes into its own log line, a boot and a run. Taken out before the filter looks at that line, and only there: 32 hex in exactly these places (the run also inside the command that ends its backup); a token of this project has 64.
LOG_NUMBERS = re.compile(r'"boot": ?"[0-9a-f]{32}"|"run": ?"cold-[0-9a-f]{32}"|"command": ?"repair end-backup cold-[0-9a-f]{32}"')

def without_log_numbers(key, text):
    return LOG_NUMBERS.sub('""', text) if key == 'lines' and 'ZBM_BACKUP {' in text else text

# A JSON string literal in raw text (no backtracking ambiguity: linear).
JSON_STRING = re.compile(r'"(?:[^"\\]|\\.)*"')

def secret_scan(text, obj, code='EVIDENCE_MAY_CONTAIN_SECRET'):
    """Linear, single pass (round 4): every decoded key and string (\\u escapes cannot hide a secret), exempt only
    under the documented digest keys, AND the raw text outside string literals (catches long numeric runs, which
    decode to numbers). Each byte is examined a bounded number of times whatever the number of distinct values."""
    stack = [(None, obj)]
    while stack:
        key, o = stack.pop()
        if type(o) is dict:
            for k, v in o.items():
                need(not secretish(k), code)
                stack.append((k, v))
        elif type(o) is list:
            stack.extend((key, v) for v in o)
        elif type(o) is str:
            # The public production commit may appear inside text (e.g. merge's named checks quote it).
            need((key is not None and _allowed_digest(key, o))
                 or not secretish(without_log_numbers(key, o.replace(PRODUCTION_COMMIT_FULL, ''))), code)
    need(not secretish(JSON_STRING.sub('""', text)), code)

# Round 6b: ONE canonical instant spelling is accepted anywhere in evidence (YYYY-MM-DDTHH:MM:SS[.f]Z or +HH:MM);
# any other string Python reads as an instant (hour-only offset, comma decimal, basic format, space separator...)
# refuses EVIDENCE_TIMESTAMP_NOT_CANONICAL, so one capture has one spelling. An instant outside datetime's range
# refuses EVIDENCE_TIMESTAMP_INVALID (never an OverflowError).
ISO_INSTANT = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?(Z|[+-][0-9]{2}:[0-5][0-9])')
# Round 8 (rt-gremlin encoding-confusion:567): every date spelling fromisoformat reads starts with the 4-digit year:
# calendar (2026-12-14, 20261214) and ISO week dates (2026-W51-1, 2026W511). Any of them that is an aware instant and
# not ISO_INSTANT refuses as non-canonical.
INSTANT_PREFIX = re.compile(r'[0-9]{4}')

def canonical_instant(value):
    """An instant in canonical form -> one UTC spelling; Refused if it does not parse or leaves datetime's range."""
    try:
        need(ISO_INSTANT.fullmatch(value) is not None, 'EVIDENCE_TIMESTAMP_INVALID')  # round 23 (N20): here too, so that no caller can read minutes above 59 in an offset
        t = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        u = t.astimezone(dt.timezone.utc)
        # Round 11 (rt-gremlin crash-on-input:614): built from the fields with a zero-padded 4-digit year (strftime's
        # %Y does not pad years below 1000 on every platform), so the result always fullmatches ISO_INSTANT.
        return '%04d-%02d-%02dT%02d:%02d:%02d.%06dZ' % (u.year, u.month, u.day, u.hour, u.minute, u.second,
                                                        u.microsecond)
    except (ValueError, OverflowError):
        raise Refused('EVIDENCE_TIMESTAMP_INVALID') from None

def instant_or_none(o):
    """Normal form of a string that is an instant, None if it is not one; a non-canonical instant refuses. Round 7
    (rt-gremlin encoding-confusion:580): no length gate: ANY string Python reads as an aware instant must fullmatch
    ISO_INSTANT, whatever its length. Round 8: week-date spellings included (INSTANT_PREFIX)."""
    if ISO_INSTANT.fullmatch(o) is not None:
        return canonical_instant(o)
    if INSTANT_PREFIX.match(o) is not None:
        try:
            t = dt.datetime.fromisoformat(o)
        except (ValueError, OverflowError):
            return None
        if t.tzinfo is not None:
            raise Refused('EVIDENCE_TIMESTAMP_NOT_CANONICAL')
    return None

def _identity(o, key=None):
    """Typed normal form for evidence identity (round 4): strings and keys NFC, integral floats as ints (bools stay
    bools), and EVERY list treated as a set (deduplicated, sorted by canonical form). Round 5: every timestamp field
    (a key ending in _at or At) in one canonical UTC form, so one instant gives one identity whatever its offset or
    spelling. Two inputs that differ only in these ways, or in log_ends_at, are the same evidence."""
    if type(o) is dict:
        out = {}
        for k, v in o.items():
            if k == 'log_ends_at':
                continue  # round 26 (rt-revenant REV-3): what the operator read in a log and wrote into an export makes no other export of it
            nk = unicodedata.normalize('NFC', k)
            need(nk not in out, 'EVIDENCE_KEY_COLLISION')
            out[nk] = _identity(v, nk)
        return out
    if type(o) is list:
        items = {canonical(x): x for x in (_identity(v, key) for v in o)}
        return [items[k] for k in sorted(items)]
    if type(o) is str:
        o = unicodedata.normalize('NFC', o)
        # Round 6: by value type, not key name. Round 6b: only the canonical spelling (see ISO_INSTANT).
        t = instant_or_none(o)
        return o if t is None else t
    if type(o) is float and o.is_integer():
        return int(o)
    return o

def evidence_identity(obj):
    return sha(canonical(_identity(obj)))

# Round 21 (B2, J2): a deployment runs a step's change only if it was made after the COMMIT, not merely after the begin. These steps commit
# and then deploy (or the commit deploys): their close file says when. schedule-activation needs no field: its readback comes before its
# deployment. ledger-switch and owner-limits only stage what a later step deploys after its own commit. Round 22: the commissioning's readback that the
# one-shot is gone (null) is null before the one-shot is committed too: it has to be later than the last commit.
COMMITTED_STEPS = ('closed-configuration', 'secret-commit', 'compliance-commission', 'routing', *('owner-activation:' + o for o in OWNER_ORDER), 'control-activation', 'portal')
COMMITTED_AT = ('committed_at: the clock time just BEFORE you approved the last commit of this step, with the seconds and the time zone, such as '
                '2026-12-24T14:05:30-08:00 or 2026-12-24T22:05:30Z')
COMMITTED_HOW = (COMMITTED_AT + '. If you did not note it: look at the activity of the production environment on Railway for the time of that commit, and give exactly that. '
                 'If it does not show one: write no time that you did not see, and contact the coordinator. Never take it from the list of deployments: a deployment is made after its commit. If a service was deployed before the commit, it does not run the change: deploy it once more, then read back again')
TYPED_INSTANT = re.compile(r'([0-9]{4}-[0-9]{2}-[0-9]{2})[Tt ]{1,2}([0-9]{1,2}:[0-9]{2})(:[0-9]{2}(?:[.,][0-9]{1,6})?)?[ ]?([Zz]|UTC|[+-][0-9]{2}:?[0-5][0-9])')

NOT_FROM_THE_LIST = ('is this the time just before the commit? The time of a deployment is later, and with it the runner cannot see whether a service was deployed too early. If it is from the list of '
                     'deployments: answer no to the question (not Ctrl-C), correct the file and close again')
NOTE_THE_TIME = ('note the time now, before you approve the last commit of this step: the close file needs it. ' + COMMITTED_AT + '. Deploy after the commit, not before it')
# Round 23 (N26, rt-nemesis time_per_service): the steps whose close file has staged_services. Only there a time for each service says which commit is whose.
TIME_FOR_EACH_STEPS = tuple(s for s in COMMITTED_STEPS if s not in ('compliance-commission', 'portal'))
TIME_FOR_EACH = '. If you commit service by service, note the time of each: committed_at can also be {service: time} for every staged service'

NOTHING_BY_HAND = ('was a service rolled back, or deployed or redeployed by hand, since the step before this one was closed (at the first step of an admission run: since sitting 1 ended), without the runner or the checklist asking for it? A rollback runs the old image, the old variables and the old start command as a new '
                   'deployment; the settings go on showing the new ones, and no file shows it. Only the page of that one deployment does: ' + THE_PAGE + '. This is a question of its own. If you know that nothing was done by hand, type the words it asks for. If something was, or if you do not know, type NO '
                   '(not Ctrl-C): that is written down, the step stays open, and you call the coordinator. So is every other answer, Enter alone too; only the right words with a slip in them count as nothing: then nothing is written down, and '
                   'the same command asks again')
DONE_BY_HAND = 'HAND_DEPLOYMENT:NOT_RULED_OUT:CALL_THE_COORDINATOR'

# Round 28 (rt-inquisitor R27-INQ-8, rt-usurper, rt-nemesis): every step whose own actions order a commit or a deployment. The merge commits on GitHub only; the writer deploys nothing (--skip-deploys).
BY_HAND_STEPS = ('production-branch-repoint', *COMMITTED_STEPS, 'ledger-switch', 'owner-limits', 'crash-notification', 'schedule-activation', 'capacity')

def asks_by_hand(run, name):
    return name in (BY_HAND_STEPS if run.m['kind'] == 'sitting' else ('baseline', 'capacity'))

def may_deploy(frozen, run, step):
    """The services of which this step's own actions, or Railway after its commit, make a deployment."""
    if step in ('secret-commit', 'capacity'):  # what the writer wrote to; and at capacity any service, by its own order to redeploy
        return {n.split('.', 1)[0] for n in written_names(chain_facts(run.chain, 'secret-provision'))} if step == 'secret-commit' else set(plan_target(frozen)['services'])
    if step == 'closed-configuration' or step == 'owner-limits' or step.startswith('owner-activation:') or step == 'control-activation':
        return {*expected_staged(step), *(OWNER_ORDER if step == 'control-activation' else ())}  # a fenced owner is deployed again before the coordinator's second start
    return set({'production-branch-repoint': pt.REPO_SOURCED, 'compliance-commission': ('compliance', 'ledger'), 'ledger-switch': ('ledger', 'compliance'), 'routing': (*pt.REPO_SOURCED, *expected_staged('routing')),
                'crash-notification': (CRASH_TARGET,), 'schedule-activation': ('backup-trigger',), 'portal': ('client-portal',)}.get(step, ()))

def deployed_by_nobody(run, frozen, shown):
    """Round 28 (rt-counterfeit R27-CF1, -2): the deployments of an evidence file (shown_ids) that this run was never shown before and that were not made while a step was open that deploys this service: a rollback or a
    redeploy by hand between two steps, or after sitting 1. A rollback runs old variables and the old command, and the settings do not show it. An admission run deploys nothing, so there every new one is one."""
    # Round 30 (rt-counterfeit R28-CF5): in an admission run what only the freeze has seen is not explained by it: sitting 1 had ended.
    seen = {i.casefold() for rows in deployments_seen(known_before(frozen, run)).values() for i, _, step in rows if run.m['kind'] == 'sitting' or step != THE_FREEZE}
    spans = []
    for step in SITTING_STEPS if run.m['kind'] == 'sitting' else ():
        at = {r['status']: instant(r['at']) for r in run.chain if r['step'] == step}
        if 'UNKNOWN' in at:
            spans.append((at['UNKNOWN'] - CAPTURE_SKEW, at.get('PASS'), may_deploy(frozen, run, step)))
    return [{'service': n, 'deployment': i, 'created': created} for role, n, i, created in shown if role == 'deployment' and i.casefold() not in seen
            and not any([n in services and start <= instant(canonical_instant(created)) and (end is None or instant(canonical_instant(created)) <= end) for start, end, services in spans])]

NOT_BEGUN_THEN = 'not begun'  # round 29 (rt-revenant R28-REV-1): a finding of a begin, asked before the step had a record or a latch, is no trace of the step

def reserved_here(run, name):
    """Whether this run holds the latch of the one-time step, or the key store gives no answer."""
    try:
        return name in ONE_TIME_STEPS and onetime_holder(run, name) == run.m['run_id']
    except Refused:
        return True

def nothing_by_hand(run, name, raw_sha, unexplained=()):
    """Round 27 (rt-inquisitor INQ-1; round 26 asked it inside the CLOSE question, and a "no" there ended in the order to type the phrase): a rollback or a deployment by hand after the commit is newer than the commit and
    stands in no file, so a person is asked. His yes goes on. Any other answer is a finding: written down (HAND_DEPLOYMENT, like a doubt about a guard; `status` and every later begin and close show it), and the step stays open."""
    if unexplained:
        show(json.dumps({'no_step_of_this_run_explains_these_deployments': list(unexplained), 'look_at': 'each of them on Railway: who made it, and did a screen of the runner or the checklist ask for it? A rollback runs old variables '
                         'and an old command, and the settings do not show that. The words below are right only if every one was asked for'}))
    show(json.dumps({'since_the_step_before': NOTHING_BY_HAND}))
    try:
        with interruptible():
            confirm(BY_HAND + ' ' + run.head_code())
        return
    except Refused as e:
        if str(e) != 'NOT_APPROVED' or getattr(e, 'mistyped', False):
            raise
    was = 'begun' if name in chain_state(run.chain) or reserved_here(run, name) else NOT_BEGUN_THEN
    try:
        kept = {'recorded_as': write_doubt(run, name, {'kind': 'HAND_DEPLOYMENT', 'the_step_was': was, 'facts': [], 'why': 'asked; the answer was not that nothing was done by hand', 'guard_captured_at': None,
                                                       'the_file_says': list(unexplained)}, raw_sha)}
    except (OSError, Refused) as x:
        kept = {'could_not_be_recorded': why_not_kept(x)}
    raise refused_with(DONE_BY_HAND, [{**kept, **({'the_step_was': NOT_BEGUN_THEN + ': that means only that the runner had not begun it. Whether it ran on Railway all the same, nobody can see here: look at the log of every '
                                       'deployment of Compliance and tell the coordinator'} if name in ONE_TIME_STEPS and was == NOT_BEGUN_THEN else {}), **({'no_step_explains': list(unexplained)} if unexplained else {}), 'how': 'the step stays as it is. Write down what was done, on which service and when, or that you do not know. Change nothing on Railway: no rollback, no deploy, no redeploy. '
                                       'Then call the coordinator'}])

def note_the_time(step):
    return NOTE_THE_TIME + (TIME_FOR_EACH if step in TIME_FOR_EACH_STEPS else '')

NO_COMMIT_HERE = ('nothing is staged: the names the writer set are live already. There is no commit in this step: leave committed_at out of the close file; deploy the services after this '
                  'begin. If you do commit something here: note the time just before, with the seconds, and give it as committed_at')

def instant_of(x):
    return instant_or_none(x) if type(x) is str else None

def commit_refused(code):
    return refused_with(code, [{'how': COMMITTED_HOW}])

def typed_instant(x):
    """committed_at as a person writes it -> its one spelling: a blank for the T, a comma for the point, UTC for Z are all read. Round 22 (K14): not one
    without the seconds: a deployment made in that minute but before the commit would pass for one made after it."""
    m = TYPED_INSTANT.fullmatch(x.strip()) if type(x) is str else None
    if m is None:
        raise commit_refused('COMMITTED_AT_NOT_READ')
    day, minute, seconds, zone = m.groups()
    if seconds is None:
        raise refused_with('COMMITTED_AT_NEEDS_THE_SECONDS', [{'your_time': x.strip(), 'how': 'a time without its seconds proves nothing. Look again: the activity of the production environment on Railway '
                                                               'has the time of that commit; open the entry to see the seconds. If you find none, do not make them up: contact the coordinator'}])
    zone = 'Z' if zone in ('Z', 'z', 'UTC') else zone if ':' in zone else zone[:3] + ':' + zone[3:]
    try:
        return canonical_instant(day + 'T' + minute.zfill(5) + seconds.replace(',', '.') + zone)
    except Refused:
        raise commit_refused('COMMITTED_AT_NOT_READ') from None

def typed_commits(x):
    """committed_at: one time (every commit was made by then), or {service: time} for whoever committed service by service (round 22, K31)."""
    if type(x) is dict and x:
        return {n: typed_instant(v) for n, v in x.items()}
    return typed_instant(x)

OUR_FILES = {'gate5-frozen-plan-v1': 'the frozen plan', MANIFEST_SCHEMA: 'the manifest of a run', RECORD_SCHEMA: 'a record of a run', 'gate5-guard-doubt-v2': 'a doubt a run recorded'}

def not_one_of_ours(obj):
    """Round 26 (rt-gremlin GREMLIN-2): before the scan for secrets, which takes the commits and digests of these files for keys and told the operator to delete them."""
    what = OUR_FILES.get(obj.get('schema')) if type(obj) is dict and type(obj.get('schema')) is str else None
    if what is None and type(obj) is dict:  # round 27 (rt-labyrinth R26-LAB-5): these have no schema of their own
        what = {MARKER_KEYS: 'a mark of used evidence', frozenset({'reason'}): 'a mark of a stop', frozenset({'stopped_at', 'reason'}): 'the STOP file of a run'}.get(frozenset(obj))
    if what is None and credential_plan.program_file(obj) is not None:
        what = 'a file of the program itself: ' + credential_plan.program_file(obj)
    if what is not None:
        raise refused_with('THIS_IS_A_FILE_OF_THE_RUNNER', [{'this_file_is': what, 'how': 'it is needed and right where it is: do not delete or change it. Give the same command again with the evidence file of this step'}])

def load_evidence_full(path, step=None, must_commit=True):
    """step: the step this file closes, whose committed_at is read first (typed_commits). must_commit: whether it must have one (nothing_to_commit). Returns (decoded object, identity sha256, sha256 of the exact bytes). Single use is keyed by the identity
    sha256 (typed normal form, see _identity), so re-encoding, list order, duplicates or Unicode normalisation
    cannot replay evidence. Round 6b: any unexpected error is the refusal EVIDENCE_MALFORMED, never a crash."""
    data = bounded_read(path, EVIDENCE_LIMIT, 'EVIDENCE')
    try:
        text, obj = strict_json(data, 'EVIDENCE')
        not_one_of_ours(obj)
        secret_scan(text, obj)
        if step in COMMITTED_STEPS and type(obj) is dict:
            if must_commit and 'committed_at' not in obj:
                raise commit_refused('COMMITTED_AT_REQUIRED')
            if 'committed_at' in obj:
                obj['committed_at'] = typed_commits(obj['committed_at'])
            if step == 'compliance-commission' and set(obj) >= COMMISSION_KEYS:  # round 28 (D11): asked for here, like committed_at; its rules: after_the_one_shot
                need('after_the_one_shot' in obj, NOTHING_AFTER_THE_ONE_SHOT)
            if step == 'closed-configuration' and 'converged_export' in obj:  # round 28 (item 51): the settings never show what runs
                need('own_start_commands' in obj, 'OWN_START_COMMANDS_NOT_SHOWN')
        if step == 'schedule-activation' and SCHEDULE_KEYS <= set(obj):
            need('trigger_runs' in obj, 'TRIGGER_NOT_DEPLOYED_AFTER_THE_READBACK')
            need('supervisor_logs' in obj, 'COORDINATOR_LOG_NOT_SHOWN')  # round 31: the trigger ends well also when the business is shut
        return obj, evidence_identity(obj), sha(data)
    except Refused:
        raise
    except Exception as e:  # noqa: BLE001
        raise Refused('EVIDENCE_MALFORMED:' + type(e).__name__) from None

def load_evidence(path):
    obj, canon, _ = load_evidence_full(path)
    return obj, canon

def is_int(x):
    return type(x) is int

def name_list(x, pattern, code):
    need(type(x) is list and all(type(n) is str and pattern.fullmatch(n) for n in x) and len(x) == len(set(x)), code)
    return x

# ------------------------------------------------------------------------------------------------ code and plan
def code_file(name):
    return DECISIONS if name == 'open_decisions.json' else ROOT / name

CODE_NAME = re.compile('[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}')

def code_entries(root):
    """EVERY entry under root, recursively, without following symlinks: (relative path, kind) with kind one of
    file, dir, symlink, other. Sorted, so the first refusal is deterministic."""
    out, stack = [], [(Path(root), '')]
    while stack:
        base, prefix = stack.pop()
        with os.scandir(base) as it:
            for e in it:
                rel = prefix + e.name
                if e.is_symlink():
                    kind = 'symlink'
                elif e.is_dir(follow_symlinks=False):
                    kind = 'dir'
                    stack.append((Path(e.path), rel + '/'))
                elif e.is_file(follow_symlinks=False):
                    kind = 'file'
                else:
                    kind = 'other'
                out.append((rel, kind))
    return sorted(out)

def code_manifest():
    """sha256 of every file under deploy/gate5. The pinned list is code-owned (freeze_plan.INPUTS). Round 4: every
    entry on disk is enumerated recursively (files, directories, symlinks, __pycache__, .pyc, hidden files); any
    entry that is not a listed regular file refuses CODE_UNLISTED:<escaped name>, so a package directory or a
    sourceless module next to the runner can never be missed."""
    listed = set(freeze_plan.INPUTS)
    need(listed and len(listed) == len(freeze_plan.INPUTS) and all(type(n) is str and CODE_NAME.fullmatch(n)
                                                                   for n in listed), 'CODE_LIST_INVALID')
    seen = set()
    for rel, kind in code_entries(ROOT):
        need(rel in listed and kind == 'file', 'CODE_UNLISTED:' + credential_plan.outside(rel))
        seen.add(rel)
    missing = sorted(listed - seen)
    need(not missing, 'CODE_FILE_MISSING:' + (missing[0] if missing else ''))
    return {n: sha(snap(code_file(n))) for n in sorted(listed)}

def load_plan(path):
    data = bounded_read(path, PLAN_LIMIT, 'PLAN')
    # The plan is our own freeze output (IDs, digests, the image commit): bounded, strict and character-checked,
    # then bound by sha256; it is not secret-scanned (its 40/64-hex digests are expected).
    _, frozen = strict_json(data, 'PLAN')
    need(frozen.get('schema') == 'gate5-frozen-plan-v1' and frozen.get('status') == 'HOLD'
         and frozen.get('executable') is False and frozen.get('kind') in KINDS and type(frozen.get('seen_at_freeze')) is dict, 'FROZEN_PLAN')
    need((frozen['kind'] == 'admission') == ('sitting1' in frozen), 'FROZEN_PLAN')
    if 'sitting1' in frozen:  # round 19: what init compares with the run it is given
        s1 = frozen['sitting1']
        need(type(s1) is dict and set(s1) == {'binding', 'end_state', 'ids', 'ended_at'} and type(s1['ids']) is list and type(s1['ended_at']) is str and type(s1['binding']) is dict
             and type(s1['end_state']) is dict and set(s1['end_state']) == END_STATE_KEYS, 'FROZEN_PLAN')
    plan_pinned(frozen)  # R8-Q1: an unpinned plan never loads (round 10: a sitting plan; an admission plan pins none)
    pres = frozen.get('preserve')
    need(type(pres) is dict and set(pres) == set(freeze_plan.KIND_SERVICES[frozen['kind']])
         and all(type(v) is dict and type(v.get('variableNames')) is list for v in pres.values()), 'FROZEN_PLAN')
    return frozen, sha(data)

def plan_target(frozen):
    t = frozen.get('target')
    uuid_ok = lambda v: type(v) is str and freeze_plan.UUID.fullmatch(v) is not None
    need(type(t) is dict and set(t) == {'project_id', 'environment_id', 'services', 'volumes'}, 'PLAN_TARGET')
    need(uuid_ok(t['project_id']) and uuid_ok(t['environment_id']), 'PLAN_TARGET')
    kind = frozen.get('kind', 'sitting')
    need(kind in KINDS, 'PLAN_TARGET')
    need(type(t['services']) is dict and set(t['services']) == set(freeze_plan.KIND_SERVICES[kind])
         and all(uuid_ok(v) for v in t['services'].values()), 'PLAN_TARGET')
    need(type(t['volumes']) is dict and set(t['volumes']) == set(freeze_plan.KIND_VOLUMES[kind])
         and all(uuid_ok(v) for v in t['volumes'].values()), 'PLAN_TARGET')
    return t

# Round 8 (rt-nemesis business-logic-abuse:693): a plan without the reviewed head pinned (freeze_plan
# --reviewed-head) can never reach the merge proof, so it is refused before the run's first production write: at
# `init` and at begin of the steps up to and including the merge (decisions is the last local gate before the
# repoint, the first production write). freeze_plan's CLI refuses to write such a plan at all, and (R8-Q1) load_plan
# refuses one for every command.
PINNED_PLAN_STEPS = ('decisions', 'production-branch-repoint', 'merge')

def plan_pinned(frozen):
    pinned = frozen.get('reviewed_head_commit')
    if frozen.get('kind') == 'admission':
        # Round 10: the admission run has no merge step: its plan carries no reviewed head.
        need(pinned is None, 'PLAN_REVIEWED_HEAD_NOT_FOR_ADMISSION')
        return
    need(type(pinned) is str and COMMIT.fullmatch(pinned) is not None, 'PLAN_REVIEWED_HEAD_NOT_PINNED')

def check_inputs(frozen, code):
    """The plan's input map must name exactly freeze_plan.INPUTS (code-owned) and match the code on disk. Round 4:
    the runner executing now is compared with the plan's pinned hash (an independent value), not with itself."""
    inputs = frozen.get('input_sha256')
    need(type(inputs) is dict and set(inputs) == set(freeze_plan.INPUTS), 'PLAN_INPUT_SET')
    need(inputs.get('sitting_runner.py') == SELF_SHA256, 'INPUT_DRIFT:sitting_runner.py')
    for n in sorted(inputs):
        need(inputs[n] == code[n], 'INPUT_DRIFT:' + n)

# ------------------------------------------------------------------------------------------------ run directory
def safe_text(s):
    """Terminal-safe: printable ASCII kept, everything else (newline, controls, non-ASCII) backslash-escaped."""
    return str(s).encode('unicode_escape').decode('ascii')

def path_key(path):
    """Round 5: a path as the key store names it: NFC-normalised and case-folded, so that on a case- and
    normalisation-insensitive file system (APFS default on the sitting Mac) every spelling of one directory gives one
    key. On a case-sensitive file system two directories differing only in case share a key: the second refuses
    (fail closed). Device and inode were not chosen because a removed and recreated directory gets a new inode, which
    would look like a place no run was ever in."""
    return sha(unicodedata.normalize('NFC', str(path)).casefold().encode())

def dir_id(d):
    """Key-store name of a run directory (run-dir anchor): path_key of its resolved absolute path."""
    return path_key(d)

def run_dir(path, stopping=False):
    """The run directory a command names. stopping: `stop` needs none that is there or can be read: the key store's anchor of the path says which run it is (round 22)."""
    p = Path(path)
    need(p.is_absolute(), 'RUN_DIR_MUST_BE_PRIVATE')
    r = p.resolve()
    need(str(r).startswith(str(PRIVATE_ROOT.resolve()) + '/'), 'RUN_DIR_MUST_BE_PRIVATE')
    need(not {STOP_MARKERS, REGISTRY_NAME} & {x.casefold() for x in r.parts}, 'RUN_DIR_IS_THE_RUNNERS_OWN')  # round 22: the markers of stops, the record of used evidence
    if stopping:
        try:
            return run_dir(path)
        except Refused as e:
            with contextlib.suppress(Refused):
                if keystore().get_dir(dir_id(r)) is not None:
                    return r
            raise e from None
    try:
        gone = not exists(r) and not exists(p)
    except OSError as e:
        raise Refused('RUN_DIR_UNREADABLE:' + type(e).__name__) from None
    if gone:
        # A run directory that was bound once and is gone (deleted or moved away) refuses as missing.
        try:
            anchored = keystore().get_dir(dir_id(r)) is not None
        except Refused:  # round 27 (rt-labyrinth R26-LAB-4): no answer is no "never bound"
            raise refused_with('RUN_DIR_MISSING:AND_THE_KEY_STORE_GAVE_NO_ANSWER', [{'nothing_is_there': credential_plan.outside(str(p)), 'runs_beside_it': runs_below(r.parent), 'how':
                               'two things at once: nothing is at this path, and the keychain gave no answer, so it is not known whether a run was ever begun here. Look whether the disk is connected and the name is right, '
                               'unlock the keychain (Keychain Access, login), and give the same command again'}]) from None
        need(not anchored, 'RUN_DIR_MISSING')
        raise refused_with('RUN_DIR_MODE_0700', [{'nothing_is_there': credential_plan.outside(str(p)), 'runs_beside_it': runs_below(r.parent), 'how':
                           'there is nothing at this path. Look at the name letter by letter, and give the same command with the right one. For a new run (init) make the directory first: empty, and only you can open it '
                           '(chmod 700)'}])
    try:
        need(is_kind(r, stat.S_ISDIR) and not is_kind(p, stat.S_ISLNK) and (r.stat().st_mode & 0o077) == 0, 'RUN_DIR_MODE_0700')
    except OSError as e:
        raise Refused('RUN_DIR_UNREADABLE:' + type(e).__name__) from None
    return r

def runs_below(d):
    """The names of the directories in d that hold a run: for whoever mistyped one."""
    with contextlib.suppress(OSError):
        return [credential_plan.outside(x) for x in sorted(os.listdir(d)) if _there(Path(d) / x / MANIFEST)][:20]
    return []

STATUS_LOCK_WAIT_SECONDS = 3.0
WRITER_LOCK_WAIT_SECONDS = 1.0

class RunLock:
    """flock on the run directory: exclusive for a whole begin or close (a second one refuses RUN_LOCKED after
    WRITER_LOCK_WAIT_SECONDS, which also rides out a status reader's brief shared lock); shared for status (round 4),
    waiting up to STATUS_LOCK_WAIT_SECONDS for a writer to finish, so a reader never sees a transition half
    written. Round 22: while it is held, the directory's entries are reached through its descriptor (held, inside)."""
    def __init__(self, d, shared=False):
        self.d, self.shared = d, shared
    def __enter__(self):
        self.fd = os.open(self.d, os.O_RDONLY | os.O_DIRECTORY)
        mode = (fcntl.LOCK_SH if self.shared else fcntl.LOCK_EX) | fcntl.LOCK_NB
        wait = STATUS_LOCK_WAIT_SECONDS if self.shared else WRITER_LOCK_WAIT_SECONDS
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(self.fd, mode)
                hold(self.d, self.fd)
                return self
            except OSError as e:
                if e.errno not in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
                    os.close(self.fd)
                    raise
                if time.monotonic() >= deadline:
                    os.close(self.fd)
                    raise Refused('RUN_LOCKED') from None
                time.sleep(0.05)
    def __exit__(self, *exc):
        let_go(self.d, self.fd)
        return False

@contextlib.contextmanager
def opened(d):
    """Round 25 (rt-splitsecond S2): the directory `stop` asks about, open from before the question until the last write, without its lock (another command has it): what is moved to its path meanwhile
    gets nothing. One that cannot be opened: nothing is written into any."""
    if holds(d):
        yield
        return
    try:
        fd = os.open(d, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        yield
        return
    hold(d, fd)
    try:
        yield
    finally:
        let_go(d, fd)

def still_here(d):
    """The path of a locked run directory still names it: asked right before a record is announced and before the writer gets GO."""
    try:
        same = os.path.samestat(os.stat(d), os.stat(held(d)))
    except FileNotFoundError:
        same = False
    except OSError as e:
        raise Refused('RUN_DIR_UNREADABLE:' + type(e).__name__) from None
    need(same, NOT_THE_RUNS_DIRECTORY)

def fsync_dir(p):
    fd = held(p)
    if type(fd) is int:
        return credential_plan.to_disk(fd)
    fd = os.open(p, os.O_RDONLY | os.O_DIRECTORY)
    try:
        credential_plan.to_disk(fd)
    finally:
        os.close(fd)

def write_new(f, obj):
    name, where = inside(f)
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, **where)
    try:
        view = memoryview((json.dumps(obj, sort_keys=True) + '\n').encode())
        while view:
            view = view[os.write(fd, view):]
        credential_plan.to_disk(fd)
    finally:
        os.close(fd)
    fsync_dir(f.parent)

def _tmp_with(d, data, prefix='.tmp-'):
    """A new temporary file in d holding data, fsynced (O_EXCL, O_NOFOLLOW, 0600)."""
    tmp = d / (prefix + uuid.uuid4().hex)
    name, where = inside(tmp)
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, **where)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
        credential_plan.to_disk(fd)
    except BaseException:
        os.close(fd)
        _drop(tmp)
        raise
    os.close(fd)
    return tmp

# Round 7: the exact names _tmp_with and the writer's checkpoint give a temporary file. Round 22 (L11): a name proves nothing: one left behind is no stop. The
# manifest's own bytes under such a name (an init that was killed) are removed; the writer's say nothing, its state file does; any other is a foreign file.
STRAY_TMP = re.compile(r'\.tmp-(?:[0-9a-f]{32}|writer-[0-9a-f]{16})')

# Round 20: the bytes of a record before its anchor. Round 22 (R22-Q1, Andre 2026-12-24 08:54 PT): the head names a record that is not there: with these very bytes left
# behind (their sha256 is the head's) that is a crash inside a record write (INTENT_WITHOUT_RECORD, stopped: R4-Q6 a); without them a file of the run is missing: a plain refusal
# until the exact file is back. The head did not move: nothing happened, and the next command removes the file.
PREPARED = re.compile(r'\.new-[0-9a-f]{32}')
WRITER_TMP = re.compile(r'\.tmp-writer-[0-9a-f]{16}')

def entries(d):
    """(the runner's own entries, whether there is a foreign one). Round 4: a refusal never echoes a run-directory entry name (an
    attacker who can write the directory but holds no key could otherwise put text in front of the operator). Round 7: a
    crash leftover (STRAY_TMP) is listed; load_chain makes it a stop condition."""
    names = [e for e in names_in(d) if not PREPARED.fullmatch(e) and not DOUBT_ASIDE.fullmatch(e)]
    own = [e for e in names if e in RUN_DIR_FIXED or RECORD_FILE.fullmatch(e) or STRAY_TMP.fullmatch(e) or DOUBT_FILE.fullmatch(e)]
    return own, len(own) != len(names)

NEVER_OURS = ('.DS_Store', '.localized')  # round 28: macOS itself writes these two; no file of the runner ever had such a name

def what_else_is_here(d, others=()):
    """Round 28 (red team 27: rt-revenant REV-1, -2): what an entry that is not the runner's means. Whatever has no name of NEVER_OURS may be all that is left of a step that was begun, so nobody is told to take it out."""
    foreign = [n for n in names_in(d) if not PREPARED.fullmatch(n) and not DOUBT_ASIDE.fullmatch(n) and n not in entries(d)[0]]
    if foreign and not others and all([n in NEVER_OURS for n in foreign]):
        return [{'directory': str(d), 'files_of_macOS': foreign, 'how': 'macOS itself wrote what is named here, and it says nothing of any run. Delete exactly this and nothing else, then give the same command again'}]
    return [{'directory': str(d), 'how': 'something is in it that the runner does not know, and it may be all that is left of a step that was begun. ' + NOTHING_BACK[0].upper() + NOTHING_BACK[1:] + '. For a new run (init) take a new, empty directory'}]

# Round 18/19 (class B): ONE function answers "is this run stopped, and why": stop_sighted. It looks at the STOP file, then at
# the markers; every source that is COMPUTED reports to it where it is computed (found=...): the chain (a chained STOP, a tail
# that is not committed, a state that cannot be read: load_chain, load_manifest), the key-store latch (latch_read) and, for an
# admission run, sitting 1 (sitting1_stops). Round 22 (L1-L12): a sighting is durable, so it needs PROOF bound to this very run: (a) a person said it (a STOP file, the
# typed `stop` or FAIL, a signal), for the run the key store's anchor of this path names; (b) the key store says it (the latch, the head of a STOP or FAIL); (c) a file
# proves it: a STOP or FAIL record with this run's HMAC, or the exact bytes the head announced, left behind unlinked; (d) this very process did or read it (ENDS). A
# file name, a manifest nobody verified and a file that cannot be read prove nothing. When the answer is yes it is ALREADY durable: markers outside the run directory,
# one under the directory's path and one under the run id (a renamed directory keeps its stop), written without the run lock
# or the key store. No other code looks at the file or the markers, or reads a computed source (a test pins every use). A
# marker is never removed: every later command treats it as a stop, also when the file, the crash leftover or the state that
# was seen is gone.
STOP_FILE = 'STOP'
STOP_MARKERS = '.gate5-stops'
NOTHING_DURABLE = 'NOTHING_DURABLE_TREAT_RUN_AS_STOPPED'
KEPT_NOWHERE = {'this_run_is_stopped_but_no_place_kept_it': 'neither the disk nor the key store took this stop, so a later command may not know of it. Give no further command on this run, whatever '
                'else this refusal says: not now, not after a restart, and not when the disk or the keychain works again. Call the coordinator'}


# Round 20 (REDESIGN; H2, H3): the closed table of what may END a run. Everything else that goes wrong is a refusal that leaves
# the run and the step as the records say, to be tried again: "could not read", "busy", "locked", "timed out" and "could not
# print" never end a run. halt() is the one function that ends one, and takes only a cause named here (a test lists every use).
# Round 22 (REDESIGN; K5, K8, K10): damage is no cause. Files that are not what this runner wrote (the manifest, a record, the evidence registry,
# another directory at the path, sitting 1's too) refuse for as long as it lasts and say nothing about the run: only the exact bytes the key store's
# head and anchor name let it go on. What a stop, a FAIL or a crash left is asked first, of the key store and of the file names (key_store_first).
#   operator: a person said stop. fact: evidence that was read says something fatal. begun: a change that cannot be taken back was
#   started and its outcome is not known. damage: two full reads, one after the other, both prove it (never an answer that failed).
ENDS = {
    'STOP_SEEN': ('operator', 'a STOP file, a marker, the key-store latch or a STOP record'),
    'STOP_COMMAND': ('operator', 'the typed `stop`'),
    'OPERATOR_FAIL': ('operator', 'the typed CLOSE <step> FAIL'),
    'SIGNAL': ('operator', 'TERM, HUP or INT while a step is begun'),
    'SITTING1_STOPPED': ('operator', 'the sitting-1 run of an admission run is stopped'),
    'RAILWAY_CONFIG_APPLY_USED': ('fact', 'the guard says so, and the operator typed that it is so'),
    'COMPLIANCE_STARTED_PAST_CONFIG_LOAD': ('fact', 'the guard says so, and the operator typed that it is so'),
    'RECORD_UNCERTAIN': ('begun', 'a record announced in the key store that did not land, or a write a crash left half done'),
    'WRITER_UNFINISHED': ('begun', 'the writer was released, or left a state file, and did not finish'),
}

def exists(p):
    """Whether an entry of that name exists (a dangling symlink too). Only ENOENT means absent; any other error is no answer and is
    raised (os.path.lexists would call it absent)."""
    name, where = inside(p)
    try:
        os.lstat(name, **where)
        return True
    except FileNotFoundError:
        return False

def is_kind(p, test, follow=False):
    """Round 21: whether there is an entry at p of this kind (stat.S_ISDIR, S_ISREG, S_ISLNK). Path.is_dir and its like answer False when
    they got no answer (which errors, depends on the Python version); here only "not there" is False and any other error is raised."""
    name, where = inside(p)
    try:
        return test((os.stat if follow else os.lstat)(name, **where).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False

STOP_UNREADABLE = 'STOP_FILE_UNREADABLE:NOT_KNOWN_WHETHER_STOPPED_TRY_AGAIN'

def _there(p):
    """True, False, or None when the question got no answer."""
    try:
        return exists(p)
    except OSError:
        return None

def _mark_stop(marker, where):
    """The marker created (O_EXCL) and fsynced with its directory; one that exists already (another process may have died
    between creating and syncing it) is synced again. True only when that succeeded."""
    base = marker.parent
    try:
        try:
            os.mkdir(base, 0o700)
        except FileExistsError:
            pass
        fsync_dir(base.parent)
        try:
            write_new(marker, {'reason': credential_plan.shortened(safe_text(where), 200)})
            return True
        except OSError:  # it exists, or it was created and could not be filled: its name is what counts
            fd = os.open(marker, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                credential_plan.to_disk(fd)
            finally:
                os.close(fd)
            fsync_dir(base)
            return True
    except OSError:
        return False

class Sighting:
    """A stop that was seen (or decided). durable: every marker is on disk. layers: what holds it, by name. held: the same for each run it counts for (none: only the path).
    unsure: a marker could not be looked at, so that a run that is not in `held` may be stopped too."""
    def __init__(self, durable, layers=(), held=None, unsure=False):
        self.durable, self.layers, self.held, self.unsure = durable, tuple(layers), held or {}, unsure

def _there_by_path(p):
    """_there, whatever directory is locked: what stands at the path now."""
    try:
        os.lstat(p)
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return None

class Owners:
    """Round 23 (N12): the runs for which a stop counts that is seen or said at one directory. place: the run the key store's anchor of this path names, whatever stands there.
    own: the run whose very directory this is. unproven: what could not be asked, or proves nothing: nobody may be told that everybody is stopped. copy_of: the run of which this
    directory is a copy (its key proves the manifest, the inode is another): no owner, and said to be none."""
    def __init__(self, place=None, own=None, unproven=(), copy_of=None, anchor=None, error=None):
        self.place, self.own, self.unproven, self.copy_of, self.anchor, self.error = place, own, tuple(unproven), copy_of, anchor, error
        self.runs = tuple(dict.fromkeys(x for x in (own, place) if x is not None))

NOBODY = Owners()  # before the key store is asked: only the path itself

def marks_of_two():
    """The names of the markers that hold one stop for two runs at once (a single file: no crash can come between the two). None: no answer."""
    try:
        return [n for n in os.listdir(PRIVATE_ROOT.resolve() / STOP_MARKERS) if '+' in n]
    except FileNotFoundError:
        return []
    except OSError:
        return None

def together(seen):
    """Several sightings of one look as one, or None."""
    seen, held = [x for x in seen if x is not None], {}
    for x in seen:
        for run, layers in x.held.items():
            held[run] = held.get(run, []) + [n for n in layers if n not in held.get(run, [])]
    return Sighting(all([x.durable for x in seen]), dict.fromkeys([n for x in seen for n in x.layers]), held, any([x.unsure for x in seen])) if seen else None

def stop_sighted(d, where, decided=False, found=(), who=None, of=None):
    """None if nothing here says that a run is stopped; otherwise a Sighting, with the markers already on disk (or .durable False: every caller then says NOTHING_DURABLE).
    decided: this command itself stops the run, for this cause (halt, a typed FAIL or STOP; a row of ENDS). found: the computed sources that say so (round 19), of the run `of`
    (else of every owner). Round 20: a place that cannot be looked at is neither: STOP_UNREADABLE refuses, unless another place says yes.
    Round 23 (N12): who: the owners (else the ones key_store_first proved under this lock, else NOBODY: only the path). Whose stop it is, is decided here and nowhere else:
      - a STOP file in the directory (or in what stands at its path, L2) and a word this command decided: every owner;
      - the marker of the path: the run whose place it is (a run whose directory is here for a while is not meant); a marker run-X, and what was found of X: X.
    A word for two runs is one file first, that names both (C1), then each run's own marker."""
    need(decided is False or decided in ENDS, 'CAUSE_WITHOUT_A_ROW')
    base, who, path = PRIVATE_ROOT.resolve() / STOP_MARKERS, who or proven_bound(d) or NOBODY, dir_id(d)
    files = [_there(Path(d) / STOP_FILE)] + ([_there_by_path(Path(d) / STOP_FILE)] if holds(d) else [])
    here, joint = _there(base / path), marks_of_two()
    single = {x: _there(base / ('run-' + x)) for x in who.runs}
    both = {x for n in joint or () for x in n.split('+')}
    word, at_path = any(files) or bool(decided), here is True or path in both
    held = {x for x in who.runs if word or single[x] or 'run-' + x in both or (x == who.place and at_path) or (found and of in (None, x))}
    if not (held or word or at_path or (found and not who.runs)):
        if None in (*files, here, joint, *single.values()):
            raise Refused(STOP_UNREADABLE)
        return None
    first = [base / '+'.join([path, *('run-' + x for x in who.runs)])] if word and len(who.runs) == 2 else []
    marks = {x: ([base / path] if x == who.place else []) + [base / ('run-' + x)] for x in who.runs if x in held}
    alone = [base / path] if word or not held else []
    done = {m: _mark_stop(m, where) for m in dict.fromkeys([*first, *alone, *[m for ms in marks.values() for m in ms]])}
    layers = lambda ok, found=found: (['STOP_FILE'] if any(files) else []) + (['MARKER'] if ok else []) + sorted(found)  # noqa: E731
    return Sighting(all(done.values()), layers(all(done.values())), {x: layers(all([done[m] for m in ms]), found if of in (None, x) else ()) for x, ms in marks.items()},
                    None in (joint, *single.values()))

# Round 27 (rt-revenant R26-REV-1; REDESIGN): the program never orders anything of the run directory, the record of used evidence or the keychain to be put back, in no state. Which copy is the newest one cannot
# be proven here (a size, an age and a name prove nothing), and an order that was followed gave a one-time step its GO twice, two rounds in a row. The runner still takes the exact bytes when they
# are there; to lay them there is the coordinator's act, by a page of his own.
NOTHING_BACK = ('put nothing back and take nothing away: not in this directory, not in the record of used evidence, not in the keychain, and no copy of them. Look on Railway what was done last, change nothing '
                'there, and contact the coordinator with this screen (his page: docs/deploy/gate5-coordinator-page.md)')

def damaged(name):
    """What the operator does about a file of the run that is not what the runner wrote (round 22). The commands say it of ALL files at once (all_damage)."""
    return [{'file': name, 'what_it_means': 'this is not what the runner wrote there, and nothing goes on while it lasts',
             'how': NOTHING_BACK + '. `stop` stops this run for good'}]

def not_read(name):
    """The same for a file that could not be read (round 23, N8): the disk gave no answer, or a link stands there."""
    return [{'could_not_be_read': name, 'how': 'the disk gave no answer, or this is a link and not the file itself. Give the same command again. If it '
             'stays so: look whether the disk is connected and whether an ordinary file stands there; if it is a link or a folder, do not delete it and call the coordinator'}]

def items_gone(d):
    """Which of the run's three items the key store does not have (round 23, N8). The run is the one the anchor of this path names, else the one the manifest claims: asked for, never judged."""
    ks, gone, run_id = keystore(), [], None
    with contextlib.suppress(Refused):
        bound = DIR_ANCHOR.fullmatch(ks.get_dir(dir_id(d)) or '')
        if bound is None:
            gone.append('the anchor of this directory')
        run_id = bound.group(1) if bound is not None else (_load_manifest(d)[0] or {}).get('run_id')
    for what, ask in (('the key of this run', ks.get_key), ('the chain head of this run', ks.get_head)) if run_id else ():
        try:
            ask(run_id)
        except Refused as e:
            if str(e) == 'KEYSTORE_ITEM_MISSING':
                gone.append(what)
    return [{'not_in_the_key_store': gone, 'how': 'if this is another Mac or another user than the run was begun with: go to that one. Otherwise the keychain was reset, or it is an older one: ' + NOTHING_BACK +
             '. `stop` stops this run for good'}] if gone else []

def no_answer(code):
    """Whether a refusal of the run's own state means that nothing could be read (a locked keychain, a failed read), not that what was read is wrong."""
    word = code.split(':')[0]
    return word.endswith('_UNREADABLE') or (word.startswith('KEYSTORE_') and word != 'KEYSTORE_ITEM_MISSING')

def all_damage(error, d, known):
    """Round 22 (L3): a refusal over ONE damaged file, with every file of the run that is missing or not what the runner wrote, and one way out: the coordinator
    (round 27). A refusal that names no file is returned as it is, but one over an item of the key store names the item (round 23, N8)."""
    if str(error) == 'KEYSTORE_ITEM_MISSING' and not getattr(error, 'more', ()):
        error.more = items_gone(d)
        return error
    if known is None or known.run_id is None or not any(['file' in x for x in getattr(error, 'more', ())]):
        return error
    names = names_in(d)
    bound, seq = DIR_ANCHOR.fullmatch(known.anchor or ''), 0
    with contextlib.suppress(Refused):
        seq = parse_head(known.head)[0]
    bad, unread, m_sha = [], [], None

    def read(n, how):
        try:
            return how()
        except Refused:
            unread.append(n)
    m_sha = read(MANIFEST, lambda: sha_of(d / MANIFEST))
    if MANIFEST not in unread and (m_sha is None or (bound is not None and m_sha != bound.group(2))):
        bad.append(MANIFEST)
    here = {n: read(n, lambda n=n: own_record(d, n, known.key, known.run_id)) for n in names if RECORD_FILE.fullmatch(n)}
    whole = lambda i: (here.get('rec-%04d.json' % i) or {}).get('seq') == i  # noqa: E731
    bad += ['rec-%04d.json' % i for i in range(1, seq + 1) if not whole(i) and 'rec-%04d.json' % i not in unread]
    past = sorted(n for n in here if int(n[4:8]) > seq and n not in unread)
    lines = [x for n in unread for x in not_read(n)] + [{'file': n, 'it_is': 'not what the runner wrote' if n in names else 'missing'} for n in bad]
    if bad:
        lines.append({'how': NOTHING_BACK + '. `stop` stops this run for good'})
    if any([here[n] for n in past]):
        lines.append({'the_key_store': 'it is older than the files: it names record %d as the last one, and here is more, each one this run\'s own, which it does not know yet: %s' % (
            seq, ', '.join(n for n in past if here[n])), 'how': 'a power cut took the '
                      'last write of the keychain, or the keychain is an older one. Every file here is right: keep all of them. ' + NOTHING_BACK[0].upper() + NOTHING_BACK[1:] + '. `stop` stops this run for good'})
    if any([here[n] is None for n in past]):
        lines.append({'not_from_this_run': [n for n in past if here[n] is None], 'how': 'the runner cannot tell what this is. It may be all that is left of a step that was begun. ' + NOTHING_BACK[0].upper() + NOTHING_BACK[1:] + '. `stop` stops this run for good'})
    return refused_with(str(error), lines or error.more)

def state_read(read, name=None):
    """read() of the run's own state; an error of the disk is no answer; name: the file read, named to the operator when its contents are wrong."""
    try:
        return read()
    except OSError as e:
        raise Refused('RUN_STATE_UNREADABLE:' + type(e).__name__) from None
    except Refused as e:
        if name is None or getattr(e, 'more', ()) or no_answer(str(e)) and not str(e).endswith('_UNREADABLE'):
            raise
        raise refused_with(str(e), not_read(name) if no_answer(str(e)) else damaged(name)) from None

def undurable(sighting, latched=False):
    """The suffix of a refusal when neither the marker nor the key-store latch holds the stop."""
    return '' if sighting is None or sighting.durable or latched else ':' + NOTHING_DURABLE

def another_writing(last):
    """Round 23 (N23, rt-splitsecond w4_orphan_write): every record in the directory was read and is this run's own (_load_chain judged each before the head), and the head names another
    writing of the last one: the files are right, the key store is not. (A head behind the files: all_damage says it.) last: the number of the last record."""
    return [{'the_key_store': 'it names another writing of rec-%04d.json than the one in this directory. The file here is right and this run\'s own, and so is every other one: keep all of them '
                              'and put nothing back' % last,
             'what_happened': 'a command was killed while the keychain waited (for its password, say), the same command was given again, and the old write came last',
             'how': 'This run is lost all the same: the runner never corrects the key store. `stop` stops it; contact the coordinator. If the last step '
                    'starts once per project: look on Railway first what it did'}]

# ------------------------------------------------------------------------------------------------ child processes
_DEADLINE = [None]

class key_store_deadline:
    """One total deadline for everything in the body that calls a tool or waits to retry the key store (nesting keeps
    the earlier one)."""
    def __init__(self, seconds):
        self.seconds = seconds
    def __enter__(self):
        self.old = _DEADLINE[0]
        mine = time.monotonic() + self.seconds
        _DEADLINE[0] = mine if self.old is None else min(self.old, mine)
        return self
    def __exit__(self, *exc):
        _DEADLINE[0] = self.old
        return False

def retry_wait(delay):
    """Sleep before a key-store retry; False when there is no time left for one."""
    if _DEADLINE[0] is not None and time.monotonic() + delay >= _DEADLINE[0]:
        return False
    time.sleep(delay)
    return True

def run_tool(args, code, ok=(0,), timeout=30, quiet=False, data=None, env=None):
    """Round 18: the ONE place this runner runs a tool and reads its answer: (exit status, stdout bytes). A tool that
    cannot start or times out, or an exit status that is not one of `ok`, refuses `code`: an exit status is never
    ignored. Input and output are bytes (the caller decodes). quiet: anything on stderr refuses too. The total deadline
    of a halt (key_store_deadline) also ends the call."""
    left = timeout if _DEADLINE[0] is None else min(timeout, _DEADLINE[0] - time.monotonic())
    need(left > 0, code)
    try:
        # Round 22, rule 36: a tool that is given nothing to read gets no terminal either: it cannot stop and ask.
        r = subprocess.run(args, stdin=subprocess.DEVNULL if data is None else None, input=data, capture_output=True, timeout=left, env=env)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise Refused(code) from None
    need(r.returncode in ok and not (quiet and r.stderr.strip()), code)
    return r.returncode, r.stdout

# ------------------------------------------------------------------------------------------------ key store
KEYSTORE_VALUE = re.compile('[0-9A-Za-z:-]{1,200}')

class MacKeychain:
    """Per-sitting HMAC key, chain head and run-directory anchor as generic passwords in the user's default macOS
    keychain, through /usr/bin/security. Item names are scoped to the run id (key, head) or the run directory
    (dir). Values never travel in argv: writes go through `security -i`, which reads the command line from stdin;
    reads print the value to a pipe we hold. Exit status 44 of find-generic-password is "item not found"."""
    SECURITY = '/usr/bin/security'
    ACCOUNT = 'zbm-gate5-sitting'
    NOT_FOUND = 44

    def _service(self, run_id, kind):
        need(type(run_id) is str and freeze_plan.UUID.fullmatch(run_id) is not None, 'KEYSTORE_RUN_ID')
        return 'zbm-gate5-sitting.' + run_id + '.' + kind

    def _dir_service(self, did):
        need(type(did) is str and HEX64.fullmatch(did) is not None, 'KEYSTORE_DIR_ID')
        return 'zbm-gate5-sitting.dir.' + did

    def _write(self, service, value, update):
        need(KEYSTORE_VALUE.fullmatch(value) is not None, 'KEYSTORE_VALUE')
        line = ('add-generic-password ' + ('-U ' if update else '') + '-a ' + self.ACCOUNT + ' -s ' + service
                + ' -w ' + value)
        run_tool([self.SECURITY, '-i'], 'KEYSTORE_WRITE_FAILED', data=(line + '\n').encode('ascii'), quiet=True,
                 env={'PATH': '/usr/bin:/bin'})

    def _read(self, service, missing_ok=False):
        for _ in range(1 if missing_ok else 2):  # round 21 (J6): an item that has to be there is said to be missing only after a second look
            rc, out = run_tool([self.SECURITY, 'find-generic-password', '-a', self.ACCOUNT, '-s', service, '-w'],
                               'KEYSTORE_READ_FAILED', ok=(0, self.NOT_FOUND), env={'PATH': '/usr/bin:/bin'})
            if rc != self.NOT_FOUND:
                break
        if rc == self.NOT_FOUND and missing_ok:
            return None
        need(rc != self.NOT_FOUND, 'KEYSTORE_ITEM_MISSING')
        # Round 18: bytes that are not ASCII never raise here; the value's own grammar then refuses it by name. No item is empty.
        value = out.decode('ascii', 'replace').strip()
        need(value, 'KEYSTORE_READ_FAILED')
        return value

    def create_key(self, run_id):
        key = secrets.token_hex(32)
        self._write(self._service(run_id, 'key'), key, update=False)  # no -U: an existing item refuses
        return bytes.fromhex(key)

    def get_key(self, run_id):
        v = self._read(self._service(run_id, 'key'))
        need(re.fullmatch('[0-9a-f]{64}', v) is not None, 'KEYSTORE_KEY_INVALID')
        return bytes.fromhex(v)

    def set_head(self, run_id, head):
        self._write(self._service(run_id, 'head'), head, update=True)

    def get_head(self, run_id):
        return self._read(self._service(run_id, 'head'))

    def get_dir(self, did):
        return self._read(self._dir_service(did), missing_ok=True)

    def create_dir(self, did, value):
        self._write(self._dir_service(did), value, update=False)  # no -U: a directory is anchored once

    def get_registry(self, rid):
        need(type(rid) is str and HEX64.fullmatch(rid) is not None, 'KEYSTORE_REGISTRY_ID')
        return self._read('zbm-gate5-sitting.registry.' + rid, missing_ok=True)

    def set_registry(self, rid, value):
        need(type(rid) is str and HEX64.fullmatch(rid) is not None, 'KEYSTORE_REGISTRY_ID')
        self._write('zbm-gate5-sitting.registry.' + rid, value, update=True)

    def get_stop(self, run_id):
        return self._read(self._service(run_id, 'stop'), missing_ok=True)

    def get_onetime(self, lid):
        need(type(lid) is str and HEX64.fullmatch(lid) is not None, 'KEYSTORE_ONETIME_ID')
        held = self._read('zbm-gate5-sitting.onetime.' + lid, missing_ok=True)
        need(held is None or freeze_plan.UUID.fullmatch(held) is not None, 'KEYSTORE_READ_FAILED')  # round 21: a cut answer is nobody's id
        return held

    def create_onetime(self, lid, value):
        need(type(lid) is str and HEX64.fullmatch(lid) is not None, 'KEYSTORE_ONETIME_ID')
        self._write('zbm-gate5-sitting.onetime.' + lid, value, update=False)  # no -U: set once, never cleared

    def set_stop(self, run_id):
        self._write(self._service(run_id, 'stop'), 'STOP', update=True)

# Round 22, rule 41 (K12): said before every record but a STOP or FAIL (a halt says nothing first: it writes).
KEYCHAIN_MAY_ASK = ('writing the record: macOS may ask for the keychain password now. There are %d seconds for it. If the command then refuses KEYSTORE_WRITE_FAILED, unlock the keychain '
                    'and give the same command again.')

def keystore():
    if KEYSTORE is not None:
        return KEYSTORE
    if sys.platform == 'darwin' and os.path.exists(MacKeychain.SECURITY):
        return MacKeychain()
    raise Refused('KEYSTORE_UNAVAILABLE')

def mac(key, obj):
    """HMAC-SHA256 over the canonical bytes of obj without its 'hmac' field."""
    return hmac.new(key, canonical({k: v for k, v in obj.items() if k != 'hmac'}), hashlib.sha256).hexdigest()

def mac_ok(key, obj):
    return type(obj.get('hmac')) is str and hmac.compare_digest(obj['hmac'], mac(key, obj))

def head_value(seq, record_sha, status=None):
    """Chain-head anchor: '<seq>:<record sha256>:<status>' (status of the anchored record; INIT for the manifest)."""
    return '%d:%s' % (seq, record_sha) + ('' if status is None else ':' + status)

def parse_head(v):
    m = re.fullmatch('([0-9]{1,6}):([0-9a-f]{64})(?::(INIT|UNKNOWN|PASS|FAIL|STOP))?', v or '')
    need(m is not None, 'CHAIN_HEAD_INVALID')
    return int(m.group(1)), m.group(2), m.group(3)

def dir_anchor_value(m, m_sha):
    """Round 22: with the directory's inode, so that the key store alone says which directory is the run's (its manifest may be what is damaged)."""
    return '%s:%s:%d' % (m['run_id'], m_sha, m['run_dir_ino'])

DIR_ANCHOR = re.compile('([0-9a-f-]{36}):([0-9a-f]{64}):([0-9]{1,20})')

# ------------------------------------------------------------------------------------------------ signals
TRAP = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)

class Interrupted(BaseException):
    """SIGTERM/SIGHUP/SIGINT during a begin or close: becomes FAIL + STOP if a step is begun."""

# Handler-side guard: Python runs signal handlers in the main thread whichever thread the kernel delivered the
# signal to, so the mask alone is not enough if another thread exists. Outside an interruptible window the handler
# only records the signal (_HELD); take_pending and interruptible pick it up at the decision points.
_HELD = []
_WINDOW = [False]

def _on_signal(signum, frame):
    # One signal is enough: later ones are ignored so the FAIL + STOP write cannot itself be interrupted.
    for s in TRAP:
        signal.signal(s, signal.SIG_IGN)
    if not _WINDOW[0]:
        _HELD.append(signum)
        return
    raise Interrupted(signum)

class signals_blocked:
    """TERM/HUP/INT blocked (pthread_sigmask) for the body: a signal that arrives is held pending, never delivered
    in the middle of a record append. Nesting is safe (the previous mask is restored)."""
    def __enter__(self):
        self.old = signal.pthread_sigmask(signal.SIG_BLOCK, TRAP)
        return self
    def __exit__(self, *exc):
        signal.pthread_sigmask(signal.SIG_SETMASK, self.old)
        return False

class interruptible:
    """Inside a blocked begin/close: the only windows where TERM/HUP/INT are delivered (the typed confirmation and
    the writer's run). A signal pending from the blocked part is delivered on entry and raises Interrupted."""
    def __enter__(self):
        _WINDOW[0] = True
        try:
            if _HELD:
                raise Interrupted(_HELD.pop(0))
            signal.pthread_sigmask(signal.SIG_UNBLOCK, TRAP)
        except BaseException:
            _WINDOW[0] = False
            signal.pthread_sigmask(signal.SIG_BLOCK, TRAP)
            raise
        return self
    def __exit__(self, *exc):
        _WINDOW[0] = False
        signal.pthread_sigmask(signal.SIG_BLOCK, TRAP)
        return False

def take_pending():
    """Consume a TERM/HUP/INT held pending by the mask; returns its number or None (never raises)."""
    pending = signal.sigpending() & set(TRAP)
    for s in sorted(pending):
        signal.sigwait({s})
    held, _HELD[:] = list(_HELD), []
    got = sorted(pending) + held
    return got[0] if got else None

class signals_trapped:
    """For a whole begin or close (round 4): TERM/HUP/INT handlers installed (main thread) AND the signals blocked;
    they are delivered only inside `interruptible` windows, or found by take_pending at the decision points. At the
    end a still-pending signal is consumed (the command's transition is complete) and everything is restored."""
    def __enter__(self):
        self.saved, _HELD[:], _WINDOW[0] = {}, [], False
        try:
            for s in TRAP:
                self.saved[s] = signal.signal(s, _on_signal)
        except ValueError:  # not the main thread (embedded use): mask only
            for s, h in self.saved.items():
                signal.signal(s, h)
            self.saved = {}
        self.old = signal.pthread_sigmask(signal.SIG_BLOCK, TRAP)
        return self
    def __exit__(self, *exc):
        take_pending()
        signal.pthread_sigmask(signal.SIG_SETMASK, self.old)
        for s, h in self.saved.items():
            signal.signal(s, h)
        _HELD[:], _WINDOW[0] = [], False
        return False

# ------------------------------------------------------------------------------------------------ manifest and chain
def load_manifest(d):
    return state_read(lambda: _load_manifest(d), MANIFEST)

def key_store_first(d, ks):
    """Round 22 (REDESIGN): what is known of the run at this path before its files are judged. The caller holds the run lock.
      1. Which run is bound here, and to which directory (inode): the directory's anchor. (No anchor: a manifest this run's own key proves, of this very directory.)
      2. Its latch and its head: a latch that is set, or a head of a STOP or FAIL record, is a stop whatever the files look like.
      3. In the run's own directory, what proves a stop or a crash (own_end, unlanded): each file for itself, so that damage in one hides nothing in another.
    A stop is durable before this returns: the markers, if the disk takes them (Sighting.durable), and the key-store latch, if it answers (L1). Another directory at the
    path refuses. Returns anchor, run_id (None: no run is proven here), head, key, latched, seen (the Sighting or None)."""
    return state_read(lambda: _key_store_first(d, ks))

def _key_store_first(d, ks):
    who = owners(d, ks)
    main = who.place or who.own
    known = types.SimpleNamespace(anchor=who.anchor, who=who, run_id=main, head=None, key=None, latched=False, seen=None, latches={})
    seen = []
    prove_bound(d, who)
    names, errors = None, {x: [] for x in who.runs}
    for x in who.runs:  # each for itself: what gives no answer for one hides nothing of the other
        seq, head_sha, key = 0, None, None
        try:
            known.latches[x] = 'SET' if latch_read(d, x, ks, who) else 'NOT_SET'  # read once: `latches` below does not ask again
        except Refused as e:
            errors[x].append(e)
            known.latches[x] = unread(e)
            continue
        try:
            head = ks.get_head(x)
            seq, head_sha, status = parse_head(head)
            if status in ('STOP', 'FAIL'):
                seen.append(stop_sighted(d, 'KEY_STORE_HEAD:' + status, found=('KEY_STORE',), of=x, who=who))
            known.head = head if x == main else known.head
        except Refused as e:  # said below: an item that is gone hides no stop a file of the run proves (L12)
            errors[x].append(e)
        if x != who.own:
            continue
        try:
            key = ks.get_key(x)
            known.key = key if x == main else known.key
        except Refused as e:
            errors[x].append(e)
        names = names_in(d) if names is None else names
        for ended in (lambda x=x, key=key: own_end(d, names, key, x), lambda seq=seq, head_sha=head_sha: seq and unlanded(d, names, seq, head_sha)):
            try:
                if ended():
                    seen.append(stop_sighted(d, 'CHAIN', found=('CHAIN',), of=x, who=who))
            except Refused as e:
                errors[x].append(e)
    known.seen = together(seen)
    with contextlib.suppress(Refused, OSError):  # also a STOP file or a marker alone: with the latch nothing that happens to the files can erase it (L1)
        seen.append(stop_sighted(d, 'STOP_SEEN', who=who))
        known.latches = latches(d, who, ks, together(seen), known.latches)
    known.latched = known.latches.get(main) == 'SET'
    # Round 25 (rt-blackout BLACKOUT-4): a look at the directory that got no answer does not say that another one stands here.
    need(who.place is None or who.place == who.own or not any([x.split(':')[0] == 'RUN_DIR_UNREADABLE' for x in who.unproven]), 'RUN_DIR_UNREADABLE:GIVE_THE_SAME_COMMAND_AGAIN')
    need(who.place is None or who.place == who.own, NOT_THE_RUNS_DIRECTORY)
    for e in ([who.error] if who.error is not None else []) + errors.get(main, []):
        raise e
    return known

def owners(d, ks):
    """Round 23 (N12): the ONE answer to whose stop a stop at this directory is. A file claims nothing by itself (L5, L6): the run of the manifest here is an owner only if that run's
    key proves the manifest and the anchor of its own home names this very directory (its inode); before that anchor is written, path and inode of the proven manifest."""
    place = anchor = error = None
    unproven = []
    try:
        anchor = ks.get_dir(dir_id(d))
        bound = DIR_ANCHOR.fullmatch(anchor or '')
        need(anchor is None or bound is not None, 'RUN_DIR_ANCHOR_INVALID')
    except Refused as e:
        error, bound = e, None
        unproven.append(str(e))
    try:
        ino = os.stat(held(d)).st_ino
    except FileNotFoundError:
        ino = None
    except OSError as e:
        ino = None
        unproven.append('RUN_DIR_UNREADABLE:' + type(e).__name__)
    if bound is not None:
        place = bound.group(1)
        if ino is not None and int(bound.group(3)) == ino:
            return Owners(place, place, (), None, anchor)
    if ino is None:
        return Owners(place, None, unproven, None, anchor, error)
    own, copy_of, why, at_home = own_run(d, ks)
    return Owners(place, own, () if own is not None and (error is None or at_home) else unproven + why, copy_of, anchor, error)

def own_run(d, ks):
    """(the run whose very directory this is, or None; the run it is a copy of, or None; why nothing is proven; whether this is that run's own place)."""
    try:
        m, _ = _load_manifest(d)
        if m is None:
            return None, None, ['MANIFEST_MISSING'] if any([RECORD_FILE.fullmatch(n) for n in names_in(d)]) else [], False
        need(mac_ok(ks.get_key(m['run_id']), m), 'MANIFEST_HMAC_INVALID')
        home = DIR_ANCHOR.fullmatch(ks.get_dir(path_key(m['run_dir'])) or '')
    except Refused as e:
        return None, None, [str(e)], False
    if home is not None and (home.group(1), int(home.group(3))) == (m['run_id'], os.stat(held(d)).st_ino):
        return m['run_id'], None, [], path_key(m['run_dir']) == dir_id(d)
    try:
        bound_here(d, m)
    except Refused:
        return None, m['run_id'], [], False
    return m['run_id'], None, [], True

def unread(e):
    return 'UNREADABLE:' + credential_plan.shortened(safe_text(e if isinstance(e, Refused) else type(e).__name__), 80)

def latches(d, who, ks, sighting, known=()):
    """The key-store latch of every owner: 'SET', 'NOT_SET', or 'UNREADABLE:<why>'. The ONE place where a stop that was seen or typed gets its latches (halt: latch_stop)."""
    out = dict(known)
    for x in who.runs:
        try:
            if x not in out:
                out[x] = 'SET' if latch_read(d, x, ks, who) else 'NOT_SET'
            if out[x] == 'NOT_SET' and sighting is not None and x in sighting.held:
                ks.set_stop(x)
                out[x] = 'SET'
        except (Refused, OSError) as e:
            out[x] = unread(e)
    return out

def whole_file(p):
    """The bytes of a small file of the run, or None where it is proven that no ordinary file of the runner's is there (nothing, a link, a folder, a larger one). Round 26 (rt-blackout BLACKOUT-1):
    a disk that gives no answer is neither: it refuses, so that `not read` is never taken for `not ours` or `not there`, and nothing is judged or removed by it."""
    try:
        return bounded_read(p, RECORD_LIMIT, 'RUN_FILE')
    except Refused as e:
        if str(e) != 'RUN_FILE_UNREADABLE' or no_file_there(p):
            return None
        raise refused_with('RUN_STATE_UNREADABLE:FILE', not_read(Path(p).name)) from None

def no_file_there(p):
    """Whether a file that could not be opened is proven to be none of the runner's: nothing stands there, or something that is no ordinary file."""
    name, where = inside(p)
    try:
        return not stat.S_ISREG(os.lstat(name, **where).st_mode)
    except FileNotFoundError:
        return True
    except OSError:
        return False

def own_record(d, name, key, run_id):
    """The record in this file if this run's key proves it, else None: a file of another run, an empty one. One that cannot be read refuses (whole_file)."""
    data = whole_file(d / name)
    with contextlib.suppress(Refused, RecursionError):
        r = strict_json(data or b'', 'RECORD')[1]
        if key is not None and r.get('run_id') == run_id and mac_ok(key, r):
            return r
    return None

def own_end(d, names, key, run_id):
    """Whether a STOP or FAIL record of this run is here, whatever its number: only a halt writes one (L7, L10). One that cannot be read hides nothing of the others; if none of them says it, that is no answer."""
    unread = None
    for n in sorted(names):
        try:
            if RECORD_FILE.fullmatch(n) and (own_record(d, n, key, run_id) or {}).get('status') in ('STOP', 'FAIL'):
                return True
        except Refused as e:
            unread = e
    if unread is not None:
        raise unread
    return False

def unlanded(d, names, seq, head_sha):
    """R22-Q1: the bytes of the head's record that a crash (or an error) between the head and the link left behind: [their names]."""
    if 'rec-%04d.json' % seq in names:
        return []
    return [n for n in names if PREPARED.fullmatch(n) and sha_of(d / n) == head_sha]

def sha_of(p):
    """The sha256 of a small file of the run, or None if none is there. One that cannot be read refuses (whole_file)."""
    data = whole_file(p)
    return None if data is None else sha(data)

def strange(d, names, m_sha):
    """The temporary files here that are neither the manifest's own bytes (an init that was killed after its link) nor the writer's."""
    return [n for n in names if STRAY_TMP.fullmatch(n) and not WRITER_TMP.fullmatch(n) and sha_of(d / n) != m_sha]

def _load_manifest(d):
    f = d / MANIFEST
    if not exists(f):
        return None, None
    data = bounded_read(f, RECORD_LIMIT, 'MANIFEST')
    _, m = strict_json(data, 'MANIFEST')
    need(set(m) == MANIFEST_KEYS and m['schema'] == MANIFEST_SCHEMA and type(m['run_id']) is str
         and freeze_plan.UUID.fullmatch(m['run_id']) is not None
         and type(m['code']) is dict and type(m['target']) is dict and m['kind'] in KINDS, 'MANIFEST_SCHEMA')
    b = m['sitting1']
    need((m['kind'] == 'sitting' and b is None)
         or (m['kind'] == 'admission' and type(b) is dict and set(b) == SITTING1_KEYS
             and all(type(b[k]) is str for k in ('run_dir', 'run_id', 'dir_id', 'head_sha256'))
             and is_int(b['head_seq'])), 'MANIFEST_SCHEMA')
    return m, sha(data)

def bound_here(d, m):
    """The run directory is the one that was initialised: path and inode (asked by status too). Round 20 (rt-labyrinth device): the
    device number is not asked for: a restart or another disk may change it; the anchor and the chain head in the key store
    bind the contents."""
    need(path_key(m['run_dir']) == dir_id(d) and m['run_dir_ino'] == os.stat(held(d)).st_ino, NOT_THE_RUNS_DIRECTORY)  # round 22: in any letter case, as the key store

NOT_THE_RUNS_DIRECTORY = 'RUN_DIR_NOT_BOUND_TO_MANIFEST:THIS_IS_NOT_THE_RUNS_OWN_DIRECTORY_CALL_THE_COORDINATOR'

def verify_binding(d, m, plan_sha, frozen, code):
    """Every begin and close: same directory, same plan bytes, same code, same inputs, same target. Called only
    after the manifest HMAC verified (round 4), and the refusal names only files from our own code list."""
    bound_here(d, m)
    need(m['plan_sha256'] == plan_sha, 'PLAN_NOT_BOUND_TO_RUN')
    need(m['kind'] == frozen.get('kind'), 'PLAN_KIND_NOT_RUN_KIND')
    # Independent value: the executing runner's own hash against the manifest's pinned one.
    need(m['code'].get('sitting_runner.py') == SELF_SHA256, 'CODE_DRIFT:sitting_runner.py')
    drift = sorted(n for n in code if m['code'].get(n) != code[n])
    need(not drift and set(m['code']) == set(code),
         'CODE_DRIFT:' + (','.join(drift) if drift else 'MANIFEST_FILE_SET'))
    check_inputs(frozen, code)
    need(plan_target(frozen) == m['target'], 'PLAN_TARGET_NOT_BOUND_TO_RUN')

def create_manifest(d, plan_sha, frozen, code, sitting1=None):
    """Order (round 4; round 20: the head before the directory's anchor): key, manifest bytes to a temp file (fsync), the head, both
    under a run id nothing else knows, so a failure up to here leaves nothing and init is simply given again; then the
    run-directory anchor (create-only), the commit point; then the link of the manifest. A crash or a full disk between those two
    leaves an anchored directory without a manifest, which refuses for good: a new run directory (nothing was begun in this one)."""
    stop_seen_unbound(d)  # round 17: a STOP that landed since open_run (e.g. during the typed confirmation)
    own, foreign = entries(d)
    if foreign:
        raise refused_with('RUN_DIR_UNEXPECTED_ENTRY', what_else_is_here(d))
    need(not own, 'RUN_DIR_NOT_EMPTY')
    try:  # round 25 (rt-puppeteer PUP-3): what this command writes, every later one has to read
        strict_json(canonical({'run_dir': str(d)}), 'MANIFEST')
    except (Refused, ValueError):
        raise refused_with('RUN_DIR_NAME_CANNOT_BE_READ_AGAIN', [{'run_directory': credential_plan.outside(d), 'how': 'the name of this directory holds a character that nobody sees, or one that no file of the '
                                                                  'run may hold (it is often pasted from a page or a mail). Make a new directory, type its name by hand, with plain '
                                                                  'letters, and give the command with it'}]) from None
    kind = frozen.get('kind')
    need(kind in KINDS and (sitting1 is None) == (kind == 'sitting'), 'ADMISSION_RUN_INIT_REQUIRED'
         if kind == 'admission' else 'RUN_KIND')
    ks = keystore()
    onetime_not_lost(ks, plan_target(frozen), registry_is_sound(ks)[0])
    did = dir_id(d)
    need(ks.get_dir(did) is None, 'RUN_DIR_ANCHORED')
    need(DIR_FD_WORKS, 'THIS_PYTHON_CANNOT_WORK_INSIDE_AN_OPEN_DIRECTORY')
    st = os.stat(held(d))
    m = {'schema': MANIFEST_SCHEMA, 'run_id': str(uuid.uuid4()),
         'created_at': dt.datetime.now(dt.timezone.utc).isoformat(), 'run_dir': str(d), 'run_dir_dev': st.st_dev,
         'run_dir_ino': st.st_ino, 'plan_sha256': plan_sha, 'code': code, 'target': plan_target(frozen),
         'kind': kind, 'sitting1': sitting1}
    with signals_blocked():
        key = ks.create_key(m['run_id'])
        m['hmac'] = mac(key, m)
        data = canonical(m)
        tmp = _tmp_with(d, data)  # written and fsynced before any anchor: a full disk here anchors nothing
        try:
            still_here(d)
            ks.set_head(m['run_id'], head_value(0, sha(data), 'INIT'))
            try:
                ks.create_dir(did, dir_anchor_value(m, sha(data)))
            except Refused:
                if ks.get_dir(did) != dir_anchor_value(m, sha(data)):  # refused or timed out, and it did not land
                    raise
            try:
                link(tmp, d / MANIFEST)
                fsync_dir(d)
            except FileExistsError:
                raise Refused('RUN_ALREADY_INITIALISED') from None
            except OSError as e:
                if not same_file(tmp, d / MANIFEST):
                    raise Refused('INIT_HALF_DONE_USE_A_NEW_RUN_DIRECTORY:' + type(e).__name__) from None
        finally:
            _drop(tmp)
    return m, sha(data)

COMMITTED, UNANCHORED_RECORD, INTENT_WITHOUT_RECORD = 'COMMITTED', 'UNANCHORED_RECORD', 'INTENT_WITHOUT_RECORD'

def read_record(data, m, key, seq, prev, state, stopped, used):
    """Round 18b: the ONE check of a record's bytes: load_chain applies it to every record it reads and Run._write to the
    exact bytes it is about to write, before anything is anchored or written, so a record that could not be read back is
    never written. seq, prev, state (step -> status), stopped and used (evidence identities) describe the chain before it.
    Returns the record."""
    need(len(data) <= RECORD_LIMIT, 'RECORD_TOO_LARGE')
    _, r = strict_json(data, 'RECORD')
    need(set(r) == RECORD_KEYS and r['schema'] == RECORD_SCHEMA and is_int(r['seq']) and r['seq'] == seq,
         'RECORD_SCHEMA')
    need(mac_ok(key, r), 'RECORD_HMAC_INVALID')
    need(r['run_id'] == m['run_id'] and r['plan_sha256'] == m['plan_sha256']
         and r['code_sha256'] == sha(canonical(m['code'])), 'RECORD_NOT_BOUND_TO_RUN')
    need(r['prev_record_sha256'] == prev, 'CHAIN_BROKEN')
    need(type(r['step']) is str and r['step'] in KIND_STEPS[m['kind']] and r['status'] in RECORD_STATUSES,
         'RECORD_SCHEMA')
    before = state.get(r['step'])
    if r['status'] == 'STOP':
        need(not stopped and r['evidence_sha256'] is None, 'RECORD_TRANSITION')
    else:
        # Round 6b: a PASS can be revoked by FAIL after the STOP record (STOP during its record, failed claim).
        need((before is None and r['status'] == 'UNKNOWN') or (before == 'UNKNOWN' and r['status'] != 'UNKNOWN')
             or (before == 'PASS' and r['status'] == 'FAIL' and stopped), 'RECORD_TRANSITION')
        # FAIL only after the STOP record; nothing but FAIL after it.
        need((r['status'] == 'FAIL') == stopped, 'RECORD_TRANSITION')
    seen = set(used)
    for ev in record_identities(r):
        need(type(ev) is str and HEX64.fullmatch(ev) is not None and ev not in seen, 'EVIDENCE_REUSED_IN_CHAIN')
        seen.add(ev)
    return r

def load_chain(d, m, m_sha, key=None, head=None, ks=None):
    """_load_chain; round 19: a chain that says "stopped", in whatever way, is durable before the answer leaves."""
    chain = state_read(lambda: _load_chain(d, m, m_sha, key, head, ks))
    if chain.stopped:
        stop_sighted(d, 'CHAIN:' + ('STOP_RECORDED' if chain.tail == COMMITTED else chain.tail), found=('CHAIN',))
    return chain

def _load_chain(d, m, m_sha, key=None, head=None, ks=None):
    """Verify the whole record chain: contiguous, linked by sha256, every record (and the manifest) HMAC'd with this
    run's key, bound to this run and plan, legal transitions (UNKNOWN once, then exactly one PASS or FAIL; a STOP
    record ends the run: afterwards only FAIL records), evidence never reused, and the run directory anchored to
    this run in the key store. Round 21/22: first of all, whether this IS the run's directory (path and inode): another directory
    says nothing about the run, whatever it holds (RUN_DIR_NOT_BOUND_TO_MANIFEST). Contents that are wrong only refuse (round 22).

    Chain end (round 4, intent-then-commit): the key store's head names the last record (COMMITTED). Two crash
    shapes are binding: the head names a record that is not on disk and the bytes it announced were left behind (INTENT_WITHOUT_RECORD, round 22: unlanded; without
    them a file is missing: RECORD_MISSING), or the last record on disk is one past the head
    (UNANCHORED_RECORD, only for a STOP or FAIL record: every other one is announced first; round 9: also a STOP record at the SAME seq as an
    anchored UNKNOWN/PASS intent that never landed, which it supersedes). Both load as STOPPED: only STOP and FAIL
    records can follow. Anything else refuses CHAIN_HEAD_MISMATCH."""
    if m is not None:
        bound_here(d, m)  # nothing is judged until the run's own directory is back
    names, foreign = entries(d)
    recs = sorted(n for n in names if RECORD_FILE.fullmatch(n))
    ks = ks or keystore()
    anchor = ks.get_dir(dir_id(d))
    if m is None:
        if anchor is not None:
            # The anchor names the run. Its head still at INIT: an init that stopped half way, or a run with nothing begun.
            head = ks.get_head(anchor.split(':')[0])
            need(recs or not head.endswith(':INIT'), 'INIT_HALF_DONE_USE_A_NEW_RUN_DIRECTORY')
            need(anchor.split(':')[-1] == str(os.stat(held(d)).st_ino), NOT_THE_RUNS_DIRECTORY)
            raise refused_with('MANIFEST_MISSING', damaged(MANIFEST))
        need(not recs and MANIFEST not in names, 'RUN_DIR_NOT_EMPTY')
        if foreign:
            raise refused_with('RUN_DIR_UNEXPECTED_ENTRY', what_else_is_here(d))
        return Chain([], ZERO, False, COMMITTED)
    need(anchor is not None, 'KEYSTORE_ITEM_MISSING')  # of this very directory (bound_here): round 22 (K10), like the run's other two items
    if key is None:
        key = ks.get_key(m['run_id'])
    if head is None:
        head = ks.get_head(m['run_id'])
    state_read(lambda: need(mac_ok(key, m), 'MANIFEST_HMAC_INVALID'), MANIFEST)
    state_read(lambda: need(anchor == dir_anchor_value(m, m_sha), 'RUN_DIR_ANCHOR_MISMATCH'), MANIFEST)
    h_seq, h_sha, h_status = parse_head(head)
    chain, prev, used, state, stopped, shas = [], m_sha, set(), {}, False, [m_sha]
    for i, n in enumerate(recs, 1):
        state_read(lambda i=i, n=n: need(n == 'rec-%04d.json' % i, 'CHAIN_GAP'), 'rec-%04d.json' % i)
        data = state_read(lambda n=n: bounded_read(d / n, RECORD_LIMIT, 'RECORD'), n)
        r = state_read(lambda i=i, data=data, prev=prev, stopped=stopped: read_record(data, m, key, i, prev, state, stopped, used), n)
        if r['status'] == 'STOP':
            stopped = True
        else:
            state[r['step']] = r['status']
        used.update(record_identities(r))
        chain.append(r)
        prev = sha(data)
        shas.append(prev)
    last = len(chain)
    status_at = lambda i: chain[i - 1]['status'] if i else 'INIT'
    if h_seq == last and h_sha == prev and h_status in (None, status_at(last)):
        tail = COMMITTED
    elif (last >= 1 and h_seq == last - 1 and h_sha == shas[h_seq] and h_status in (None, status_at(h_seq))
          and chain[-1]['status'] in ('STOP', 'FAIL')):
        tail = UNANCHORED_RECORD
    elif h_seq == last + 1 and unlanded(d, names_in(d), h_seq, h_sha):
        tail = INTENT_WITHOUT_RECORD
    elif h_seq > last:
        raise refused_with('RECORD_MISSING', damaged('rec-%04d.json' % (last + 1)))
    elif (last >= 1 and h_seq == last and h_sha != prev and h_status in (None, 'UNKNOWN', 'PASS')
          and chain[-1]['status'] == 'STOP'):
        # Round 9 (rt-blackout partial-write-left:1281): a live record's intent was anchored at seq `last`, its link
        # failed and the key store went down with it; halt then wrote its STOP record, unanchored, at the SAME seq.
        # The STOP supersedes the intent that never landed (it is chained to the record before it, HMAC'd): the run
        # loads as stopped, and `stop` anchors the STOP record and writes the FAILs.
        tail = UNANCHORED_RECORD
    else:
        raise refused_with('CHAIN_HEAD_MISMATCH', another_writing(last) if h_seq == last > 0 else damaged('rec-%04d.json' % max(h_seq, 1)))
    out = Chain(chain, prev, stopped, tail)
    if (foreign or strange(d, names, m_sha)) and not out.stopped:
        raise refused_with('RUN_DIR_UNEXPECTED_ENTRY', what_else_is_here(d, strange(d, names, m_sha)))  # round 20: last, so that a foreign file hides no stop
    return out

class Chain(list):
    """Verified records plus the chain-end state. stop_recorded: a chained STOP record exists. tail: COMMITTED,
    UNANCHORED_RECORD or INTENT_WITHOUT_RECORD (both: the run is stopped). pending: an intent
    anchored by this process whose record has not landed yet."""
    def __init__(self, records, head_sha, stop_recorded, tail=COMMITTED):
        super().__init__(records)
        if tail is False:
            tail = COMMITTED
        self.head_sha, self.stop_recorded, self.tail, self.pending = head_sha, stop_recorded, tail, None
    @property
    def stopped(self):
        return self.stop_recorded or self.tail != COMMITTED or self.pending is not None
    @stopped.setter
    def stopped(self, value):
        self.stop_recorded = bool(value)

def chain_state(chain):
    out = {}
    for r in chain:
        if r['status'] != 'STOP':
            out[r['step']] = r['status']
    return out

def chain_facts(chain, name):
    for r in chain:
        if r['step'] == name and r['status'] == 'PASS':
            return r['facts']
    return None

def chain_record(chain, name, status):
    for r in chain:
        if r['step'] == name and r['status'] == status:
            return r
    return None

class Run:
    """A verified view of a bound run directory (taken under the lock)."""
    def __init__(self, d, m, m_sha, chain, key=None, ks=None):
        if not isinstance(chain, Chain):
            chain = Chain(chain, sha(canonical(chain[-1])) if chain else m_sha, False, COMMITTED)
        self.d, self.m, self.m_sha, self.chain = d, m, m_sha, chain
        self.ks = ks or (keystore() if m is not None else None)
        self.key = key if key is not None or m is None else self.ks.get_key(m['run_id'])
        self.latched = False  # round 6: the key-store STOP latch (read by open_run, set by halt)
        self.later = []  # round 19: what this command says on success, printed by its frame after the last look
        self.announced = False  # round 22: the head may name a record that has not landed: its prepared bytes are the proof of it, and stay
        self.landed = None  # round 20: the status of the last record this command committed
        self.accepted = False  # round 26 (rt-blackout BLACKOUT-3): the phrase of `stop` was typed: from here on nobody may be told that this command stopped nothing
        self.wrote = []  # round 26 (rt-inquisitor INQ-2): what this command wrote beside records, one text for each; said when no record came of it (Command.what_it_did)
        self.reserved = None  # round 27: the one-time step whose latch this command took
        self.writer_released = False  # round 20: from GO until the writer ended well
        self.passed = None  # round 19: the step this command closed PASS; not announced yet, so a stop seen at the end revokes it
        self.halted = False  # round 17: this command already halted or refused on a stop (Command's exit adds nothing)
    @property
    def stopped(self):
        return self.chain.stopped or self.latched or self.sighted('STOP_SIGHTED') is not None
    def sighted(self, where, **more):
        """stop_sighted for this run: loaded, so this is its own directory at its own place (bound_here, the manifest's HMAC)."""
        return stop_sighted(self.d, where, who=self.own_place(), **more)
    def own_place(self):
        return None if self.m is None else Owners(self.m['run_id'], self.m['run_id'])
    def ask_the_latch(self):
        """Round 26 (rt-splitsecond R25-S1): the key-store latch, asked again: a `stop` beside this command may have found no room on the disk, and then only the key store holds it. Set: the next
        stop_seen stops this command. No answer refuses."""
        if self.m is not None and not self.latched:
            self.latched = latch_read(self.d, self.m['run_id'], self.ks, self.own_place())
        return self.latched
    def head_code(self):
        return (self.chain.head_sha if self.m is not None else ZERO)[:8]
    def status(self, name):
        return chain_state(self.chain).get(name)
    def append(self, name, status, evidence_sha=None, note=None, facts=None):
        """Intent-then-commit (round 4), with TERM/HUP/INT blocked throughout: compute the record, anchor the key
        store's head to it FIRST (seq, sha256, status), then link the record file (O_EXCL tmp, fsync, link,
        directory fsync), then update the in-memory chain. A crash or failure after the anchor leaves an anchored
        intent without its record, which loads as stopped (never as a lag to repair). STOP is re-checked under the
        lock before the anchor and again just before the link; a plain STOP file that appears while a non-FAIL
        record is written is chained as a STOP record right after it."""
        with signals_blocked():
            r = self._append(name, status, evidence_sha, note, facts)
            try:
                sighted = status not in ('FAIL', 'STOP') and look_patiently(lambda: self.sighted('STOP_FILE_DURING_RECORD') is not None or self.ask_the_latch())
            except Refused:
                sighted = False  # round 20: no answer: the record stands; every caller looks again (the writer's GO, the frame's last look)
            if status not in ('FAIL', 'STOP') and not sighted:
                try:  # round 27: the sitting 1 of an admission run too
                    sitting1_goes_on(self, name, 'STOP_FILE_DURING_RECORD', (name,) if status == 'PASS' else ())
                except Refused:
                    if self.halted:
                        raise  # stopped; no answer: as above
            if sighted:
                # Round 6: a STOP that arrived while this record was written ends the command non-zero (never
                # 'perform actions' or PASS); the halt (latch, STOP record, FAIL of a begun step) goes through halt.
                halt(self, name, 'STOP_SEEN', 'STOP_FILE_DURING_RECORD', revoke=status == 'PASS')
                raise Refused('RUN_STOPPED_DURING_RECORD')
            return r
    def _append(self, name, status, evidence_sha, note, facts):
        live = status not in ('FAIL', 'STOP')
        if live:
            self.ask_the_latch()
            stop_seen(self, name, 'STOP_SEEN_AT_RECORD')  # round 17: e.g. a STOP that landed during a confirmation
            clock_goes_on(self, dt.datetime.now(dt.timezone.utc))
        if live and self.m['kind'] == 'admission':
            # Round 11 (rt-revenant/rt-blackout/rt-splitsecond high): every PASS/UNKNOWN record of an admission run
            # re-verifies its sitting-1 run AFTER every typed confirmation, and sitting 1's shared run lock is held
            # from this check through the record link (a `stop` of sitting 1 cannot take its lock meanwhile: it waits up
            # to WRITER_LOCK_WAIT_SECONDS, then refuses RUN_LOCKED and is run again). A stopped, changed,
            # unreadable or locked sitting 1 refuses here, before anything is anchored. FAIL/STOP never check it.
            with sitting1_bound(self, name):
                return self._write(name, status, evidence_sha, note, facts, live)
        return self._write(name, status, evidence_sha, note, facts, live)
    def _write(self, name, status, evidence_sha, note, facts, live):
        seq = len(self.chain) + 1
        r = {'schema': RECORD_SCHEMA, 'run_id': self.m['run_id'], 'plan_sha256': self.m['plan_sha256'],
             'code_sha256': sha(canonical(self.m['code'])), 'seq': seq, 'step': name,
             'status': status, 'evidence_sha256': evidence_sha, 'note': note, 'facts': facts,
             'at': dt.datetime.now(dt.timezone.utc).isoformat(), 'prev_record_sha256': self.chain.head_sha}
        r['hmac'] = mac(self.key, r)
        data = canonical(r)
        # Round 20: ONE order. Everything that can fail comes before the anchor, the commit point: the registry's lock, the evidence
        # unused, the record's own check, its bytes on disk, and the claims: the record's own evidence AND every export nested in it
        # (record_identities) belong to this run and step BEFORE a record says so. So no other run or step can use the evidence of
        # a committed record in any order, and nothing is left to do after the commit. A transition that then does not happen burns
        # nothing for its own step: a claim of this run and step is free for exactly that step (evidence_unused).
        identities, starts = record_identities(r), name in ONE_TIME_STEPS and status == 'UNKNOWN'
        with RegistryLock() if identities or starts else contextlib.nullcontext():
            claims = evidence_unused(self, identities, name, holding=True) if identities else ()
            # Round 18b: the loader's own check of these very bytes, before anything is anchored or written.
            used = {i for x in self.chain for i in record_identities(x)}
            read_record(data, self.m, self.key, seq, self.chain.head_sha, chain_state(self.chain), self.chain.stop_recorded, used)
            tmp = _tmp_with(self.d, data, '.new-')
            self.announced = starts  # from the claim on, too (onetime_not_lost)
            try:
                fsync_dir(self.d)  # round 22 (R22-Q1): its name too, before the head can name it: a power cut in between still reads as a crash
                new = [i for i in identities if i not in claims]
                for identity in [*new, *([sha(data)] if starts else [])]:  # round 23 (N16), round 25 (REV-1): every try of a one-time step claims its own bytes, also when its files are new
                    self.wrote.append('the files you gave are marked, or may be, as used by this step of this run: give the same ones again here, and to no other step')
                    claim_held(identity, self.m['run_id'], name, self.ks)
                self._commit(tmp, r, seq, sha(data), live)
            finally:
                if not self.announced and not (starts and self.status(name) is None):  # round 26 (R25-S2): a halt in between writes its own record, and these bytes still account for the claims
                    _drop(tmp)
            if starts:
                self._begun_for_good(name)
            self._sync_record()
        if status in ('STOP', 'FAIL'):  # it takes the place of what never landed; but the bytes of a one-time begin that was cut off stay: they account for its claims (round 26, rt-splitsecond R25-S2)
            drop_superfluous(self)
        return r

    def _begun_for_good(self, name):
        """Round 22 (L18): before GO, and before the sync that follows: no prepared bytes are left that would later say this one-time step was cut off before its record. While
        they cannot be removed there is no GO."""
        for delay in (*self.SYNC_RETRY_SECONDS, None):
            with contextlib.suppress(OSError, Refused):  # one failed look is no answer
                drop_superfluous(self)
                if name not in cut_off(self.d, self.key, self.m['run_id']):
                    return
            need(delay is not None and retry_wait(delay), 'PREPARED_BYTES_LEFT_NO_GO')

    SYNC_RETRY_SECONDS = (0.5, 1.0, 2.0)

    def _sync_record(self):
        """The directory sync after a record's link. Round 21 (rt-blackout p1_dirsync): the record is committed by now, and at secret-provision an
        error here withholds GO for good, so one failed sync is tried again. If it still fails, the error goes on as before: a
        refusal that says that the record stands (at secret-provision: on the lost-run list)."""
        for delay in (*self.SYNC_RETRY_SECONDS, None):
            try:
                return fsync_dir(self.d)
            except OSError:
                if delay is None or not retry_wait(delay):
                    raise

    def _commit(self, tmp, r, seq, rsha, live):
        """The anchor, then the link of the record's bytes (tmp)."""
        name, status, f = r['step'], r['status'], self.d / ('rec-%04d.json' % seq)
        if live:
            still_here(self.d)  # round 22 (K29); a STOP or FAIL is written whatever stands at the path now
            if _WRITER[0] is not None:
                self._head_as_it_is()
                writer_lives()
            if status == 'UNKNOWN':
                # Round 29 (rt-splitsecond R28-SPLIT-1): behind the last wait and before the head, for every step. last_look asked before the latch and the claims, each of which can wait for a password of the keychain.
                need(take_pending() is None, 'INTERRUPTED_NOTHING_BEGUN')
        self.announced = True  # until it lands
        try:
            self._anchor(seq, rsha, status)  # intent first
        except Refused:
            if live:
                raise  # nothing anchored, nothing written: the transition did not happen
            # A STOP/FAIL whose anchor cannot be written even after retries: the record is still written, unanchored
            # (it loads as stopped), next to the plain STOP file; the refusal says the halt is not key-store backed.
            need(not exists(f), 'RECORD_EXISTS')
            link(tmp, f)
            self.announced = False  # a STOP or FAIL here is its own proof (own_end)
            fsync_dir(self.d)
            raise Refused('STOP_NOT_ANCHORED:' + name) from None
        self.chain.pending = (seq, status)
        if live:
            # Round 5: a signal that arrived up to and during the anchor is acted on now, before the record exists:
            # the anchored intent is replaced by STOP (and FAIL) by the caller's guarded region.
            # Round 29: a begin that has no record yet takes its intent back instead (_take_back): nothing outside was done for it.
            sig = take_pending()
            if sig is not None and status == 'UNKNOWN' and self._take_back():
                raise Refused('INTERRUPTED_NOTHING_BEGUN')
            if sig is not None:
                raise Interrupted(sig)
            try:
                sighted = self.sighted('STOP_FILE_BEFORE_COMMIT') is not None
            except Refused:
                sighted = False  # no answer: looked at again after the record (append)
            if sighted:
                # STOP appeared after the anchor: the intent is replaced by a chained STOP record (through halt).
                self.chain.pending = None
                halt(self, name, 'STOP_SEEN', 'STOP_FILE_BEFORE_COMMIT')
                raise Refused('RUN_STOPPED')
        link_error = None
        try:
            link(tmp, f)
        except FileExistsError:
            raise Refused('RECORD_EXISTS') from None
        except OSError as e:
            # Round 17 (rt-blackout partial-write-left:1454): an error reported although the record DID appear (a
            # network file system). The complete, fsynced record is on disk under its name (same inode as tmp),
            # so it is part of the chain: in memory too, so that the halt below follows it and `stop` can finish.
            if not same_file(tmp, f):
                if status == 'UNKNOWN' and not exists(f):
                    self._take_back()  # round 29: a full disk here is the same loss as a signal; taken back, the refusal is a plain one and the same begin goes on
                raise
            link_error = type(e).__name__
        self.announced = False
        self.chain.append(r)
        self.chain.head_sha, self.chain.pending, self.chain.tail = rsha, None, COMMITTED
        self.landed = status
        if status == 'STOP':
            self.chain.stop_recorded = True
        if link_error is not None and live:
            halt(self, name, 'RECORD_UNCERTAIN', 'RECORD_LINK_ERROR:' + link_error, revoke=status == 'PASS')
            raise Refused('RECORD_LINK_ERROR_RUN_STOPPED:' + link_error)

    def _may_ask(self):
        if isinstance(self.ks, MacKeychain):
            with contextlib.suppress(OSError, ValueError):  # a record is written without a terminal to say it to
                print(KEYCHAIN_MAY_ASK % self.HEAD_WRITE_SECONDS, file=sys.stderr, flush=True)

    def _take_back(self):
        """Round 29: the head of a begin whose record was never linked goes back to the record before it, and is read back. Whether that is so: then the run is what it was when the command began. Its claims stay, and so do the
        prepared bytes of a one-time step (they account for its claims): exactly as where the head itself was refused. No sure answer: the intent stands, and the run ends as before."""
        before = head_value(len(self.chain), self.chain.head_sha, self.chain[-1]['status'] if self.chain else 'INIT')
        try:
            with key_store_deadline(self.HEAD_SECONDS):
                with contextlib.suppress(Refused):  # refused, and it can have landed all the same
                    self.ks.set_head(self.m['run_id'], before)
                if not self._landed(before):  # round 30 (rt-splitsecond R29-SPLIT-1): one look without an answer is no answer
                    return False
        except Refused:
            return False
        self.chain.pending, self.announced = None, False
        return True

    def _head_as_it_is(self):
        """Round 23 (N17): the head is written with the value it has: whatever the keychain asks for that write it asks now, before the last look at the writer. If it
        fails, or its end is not known, the head is what it was (there is no other value it could take), and nothing is begun."""
        self._may_ask()
        with key_store_deadline(self.HEAD_WRITE_SECONDS):
            self.ks.set_head(self.m['run_id'], head_value(len(self.chain), self.chain.head_sha, self.chain[-1]['status']))

    ANCHOR_RETRY_SECONDS = (0.2, 0.5, 1.0, 2.0, 4.0)

    def _anchor(self, seq, rsha, status):
        """Write the head intent. A STOP or FAIL anchor is retried (within halt's HALT_DEADLINE_SECONDS: a locked keychain
        can be unlocked at its prompt) because only an anchored halt survives deletion of the run directory's files."""
        live = status not in ('FAIL', 'STOP')
        if live and _DEADLINE[0] is None:
            # Round 21 (rt-siphon landed): one total for the write and its read-backs, whatever the key store does; a STOP has halt's own.
            self._may_ask()
            with key_store_deadline(self.HEAD_SECONDS):
                return self._anchor(seq, rsha, status)
        for delay in (*(() if live else self.ANCHOR_RETRY_SECONDS), None):
            try:
                with key_store_deadline(self.HEAD_WRITE_SECONDS) if live else contextlib.nullcontext():
                    self.ks.set_head(self.m['run_id'], head_value(seq, rsha, status))
                return
            except Refused:
                # Round 20: a write that was refused or timed out may have landed: the head is read back.
                if self._landed(head_value(seq, rsha, status)):
                    return
                if delay is None or not retry_wait(delay):
                    raise

    HEAD_SECONDS, HEAD_WRITE_SECONDS = 30.0, 20.0  # in all, and of them at most for the write itself

    LOOK_AGAIN_SECONDS = (0.5, 1.0, 2.0)

    def _landed(self, head):
        """Whether the head is there after all: asked again for 3.5 s, inside the total, also when the answer is the old head (round 21,
        rt-blackout p5_late_head: a write that was given up can still land). Not there by then: the next load reads the head and
        decides (a head without its record is an uncertain write, R4-Q6 a; on the lost-run list)."""
        for delay in (*self.LOOK_AGAIN_SECONDS, None):
            with contextlib.suppress(Refused, OSError):
                if self.ks.get_head(self.m['run_id']) == head:
                    return True
            if delay is None or not retry_wait(delay):
                return False

def _drop(tmp):
    """Remove a temporary file of this process; a second try, then it is left (load_chain knows a record's other name)."""
    name, where = inside(tmp)
    for _ in range(2):
        try:
            os.unlink(name, **where)
            return
        except FileNotFoundError:
            return
        except OSError:
            continue

def drop_superfluous(run):
    """The prepared bytes of records that commands left which were killed. The caller holds the run lock, and none of them is the proof of a crash (unlanded). Round 26 (rt-blackout BLACKOUT-1): the ONE place
    where a file of a run that this process did not just make is removed, and only one that was read whole, is proven to be this run's own and is needed by nobody: not the bytes of a one-time step that
    has no record (they alone say that it was cut off and not begun), nor one that could not be read, nor one that is not proven to be ours."""
    for n in names_in(run.d):
        with contextlib.suppress(Refused):
            r = own_record(run.d, n, run.key, run.m['run_id']) if PREPARED.fullmatch(n) else None
            if r is not None and not (r['step'] in ONE_TIME_STEPS and run.status(r['step']) is None):
                _drop(run.d / n)

def same_file(a, b):
    (na, wa), (nb, wb) = inside(a), inside(b)
    try:
        return os.path.samestat(os.lstat(na, **wa), os.lstat(nb, **wb))
    except OSError:
        return False

# Round 17 (class C; rt-revenant p3_converged_replay): a full export nested in another evidence object is evidence of its
# own. Its identity is recorded (facts.evidence_parts) and claimed with the record, so the same export can never be used
# again, alone or nested, by any step or run. Round 18: the places are DECLARED here, per evidence kind, and read only from
# evidence whose closed schema already passed (never searched for by shape: 27,000 look-alikes were 27,000 registry reads).
NESTED_EXPORTS = {'staged': ('converged_export',), 'capacity': ('end_state_export',)}

def nested_exports(kind, ev):
    """Identities of the evidence the verified evidence of `kind` carries inside it: its exports, and (round 19) the
    commissioning output without the readback beside it, so that another capture time does not make the output new."""
    inside = [ev[k] for k in NESTED_EXPORTS.get(kind, ()) if k in ev]
    if kind == 'commission':
        inside.append({k: ev[k] for k in COMMISSION_KEYS})
    return sorted({evidence_identity(x) for x in inside})

def with_parts(facts, parts):
    return {**(facts or {}), 'evidence_parts': parts} if parts else facts

def record_identities(r):
    """Every evidence identity a record uses: its own evidence and its nested exports."""
    parts = r['facts'].get('evidence_parts') if type(r['facts']) is dict else None
    return ([r['evidence_sha256']] if r['evidence_sha256'] is not None else []) + (parts or [])

def evidence_unused(run, identities, name, holding=False):
    """EVIDENCE_ALREADY_USED if any identity is used by a record of this run or claimed in the cross-run registry. Also
    called before the typed confirmation, so a used export refuses before anything is typed. A claim
    this run made for this very step (a transition that did not happen) is free for it. Returns the claims. holding: the caller holds RegistryLock."""
    used = {i for x in run.chain for i in record_identities(x)}
    need(not used & set(identities), 'EVIDENCE_ALREADY_USED')
    claimed = registry_guard(lambda: registry_state(run.ks)[0] if holding else evidence_claims(run.ks), run.ks, run.m.get('target'), run)  # round 18: one registry load for all of them
    need(all(i not in claimed or (claimed[i]['run_id'], claimed[i]['step']) == (run.m['run_id'], name) for i in identities),
         'EVIDENCE_ALREADY_USED')
    return claimed

REGISTRY_NAME = '.gate5-evidence-used'
REGISTRY_FOREIGN = 'EVIDENCE_REGISTRY_ENTRY:CHANGE_NOTHING_THERE_CALL_THE_COORDINATOR'
MARKER_KEYS = frozenset({'run_id', 'step', 'n', 'prev'})

def registry_dir():
    return PRIVATE_ROOT.resolve() / REGISTRY_NAME

def registry_id():
    return path_key(PRIVATE_ROOT.resolve())

def registry_link(prev, evidence_sha):
    return sha((prev + ':' + evidence_sha).encode())

REGISTRY_LOCK_WAIT_SECONDS = 5.0

def registry_locked(d):
    """A descriptor of the directory that holds an exclusive lock on it."""
    fd = os.open(d, os.O_RDONLY | os.O_DIRECTORY)
    deadline = time.monotonic() + REGISTRY_LOCK_WAIT_SECONDS
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except BlockingIOError:
            if time.monotonic() >= deadline:
                os.close(fd)
                raise Refused('EVIDENCE_REGISTRY_BUSY') from None
            time.sleep(0.05)

class RegistryLock:
    """Exclusive flock on the evidence-used registry directory (created 0700 if missing): one claim at a time across
    runs that share the private root. Round 6: waits at most REGISTRY_LOCK_WAIT_SECONDS, then refuses
    EVIDENCE_REGISTRY_BUSY (never an unbounded wait with signals blocked)."""
    def __init__(self, create=True):
        self.create = create
    def __enter__(self):
        reg = registry_dir()
        self.fd = None
        if not exists(reg):
            if not self.create:
                return self  # round 7 (status): nothing to lock and nothing created; registry_state reads the anchor
            # Round 23 (N22, rt-splitsecond race_first_claim): there is nothing of the registry to lock yet, so whether there is one, and whether the key store knows
            # one, is asked under a lock on the directory it is made in: the first claim of another run is not seen half done.
            above = registry_locked(reg.parent)
            try:
                if not exists(reg):
                    need(keystore().get_registry(registry_id()) is None, 'EVIDENCE_REGISTRY_MISSING')  # round 22 (L9): never an empty one in the place of one that was moved away
                    os.mkdir(reg, 0o700)
            finally:
                os.close(above)
        need(is_kind(reg, stat.S_ISDIR), 'EVIDENCE_REGISTRY')
        self.fd = registry_locked(reg)
        return self
    def __exit__(self, *exc):
        if self.fd is not None:
            os.close(self.fd)
        return False

def registry_check(ks, create=True):
    """Round 7: the registry verified under RegistryLock, so a legitimate claim by another run is never seen half
    done (anchor read before a claim, listing after it). Refusals as registry_state, plus EVIDENCE_REGISTRY_BUSY.
    create=False (status) creates nothing: with no registry directory there is nothing to lock, and if one appears
    while it is read (another run's first claim) it is read once more, under its lock."""
    for _ in range(2):
        lock = RegistryLock(create=create)
        with lock:
            if lock.fd is not None:
                return registry_state(ks)
            try:
                return registry_state(ks, heal=False)  # round 20 (rt-splitsecond p12): nothing shared is written without its lock
            except Refused:
                if not exists(registry_dir()):
                    raise
    with RegistryLock(create=create):
        return registry_state(ks)

def registry_state(ks, heal=True):
    """Round 5: the registry verified against its key-store anchor ('<count>:<chain hash>'). Every marker carries
    its number and the previous chain hash; markers 1..N must be contiguous and chained. The anchor names N, or N-1
    after a crash between the marker and the anchor update (an extra marker only marks more evidence used). Round 19
    (rt-blackout registry_wedge): that gap is closed here, at every load (the caller holds the registry lock), so that two
    failures never add up to two unanchored markers; a key store that refuses leaves it for the next load. A
    removed, emptied or rolled-back registry refuses EVIDENCE_REGISTRY_MISSING. Returns ({evidence sha: marker}, number of
    markers, chain hash, number of markers the anchor covered when it was read)."""
    reg, anchor = registry_dir(), ks.get_registry(registry_id())
    if not exists(reg):
        need(anchor is None, 'EVIDENCE_REGISTRY_MISSING')
        return {}, 0, ZERO, 0
    need(is_kind(reg, stat.S_ISDIR), 'EVIDENCE_REGISTRY')
    markers, by_n = {}, {}
    for e in os.listdir(reg):
        if e.startswith('.tmp-'):
            continue  # round 6b: a marker write that crashed before its link (never a marker)
        need(HEX64.fullmatch(e) is not None, REGISTRY_FOREIGN)
        try:
            data = bounded_read(reg / e, RECORD_LIMIT, 'EVIDENCE_MARKER')
        except Refused as x:
            raise Refused('EVIDENCE_REGISTRY_UNREADABLE:MARKER') if str(x) == 'EVIDENCE_MARKER_UNREADABLE' and not no_file_there(reg / e) else x from None
        _, mk = strict_json(data, 'EVIDENCE_MARKER')
        need(set(mk) == MARKER_KEYS and is_int(mk['n']) and mk['n'] >= 1 and mk['n'] not in by_n, 'EVIDENCE_REGISTRY_BROKEN')
        markers[e], by_n[mk['n']] = mk, e
    total, h, hashes = len(by_n), ZERO, [ZERO]
    for n in range(1, total + 1):
        need(n in by_n and markers[by_n[n]]['prev'] == h, 'EVIDENCE_REGISTRY_BROKEN')
        h = registry_link(h, by_n[n])
        hashes.append(h)
    if anchor is None:
        # Round 6 (first-claim wedge): one marker with no anchor yet is the crash or key-store refusal between the
        # first marker and the first anchor write; like the N-1 case below it only marks more evidence used.
        need(total <= 1, 'EVIDENCE_REGISTRY_UNANCHORED')
        a_n = 0
    else:
        m = re.fullmatch('([0-9]{1,9}):([0-9a-f]{64})', anchor)
        need(m is not None, 'EVIDENCE_REGISTRY_ANCHOR_INVALID')
        a_n, a_h = int(m.group(1)), m.group(2)
        need(a_n <= total <= a_n + 1 and hashes[a_n] == a_h, 'EVIDENCE_REGISTRY_MISSING')
    if total > a_n and heal:
        try:
            anchor_registry(ks, total, h)
        except (Refused, OSError):
            pass  # still at most one past the anchor: claim_evidence adds no second one
    return markers, total, h, a_n

def anchor_registry(ks, total, h):
    if total == 1:  # round 23 (N18, rt-blackout q3): before the key store first knows a registry, the entry of its directory is on disk too, whoever made it
        fsync_dir(registry_dir().parent)
    ks.set_registry(registry_id(), '%d:%s' % (total, h))

def evidence_claims(ks):
    """{evidence identity: marker} of every claim (the registry read once and verified against its anchor)."""
    return registry_claims(ks)[0]

def registry_claims(ks):
    """Round 9/19: (every claim, how many of them the key-store anchor covered): one load. A marker one past the anchor is a
    claim that did not complete (crash or failure before the anchor)."""
    with RegistryLock():
        markers, _, _, anchored = registry_state(ks)
    return markers, anchored

def claim_evidence(evidence_sha, run_id, name, ks=None):
    """Single use across runs: an O_EXCL marker per evidence identity sha256 under the private root, chained and
    anchored in the key store (round 5). Round 20: made before the record that uses the evidence is committed (Run._write)."""
    with RegistryLock():
        claim_held(evidence_sha, run_id, name, ks or keystore())

def claim_held(evidence_sha, run_id, name, ks):
    """claim_evidence for a caller that holds RegistryLock."""
    markers, total, h, anchored = registry_state(ks)
    need(evidence_sha not in markers, 'EVIDENCE_ALREADY_USED')
    if anchored < total:
        anchor_registry(ks, total, h)  # round 19: refuses here, before a second marker past the anchor could exist
    # Round 6b: written like a record (tmp, fsync, link, directory fsync): a crash or a full disk never leaves a
    # torn marker at its final name.
    reg = registry_dir()
    tmp = _tmp_with(reg, (json.dumps({'run_id': run_id, 'step': name, 'n': total + 1, 'prev': h},
                                     sort_keys=True) + '\n').encode())
    try:
        link(tmp, reg / evidence_sha)
    except FileExistsError:
        raise Refused('EVIDENCE_ALREADY_USED') from None
    finally:
        _drop(tmp)
    fsync_dir(reg)
    anchor_registry(ks, total + 1, registry_link(h, evidence_sha))

def repair_claims(run, claims=None):
    """Round 5, at every open_run under the run lock: each committed record's evidence must be claimed by this run
    and step; a claim that is missing (a record of an earlier version of this order) is written now.
    Evidence claimed by another run or step refuses EVIDENCE_REGISTRY_CONFLICT. claims: a load the caller made already."""
    claims = evidence_claims(run.ks) if claims is None else claims
    for r in run.chain:
        for ev in record_identities(r):
            mk = claims.get(ev)
            if mk is None:
                claim_evidence(ev, run.m['run_id'], r['step'], run.ks)
            else:
                need(mk['run_id'] == run.m['run_id'] and mk['step'] == r['step'], 'EVIDENCE_REGISTRY_CONFLICT')

def plan_of(d, path):
    """load_plan; when the file is gone, the refusal names the copy the run keeps (round 22, K33)."""
    try:
        return load_plan(path)
    except Refused as e:
        if str(e) != 'PLAN_UNREADABLE' or _there(d / PLAN_COPY) is not True:
            raise
        raise refused_with('PLAN_UNREADABLE', [{'a_copy_of_the_plan_of_this_run': str(d / PLAN_COPY), 'how': 'copy it to where the plan was, or give it with --plan'}]) from None

def open_run(d, plan_path, create=False, stopping=False):
    """Load and verify everything bound to the run. create=True allows an empty directory with no manifest. Round 4:
    the manifest HMAC is verified before any manifest field is compared or could be echoed. stopping: for `stop`, which asks for no plan,
    no code and no registry (round 22: a person can stop a run whose plan file is gone)."""
    frozen, plan_sha, code = (None, None, None) if stopping else (*plan_of(d, plan_path), code_manifest())
    ks = keystore()
    try:
        known = key_store_first(d, ks)
    except Refused as e:
        raise all_damage(e, d, None) from None
    try:
        run = _open_run(d, ks, frozen, plan_sha, code, create, stopping, known)
    except Refused as e:
        e = all_damage(e, d, known)
        raise refused_with(str(e) + ('' if NOTHING_DURABLE in str(e) else undurable(known.seen, known.latched)), getattr(e, 'more', ())) from None
    return run, frozen, plan_sha, code

def _open_run(d, ks, frozen, plan_sha, code, create, stopping, known):
    """The rest of open_run, after what the key store and the file names say: the run, or None in an empty directory."""
    m, m_sha = load_manifest(d)
    if m is None:
        load_chain(d, None, None)  # round 19: first; a run whose manifest is gone is no new directory
        need(create, 'RUN_NOT_INITIALISED')
        stop_seen_unbound(d)  # round 17: begin of the first step and init
        check_inputs(frozen, code)
        plan_target(frozen)
        return None
    # What was asked is the anchor's run: a manifest of another one here is judged with that one's items, and refuses (RUN_DIR_ANCHOR_MISMATCH).
    key, head = (known.key, known.head) if known.run_id == m['run_id'] else (ks.get_key(m['run_id']), None)
    # Round 10/11: the sitting-1 run an admission run is bound to is verified by begin and close (sitting1_check),
    # AFTER their own STOP-file halt (round 11: an admission STOP file is made durable first), and again under
    # sitting 1's shared lock by every PASS/UNKNOWN record (Run.append). Never at `stop`, which must always work.
    # Round 19: the chain and the latch are read before the plan and the code are compared, so that no refusal hides a stop.
    chain = load_chain(d, m, m_sha, key, head, ks)
    if not stopping:
        verify_binding(d, m, plan_sha, frozen, code)
    # R4-Q2 (Andre, 2026-12-21): a record past the key-store head (a STOP the key store refused to anchor) locks
    # every command but status until `stop` anchors it.
    need(stopping or chain.tail != UNANCHORED_RECORD, 'STOP_NOT_ANCHORED:RUN_STOP_COMMAND_FIRST')
    run = Run(d, m, m_sha, chain, key, ks)
    run.latched = known.latched
    if not stopping:
        clear_leftovers(run)
    repair_onetime(run, best_effort=stopping)
    if not stopping:
        # Round 6: `stop` must always be able to record a STOP, whatever state the shared registry is in.
        # Round 7: for every other command the shared registry is verified for EVERY run (not only runs with
        # evidence). Round 22: damage or a conflict refuses for as long as it lasts (registry_guard).
        registry_guard(lambda: (onetime_not_lost(ks, m['target'], registry_check(ks)[0], run), repair_claims(run)), ks, m['target'], run)
    return run

def clear_leftovers(run):
    """Prepared bytes and a second name of the manifest that a killed command left. `stop` does it last, and never fails by it (round 25, rt-blackout BLACKOUT-5): it is no reason not to ask."""
    if run.chain.tail != INTENT_WITHOUT_RECORD:  # there they are the proof of the crash
        drop_superfluous(run)
    for e in names_in(run.d):
        with contextlib.suppress(Refused):  # not read: it stays
            if STRAY_TMP.fullmatch(e) and not WRITER_TMP.fullmatch(e) and sha_of(run.d / e) == run.m_sha:
                _drop(run.d / e)  # the manifest's own bytes under a second name (L11)

def sitting1_binding(path, target):
    """Round 10: read and verify a completed sitting-1 run for an admission run (Railway `target` = plan_target of
    the admission plan, or the admission manifest's target): a private run directory whose manifest (HMAC) and whole
    record chain (HMACs, links, key-store anchors) verify; kind sitting; chain committed (no uncommitted tail), no
    STOP record, no STOP file, no stop marker, no key-store STOP latch; every one of its 24 steps PASS
    (SITTING1_COMPLETE); and the same Railway target as the admission plan: same project and environment, the same
    ids for the 7 existing services and 4 owner volumes, and for the new services and volumes the ids its
    new-resources step recorded. Read under its shared lock. Returns the binding {run_dir, run_id, dir_id, head_seq,
    head_sha256} (head = its final chain head). Round 11: an unreadable sitting-1 run (OSError) refuses
    SITTING1_UNREADABLE; sitting 1 held by a writer past the lock wait refuses SITTING1_LOCKED."""
    with sitting1_held(path, target) as binding:
        return binding

class sitting1_held:
    """Round 11 (rt-revenant/rt-blackout/rt-splitsecond, sitting-1 binding at commit): `with sitting1_held(path,
    target) as binding:` reads and verifies sitting 1 (see sitting1_binding) and keeps sitting 1's SHARED run lock
    until the block ends. Run.append holds it from the re-check through the record link of every PASS/UNKNOWN record
    of an admission run, so `stop` (exclusive lock) on sitting 1 cannot land between the check and the commit."""
    def __init__(self, path, target):
        self.path, self.target, self.lock = path, target, None
    def __enter__(self):
        need(type(self.path) is str and self.path, 'SITTING1_REQUIRED')
        try:
            try:
                d1 = run_dir(self.path)
            except Refused as e:
                raise Refused('SITTING1_NOT_FOUND:' + str(e)) from None  # moved, or a disk that is not mounted
            sitting1_seen_stopped(d1)  # round 19: before its lock and before any key-store call, like the run's own
            lock = RunLock(d1, shared=True)
            lock.__enter__()
        except OSError:
            raise Refused('SITTING1_UNREADABLE') from None
        except Refused as e:
            if str(e) == 'RUN_LOCKED':
                sitting1_seen_stopped(d1)  # and again after the wait
                raise Refused('SITTING1_LOCKED') from None
            raise
        self.lock = lock
        try:
            binding, self.end_state, self.ids, self.ended_at = _sitting1_read(d1, self.target)
            return binding
        except OSError:
            lock.__exit__()
            raise Refused('SITTING1_UNREADABLE') from None
        except Refused as e:
            lock.__exit__()
            raise Refused(('' if str(e).startswith(('SITTING1_', 'KEYSTORE_')) else 'SITTING1_') + str(e)) from None
        except BaseException:
            lock.__exit__()
            raise
    def __exit__(self, *exc):
        self.lock.__exit__()
        return False

def sitting1_seen_stopped(d1):
    """Round 19 (rt-inquisitor p5): a STOP file or marker of sitting 1, seen without its lock and without the key store: durable
    first, then for every run it counts for (N12), then the refusal."""
    sighting = stop_sighted(d1, 'STOP_SEEN_BY_ADMISSION_RUN')
    if sighting is not None:
        raise sitting1_is_stopped(d1, sighting)

def sitting1_is_stopped(d1, sighting, bound=None):
    """The refusal. bound: the id this admission run's manifest names, for when the key store does not answer. It says which other run this stop reaches, or may not reach."""
    who = NOBODY
    with contextlib.suppress(Refused, OSError):
        who = owners(d1, keystore())
        if who.place is None and bound is not None:
            who = Owners(bound, who.own, who.unproven, who.copy_of, who.anchor, who.error)
        sighting = stop_sighted(d1, 'STOP_SEEN_BY_ADMISSION_RUN', who=who) or sighting
    latched = latches(d1, who, keystore(), sighting)
    lines, everyone = whose_stop(who, sighting, latched)
    return refused_with('SITTING1_STOPPED' + ('' if everyone else ':' + NOT_FOR_EVERY_RUN) + undurable(sighting, latched.get(who.place or who.own) == 'SET'), [{**lines, 'directory': 'sitting 1'}] if away(who) else ())

def _sitting1_read(d1, target):
    ks = keystore()
    known = key_store_first(d1, ks)  # round 22: its stop, whatever its files look like
    m1, m1_sha = load_manifest(d1)
    if m1 is None:
        load_chain(d1, None, None)  # an anchored directory without its manifest says so
    need(m1 is not None and m1['kind'] == 'sitting', 'SITTING1_NOT_A_SITTING_RUN')
    key = ks.get_key(m1['run_id'])
    chain = load_chain(d1, m1, m1_sha, key, ks.get_head(m1['run_id']), ks)
    # Round 17/18/19: a stop seen in sitting 1, whatever its source, stops sitting 1 durably too (marker and latch).
    need(known.run_id == m1['run_id'], 'RUN_DIR_ANCHOR_MISMATCH')
    sighting = stop_sighted(d1, 'STOP_SEEN_BY_ADMISSION_RUN')
    held_by = latches(d1, known.who, ks, sighting)[m1['run_id']]
    need(sighting is None and held_by == 'NOT_SET', 'SITTING1_STOPPED' if sighting is not None or held_by == 'SET' else 'KEYSTORE_READ_FAILED')
    state = chain_state(chain)
    need(all(state.get(n) == 'PASS' for n in SITTING_STEPS), 'SITTING1_NOT_COMPLETE')
    t1, t = m1['target'], target
    new = chain_facts(chain, 'new-resources') or {}
    need(t1['project_id'] == t['project_id'] and t1['environment_id'] == t['environment_id']
         and all(t['services'].get(n) == i for n, i in t1['services'].items())
         and all(t['volumes'].get(n) == i for n, i in t1['volumes'].items())
         and type(new.get('services')) is dict and type(new.get('volumes')) is dict
         and all(t['services'].get(n) == i for n, i in new['services'].items())
         and all(t['volumes'].get(n) == i for n, i in new['volumes'].items())
         and set(t['services']) == set(t1['services']) | set(new['services'])
         and set(t['volumes']) == set(t1['volumes']) | set(new['volumes']), 'SITTING1_TARGET_MISMATCH')
    end = (chain_facts(chain, 'capacity') or {}).get('end_state')
    need(type(end) is dict and set(end) == END_STATE_KEYS, 'SITTING1_END_STATE_NOT_RECORDED')
    return {'run_dir': str(d1), 'run_id': m1['run_id'], 'dir_id': dir_id(d1), 'head_seq': len(chain),
            'head_sha256': chain.head_sha}, end, [[r['step'], r['facts']['ids']] for r in chain if type(r['facts']) is dict and r['facts'].get('ids')], chain[-1]['at']

def sitting1_for_plan(path, target):
    """Round 19 (class D): {binding, end_state} of a completed, verified sitting-1 run, for freeze_plan --kind admission: the end
    state comes from its HMAC'd chain (close of capacity), never from an export of today."""
    held = sitting1_held(path, target)
    with held as binding:
        return {'binding': binding, 'end_state': held.end_state, 'ids': held.ids, 'ended_at': held.ended_at}

def sitting1_check(run, name):
    """Round 11: begin and close of an admission run verify the bound sitting-1 run (after their own STOP-file halt)."""
    if run is not None and run.m['kind'] == 'admission':
        with sitting1_bound(run, name):
            pass

def sitting1_stops(code):
    """Whether a refusal of sitting 1 ends the admission run bound to it: only its stop does. Round 22: a sitting 1 that is damaged, or another
    directory in its place, refuses for as long as it lasts."""
    return code.split(':')[0] == 'SITTING1_STOPPED'

class sitting1_bound:
    """Round 19: sitting 1 of an admission run, held as in sitting1_held and still the run it is bound to. A sitting 1 that is
    stopped stops this run too, durably (halt), before the refusal leaves; anything else only refuses (round 22)."""
    def __init__(self, run, name):
        self.run, self.name = run, name
        self.held = sitting1_held(run.m['sitting1']['run_dir'], run.m['target'])
    def __enter__(self):
        try:
            binding = self.held.__enter__()
            try:
                need(binding == self.run.m['sitting1'], 'SITTING1_CHANGED')
            except Refused:
                self.held.__exit__()
                raise
        except Refused as e:
            if sitting1_stops(str(e)):
                halt(self.run, self.name, 'SITTING1_STOPPED', str(e))
            raise
        return binding
    def __exit__(self, *exc):
        return self.held.__exit__()

def stop_step(run, name=None, revoke=()):
    """Round 18b: the step a stop is recorded against, always one of this kind of run: `name` if it is one, else the open
    step, else a step to revoke, else the step of the last record, else the first step."""
    steps = KIND_STEPS[run.m['kind']]
    open_steps = [n for n, st in chain_state(run.chain).items() if st == 'UNKNOWN']
    last = [run.chain[-1]['step']] if run.chain else []
    return next(n for n in (name, *open_steps, *sorted(revoke), *last, steps[0]) if n in steps)

# Round 20: which refusals of the evidence registry say that it is not what this runner wrote; any other (KEYSTORE_, BUSY, a failed read, a foreign file) is no answer.
REGISTRY_DAMAGE = ('EVIDENCE_REGISTRY', 'EVIDENCE_REGISTRY_BROKEN', 'EVIDENCE_REGISTRY_MISSING', 'EVIDENCE_REGISTRY_UNANCHORED',
                   'EVIDENCE_REGISTRY_ANCHOR_INVALID', 'JSON_TOO_DEEP', *('EVIDENCE_MARKER_' + x for x in (
                       'NOT_A_REGULAR_FILE', 'TOO_LARGE', 'NOT_UTF8', 'MALFORMED', 'DUPLICATE_KEY', 'NON_FINITE_NUMBER', 'NOT_AN_OBJECT',
                       'TOO_MANY_VALUES', 'BAD_CHARACTER')))

def claims_as_they_stand():
    """{name: marker} of every claim that can be read in a registry that is refused: nothing in it is proven, but a claim of a one-time step in it is a warning whatever else is wrong."""
    found, names = {}, []
    with contextlib.suppress(OSError):
        names = [e for e in os.listdir(registry_dir()) if HEX64.fullmatch(e)]
    for e in names:
        with contextlib.suppress(Refused, OSError):
            _, mk = strict_json(bounded_read(registry_dir() / e, RECORD_LIMIT, 'EVIDENCE_MARKER'), 'EVIDENCE_MARKER')
            if set(mk) == MARKER_KEYS and is_int(mk['n']):
                found[e] = mk
    return found

def registry_line():
    """Round 27: the one line about every damage of the record of used evidence. It does not say which of the two, the record or the keychain, is the older one: that is not known."""
    return [{'directory': str(registry_dir()), 'what_it_means': 'the record of used evidence and the keychain do not fit together, or something in the record is missing, damaged or not from the runner. Which of the '
             'two is right cannot be told here. Nothing goes on while it lasts', 'how': NOTHING_BACK}]

def registry_told(e, ks, target=None, run=None):
    """The refusal of a registry that is not what the runner wrote, with what to do. A one-time step's own evidence comes first (round 26, rt-revenant REV-1): a claim the keychain or the run does not know says
    that the step was begun (onetime_not_lost), whatever is wrong with the registry. Everything else has one line (round 27)."""
    if str(e) not in (*REGISTRY_DAMAGE, 'EVIDENCE_REGISTRY_CONFLICT'):
        return e
    try:
        if target is not None:
            onetime_not_lost(ks, target, claims_as_they_stand(), run)
    except Refused as first:
        if not str(first).startswith('KEYSTORE_'):
            return first  # also: a file of the run that gives no answer says nothing
    return refused_with(str(e), registry_line())

def registry_guard(fn, ks=None, target=None, run=None):
    """Run fn, a full read of the evidence registry. Round 22: a registry that is not what the runner wrote, or that gives this run's evidence to another
    one, refuses for as long as it lasts: no evidence is judged without it, and it ends no run."""
    try:
        return fn()
    except OSError as e:
        raise Refused('EVIDENCE_REGISTRY_UNREADABLE:' + type(e).__name__) from None
    except Refused as e:
        if str(e) == REGISTRY_FOREIGN:
            raise refused_with(REGISTRY_FOREIGN, registry_line()) from None
        told = registry_told(e, ks or keystore(), target, run)
        if told is e:
            raise
        raise told from None

def record(d, name):
    """Latest status of a step from the verified chain ({'step', 'status'}), or None if never begun. For
    tests: it takes no lock (so it may see a write half done) and says nothing about a stop; no command uses it."""
    m, m_sha = _load_manifest(d)
    st = chain_state(_load_chain(d, m, m_sha)).get(name)
    return None if st is None else {'step': name, 'status': st}

def write_stop(d, name, reason):
    """The runner's own plain STOP file, never raising. True only if THIS call wrote it: an entry that is already there
    (the operator's own, which the operator may delete) is not this runner's durable write (round 18)."""
    try:
        write_new(d / STOP_FILE, {'stopped_at': name, 'reason': credential_plan.shortened(safe_text(reason), 200)})
        return True
    except OSError:
        return False

# Round 27 (rt-inquisitor INQ-1): what the "no" of each question leads to, by its first word. No line of a declined question asks for the phrase: whoever is told to answer no, or does not know, ends at the
# coordinator. `stop`, the custody list, a changed row of the repoint and the decisions say theirs where they ask.
DECLINED = {
    'BEGIN': 'your answer counts as no. If something on the screen is not as it should be, if the screen says that it is too late, or if you are not sure: leave the step as it is, change nothing on Railway and contact '
             'the coordinator. If everything on the screen is right and you are ready: the same begin shows it once more',
    'CLOSE': 'your answer counts as no, and the step stays as it is. If a line of the screen told you to correct the file: correct it and close again. If something else is not as it should be, or if you are not sure: '
             'change nothing on Railway and contact the coordinator. If everything on the screen is right: the same close shows it once more',
    'FAIL': 'your answer counts as no. A FAIL ends this run for good, and nothing takes it back. If the step went wrong, or if you are not sure: change nothing on Railway, leave the step as it is and contact the coordinator'}
BY_HAND = 'NOTHING WAS DONE BY HAND'
WHAT_ELSE = 'if you know that it is so. If something was done, or you do not know, type NO (not Ctrl-C)'

def confirm(phrase):
    """The typed yes of a person: exactly the phrase. Anything else is NOT_APPROVED, with what that answer leads to (DECLINED). mistyped on it: the same letters and digits, only written in another way."""
    word, head = phrase.split(' ')[0], phrase.rsplit(' ', 1)[-1]
    try:
        answer = ask(f'Chain head {head}. Type exactly "{phrase}" ' + (WHAT_ELSE if phrase.startswith(BY_HAND) else 'to continue') + ': ')
    except Refused as e:
        if str(e) != 'NOT_APPROVED':
            raise
        answer = None  # the end of the input, or a line that is no text
    if answer == phrase:
        return
    how = DECLINED.get('FAIL' if word == 'CLOSE' and ' FAIL ' in phrase else word)
    plain = lambda x: re.sub('[^A-Z0-9]', '', x.upper())  # noqa: E731
    mistyped = answer is not None and plain(answer) == plain(phrase)
    no = refused_with('NOT_APPROVED', [{'answer': 'nearly the words of the question, but not exactly (mistyped): it counts as no' if mistyped else 'not the words of the question: it counts as no', 'how': how}] if how else [])
    no.mistyped = mistyped
    raise no

def ask(prompt):
    """One line typed at the terminal."""
    began = time.monotonic()
    try:
        need(sys.stdin.isatty(), 'TERMINAL_REQUIRED')
        return input(prompt)
    except (EOFError, UnicodeError):
        # Round 8 (rt-gremlin crash-on-input:1549): a line the terminal cannot decode is a wrong confirmation (the
        # step stays open), never an exception inside a begun step.
        raise Refused('NOT_APPROVED') from None
    except Refused:
        raise
    except (OSError, ValueError, AttributeError) as e:
        raise Refused('TERMINAL_UNAVAILABLE:' + type(e).__name__) from None  # round 20: nobody was asked, nothing was typed
    finally:
        if _DEADLINE[0] is not None:
            _DEADLINE[0] += time.monotonic() - began  # round 19: the operator's typing is not key-store time

# Round 9 (REDESIGN C; R9-Q1 approved by Andre 2026-12-21 19:21 PT): founder approval of the decisions is typed by
# Andre on the sitting Mac at the decisions step. No coordinator-written text (ledger, quote, founder_approval field)
# is an authority any more. open_decisions.json is parsed by freeze_plan.parse_decisions (the ONE strict parser that
# freeze also uses) from the snapshot bytes the code manifest hashes, and checked by freeze_plan.check_decisions.
DECISION_FP_HEX = 8

def decisions_obj():
    """(decoded open_decisions.json, its rows) from the per-process snapshot (pinned by the plan and the manifest)."""
    data = snap(DECISIONS, CODE_LIMIT, 'DECISIONS')
    try:
        obj = freeze_plan.parse_decisions(data)
        return obj, freeze_plan.check_decisions(obj)
    except freeze_plan.Refused as e:
        raise Refused(str(e)) from None

def decisions():
    return decisions_obj()[1]

def decision_fp(row):
    """A row's fingerprint: the first DECISION_FP_HEX hex digits of sha256(canonical JSON of the WHOLE row), canonical
    = sorted keys, separators ',' ':', ASCII escapes, one trailing newline (sitting_runner.canonical). Any change to
    the row (status, blocks, question, resolution, decided_by) changes it."""
    return sha(canonical(row))[:DECISION_FP_HEX]

def decision_set(obj, rows):
    """What the decisions record pins (round 9): sha256 of the canonical whole file object and every row's
    (id, status, blocks), in file order."""
    return {'decisions_sha256': sha(canonical(obj)),
            'decisions': [[r['id'], r['status'], list(r['blocks'])] for r in rows]}

def decision_listing(rows):
    """Every row as printed at the decisions step: id, status, the steps it blocks, fingerprint."""
    return [{'id': r['id'], 'status': r['status'], 'blocks': list(r['blocks']), 'fp': decision_fp(r)} for r in rows]

def read_fingerprint(row_id, row_status='RESOLVED'):
    """One typed line for one decision (round 10: every row, whatever its status). A real terminal is required; a
    line the terminal cannot decode (or end of input) is NOT_APPROVED, never an exception."""
    try:
        need(sys.stdin.isatty(), 'TERMINAL_REQUIRED')
        return input('Decision ' + safe_text(row_id) + ' (' + safe_text(row_status) + '): check its status and the '
                     'steps it blocks in the list above, then type its fp: ')
    except (EOFError, UnicodeError):
        raise Refused('NOT_APPROVED') from None
    except Refused:
        raise
    except (OSError, ValueError, AttributeError) as e:
        raise Refused('TERMINAL_UNAVAILABLE:' + type(e).__name__) from None

DECISION_TEXT_WIDTH = freeze_plan.DECISION_TEXT_WIDTH
DECISION_TEXT_PREFIX = freeze_plan.DECISION_TEXT_PREFIX

def _framed(text):
    """'  | ' + each run of `text` wrapped at single spaces (only at spaces; no word is split or dropped)."""
    return [DECISION_TEXT_PREFIX + line for line in textwrap.wrap(
        text, DECISION_TEXT_WIDTH - len(DECISION_TEXT_PREFIX), break_long_words=False, break_on_hyphens=False,
        expand_tabs=False, replace_whitespace=False, drop_whitespace=True)]

def decision_text_block(row):
    """Round 9b (R9-Q2), framed in round 10 (B2): one row as Andre reads it before typing. Lines: a row of 100 '=';
    'decision <id>'; 'status <status>'; 'blocks:' and the blocked steps; then for each of question, resolution,
    decided_by present: '<field>:' and the field's text; then 'fp: <fp>'. Every line that comes from the file's text
    (and the blocks list) starts with '  | ', which no header line does, and is at most 100 columns. The texts follow
    freeze_plan.decision_text_form_ok (printable ASCII; not empty; no leading, trailing or double space; no word
    longer than 96 characters; none of 'fp:', '===', 'decision ' at the start or after a space, 'question:',
    'resolution:', 'decided_by:' in any case), so each break drops exactly one space: the field's printed runs joined
    with one space each are exactly the field's text. The fp is the first 8 hex digits of sha256 of the canonical
    JSON of the WHOLE row (id, status, blocks and these texts; see decision_fp)."""
    out = ['=' * DECISION_TEXT_WIDTH, 'decision ' + row['id'], 'status ' + row['status'], 'blocks:']
    out.extend(_framed(', '.join(row['blocks'])) or [DECISION_TEXT_PREFIX + '(none)'])
    for k in freeze_plan.DECISION_TEXT_FIELDS:
        if k in row:
            out.append(k + ':')
            out.extend(_framed(row[k]))
    if 'admission_changes' in row:  # round 19: exactly what the admission run would accept
        out.append('admission_changes:')
        for c in row['admission_changes']:
            text = json.dumps(c, sort_keys=True, ensure_ascii=True)
            width = DECISION_TEXT_WIDTH - len(DECISION_TEXT_PREFIX)
            out.extend(DECISION_TEXT_PREFIX + text[k:k + width] for k in range(0, len(text), width))
    out.append('fp: ' + decision_fp(row))
    return '\n'.join(out)

def confirm_decisions(rows):
    """Round 9: print EVERY row; round 10 (B1): then one prompt per row, WHATEVER its status (RESOLVED, DEFERRED,
    FOUNDER_CONFIRMATION_REQUIRED...); Andre types that row's fp. Round 9b: each row is printed in full first
    (decision_text_block), then the summary listing. Any mismatch is NOT_APPROVED (nothing recorded; the step stays
    open). Zero rows refuse (freeze_plan.check_decisions: DECISIONS_EMPTY). Returns {id: typed fp}."""
    try:
        freeze_plan.check_decision_ids(rows)  # nothing but grammar-checked ids reaches the screen
    except freeze_plan.Refused as e:
        raise Refused(str(e)) from None
    for r in rows:
        show(decision_text_block(r))
    show(json.dumps({'decisions': decision_listing(rows),
                     'founder': 'check every row, and what each one blocks, before typing'}, indent=1))
    typed = {}
    need(len(rows) > 0, 'DECISIONS_EMPTY')
    for r in rows:
        with interruptible():
            line = read_fingerprint(r['id'], r['status'])
        if line != decision_fp(r):
            raise refused_with('NOT_APPROVED', [{'decision': r['id'], 'how': 'what was typed is not the fp of this decision, so it is not confirmed. If the founder does not agree with it as it stands, or is not sure: do '
                                                 'not go on with the sitting and contact the coordinator. If he agrees: the same command shows every decision once more'}])
        typed[r['id']] = line
    return typed

def decisions_pinned(run, frozen):
    """Round 9, at every begin and close after the decisions PASS: the decision set recomputed from the plan-pinned
    bytes must equal the one the decisions record pinned (DECISIONS_CHANGED)."""
    if run is None or run.status('decisions') != 'PASS':
        return
    pinned = chain_facts(run.chain, 'decisions')
    data = snap(DECISIONS, CODE_LIMIT, 'DECISIONS')
    need(sha(data) == (frozen.get('input_sha256') or {}).get('open_decisions.json'), 'DECISIONS_CHANGED')
    obj, rows = decisions_obj()
    now = decision_set(obj, rows)
    need(type(pinned) is dict and pinned.get('decisions_sha256') == now['decisions_sha256']
         and pinned.get('decisions') == now['decisions'], 'DECISIONS_CHANGED')

def open_blockers(name):
    # DEFERRED never blocks starting the sitting, only the steps it lists.
    # Round 5 (governance, Andre 2026-12-21 09:22 PT): FOUNDER_CONFIRMATION_REQUIRED behaves like DEFERRED: it
    # blocks the steps it lists, not the decisions step.
    # Round 6: an entry blocks its exact step name or every step with that prefix (both validated by check_decisions).
    return sorted(d['id'] for d in decisions() if d['status'] != 'RESOLVED'
                  and (name in d['blocks'] or name.split(':')[0] in d['blocks']
                       or (name == 'decisions' and d['status'] not in ('DEFERRED', 'FOUNDER_CONFIRMATION_REQUIRED'))))

DAMAGED_STATE = 'DAMAGED'

def writer_word(chain, d):
    """What the writer's state file says: None without one, '' if it gives no answer, DAMAGED if it is there and is not what the writer writes (rule 32: asking again does
    not help), else COMPLETE_HOLD only if the close would take it (writer_result, the close's own judgement), else its status or that judgement's refusal."""
    there = _there(d / 'writer-state.json')
    if not there:
        return None if there is False else ''
    try:
        word = strict_json(bounded_read(d / 'writer-state.json', WRITER_STATE_LIMIT, 'WRITER_STATE'), 'WRITER_STATE')[1].get('status')
    except Refused as e:
        return '' if no_answer(str(e)) else DAMAGED_STATE
    if word == 'COMPLETE_HOLD':
        try:
            writer_result(types.SimpleNamespace(chain=chain), d)
        except Refused as e:
            return '' if str(e) == 'WRITER_STATE_UNREADABLE' else str(e)
    return word if type(word) is str and word else 'no status'

def next_of(name, writer):
    """What the operator does with a step that is open. writer: writer_word."""
    if name == 'decisions':
        return 'close decisions --result PASS (it asks for the fingerprints again)'
    if BY_NAME[name]['kind'] != 'writer':
        return 'perform the actions that are not done yet, then close with evidence' + ('' if name != 'compliance-commission' else (
            '. If the one-shot was started and did not print COMMISSIONED_CLOSED: do NOT run it again (its store is no longer empty: '
            'EMPTY_STORE_REQUIRED for ever); close ' + name + ' --result FAIL and contact the coordinator. Never Redeploy or Restart Compliance while its newest deployment is the one-shot'))
    if writer == 'COMPLETE_HOLD':
        return 'the writer ran: close ' + name + ' --result PASS reads its state file'
    if writer == '':
        return 'the writer was started, and its state file cannot be read now: free the disk or look at the directory, then give status again'
    if writer == DAMAGED_STATE:
        return ('the state file of the writer (writer-state.json) is damaged: it does not say what the writer did. Some values may be written in production, and the writer can be started only once. '
                'Put nothing in its place, and contact the coordinator before you close ' + name + ': without the exact file only --result FAIL is left')
    if writer is not None:  # round 21 (J16): it was released and did not finish
        return ('the writer did NOT finish (its state file says ' + json.dumps(credential_plan.shortened(safe_text(writer), 80)) + '): some values may be written in production, and it can be started '
                'only once; close ' + name + ' --result FAIL and contact the coordinator')
    # Round 22 (L14): the record of this step is written before the writer gets its go-ahead, so nothing here says whether it got it.
    return ('no writer-state.json in the run directory. The runner cannot tell whether the writer was released: either it never was, or it ran and its state file is gone. It can be '
            'started only once (R6-Q1). Some values may be written in production. Put nothing in its place, and contact the coordinator before you close ' + name +
            ': without the exact file only --result FAIL is left')

STOP_OF_A_PATH = ('nothing proves which run is here, so this stop holds for this path only. Leave the STOP file where it is, and give status again when the key store answers. '
                  'If it stays so, contact the coordinator')
A_COPY = 'this directory is a copy of the one of run %s. Nothing done here stops that run: give `stop` in its own directory'
NOT_FOR_EVERY_RUN = 'NOT_FOR_EVERY_RUN'  # status "stopped": a stop is here, and a run it is meant for is not held by it, or could not be asked

def away(who):
    """Whether this is anything but one proven run in its own directory at its own place (or a directory without a run)."""
    return bool(who.unproven) or who.place != who.own or who.copy_of is not None

def whose_stop(who, sighting, latched):
    """Round 23 (N12): what a screen says about WHOM a stop holds: every run by the first characters of its id, and what is missing. `everyone`: whether nothing is missing."""
    held = {x: [n for n in sighting.held.get(x, ()) if n != 'KEY_STORE'] + (['KEY_STORE'] if latched.get(x) == 'SET' else []) for x in who.runs} if sighting is not None else {}
    held = {x: names for x, names in held.items() if names}
    durable = [x for x, names in held.items() if set(names) - {'STOP_FILE'} or not away(who)]  # at home the file alone counts too: NOTHING_DURABLE says it
    missing = [x for x in who.runs if x not in durable]
    out = {'stop_held_for': {x[:8]: names for x, names in held.items()}}
    if not who.runs:
        out['this_path_only'] = STOP_OF_A_PATH
    if missing:
        out['not_stopped'] = {'runs': [x[:8] for x in missing], 'how': 'this stop does not hold these runs. A stop of one of them is given in its own directory at its own place'}
    if who.copy_of is not None:
        out['a_copy'] = A_COPY % who.copy_of[:8]
    if who.unproven:
        out['could_not_be_asked'] = {'why': [credential_plan.shortened(safe_text(x), 80) for x in who.unproven], 'how':
                                     'nobody can say yet whether the run whose directory this is, is stopped. Leave the STOP file in it, do not go on with any run in it, and give '
                                     '`stop` again when the key store answers. If it stays so, contact the coordinator'}
    return out, not missing and not who.unproven and (bool(who.runs) or who.copy_of is None)

def key_is_gone(d):
    """Whether the key store answers that it has no key of the run here (no answer: False)."""
    return any(['the key of this run' in x['not_in_the_key_store'] for x in items_gone(d)])

def why_stopped(chain, d, known):
    """Round 25 (rt-inquisitor p76): what the first STOP record of the run says, in the words of ENDS. Round 26 (INQ-3, rt-blackout BLACKOUT-2): that there is none is said only when every record was read;
    when the chain could not be loaded (chain None), each record that this run's key proves is asked alone."""
    more, records, names = '', chain, []
    if chain is None:
        try:
            names = sorted(n for n in names_in(d) if RECORD_FILE.fullmatch(n)) if known is not None and known.key is not None else None
        except OSError:
            names = None
        records, unread_ones = [], 0
        for n in names or ():
            try:
                records.append(own_record(d, n, known.key, known.run_id))
            except Refused:
                unread_ones += 1
        whole = names is not None and not unread_ones and None not in records and bool(names)
        records, more = [x for x in records if x is not None], '' if whole else '. Not every record of the run could be read or proven: `chain` says what is the matter'
        if (known is None or known.key is None) and key_is_gone(d):  # round 27 (rt-inquisitor R26-INQ-9): proven absent is not "no answer"
            return 'not known: the key of this run is not in the keychain any more, so no record can be proven. Asking again changes nothing. The stop holds all the same (stop_held_by). Contact the coordinator'
        if names is None or (unread_ones and not any([x['status'] == 'STOP' for x in records])):
            return 'not known now: the records could not be read. The stop holds all the same (stop_held_by). Give `status` again'
    r = next((r for r in records if r['status'] == 'STOP'), None)
    if r is None:
        return ('not written down: the stop is held (stop_held_by), but the run has no STOP record. `stop` writes it' if not more else
                'not known: the stop is held (stop_held_by), and no STOP record of this run is found here' + more)
    cause = (r['note'] or '').split(':')[0]
    return '%s (%s), at %s, step %s' % (ENDS[cause][1] if cause in ENDS else 'the note of the STOP record says it', cause if cause in ENDS else 'no known cause', r['at'], r['step']) + more

def status(d):
    """Round 4: taken under a SHARED lock, so it never reads a transition half written (no false INVALID while a
    begin or close writes). A writer holding the lock past STATUS_LOCK_WAIT_SECONDS (e.g. waiting at a typed
    confirmation) gives chain BUSY (exit 3), not INVALID. tail names a binding crash shape (see load_chain).
    Round 19: stopped is true, false, or "UNKNOWN" (the key store, the registry or the directory gave no answer): exit 2 for
    true and UNKNOWN, BUSY too. Every source that says "stopped" is durable before this returns; the last act is a look.
    stop_held_by names every layer that holds the stop."""
    where, kind_of, found, unknown, here = 'STOP_SEEN_BY_STATUS', [None], set(), [], [NOBODY]
    steps = lambda state: [{'step': n, 'status': state.get(n, 'NOT_STARTED')}
                           for n in (KIND_STEPS[kind_of[0]] if kind_of[0] else [s['name'] for s in STEPS])]
    named = lambda e: safe_text(e if isinstance(e, Refused) else type(e).__name__)  # noqa: E731

    def look():
        """A stop seen, or None; a STOP file that cannot be looked at makes the answer UNKNOWN (round 20)."""
        try:
            return stop_sighted(d, where, found=tuple(found), of=here[0].place or here[0].own, who=here[0])
        except Refused:
            unknown.append('stop')
            return None
    look()  # round 18: before the lock, durable whatever follows

    def latch_of(which):
        """The latch, always asked for when a run is proven to be here (which(): the owners): a key store that does not answer is UNREADABLE, never NOT_READ. Every owner's latch
        is asked and, for a stop seen here, set; the answer is the one of the run of this place (else of this directory)."""
        try:
            here[0] = which()
            latched_now.update(latches(d, here[0], keystore(), look()))
            if any([x.startswith('UNREADABLE') for x in latched_now.values()]) or here[0].error is not None:
                unknown.append('latch')
            main = here[0].place or here[0].own
            if latched_now.get(main) == 'SET':
                found.add('KEY_STORE')
            return unread(here[0].error) if here[0].error is not None else latched_now.get(main, 'NOT_READ')  # no run yet, or nothing says which one: there is no latch to ask for
        except (Refused, OSError) as e:
            unknown.append('latch')
            return unread(e)

    def answered(out, latch):
        sighting, who = look(), here[0]
        lines, everyone = whose_stop(who, sighting, latched_now)
        out['stopped'] = ('UNKNOWN' if unknown else False) if sighting is None else True if everyone else NOT_FOR_EVERY_RUN
        # Round 22: with no run proven the marker is of this path alone; it does not go with a directory that is moved.
        layers = [] if sighting is None else [x if who.runs or x != 'MARKER' else 'MARKER_OF_THIS_PATH' for x in sighting.layers]
        if 'SET' in latched_now.values() and sighting is not None and 'KEY_STORE' not in layers:
            layers.append('KEY_STORE')
        if sighting is not None and (away(who) or not who.runs):
            out.update(lines)
        out['stop_held_by'] = [] if sighting is None else layers + (
            [] if sighting.durable or 'SET' in latched_now.values() else [NOTHING_DURABLE])
        return out
    latched_now = {}
    try:
        lock = RunLock(d, shared=True)
        lock.__enter__()
    except OSError as e:  # round 22 (L15): no answer
        unknown.append('directory')
        return answered({'stopped': None, 'chain': 'INVALID:RUN_DIR_UNREADABLE:' + type(e).__name__, 'tail': None, 'steps': steps({}), 'stop_latch': 'NOT_READ'}, 'NOT_READ')
    except Refused:
        try:  # the wait took up to STATUS_LOCK_WAIT_SECONDS: latch_of and answered look again
            m, _ = load_manifest(d)
            kind_of[0] = m['kind'] if m is not None else None
            latch = latch_of(lambda: owners(d, keystore()))
        except Refused as e:
            latch = unread(e)
            unknown.append('manifest')
        out = answered({'stopped': None, 'chain': 'BUSY', 'tail': None, 'steps': steps({}), 'stop_latch': latch}, latch)
        if out['stop_held_by']:
            out['stopped_because'] = 'not read: another command holds the run. Give `status` again when it has ended'
        return out
    try:
        m, m_sha, chain, state, tail, sitting1, wrong, repair, known, reserved, loaded_chain = None, None, [], {}, None, None, None, (), None, (), False
        try:
            try:
                m, m_sha = load_manifest(d)
                kind_of[0] = m['kind'] if m is not None else None
            except Refused as e:
                wrong = e  # said after what the key store and the file names say
            known = key_store_first(d, keystore())
            found.update({'CHAIN', 'KEY_STORE'} & set(known.seen.layers if known.seen is not None else ()))
            if wrong is not None:
                raise wrong
            chain = load_chain(d, m, m_sha)
            loaded_chain = True
            if m is not None and not chain.stopped:
                state_read(lambda: bound_here(d, m))  # round 20: what begin and close will say
            state, tail = chain_state(chain), chain.tail
            if chain.stopped:
                found.add('CHAIN')
            chain_ok = 'VALID' if tail == COMMITTED else 'UNCOMMITTED_TAIL:' + tail
            if tail == UNANCHORED_RECORD:
                chain_ok += ':STOP_NOT_ANCHORED:RUN_STOP_COMMAND_FIRST'
        except Refused as e:
            chain_ok = 'INVALID:' + credential_plan.shortened(safe_text(e), 200)
            try:
                repair = getattr(all_damage(e, d, known), 'more', ())
            except OSError:
                repair = getattr(e, 'more', ())
            unknown.append('chain')
        try:  # round 6b/7: the shared evidence registry's health, read under RegistryLock (never mid-claim)
            loaded = Run(d, m, m_sha, chain, known.key, keystore()) if known is not None and known.run_id is not None and m is not None and chain_ok == 'VALID' else None
            try:
                claims = registry_check(keystore(), create=False)[0]
            except Refused as e:
                raise registry_told(e, keystore(), None if m is None else m['target'], loaded) from None
            if loaded is not None:
                onetime_not_lost(keystore(), m['target'], claims, loaded)
                reserved = reserved_by(loaded)
            registry = 'VALID'
        except (Refused, OSError) as e:
            if str(e) == 'EVIDENCE_REGISTRY_BUSY':
                registry = 'BUSY'  # another run holds it longer than the lock wait: retry status (exit 3)
            else:  # BROKEN: every begin and close refuses until it is back as it was; UNREADABLE: no answer now
                registry = ('BROKEN:' if str(e) in REGISTRY_DAMAGE or str(e).startswith((LATCH_LOST, RECORD_GONE)) else 'UNREADABLE:') + credential_plan.shortened(named(e), 100)
                repair = repair or getattr(e, 'more', ())
                unknown.append('registry')
        if kind_of[0] == 'admission' and (known is None or known.anchor is None or known.anchor.split(':')[1] != m_sha):
            sitting1 = 'NOT_READ'  # round 22 (L5): nothing proves that this manifest is this run's, so its sitting 1 is not asked: the chain's refusal says it
            unknown.append('sitting1')
        elif kind_of[0] == 'admission':
            # Round 11 (rt-counterfeit vacuous-success-condition:1846): status of an admission run reads and verifies
            # its bound sitting-1 run (under sitting 1's shared lock); a binding that no longer holds is a stopped
            # admission run only if sitting 1 is stopped (round 22), else not known. Sitting 1 locked past the wait is BUSY (exit 3, retry).
            try:
                ok = sitting1_binding(m['sitting1']['run_dir'], m['target']) == m['sitting1']
                sitting1 = 'VALID' if ok else 'BINDING_BROKEN:SITTING1_CHANGED'
            except Refused as e:
                if str(e) == 'SITTING1_LOCKED':
                    sitting1 = 'BUSY'
                elif sitting1_stops(str(e)):
                    sitting1 = 'BINDING_BROKEN:' + credential_plan.shortened(safe_text(e), 100)
                    found.add('SITTING1')
                else:
                    sitting1 = 'UNREADABLE:' + credential_plan.shortened(safe_text(e), 100)
                    unknown.append('sitting1')
            if sitting1 == 'BINDING_BROKEN:SITTING1_CHANGED':
                unknown.append('sitting1')
        latch = latch_of(lambda: known.who if known is not None else owners(d, keystore()))
        out = {'stopped': None, 'chain': chain_ok, 'tail': tail, 'kind': kind_of[0], 'steps': steps(state),
               'registry': registry, 'stop_latch': latch}
        if repair:
            out['repair'] = list(repair)
        if sitting1 is not None:
            out['sitting1'] = sitting1
        if kind_of[0] == 'sitting' and state.get('closed-configuration') == 'PASS':
            # Round 11b (D12): the deadline for control-activation and schedule-activation, from the recorded first due.
            try:
                due = (chain_facts(chain, 'closed-configuration') or {}).get('first_due_utc_seconds')
                out['control_schedule_activation_deadline'] = first_due_deadline(due)
            except Refused as e:
                out['control_schedule_activation_deadline'] = 'UNAVAILABLE:' + credential_plan.shortened(safe_text(e), 60)
        if known is not None and known.key is not None and m is not None:
            try:
                doubts = guard_doubts(types.SimpleNamespace(d=d, m=m, key=known.key))
            except Refused as e:
                doubts = unread(e)  # it says that they were not read: a doubt stops no run, so nothing else here depends on it
            if doubts:
                out['guard_doubts'] = doubts
        else:  # round 26 (rt-blackout BLACKOUT-8): without the manifest or the key none can be judged; that there are some is said all the same
            try:
                doubts = doubt_files(d)
            except Refused as e:
                out['guard_doubts'] = unread(e)
            else:
                if doubts:
                    gone = (known is None or known.key is None) and key_is_gone(d)
                    out['guard_doubts'] = 'UNREADABLE:' + ','.join(doubts) + (':THE_KEY_OF_THE_RUN_IS_GONE' if gone else ':THE_MANIFEST_OR_THE_KEY_OF_THE_RUN_GAVE_NO_ANSWER')
        answered(out, latch)
        if out['stop_held_by']:
            out['stopped_because'] = why_stopped(chain if loaded_chain else None, d, known)
            out.update(gone_back(chain, kind_of[0]) if loaded_chain else {})
        now = what_now(types.SimpleNamespace(chain=chain, m=m), kind_of[0], out['stopped']) if known is not None and kind_of[0] else types.SimpleNamespace(late=None, opened=None)
        if reserved:
            can = can_begin_here(loaded, reserved, out['stopped'], now.late)
            out['reserved_for_this_run'] = {'steps': reserved, 'can_begin_here': can, 'what_it_means': reservation_says(out['stopped'], now.late) if can is True or out['stopped'] is not False or now.late else
                                            'it is reserved for this run and not begun, but something in another directory speaks against its begin, or gave no answer. Its begin names that directory and begins nothing then'}
        if now.late is not None:
            out['too_late'] = now.late
        elif out['stopped'] is False and known is not None and kind_of[0]:
            out.update(may_begin_until(types.SimpleNamespace(chain=chain, m=m), dt.datetime.now(dt.timezone.utc)))
        held = None
        if out['stopped'] is False and known is not None and known.key is not None and m is not None and loaded_chain:
            with contextlib.suppress(Refused, OSError):  # no answer: guard_doubts says so
                held = held_by(types.SimpleNamespace(d=d, m=m, key=known.key, chain=chain))
        if held is not None:
            out['held_by'] = held  # round 30: what comes next is this, and nothing that an open step orders
        if now.opened is not None and out['stopped'] is False:
            # Round 20: a step that is begun although its command could not say so (a terminal gone, no answer): its actions again. Round 27: none when it is too late.
            s = BY_NAME[now.opened]
            out['open_step'] = {'step': now.opened, 'actions': [], **way_back(now.opened), 'next': 'nothing on Railway: do none of the actions that are not done yet. It is too late (' + now.late['code'] + '). ' + now.late['how']} if now.late is not None else {
                'step': now.opened, 'actions': [], **way_back(now.opened), 'next': held['how']} if held is not None and held['code'] == DONE_BY_HAND else {
                'step': now.opened, 'actions': actions_of(now.opened, kind_of[0]), **way_back(now.opened), 'next': next_of(now.opened, writer_word(chain, d)),
                **({'before_you_commit': NO_COMMIT_HERE if nothing_to_commit(types.SimpleNamespace(chain=chain), now.opened) else note_the_time(now.opened)} if now.opened in COMMITTED_STEPS else {})}
        # Round 12 (rt-inquisitor claim-falsified:1927): the run line only for a run whose every check READ as valid:
        # the registry VALID and, for an admission run, the sitting-1 binding VALID (never while either is BUSY).
        if (kind_of[0] and out['stopped'] is False and chain_ok == 'VALID' and registry == 'VALID' and sitting1 in (None, 'VALID')
                and latch == 'NOT_SET'
                and all(state.get(n) == 'PASS' for n in KIND_STEPS[kind_of[0]])):
            out['run'] = 'SITTING1_COMPLETE' if kind_of[0] == 'sitting' else 'ADMISSION_RUN_COMPLETE'
        return out
    finally:
        lock.__exit__()

# ------------------------------------------------------------------------------------------------ expected sets
def templates():
    """phase_templates built from the snapshot bytes the run manifest pins (no second read of the disk)."""
    return pt.templates(read_text=gate5_text)

def phase_roles():
    """Service roles each phase touches, derived from phase_templates (pinned by the code manifest)."""
    out = {}
    for p in templates()['phases']:
        roles = set()
        for o in p.get('operations', []):
            a = o['arguments']
            m = re.fullmatch(r'<service-id:([a-z-]+)>', a.get('serviceId', ''))
            roles.add(m.group(1) if m else a.get('name'))
        out[p['name']] = roles
    return out

def expected_staged(step_name):
    roles = phase_roles()
    if step_name.startswith('owner-activation:'):
        o = step_name.split(':', 1)[1]
        need(o in roles['owner-activation'], 'STAGED_STEP_UNKNOWN')
        return {o}
    phase = {'closed-configuration': 'closed-configuration', 'ledger-switch': 'ledger-switch', 'routing': 'routing',
             'owner-limits': 'owner-limits', 'control-activation': 'control-activation'}.get(step_name)
    need(phase is not None, 'STAGED_STEP_REQUIRED')
    return roles[phase]

# ---- round 30, option B: what the supervisors say in Railway's log (r30/INTERFACE.md; the words: deploy/docker/maintenance/cold/supervisor_log.py). A close of an activation rests on these lines alone: /health answers 200 for a closed
# owner and for a coordinator that never opens, and Railway's word says only that a program runs.
LOG_ROW = frozenset({'deployment_id', 'deployment_created_at', 'captured_at', 'lines'})
LOG_LINE = re.compile(r'(\A|.*\s)ZBM_BACKUP (\{.*\})\s*')
# Round 32 (rt-counterfeit R32-CF2): the reasons that can stand in the FIRST line of a deployment: a log that begins with another one was copied newest first, or not from its start on. By the programs (owner.py, coordinator.py, admin_entrypoint.py).
LOG_BEGINS = {'owner': re.compile('INTERRUPTED_WRITE_PUT_ASIDE|NEW|EARLIER_RUN(_LEFT_IN_ORDER)?'), 'observer': re.compile('ARMED'),
              'coordinator': re.compile('INTERRUPTED_WRITE_PUT_ASIDE|FIRST_START|START_OVER|FOUND_OPEN|REOPEN_BY_PERSON|BACKUP_ENDED_.*|BACKUP_REFUSED_.*|BACKUP_BEGINS|STAYS_SHUT_(PHASE.*|RUN_NOT_IDLE|OPERATION_NOT_DONE|INTERRUPTED_WRITE|REARM_NOT_DONE|ADVANCE_NOT_DONE|THE_VOLUMES?_.*|OWNER_('
                                        + '|'.join(o.upper() for o in OWNER_ORDER) + ')_.*)')}
LOG_FIELDS = {'owner': ({'boot', 'fenced', 'member', 'phase', 'reason', 'who'}, {'boot', 'files', 'member', 'reason', 'who'}),  # the second: INTERRUPTED_WRITE_PUT_ASIDE, never the last line of a start
              'coordinator': ({'member', 'open', 'phase', 'reason', 'run', 'who'}, {'command', 'member', 'open', 'phase', 'reason', 'run', 'who'},  # command: what a person has to give first
                              {'due', 'member', 'open', 'phase', 'reason', 'run', 'stage', 'who'}),  # why the backup of a due was refused (round 4 of the programs)
              'observer': ({'expected_due', 'reason', 'who'}, {'reason', 'who'}, {'event', 'primary', 'provider_message_ids', 'reason', 'secondary', 'who'},
                           {'event', 'level', 'reason', 'who'}, {'event', 'reason', 'who'})}  # the last two: a trouble begins or changes its level, and it is over (round 5 of the programs)
LOG_REFUSED = {'member', 'phase', 'reason', 'who'}  # a program that did not start
ANOTHER_FIRST_DUE = 'THE_OBSERVER_IS_ARMED_FOR_ANOTHER_FIRST_DUE'  # why the observer does not start on a volume that an earlier start armed
BOOT = re.compile('[0-9a-f]{32}')
TEST_EVENT = re.compile('test-[0-9]{4}')

def supervisor_lines(logs, services):
    """{service: its lines, read} of supervisor_logs: exactly these services, each line whole and its own. A program that refused to start is a refusal here."""
    need(type(logs) is dict and set(logs) == set(services), 'SUPERVISOR_LOG_SERVICES', lambda: [{'the_file_must_hold': list(services)}])
    out = {}
    for name in services:
        row, who, said, times = logs[name], 'owner' if name in OWNER_ORDER else name, [], []
        need(type(row) is dict and set(row) == LOG_ROW and instant_of(row['captured_at']) is not None and type(row['lines']) is list and 0 < len(row['lines']) <= 200 and type(row['deployment_id']) is str and instant_of(row['deployment_created_at']) is not None,
             'SUPERVISOR_LOG_ROW:' + name)
        for number, text in enumerate(row['lines'], 1):
            found = LOG_LINE.fullmatch(text) if type(text) is str else None
            try:
                line = strict_json(found[2].encode(), 'SUPERVISOR_LOG')[1] if found else None
            except Refused:
                line = None
            if type(line) is dict and type(line.get('cause')) is str:  # round 7 of the programs: free text beside a word (an answer that was lost, and how). Nobody judges by it and no screen shows it
                line = {k: v for k, v in line.items() if k != 'cause'}
            if type(line) is dict and line.get('reason') == 'STAYS_SHUT_REARM_NOT_DONE':  # round 14 of the programs: what broke, at which service, and what to do. Also only for the person who reads the log
                line = {k: v for k, v in line.items() if k not in ('broke', 'at', 'then') or type(v) is not str}
            if type(line) is not dict or not all(k in line for k in ('who', 'reason')) or set(line) not in (*LOG_FIELDS[who], LOG_REFUSED):
                raise refused_with('SUPERVISOR_LOG_LINE:' + name, [{'line': number, 'it_is': credential_plan.outside(text)}])
            need(line['who'] == who and (who != 'owner' or line['member'] == name), 'SUPERVISOR_LOG_OF_ANOTHER:' + name)
            need(line['reason'] != ANOTHER_FIRST_DUE, 'OBSERVER_VOLUME_KEEPS_ANOTHER_FIRST_DUE')
            if set(line) == LOG_REFUSED:
                raise refused_with('SUPERVISOR_DID_NOT_START:' + name, [{'its_reason': credential_plan.outside(line['reason'])}])
            need(who != 'owner' or type(line['boot']) is str and BOOT.fullmatch(line['boot']) is not None and type(line.get('fenced', False)) is bool, 'SUPERVISOR_LOG_ROW:' + name)
            said.append(line)
        in_the_order_of_a_log(name, who, row, said, line_times(name, row))
        out[name] = said
    return out

LOG_TIME = re.compile(r'([0-9]{4}-[0-9]{2}-[0-9]{2})[T ]([0-9]{2}:[0-9]{2}:[0-9]{2})(?:[.,]([0-9]{1,9}))? ?(Z|[+-][0-9]{2}:?[0-9]{2})?')

def line_times(name, row):
    """The time before each line, or [] where no line has one. Round 33 (rt-counterfeit R33-CF1): what stands before a line is a time that is understood to the last digit, or nothing: one that could not be read was dropped without
    a word, and then nobody looked at the order. Digits behind the microseconds are cut, never rounded."""
    out = []
    for number, text in enumerate(row['lines'], 1):
        before = LOG_LINE.fullmatch(text)[1].strip()
        m = LOG_TIME.fullmatch(before)
        try:
            at = instant(canonical_instant('%sT%s.%s%s' % (m[1], m[2], (m[3] or '0')[:6], m[4] if m[4] == 'Z' else m[4][:3] + ':' + m[4][-2:]))) if m is not None and m[4] is not None else None
        except Refused:
            at = None  # no such day or hour
        need(not before or at is not None, 'SUPERVISOR_LOG_TIME:' + name, lambda number=number, before=before, m=m: [{
            'line': number, 'before_it': credential_plan.outside(before), 'why': 'it is a time without a zone' if m is not None and m[4] is None else 'it is no time that can be read'}])
        out.append(at)
    bare = [n for n, at in enumerate(out, 1) if at is None]
    need(not bare or len(bare) == len(out), 'SUPERVISOR_LOG_TIME:' + name, lambda: [{'line': bare[0], 'before_it': '', 'why': 'other lines of this log have a time'}])
    return [] if bare else out

def order_not_proven(logs):
    """The end of the note of a close, for the logs that were given without the times of their lines."""
    bare = sorted([n for n, row in logs.items() if not line_times(n, row)])
    return '; NOT PROVEN for ' + ', '.join(bare) + ': the lines were given without their times, so nobody saw that they are in their order and of this deployment' if bare else ''

def in_the_order_of_a_log(name, who, row, said, times):
    """Oldest first and from the start on (round 32, rt-counterfeit R32-CF2). times: line_times; they belong to the life of this deployment."""
    need(type(said[0]['reason']) is str and LOG_BEGINS[who].fullmatch(said[0]['reason']) is not None, 'SUPERVISOR_LOG_ORDER:' + name, lambda: [{'it_begins_with': credential_plan.outside(said[0]['reason'])}])
    for number, (before, at) in enumerate(itertools.pairwise(times), 2):
        need(before <= at, 'SUPERVISOR_LOG_ORDER:' + name, lambda number=number: [{'older_than_the_line_before_it': number}])
    made, read = instant(canonical_instant(row['deployment_created_at'])), instant(canonical_instant(row['captured_at']))
    for number, at in enumerate(times, 1):
        need(made - dt.timedelta(seconds=1) < at <= read + CAPTURE_SKEW, 'SUPERVISOR_LOG_OF_ANOTHER_DEPLOYMENT:' + name, lambda number=number, at=at: [{'line': number, 'its_time': stamp(at), 'this_deployment_was_made': stamp(made), 'you_read_it': stamp(read)}])

def last_line(line):
    return [{'its_last_line': {k: credential_plan.outside(line[k]) if type(line[k]) is str else line[k] for k in ('phase', 'fenced', 'open', 'reason') if k in line}}]

# Round 31 (rt-counterfeit R31-CF1): the last words that a close accepts, and no other: a word that nobody judged is a refusal. The programs say "open": true together with STAYS_SHUT_, so the word counts, not only the two flags.
# An owner says why it opened: PUBLISH at a first start; after a reopening the word it came up with is still there. test_gate5_runner2_round31_words turns red when the programs learn a word that is not judged there.
SHUT_AND_NEW = ('NEW',)
OWNER_OPEN_WORDS = ('PUBLISH', 'EARLIER_RUN', 'EARLIER_RUN_LEFT_IN_ORDER')
COORDINATOR_OPEN_WORDS = ('OPENED', 'FOUND_OPEN')
OBSERVER_LAST_WORDS = ('ALERT', 'ALERTS_GO_ON')

def owner_is_closed(logs, owner):
    """The boot of an owner whose supervisor runs, shut and never used: CLOSED, not fenced, NEW."""
    line = supervisor_lines(logs, (owner,))[owner][-1]
    need(line.get('phase') == 'CLOSED' and line.get('fenced') is False and line['reason'] in SHUT_AND_NEW, 'OWNER_NOT_CLOSED_AND_NEW:' + owner, lambda: last_line(line))
    return line['boot']

def coordinator_is_open(lines):
    line = lines[-1]
    shown = [{**x, 'service': credential_plan.outside(line['member'])} if type(line.get('member')) is str else x for x in last_line(line)]  # several, with commas between them (round 6 of the programs)
    its_open = line['phase'] == 'OPEN' and line['open'] is True and type(line['reason']) is str
    need(not (its_open and line['reason'].startswith('NO_BACKUP_CAN_BEGIN_')), 'NO_BACKUP_CAN_BEGIN', lambda: shown)  # all six are open, and yet the first backup would not come
    need(its_open and line['reason'] in COORDINATOR_OPEN_WORDS, 'COORDINATOR_NOT_OPEN', lambda: shown)

def business_is_open(said):
    """{owner: its boot}, if the last lines of the coordinator and of all five owners say that they are open. said: supervisor_lines."""
    coordinator_is_open(said['coordinator'])
    for owner in OWNER_ORDER:
        its = said[owner][-1]
        need(its.get('phase') == 'OPEN' and its['fenced'] is False and its['reason'] in OWNER_OPEN_WORDS, 'OWNER_NOT_OPEN:' + owner, lambda its=its: last_line(its))
    return {owner: said[owner][-1]['boot'] for owner in OWNER_ORDER}

# Round 33 (rt-counterfeit R33-CF2): what the observer can tell beside its tests (schedule_state.py, the keys of its mails) -> (the word in the subject of that mail, what the mail says to do).
# Since round 5 of the programs the log says what stands: a line TROUBLE when it begins, when its level changes and when a deployment of the observer starts over it, and a line OVER when it ends. The last word on a key counts.
TROUBLES = {
    'APPLICATION_SAYS_ITS_STORE_IS_DAMAGED': ('DAMAGED', 'deploy that service again, then repair reopen: for that check all five are shut, and stay shut if the damage is real. If the business is in use, ask the coordinator of this project first'),
    'APPLICATION_DOES_NOT_ANSWER': ('NO_ANSWER', 'deploy that service again. If it does not open by itself within a minute: repair reopen'),
    'STORAGE_NOT_MEASURED': ('STORAGE', 'look at the log of that service, and deploy it again'),
    'STORAGE': ('STORAGE', 'no client before the storage release. Contact the coordinator of this project: the mail says what is near its limit, the store or the time that its copy takes'),
    'START': ('START AT RISK', 'deploy only what cannot wait. Contact the coordinator of this project: the mail says how full it is'),
    'SHUT': ('LOCKED', 'what the mail says: a command, or to wait and give none'), 'NOT_SETTLED': ('NOT_SETTLED', 'what the mail says: a command, or contact the coordinator of this project before anything is started anew'), 'NOT_HEARD': ('NOT_HEARD', 'look on Railway whether the coordinator service runs. If it has stopped, deploy it again. If it runs, leave it alone and contact the coordinator of this project'),
    'WOULD_NOT_START_AGAIN': ('WOULD NOT START AGAIN', 'let every service run as it runs: the business stays open only as long as nobody starts one anew. Contact the coordinator of this project: the mail names a list, and what is done with it is the decision of the founder'),
    'NEW_MONEY_IS_HELD': ('NEW MONEY IS HELD', 'this belongs to a recovery, not to a sitting. Contact the coordinator of this project'),
    'NEW_MONEY_IS_HELD_BOOKS_AND_STRIPE_DISAGREE': ('NEW MONEY IS HELD', 'this belongs to a recovery, not to a sitting. Contact the coordinator of this project'),
    'BOOKS_AND_STRIPE_DIFFER': ('BOOKS AND STRIPE DIFFER', 'this belongs to a recovery, not to a sitting. Contact the coordinator of this project'),
    'NOBODY_COMPARES_BOOKS_AND_STRIPE': ('NOBODY COMPARES', 'this belongs to a recovery, not to a sitting. Contact the coordinator of this project'),
    'THE_WATCH_AFTER_THE_RECOVERY_IS_OVER': ('RECOVERY IS OVER', 'this belongs to a recovery, not to a sitting. Contact the coordinator of this project'),
    'BOOKS_AND_STRIPE_ARE_NOT_COMPARED': ('BOOKS NOT COMPARED', 'this belongs to a recovery, not to a sitting. Contact the coordinator of this project'),
    'INVOICES_ARE_HELD': ('INVOICES TO LOOK AT', 'this belongs to a recovery, not to a sitting. Contact the coordinator of this project'),
    'WHO_ASKED_FOR_A_PAGE_CANNOT_BE_READ': ('WHO WAITS FOR US', 'this belongs to a recovery, not to a sitting. Contact the coordinator of this project'),
    'CLIENTS_WERE_TOLD_THAT_WE_CONTACT_THEM': ('PAGES WAIT FOR YOUR WORD', 'this belongs to a recovery, not to a sitting. Contact the coordinator of this project'),
    'PAGES_CAN_STILL_BE_PAID': ('PAGES ARE OPEN', 'this belongs to a recovery, not to a sitting. Contact the coordinator of this project'),
    'A_PAYMENT_HAS_NO_INVOICE': ('NO PAYMENT PAGES', 'this belongs to a recovery, not to a sitting. Contact the coordinator of this project'),
    'INVOICES_WHOSE_MONEY_DOES_NOT_ADD_UP': ('LOOK AT THESE INVOICES', 'this belongs to a recovery, not to a sitting. Contact the coordinator of this project'),
    'THE_DOOR_COULD_NOT_BE_TOLD': ('THE DOOR IS NOT TOLD', 'this belongs to a recovery, not to a sitting. Contact the coordinator of this project'),
    'MONEY_BELONGS_TO_NO_INVOICE': ('PAID TWICE', 'this belongs to a recovery, not to a sitting. Contact the coordinator of this project'),
    'A_PAYMENT_IS_SETTLED_BY_A_PERSON': ('SETTLED BY YOUR WORD', 'this belongs to a recovery, not to a sitting. Contact the coordinator of this project'),
    'THE_RECORD_AT_THE_DOOR_IS_NOT_WHOLE': ('THE BUSINESS WAITS FOR YOU', 'this belongs to a recovery, not to a sitting. Contact the coordinator of this project'),
    'RECOVERY_BEGUN': ('RECOVERY HAS BEGUN', 'this belongs to a recovery, not to a sitting. Contact the coordinator of this project'),
    'NOBODY_KNOWS_WHETHER_IT_WOULD_START_AGAIN': ('NOBODY KNOWS', 'contact the coordinator of this project. Until then put in no other volume and start nothing anew'),
    'A_PART_OF_ITS_REPORT_WAS_NOT_UNDERSTOOD': ('A PART WAS NOT UNDERSTOOD', 'contact the coordinator of this project. Until then put in no other volume and start nothing anew'),
    'IT_IS_OPEN_ON_AN_OLDER_VOLUME': ('OLDER VOLUME', 'contact the coordinator of this project. Until then put in no other volume and start nothing anew'),
    'A_VOLUME_LACKS_WHAT_WAS_SEEN_ON_IT': ('OLDER VOLUME', 'contact the coordinator of this project. Until then put in no other volume and start nothing anew'),
    'NOBODY_CAN_READ_WHAT_WAS_SEEN_ON_THE_VOLUMES': ('BOTH COPIES ARE BAD', 'contact the coordinator of this project. Until then put in no other volume and start nothing anew'),
    'ONE_COPY_OF_WHAT_WAS_SEEN_ON_THE_VOLUMES_COULD_NOT_BE_READ': ('A COPY IS BAD', 'contact the coordinator of this project. Until then put in no other volume and start nothing anew'),
    'THE_DAILY_LOOK_FAILS': ('A LOOK FAILS', 'contact the coordinator of this project. Until then put in no other volume and start nothing anew'),
    'DOWN': ('LOCKED', 'wait until the work that is under way has ended; the next mail then names the command'),
    'BLOCKED': ('NO_BACKUP_POSSIBLE', 'what the mail says: it names the reason and one command. The business is open, only the next backup cannot begin'),
    'NO_BACKUP': ('BACKUP_FAILED', 'contact the coordinator of this project'), 'ARCHIVE_FULL': ('ARCHIVE_FULL', 'contact the coordinator of this project'),
    'RECOVERY_LOCKED': ('LOCKED', 'contact the coordinator of this project')}
DEPLOYS = ('APPLICATION_SAYS_ITS_STORE_IS_DAMAGED', 'APPLICATION_DOES_NOT_ANSWER', 'STORAGE_NOT_MEASURED', 'START')  # their advice names a deployment
OWN_VOLUME = {'coordinator': 'nothing can be written there: no backup, and no reopening. The mail may also name the time that a copy takes: at its limit every backup fails', 'observer': 'nobody can be mailed'}
FOR_INFORMATION = ('OPENED_BY_ITSELF:', 'BACKUP_DONE:')  # mails about something good: a restart that ended by itself, and each good backup (round 15 of the programs: one mail with its place)
FILLS_UP = ('STORAGE', 'START')  # their level is HALF, URGENT or FULL; at HALF (half of the limit) the step may close, and the note names it

def what_it_asks(key):
    """(the word in the subject of the mail of this key, what that mail says to do)."""
    head, _, rest = key.partition(':')
    if rest.startswith('GOOD_LOCATOR_NOT_KNOWN'):
        return 'LOCATOR', 'keep the volume of the coordinator; contact the coordinator of this project'
    if head == 'STORAGE' and rest in OWN_VOLUME:  # not a store of a client: round 35 (rt-counterfeit R35-CF4)
        return 'STORAGE', 'contact the coordinator of this project: the own volume of that service fills up. When it is full, ' + OWN_VOLUME[rest]
    word, advice = TROUBLES.get(head, ('UNKNOWN', 'nobody has judged this word: contact the coordinator of this project'))
    if head == 'NEW_MONEY_IS_HELD' and rest.endswith(':NO_YES'):  # a mail of its own, with the opposite name
        word = 'NEW MONEY IS NOT HELD'
    if head in DEPLOYS:
        advice += '. ' + UNDER_WAY_FIRST
    return {'OVERDUE': 'OVERDUE', 'MISSING': 'MISSING_TRIGGER'}.get(rest.rpartition(':')[2], word) if head == 'NO_BACKUP' else word, advice

def what_stands(lines):
    """({key: (its line, its level)}, [what was told for information]) since the last ARMED: a trouble stands until its line OVER."""
    stands, noted = {}, []
    for n, x in list(enumerate(lines, 1))[armed_at(lines) + 1:]:
        key, why = x.get('event'), x['reason']
        if key is None or why == 'ALERT' and is_a_test(key):
            continue
        key = key if type(key) is str else repr(key)
        if why == 'ALERT' and key.startswith(FOR_INFORMATION):  # it has neither line
            noted.append(key)
        elif why == 'OVER':
            stands.pop(key, None)
        elif why == 'TROUBLE' or key not in stands:  # a mail about something of which no line says that it began: it stands
            stands[key] = (n, x.get('level'))
    return stands, noted

def is_a_test(key):
    return type(key) is str and TEST_EVENT.fullmatch(key) is not None

def observer_troubles(lines):
    """[what the observer told beside its tests and what may stand], for the note. A trouble that stands is a refusal with the word and the advice of its mail."""
    stands, noted = what_stands(lines)
    half = [k for k, (_, level) in stands.items() if level == 'HALF' and k.partition(':')[0] in FILLS_UP]
    bad = [{'line': n, 'it_told': credential_plan.outside(k), 'subject_of_its_mail': what_it_asks(k)[0], 'what_to_do': what_it_asks(k)[1]} for k, (n, _) in stands.items() if k not in half]
    if bad:
        word = bad[0]['subject_of_its_mail'].replace(' ', '_')
        raise refused_with('THE_OBSERVER_TOLD_A_TROUBLE:' + word, bad)
    return [credential_plan.shortened(k, 80) for k in dict.fromkeys(noted)] + [k + ' (at half of its limit)' for k in half]

def armed_at(lines):
    """Where the last line ARMED stands: with it a start of the observer begins, and it tells anew what stands."""
    armed = [n for n, x in enumerate(lines) if x['reason'] == 'ARMED' and 'expected_due' in x]
    need(armed, 'OBSERVER_NOT_ARMED')
    return armed[-1]

def observer_is_armed(lines, due):
    for_due = lines[armed_at(lines)]['expected_due']
    need(for_due == due, 'OBSERVER_ARMED_FOR_ANOTHER_DUE', lambda: [{'armed_for': for_due if is_int(for_due) else None, 'recorded': due}])

def observer_has_told(lines, receipt):
    """Since the last ARMED a test alert was accepted for both addresses, and the observer can still send."""
    tests = [x for x in lines[armed_at(lines) + 1:] if 'primary' in x and is_a_test(x['event'])]
    need(tests and taken(tests[-1]), 'TEST_ALERT_NOT_ACCEPTED', lambda: [its_mail(x) for x in tests[-1:]])
    need(type(tests[-1]['provider_message_ids']) is list and receipt in tests[-1]['provider_message_ids'], 'ALERT_RECEIPT_NOT_OF_THE_TEST_ALERT')
    observer_can_tell(lines)

def taken(mail):
    return (mail['primary'], mail['secondary']) == ('ACCEPTED', 'ACCEPTED')

def its_mail(mail):
    return {'its_last_alert': {k: credential_plan.outside(mail[k]) for k in ('event', 'primary', 'secondary')}}

def observer_can_tell(lines):
    """A positive proof that its mails arrive, since its last ARMED (round 36, rt-counterfeit R36-CF1: silence proves nothing): there is a mail, and the provider took the last one for both addresses. Round 35: and of a trouble that
    stands its own mail was taken since, or a test alert (a new start does not send again what was told within a day)."""
    since = list(enumerate(lines, 1))[armed_at(lines) + 1:]
    last = [x for _, x in since if 'primary' in x or 'event' not in x][-1:]
    need(not last or last[0]['reason'] in OBSERVER_LAST_WORDS, 'OBSERVER_CANNOT_TELL', lambda: [{'its_reason': credential_plan.outside(last[0]['reason'])}])
    mails = [(n, x) for n, x in since if 'primary' in x]
    need(mails, 'NO_MAIL_SINCE_ITS_LAST_START')
    need(taken(mails[-1][1]), 'THE_LAST_MAIL_DID_NOT_REACH_YOU', lambda: [its_mail(mails[-1][1])])
    waits = [(k, n) for k, (n, _) in what_stands(lines)[0].items() if not any([m >= n and taken(x) and (x['event'] == k or is_a_test(x['event'])) for m, x in mails])]
    need(not waits, 'THE_LAST_MAIL_DID_NOT_REACH_YOU', lambda: [{'line': n, 'no_mail_was_taken_since_for': credential_plan.outside(k)} for k, n in waits])

def observer_watches(lines, due):
    """Round 34 (rt-counterfeit R34-CF2): at schedule-activation, where no test alert is asked for: armed for the recorded first due, able to send, and no trouble stands. What it told and may stand, for the note."""
    observer_is_armed(lines, due)
    told = observer_troubles(lines)
    observer_can_tell(lines)
    return told

def also_told(told):
    return '; LOOK, the observer also told: ' + ', '.join(told) + '. What each asks of you stands in its mail' if told else ''

def all_are_open(logs, due, receipt):
    """Coordinator and five owners are open, the observer is armed for the recorded first due, and the test alert was taken for both addresses. Returns ({owner: its boot}, what else the observer told)."""
    said = supervisor_lines(logs, ('coordinator', 'observer', *OWNER_ORDER))
    boots = business_is_open(said)
    observer_is_armed(said['observer'], due)
    told = observer_troubles(said['observer'])
    observer_has_told(said['observer'], receipt)
    return boots, told

def began(lines):
    """What the log of the coordinator began with, as a word that can be compared: it has no boot of its own."""
    return sha(canonical(lines[0]))

def logs_of_their_deployments(run, logs, said):
    """Round 31 (rt-counterfeit R31-CF3): the lines are those of the deployment the row names. A new deployment begins a log of its own: no boot that an earlier step recorded, no first start told before. The same deployment still
    has the whole log: what was recorded of it stands there. Of the coordinator only the first start counts under a new deployment: two that found all open say the same."""
    for name, lines in said.items():
        for r in run.chain:
            facts = r['facts'] or {}
            was = ((facts.get('ids') or {}).get('deployment') or {}).get(name)
            boot, first = (facts.get('boots') or {}).get(name), facts.get('coordinator_log_began') if name == 'coordinator' else None
            if was is None or boot is None and first is None:
                continue
            same = was[0].casefold() == logs[name]['deployment_id'].casefold()
            its_own = [x for x in lines if (x.get('boot') == boot if boot is not None else began([x]) == first and (same or x['reason'] in ('FIRST_START', 'START_OVER')))]
            need(bool(its_own) == same, 'SUPERVISOR_LOG_OF_ANOTHER_DEPLOYMENT:' + name, lambda r=r, same=same: [{
                'an_earlier_step_recorded_other_lines_of_this_deployment' if same else 'these_lines_were_recorded_for_the_deployment_before': r['step']}])

# ------------------------------------------------------------------------------------------------ verifiers
# Per-step evidence beyond the staged-change readback (round 3). owner-activation:seo keeps its own kind (see the
# questions file, R3-Q2).
# Round 10 (B7; rt-revenant stale-state-accepted:1932 info): owner-activation (ledger, legal, compliance, finance) and
# control-activation evidence is a point-in-time readback of health/authentication (and the alert receipt) taken
# after the step's deploy: it carries captured_at, checked by fresh_capture against the step's UNKNOWN record.
STAGED_EXTRA = {'closed-configuration': frozenset({'backup_first_due_utc_seconds', 'converged_export',
                                                   'converged_values'}),  # round 12/13
                'control-activation': CONTROL_KEYS,  # captured_at: STAGED_KEYS (round 17)
                **{'owner-activation:' + o: OWNER_LOG_KEYS for o in OWNER_ORDER}}
# The steps whose staged readback also carries health: its capture refusal keeps its documented code, HEALTH_NOT_FRESH.
HEALTH_STEPS = ('control-activation', *('owner-activation:' + o for o in OWNER_ORDER))

DATA_PATH_NAME = freeze_plan.DATA_PATH_NAME  # round 14: one rule, shared with the frozen plan's delete operations
# Round 13 (CONVERGE = full comparison): the settings the plan's closed-configuration update_service sets, as the
# export shows them (limits {memoryGB, vCPUs} as memoryBytes = memoryGB * 10^9 and cpu = vCPUs; cronSchedule None =
# absent). Every other deploy setting keeps its preserved (baseline) value.
CONVERGE_SETTINGS = ('startCommand', 'restartPolicyType', 'drainingSeconds', 'overlapSeconds')
EMPTY_DOMAINS = {'serviceDomains': [], 'customDomains': []}

STAGED_OVER_HOW = ('by this export these names are live with the values the writer set, and a change is staged over them. Most of those values were generated: nobody knows them, and committing the staged '
                   'change would replace them. Do not commit. Look at each on Railway. It is live: discard its staged change, stage nothing in its place, and make the export again. It is only staged and not '
                   'live: variableNames holds the names that are live, so take it out of variableNames there. If you cannot tell which: commit nothing and contact the coordinator')
OWN_CHANGES_WAIT = ('this export was made while changes were still staged. Look at them on Railway: if they are the changes of this step, they must be committed: note the time just before (committed_at), commit '
                    'them, deploy the services, then make the export and the readbacks again. What does not belong to this step: discard it, never commit it')

def export_for(ev, frozen, after, now, code, skew_after=False, portal_names=(), staged=None, kind='sitting'):
    """Round 12/13: a production export read through the ONE export model (freeze_plan.check_baseline, kind sitting, or
    admission for production after all of sitting 1,
    the pinned topology), captured after `after` (fresh_capture: <code>_NOT_FRESH; with skew_after, more than
    CAPTURE_SKEW after it: <code>_NOT_AFTER_BEGIN or _NOT_AFTER_LAST_RECORD), on exactly the plan's target: project, environment, every service
    id, every volume id and its attachment (<code>_NOT_PLAN_TARGET)."""
    need(type(ev) is dict, code + '_SCHEMA')
    try:
        model = freeze_plan.check_baseline(ev, kind, json.loads(gate5_text('topology_plan.json')), portal_names,
                                           staged)
    except freeze_plan.Refused as e:
        named = {'BASELINE_PORTAL_NOT_EMPTY': code + '_PORTAL_NOT_EMPTY'}
        own = code == 'CONVERGED' and str(e) in ('BASELINE_STAGED', 'STAGED_CHANGES_PRESENT')
        r = Refused('SECRET_COMMIT_' + str(e) if str(e).startswith('STAGED_INCOMPLETE:') else named.get(str(e), str(e)))
        r.more = [{'how': OWN_CHANGES_WAIT}] if own else list(getattr(e, 'more', ()))
        raise r from None
    except (KeyError, TypeError, AttributeError, ValueError, IndexError, OverflowError, RecursionError):
        raise Refused(code + '_SCHEMA') from None
    t = fresh_capture(ev['captured_at'], after, now, code)
    if skew_after:
        need(t > dt.datetime.fromisoformat(after) + CAPTURE_SKEW,
             code + ('_NOT_AFTER_BEGIN' if code == 'CONVERGED' else '_NOT_AFTER_LAST_RECORD'))
    tg = plan_target(frozen)
    need(model['project']['id'] == tg['project_id'] and model['environment']['id'] == tg['environment_id']
         and {n: s['id'] for n, s in model['services'].items()} == tg['services']
         and {n: v['id'] for n, v in model['volumes'].items()} == tg['volumes']
         and all(v['serviceId'] == tg['services'][n] for n, v in model['volumes'].items()), code + '_NOT_PLAN_TARGET')
    return model

def converge_target():
    """Round 12/13: role -> the plan's closed-configuration target, from phase_templates (the pinned bytes): image,
    deploy settings as an export shows them (startCommand None where the plan sets none, D03; cpu/memoryBytes from
    limits; cronSchedule None = absent), variable names and their (non-secret) values."""
    out = {}
    phase = next(p for p in templates()['phases'] if p['name'] == 'closed-configuration')
    for o in phase['operations']:
        a = o['arguments']
        role = re.fullmatch(r'<service-id:([a-z-]+)>', a['serviceId']).group(1)
        t = out.setdefault(role, {'image': None, 'settings': {'startCommand': None}, 'values': {}})
        if o['tool'] == 'connect_service_source':
            t['image'] = a['image']
        elif o['tool'] == 'update_service':
            t['settings'].update({k: a[k] for k in CONVERGE_SETTINGS if k in a})
            if 'limits' in a:
                t['settings'].update(cpu=a['limits']['vCPUs'], memoryBytes=int(round(a['limits']['memoryGB'] * 10 ** 9)))
            if 'cronSchedule' in a:
                t['settings']['cronSchedule'] = a['cronSchedule']
        elif o['tool'] == 'set_variables':
            t['values'].update(a['variables'])
    for t in out.values():
        t['set'] = set(t['values'])
    return out

def model_view(m):
    """The comparable view of one service of the export model (everything but its id; stagedChanges must be [] in
    every export the runner reads: check_baseline refuses STAGED_CHANGES_PRESENT)."""
    return {'source': dict(m['source']), 'deploy': dict(m['deploy']), 'build': dict(m['build']),
            'variableNames': sorted(m['variableNames']), 'domains': m['domains'], 'tcpProxies': m['tcpProxies'],
            'mounts': dict(m['mounts']), 'state': m['state'], 'latestDeployment': m['latestDeployment']}

EXPECTED_STEPS = ('baseline', 'new-resources', 'closed-configuration', 'secret-provision')
VOLUME_FIELDS = ('id', 'serviceId', 'mountPath', 'sizeMB', 'region', 'name', 'state')

# Round 16 (REDESIGN A; rt-inquisitor claim-falsified:2209, rt-counterfeit vacuous-success-condition:2467): ONE table
# of every field the comparison handles. comparison() walks it; compare() is its diffs; compare_note() (the PASS note)
# and comparison_rules_text() (the checklist's rules, pinned by a test) are GENERATED from it and from what
# comparison() actually compared. Round 17: so are the closed-configuration begin table and every export-based note
# (export_note); a test pins that nothing else calls compare_note and that no export is compared elsewhere.
# (scope, field, diff label, kind): kind 'eq' (equal), 'keys' (deploy: per key), 'names' (missing/extra names),
# 'expected-only' (compared only where the expected state carries it: latestDeployment, client-portal in a sitting
# run). A field listed in freeze_plan.NULLABLE_FIELDS may be null = not reported (see comparison()).
FIELD_SPECS = (
    ('service', 'source', 'source', 'eq'),
    ('service', 'build', 'build', 'eq'),
    ('service', 'deploy', 'deploy', 'keys'),
    ('service', 'variableNames', 'names', 'names'),
    ('service', 'domains', 'domains', 'eq'),
    ('service', 'tcpProxies', 'tcp', 'eq'),
    ('service', 'mounts', 'mounts', 'eq'),
    ('service', 'state', 'state', 'eq'),
    ('service', 'latestDeployment', 'latestDeployment', 'expected-only'),
    *[('volume', f, f, 'eq') for f in VOLUME_FIELDS],
    *[('environment', f, f, 'eq') for f in ('region', 'buckets', 'sharedVariableNames', 'workspaceName',
                                            'isEphemeral')],
)
NOT_REPORTED = 'not reported by the export (null on both sides)'
EXPECTED_ONLY_REASON = 'changes with every deploy (compared only for client-portal in a sitting run: null)'

def nullable(scope, field):
    return scope + '.' + field in freeze_plan.NULLABLE_FIELDS

def expected_after(step, frozen, facts):
    """Round 13/14/16: the FULL expected state of all 12 services, 7 volumes and the environment after `step`, in the
    export model's comparable shape. Start: the frozen preserve (source, build, deploy, names, domains, TCP proxies,
    mounts, service state; volume id, attachment, path, size, region, name, state; preserve_env). step 'baseline':
    that state. After production-branch-repoint (facts present): the 4 repo services on DarksiedCEO/zbm-zbc branch
    production. step 'new-resources' (ADOPT): that state with client-portal EMPTY (D01: no source, variables, domains,
    TCP, mounts, settings) and no deployment (latestDeployment null). step 'closed-configuration' (CONVERGE): plus,
    for each closed-configuration role, the plan image, the plan's settings and names = preserved names | target
    names minus retired data-path names. step 'secret-provision' (round 17): plus exactly the names the writer recorded."""
    need(step in EXPECTED_STEPS, 'EXPECTED_STEP')
    t = plan_target(frozen)
    svc = {}
    for n in t['services']:
        p = frozen['preserve'][n]
        vol = p.get('volume')
        svc[n] = {'source': dict(p.get('source') or {}), 'deploy': dict(p.get('deploy') or {}),
                  'build': dict(p['build']), 'variableNames': list(p['variableNames']),
                  'domains': p['domains'], 'tcpProxies': p['tcpProxies'],
                  'mounts': {vol['id']: vol['mountedOn']['mountPath']} if vol else {}, 'state': p['state']}
    if step != 'baseline' and facts.get('production-branch-repoint') is not None:
        for n in pt.REPO_SOURCED:
            svc[n]['source'] = {'repo': pt.REPO, 'branch': pt.PRODUCTION_BRANCH}
    if frozen.get('kind') == 'sitting':
        svc['client-portal']['latestDeployment'] = None  # round 17: from the baseline step on (D01)
    if step != 'baseline':
        portal_platform = {k: v for k, v in svc['client-portal']['deploy'].items()
                           if k in freeze_plan.PLATFORM_DEPLOY_KEYS}  # platform defaults, pinned unchanged
        svc['client-portal'] = {'source': {}, 'deploy': portal_platform, 'build': svc['client-portal']['build'],
                                'variableNames': [], 'domains': EMPTY_DOMAINS, 'tcpProxies': [], 'mounts': {},
                                'state': svc['client-portal']['state'], 'latestDeployment': None}
    if step in ('closed-configuration', 'secret-provision'):
        for role, tt in converge_target().items():
            e = svc[role]
            e['source'] = {'image': tt['image']}
            for k, v in tt['settings'].items():
                if v is None:
                    e['deploy'].pop(k, None)
                else:
                    e['deploy'][k] = v
            e['variableNames'] = sorted((set(e['variableNames']) - set(freeze_plan.retired_names(e['variableNames'],
                                                                                                    tt['set'])))
                                        | tt['set'])
    if step == 'secret-provision':
        for slot in written_names(facts.get('secret-provision')):
            role, _, name = slot.partition('.')
            need(role in svc, 'WRITER_STATE_SCHEMA')
            svc[role]['variableNames'] = sorted(set(svc[role]['variableNames']) | {name})
    for e in svc.values():
        e['variableNames'] = sorted(e['variableNames'])
    vols = {}
    for n, i in t['volumes'].items():
        raw = frozen['preserve'][n]['volume']
        vols[n] = {'id': i, 'serviceId': t['services'][n], 'mountPath': raw['mountedOn']['mountPath'],
                   'sizeMB': raw['sizeMB'], 'region': raw['region'], 'name': raw['name'], 'state': raw['state']}
    return {'services': svc, 'volumes': vols, 'env': dict(frozen['preserve_env'])}

PORTAL_DOMAIN_PORT = ':8480'  # phase_templates: generate_domain targetPort of the portal
PORTAL_UNKNOWN = {'image': '<approved-public-portal-digest>', 'domain': '<Railway-returned-portal-domain>' + PORTAL_DOMAIN_PORT}

def apply_operation(e, tool, a):
    """One frozen plan operation applied to a service of the expected state (export model shape, names only)."""
    if tool == 'connect_service_source':
        e['source'] = {k: a[k] for k in ('repo', 'branch', 'image') if k in a}
    elif tool == 'set_variables':
        e['variableNames'] = sorted(set(e['variableNames']) | set(a['variables']))
    elif tool == 'delete_variables':
        e['variableNames'] = sorted(set(e['variableNames']) - set(a['names']))
    elif tool == 'update_service':
        for k in set(a) - {'projectId', 'environmentId', 'serviceId', 'staged', 'skipDeploys'}:
            if k == 'limits':
                e['deploy'].update(cpu=a[k]['vCPUs'], memoryBytes=int(round(a[k]['memoryGB'] * 10 ** 9)))
            elif a[k] is None:
                e['deploy'].pop(k, None)
            else:
                e['deploy'][k] = a[k]
    else:
        need(tool == 'generate_domain', 'PLAN_OPERATION_UNKNOWN')
        e['domains'] = {'serviceDomains': [PORTAL_UNKNOWN['domain']], 'customDomains': []}

def expected_end(frozen, facts, model):
    """Round 19 (class D): the state after ALL of sitting 1: after the writer (expected_after), plus every operation of the frozen
    phases that follow closed-configuration. Two values no plan knows, the portal's published image digest and the domain
    Railway gives it, are taken from the export when they have their form (a digest-pinned image; one <host>:8480 service
    domain, no custom one); in any other form the plan's placeholder stays and is a difference."""
    want = expected_after('secret-provision', frozen, facts)
    by_id = {i: n for n, i in plan_target(frozen)['services'].items()}
    names = [p['name'] for p in frozen['phases']]
    for p in frozen['phases'][names.index('closed-configuration') + 1:]:
        for o in p.get('operations', ()):
            role = by_id.get(o['arguments'].get('serviceId'))
            need(role is not None, 'PLAN_OPERATION_TARGET')
            want['services'][role].pop('latestDeployment', None)
            apply_operation(want['services'][role], o['tool'], o['arguments'])
    portal, shown = want['services']['client-portal'], model['services']['client-portal']
    image, domains = shown['source'].get('image'), shown['domains']
    if portal['source'] == {'image': PORTAL_UNKNOWN['image']} and type(image) is str and IMAGE_REF.fullmatch(image) is not None:
        portal['source'] = {'image': image}
    if (portal['domains'] == {'serviceDomains': [PORTAL_UNKNOWN['domain']], 'customDomains': []} and domains.get('customDomains') == []
            and len(domains.get('serviceDomains', [])) == 1 and domains['serviceDomains'][0].endswith(PORTAL_DOMAIN_PORT)):
        portal['domains'] = domains
    return want

END_STATE_KEYS = frozenset({'services', 'volumes', 'env', 'deployments'})

def comparable(model):
    """An export model as the comparison reads it, in plain JSON: recorded as sitting 1's end state and compared later. The
    deployments (they change with every deploy) are kept apart, to be shown."""
    services = {n: model_view(m) for n, m in model['services'].items()}
    deployments = {n: v.pop('latestDeployment') for n, v in services.items()}
    return json.loads(json.dumps({
        'services': services, 'volumes': {n: {f: v[f] for f in VOLUME_FIELDS} for n, v in model['volumes'].items()},
        'env': model['env'], 'deployments': deployments}))

def change_of(now, label):
    """A difference label of compare() as (service, field, new value): the value production has now, as the export shows it;
    'present' or 'absent' for a variable name; None when the export does not report it. Round 22: a deploy setting that is gone is a field of
    its own, deploy:<key>:removed, true: a start command can really be called absent."""
    parts = label.split(':')
    at = 2 if parts[0] == 'volume' else 1
    place, field = ':'.join(parts[:at]), ':'.join(parts[at:])
    scope = 'volume' if at == 2 else 'environment' if place == 'environment' else 'service'
    e = now['env'] if scope == 'environment' else now[scope + 's'][parts[at - 1]]
    head, _, key = field.partition(':')
    if head in ('names-missing', 'names-extra'):
        return place, field, 'absent' if head == 'names-missing' else 'present'
    if head == 'deploy':
        return (place, field, e['deploy'][key]) if key in e['deploy'] else (place, field + ':removed', True)
    source = next(f for sc, f, name, _ in FIELD_SPECS if sc == scope and name == head.removesuffix('-reported'))
    return place, field, e[source]

def approved_changes():
    """{(service, field): (new value, decision id)} of every change a RESOLVED decision names (freeze_plan.check_admission_changes)."""
    return {(c['service'], c['field']): (c['value'], d['id']) for d in decisions() if d['status'] == 'RESOLVED'
            for c in d.get('admission_changes', ())}

def may_be_named(change):
    """Whether the file of decisions takes this object at all: asked of its own check, so that nobody is told to add one that is refused there (round 25)."""
    try:
        freeze_plan.check_admission_changes({'id': 'D00-new', 'admission_changes': [change]}, set())
        return True
    except freeze_plan.Refused:
        return False

def changes_since(now, end):
    """Round 19 (class D; approved by Andre 2026-12-23): production now against sitting 1's recorded end state. Every difference must
    be named, with exactly its new value, by a RESOLVED decision; any other refuses and prints the entry to record. A value the
    export does not report cannot be approved. Returns the lines to show: each approved change, each approved change that is
    not in production, each deployment that is another one or has another status (judge_deployments decides whether it may)."""
    approved, seen, lines, unnamed = approved_changes(), set(), [], []
    for label in compare({**now, 'services': {n: {**v, 'latestDeployment': None} for n, v in now['services'].items()}}, end):
        place, field, value = change_of(now, label)
        ok, by = approved.get((place, field), (None, None))
        if value is not None and by is not None and canonical(ok) == canonical(value):
            seen.add((place, field))
            lines.append('changed since sitting 1, approved by %s: %s %s = %s' % (by, place, field, json.dumps(value, sort_keys=True)))
        else:
            unnamed.append({'service': place, 'field': field, 'value': value})
    if unnamed:
        raise refused_with('ADMISSION_UNNAMED_CHANGE:%d:%s:%s' % (len(unnamed), unnamed[0]['service'], labels_text([unnamed[0]['field']])), [
            {'changed_since_sitting1_without_a_decision': Whole(u) if may_be_named(u) else u, 'how': 'take a new export: this one does not report the value, and a value that '
             'is not reported cannot be approved' if u['value'] is None else 'no decision can hold this change as it is (its value is too long, or has characters a decision may not have): put it back as '
             'sitting 1 left it, or call the coordinator' if not may_be_named(u) else 'if Andre approves exactly this change, add this object to '
             'admission_changes of a RESOLVED decision in open_decisions.json, then freeze the admission plan again; otherwise put it '
             'back as sitting 1 left it'} for u in unnamed])
    lines += ['approved by %s but not found in production: %s %s' % (by, *k) for k, (_, by) in sorted(approved.items()) if k not in seen]
    told = lambda x: '%s %s' % (x['id'], x['status']) if x else 'none'  # noqa: E731
    return lines + ['deployment since sitting 1: %s %s, was %s' % (n, told(d), told(end['deployments'].get(n)))
                    for n, d in sorted(now['deployments'].items()) if told(d) != told(end['deployments'].get(n))]

def since_sitting1(raw, frozen):
    """What the baseline an admission plan is frozen from shows since sitting 1: its changes (changes_since), and its deployments judged as every
    export's are."""
    ev = freeze_plan.decode_baseline(raw)
    since = changes_since(comparable(freeze_plan.check_baseline(ev, 'admission')), frozen['sitting1']['end_state'])
    need(canonical_instant(ev['captured_at']) > canonical_instant(frozen['sitting1']['ended_at']), 'BASELINE_NOT_AFTER_SITTING_1:EXPORT_AGAIN')  # round 22 (A)
    known = known_before(frozen)
    ids_are_what_they_say(shown_ids('baseline', ev), known)
    judge_deployments(ev, known, frozen)
    return since

def written_names(facts):
    """The names the secret-provision PASS recorded (its facts), never empty."""
    names = facts.get('completed_names') if type(facts) is dict else None
    need(type(names) is list and names, 'WRITER_STATE_NOT_RECORDED')
    return names

def _entities(model, expected):
    """(scope, entity name, model view, expected view) for every compared entity, in a fixed order."""
    for n, e in sorted(expected['services'].items()):
        yield 'service', n, model_view(model['services'][n]), e
    for o, e in sorted(expected['volumes'].items()):
        yield 'volume', o, model['volumes'][o], e
    yield 'environment', None, model['env'], expected['env']

def _prefix(scope, entity):
    if scope == 'service':
        return entity + ':'
    return 'volume:' + entity + ':' if scope == 'volume' else 'environment:'

def comparison(model, expected):
    """Round 16: walk FIELD_SPECS over every entity. Returns {'diffs': [...], 'compared': {path: count},
    'not_compared': {path: [count, reason]}}. A nullable field (freeze_plan.NULLABLE_FIELDS) reported (non-null) on
    one side only is the diff <prefix><label>-reported; null on both sides is NOT compared (reason NOT_REPORTED).
    An 'expected-only' field is compared only where the expected state carries it."""
    diffs, compared, skipped = [], {}, {}

    def skip(path, why):
        c = skipped.setdefault(path, [0, why])
        c[0] += 1
    for scope, name, m, e in _entities(model, expected):
        pre = _prefix(scope, name)
        for sc, field, label, kind in FIELD_SPECS:
            if sc != scope:
                continue
            path = scope + '.' + field
            if kind == 'expected-only' and field not in e:
                skip(path, EXPECTED_ONLY_REASON)
                continue
            mv, ev = m.get(field), e.get(field)
            if nullable(scope, field):
                if (mv is None) != (ev is None):
                    diffs.append(pre + label + '-reported')
                    continue
                if mv is None:
                    skip(path, NOT_REPORTED)
                    continue
            compared[path] = compared.get(path, 0) + 1
            if kind == 'keys':
                diffs += [pre + label + ':' + k for k in sorted(set(mv) | set(ev)) if mv.get(k) != ev.get(k)]
            elif kind == 'names':
                have, want = set(mv), set(ev)  # round 17 (rt-siphon :2228): linear
                diffs += [pre + 'names-missing:' + x for x in ev if x not in have]
                diffs += [pre + 'names-extra:' + x for x in mv if x not in want]
            elif mv != ev:
                diffs.append(pre + label)
    return {'diffs': diffs, 'compared': compared, 'not_compared': skipped}

def compare(model, expected):
    """Every difference between an export model and an expected state (comparison()'s diffs), labelled
    <service>:<label>[:<name>] / volume:<owner>:<field> / environment:<field>, with -reported for a nullable field
    reported on one side only. stagedChanges / stagedChangeCount are never compared: any staged change is refused by
    check_baseline before this compare."""
    return comparison(model, expected)['diffs']

def staged_names_of(model):
    """['service.NAME'] of every name the export itself lists as staged (freeze_plan.check_baseline refuses any but the
    writer's own, and only begin of secret-commit accepts those)."""
    return sorted(n + '.' + x for n, s in model['services'].items() for x in s['stagedChanges'])

def labels_text(labels, most=200, sep=';'):
    """Round 22, rule 35 (K21): the labels of compare() for a person. They are our words but one: the name of a variable somebody gave production."""
    out = []
    for x in labels:
        ours, mark, name = x.partition('-extra:')  # names-extra, and the writer's trigger-extra
        out.append(ours + mark + credential_plan.outside(name) if mark else x)
    return credential_plan.shortened(sep.join(out), most)

def compare_note(model, expected):
    """Round 16: the PASS note, GENERATED from comparison(): exactly the fields compared (with how many entities) and
    exactly the fields not compared (with how many and why). Round 18: what is staged is stated from the export as given."""
    c = comparison(model, expected)
    done = ', '.join('%s (%d)' % (p, n) for p, n in c['compared'].items())
    left = ', '.join('%s (%d: %s)' % (p, n, why) for p, (n, why) in c['not_compared'].items())
    staged = staged_names_of(model)
    head = ('equal in every compared field' if not c['diffs']
            else str(len(c['diffs'])) + ' differences (' + labels_text(c['diffs'], 2000) + ')')
    return (head + '. compared: ' + done + '. not compared: ' + (left or 'nothing') + '. staged in the export: '
            + (str(len(staged)) + ' names, read as present: ' + ', '.join(staged) if staged else 'nothing'))

def export_words(ev):
    """Round 18 (rt-puppeteer forged_source): the free text an export carries, one quoted line each: its authority and its
    limitations. Their grammar has no quote, ';', ':', '=' or '|', so a text can neither leave its quotes nor imitate a
    line or a label of the runner."""
    who = ev.get('authority')
    return (['authority: ' + ('not stated' if who is None else '"' + who + '"')]
            + ['limitation: "' + x + '"' for x in ev.get('limitations', [])])

EXPORT_WORDS_ON_SCREEN = 3

def show_export_words(ev):
    """Round 28 (rt-puppeteer R27-PUP-2): what an export says in its own words, BEFORE the orders and every question of a begin or close, like the doubts: marked as not ours, each cut at 80 characters, the first few; the rest
    is counted. Whole they stand in the file, and in the note of the record."""
    if ev:
        limits = ev.get('limitations') or []
        show(json.dumps({'export_says': {'authority': 'not stated' if ev.get('authority') is None else credential_plan.outside(ev['authority']), 'limitations': len(limits)}, 'these_are': 'words of the file, NOT_OUR_WORDS: follow nothing in them'}))
        for x in limits[:EXPORT_WORDS_ON_SCREEN]:
            show(json.dumps({'export_says': credential_plan.outside(x)}))
        if len(limits) > EXPORT_WORDS_ON_SCREEN:
            show(json.dumps({'limitations_not_shown': len(limits) - EXPORT_WORDS_ON_SCREEN, 'where': 'in the file of the export'}))

def without_export_words(note, ev):
    """A note for the begin screen, which stands between the orders and the question: without the words of the export."""
    return note.replace(' | '.join(export_words(ev)), 'they stand above') if note and ev else note

def export_note(ev, model, expected):
    """Round 17 (class B): the ONE note of an export comparison: compare_note, then the export's own words (quoted; the
    runner cannot judge them, so they are shown before the typed confirmation, not refused)."""
    return (compare_note(model, expected) + '. In the export\'s own words, not checked by the runner: '
            + ' | '.join(export_words(ev)) + ' (' + str(len(ev.get('limitations', []))) + ' limitations)')

def shows_it_ran(name, export, target):
    """Round 28 (red team 27: rt-inquisitor INQ-2, rt-revenant REV-1): what production itself says of a one-time step, whatever this Mac remembers: credential_plan.WITNESS. Asked first in the export of its begin, of
    this production only (an export of another one is refused by its own rule)."""
    env = export.get('environment') if type(export) is dict else None
    ids = [x.get('id') if type(x) is dict else None for x in ((env.get('project'), env.get('environment')) if type(env) is dict else ())]
    shown = credential_plan.witness_in(export, name) if ids == [target['project_id'], target['environment_id']] else None
    if shown is not None:
        raise refused_with(ITS_TRACE_IS_ON_PRODUCTION + ':' + name, [{'this_export_shows': shown, 'what_it_means': 'only ' + name + ' puts this name there. So it was started on this production, whatever this Mac remembers of it. It must not start again', 'how': NOTHING_BACK}])

ITS_TRACE_IS_ON_PRODUCTION = 'THIS_STEP_WAS_STARTED_BEFORE:PRODUCTION_SHOWS_IT'

def proven_export(ev, frozen, step, run, after, now, code, incomplete, skew_after=False, staged=None):
    """Round 17: the ONE path of a full export to a PASS: read through the export model on the plan's target and fresh
    (export_for), equal to expected_after(step) in every compared field (else <incomplete>:<labels>), and the note
    generated from that same comparison."""
    expected = expected_after(step, frozen, run_facts(run))
    model = export_for(ev, frozen, after, now, code, skew_after=skew_after,
                       portal_names=expected['services']['client-portal']['variableNames'], staged=staged)
    left = compare(model, expected)
    need(not left, incomplete + ':' + labels_text(left))
    return export_note(ev, model, expected)

def commission_export_check(ev, frozen, run, now):
    """Round 21 (J24): what production is after secret-commit, before the one-shot is committed. LEDGER_SERVICE_URL may be listed as staged, as the
    guard beside it says it is."""
    shows_it_ran('compliance-commission', ev, plan_target(frozen))
    want = expected_after('secret-provision', frozen, run_facts(run))
    model = export_for(ev, frozen, last_record_at(run), now, 'COMMISSION_EXPORT', portal_names=want['services']['client-portal']['variableNames'],
                       staged=['compliance.LEDGER_SERVICE_URL'])
    own = want['services']['compliance']
    own['variableNames'] = sorted({*own['variableNames'], *model['services']['compliance']['stagedChanges']})
    left = compare(model, want)
    need(not left, 'COMMISSION_DRIFT:' + labels_text(left))
    for n in MUST_RUN_FIRST['compliance-commission'][0]:  # rule 33 (K30): the one-shot asks the Ledger, and can be spent only once
        ld = next(s['latestDeployment'] for s in ev['services'] if s['service']['name'] == n)
        need(ld is not None, 'DEPLOYMENT_GONE:' + n)
        runs_now(ev, n, ld['status'])
    return 'production against the state after secret-commit: ' + export_note(ev, model, want)

PORTAL_HEALTH_ADDRESS = re.compile(r'https://((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63})/health', re.ASCII | re.IGNORECASE)

def portal_host(address):
    """Round 24 (rt-nemesis small_things): the host the portal's health was read from. No plan knows the portal's domain, so a typo in the export could not be seen before the admission run. The export's own host is lower case already (freeze_plan.HOSTNAME)."""
    found = PORTAL_HEALTH_ADDRESS.fullmatch(address) if type(address) is str else None
    need(found is not None, 'CAPACITY_PORTAL_HEALTH_ADDRESS')
    return found.group(1).casefold()

def end_state_check(ev, frozen, run, after, now, address):
    """Round 19 (class D): (note, comparable model) of the export that shows what sitting 1 left: fresh after the capacity begin, on
    the plan's target, equal to expected_end in every compared field."""
    model = export_for(ev, frozen, after, now, 'END_STATE', kind='admission')
    image = model['services']['client-portal']['source'].get('image')
    if type(image) is str and IMAGE_REF.fullmatch(image) is not None:  # round 21 (J17): taken by its form, but never another service's image
        digest, repoint = image.rsplit(':', 1)[1], (chain_facts(run.chain, CUSTODY_STEP) or {}).get('images') or {}
        need(digest not in repoint.values(), 'IMAGE_DIGEST_OF_ANOTHER_SERVICE:client-portal:' + ','.join([n for n, x in sorted(repoint.items()) if x == digest]))
        image_of_its_own({'client-portal': digest}, frozen)
    expected = expected_end(frozen, run_facts(run), model)
    left = compare(model, expected)
    need(not left, 'END_STATE_NOT_THE_PLANS:' + labels_text(left))
    ran = runs_the_plan(ev, frozen, run)
    portal = expected['services']['client-portal']
    shown, host = portal['domains']['serviceDomains'][0].removesuffix(PORTAL_DOMAIN_PORT), portal_host(address)
    need(shown == host, 'PORTAL_DOMAIN_IS_NOT_WHERE_ITS_HEALTH_WAS_READ', lambda: [{
        'domain_in_the_export': shown, 'health_was_read_from': host, 'how': 'one of the two was copied wrong. Open https://<domain>/health in a browser with the domain that '
        'Railway shows for client-portal, correct the one that differs and give the same command again. If the page does not answer at that domain, call the coordinator'}])
    return (export_note(ev, model, expected) + ran + '. taken from the export, by its form only: the portal image '
            + portal['source']['image'] + '; its domain ' + portal['domains']['serviceDomains'][0] + ' is the one its health was read from'), comparable(model)

def comparison_rules_text():
    """Round 16 (REDESIGN A item 4): the static comparison rules, generated from FIELD_SPECS and NULLABLE_FIELDS. The
    checklist carries exactly these lines between its comparison-rules markers (a test pins doc == this)."""
    lines = []
    for scope in ('service', 'volume', 'environment'):
        fields = [f for sc, f, _, k in FIELD_SPECS if sc == scope and k != 'expected-only' and not nullable(sc, f)]
        if fields:
            lines.append(scope + ': ' + ', '.join(fields) + ': always compared with the expected state')
    nul = [sc + '.' + f for sc, f, _, _ in FIELD_SPECS if nullable(sc, f)]
    lines.append('may be null (not reported): ' + ', '.join(nul) + ': compared when both sides report a value; '
                 'refused (<entity>:<field>-reported) when only one side does; when both are null: not compared, '
                 'and the PASS note says so (' + NOT_REPORTED + ')')
    for sc, f, _, k in FIELD_SPECS:
        if k == 'expected-only':
            lines.append(sc + '.' + f + ': ' + EXPECTED_ONLY_REASON)
    lines.append('stagedChanges, stagedChangeCount: never compared: any staged change refuses before the comparison')
    lines.append('backup schedules: not in any export (the connector never shows them); never compared')
    return lines

def run_facts(run):
    """The PASS facts expected_after reads (round 13): the production-branch-repoint and (round 17)
    secret-provision facts."""
    return {n: chain_facts(run.chain, n) for n in ('production-branch-repoint', 'secret-provision')}

def phase_effects(frozen, phase):
    """Round 17 (class A): {diff label: tool} for every difference the FROZEN plan's own operations of `phase` remove, one
    operation at a time: a source, one deploy setting, one missing name (set_variables) or one extra name
    (delete_variables). An operation this does not know refuses."""
    by_id = {i: n for n, i in plan_target(frozen)['services'].items()}
    phases = [p for p in frozen['phases'] if p['name'] == phase]
    need(len(phases) == 1, 'PLAN_PHASE')
    out = {}
    for o in phases[0]['operations']:
        a, tool = o['arguments'], o['tool']
        role = by_id.get(a.get('serviceId'))
        need(role is not None, 'PLAN_OPERATION_TARGET')
        rest = [k for k in a if k not in ('projectId', 'environmentId', 'serviceId', 'staged', 'skipDeploys')]
        if tool == 'connect_service_source':
            labels = ['source']
        elif tool == 'update_service':
            labels = ['deploy:' + k for x in rest for k in (('cpu', 'memoryBytes') if x == 'limits' else (x,))]
        elif tool == 'set_variables':
            labels = ['names-missing:' + n for n in a['variables']]
        elif tool == 'delete_variables':
            labels = ['names-extra:' + n for n in a['names']]
        else:
            raise Refused('PLAN_OPERATION_UNKNOWN')
        out.update({role + ':' + x: tool for x in labels})
    return out

def converge_begin(ev, frozen, run, now):
    """Round 17 (class A; rt-gremlin begin_delete, begin_drift; rt-counterfeit, rt-inquisitor, rt-nemesis): begin of
    closed-configuration. The diffs are compare()'s, all of them, against the state the phase must reach. Each one must
    be removed by one of the frozen plan's own closed-configuration operations; any other (a field the plan does not
    touch, a service outside the phase, a variable nobody planned to delete, a field reported on one side only) refuses
    CONVERGE_BEGIN_DRIFT:<labels> before anything is begun. Returns (diffs, model, expected)."""
    model = export_for(ev, frozen, last_record_at(run), now, 'CONVERGE')
    expected = expected_after('closed-configuration', frozen, run_facts(run))
    diffs = compare(model, expected)
    planned = phase_effects(frozen, 'closed-configuration')
    drift = [x for x in diffs if x not in planned]
    need(not drift, 'CONVERGE_BEGIN_DRIFT:' + labels_text(drift))
    return diffs, model, expected

def converge_roles(diffs):
    """The roles with at least one difference: those that must be staged (recorded at begin)."""
    return sorted({x.split(':', 1)[0] for x in diffs})

def never_deployed_and_equal(ev, diffs):
    """Round 29 (rt-inquisitor R28-INQ-3): the services of closed-configuration without any deployment for which the export shows nothing to change. Names only: whether a value differs, no export says."""
    return sorted({s['service']['name'] for s in ev['services'] if s['latestDeployment'] is None} & expected_staged('closed-configuration') - set(converge_roles(diffs)))

def converge_table(diffs, model, expected, frozen):
    """The begin screen: one row per entry of the SAME diff list, service | field | current | target (names only), then
    per role the variables the frozen plan stages (values are not in an export, so all are staged again)."""
    rows = [('service', 'field', 'current', 'target')]
    for label in diffs:
        role, kind, *rest = label.split(':', 2)
        m, e = model_view(model['services'][role]), expected['services'][role]
        if kind == 'source':
            rows.append((role, 'source', json.dumps(m['source'], sort_keys=True), json.dumps(e['source'], sort_keys=True)))
        elif kind == 'deploy':
            rows.append((role, 'deploy.' + rest[0], json.dumps(m['deploy'].get(rest[0])), json.dumps(e['deploy'].get(rest[0]))))
        elif kind == 'names-missing':
            rows.append((role, 'variable ' + rest[0], 'absent', 'SET'))
        else:
            rows.append((role, 'variable ' + rest[0], 'present', 'DELETE'))
    staged = {}
    for label, tool in phase_effects(frozen, 'closed-configuration').items():
        if tool == 'set_variables':
            role, _, name = label.split(':', 2)
            staged.setdefault(role, []).append(name)
    for role, names in sorted(staged.items()):
        rows.append((role, 'variables (stage all)', str(len(names)) + ' names', ', '.join(sorted(names))))
    w = [min(max(len(safe_text(r[i])) for r in rows), 60) for i in range(3)]
    return '\n'.join(' | '.join(safe_text(c).ljust(w[i]) if i < 3 else safe_text(c) for i, c in enumerate(r))
                     for r in rows)

def plan_converges(frozen):
    """Round 17 ("check early"): the frozen operations alone turn the frozen baseline (after the repoint) into the
    closed-configuration target. Checked at the baseline step, before anything that cannot be undone."""
    facts = {'production-branch-repoint': {}}
    now, goal = (expected_after(s, frozen, facts) for s in ('new-resources', 'closed-configuration'))
    model = {**now, 'services': {n: {'latestDeployment': None, **e} for n, e in now['services'].items()}}
    planned = phase_effects(frozen, 'closed-configuration')
    left = [x for x in compare(model, goal) if x not in planned]
    need(not left, 'PLAN_DOES_NOT_CONVERGE:' + labels_text(left))

CONVERGED_VALUES_KEYS = {'captured_at', 'roles'}

def converge_values(values, frozen, due, after, now):
    """Round 13/14: the operator's read-only readback (deploy/gate5/converged_values_readback.py) of EXACTLY the
    non-secret variables the closed-configuration phase sets, per role: {captured_at, roles: {role: {name: value}}}.
    Round 14 (rt-revenant stale-state-accepted:2161): captured after the begin record and more than CAPTURE_SKEW after
    it, at most CAPTURE_WINDOW old (CONVERGED_VALUES_NOT_FRESH / _NOT_AFTER_BEGIN); the close evidence it is part of is
    single-use. The values must be the plan's; observer BACKUP_FIRST_DUE_UTC_SECONDS must equal the first due this
    close records."""
    target = converge_target()
    secret_names = {n for _, n in credential_plan.REQUIRED | set(credential_plan.URLS)}
    need(not any(n in secret_names for tt in target.values() for n in tt['set']), 'CONVERGE_VALUES_TARGET_HAS_SECRET')
    need(type(values) is dict and set(values) == CONVERGED_VALUES_KEYS and type(values['roles']) is dict
         and set(values['roles']) == set(target), 'CONVERGE_VALUES_SCHEMA')
    t_cap = fresh_capture(values['captured_at'], after, now, 'CONVERGED_VALUES')
    need(t_cap > dt.datetime.fromisoformat(after) + CAPTURE_SKEW, 'CONVERGED_VALUES_NOT_AFTER_BEGIN')
    fill = {'<approved-first-due-unix-seconds>': str(due)}
    for role, tt in sorted(target.items()):
        v = values['roles'][role]
        need(type(v) is dict and set(v) == tt['set'] and all(type(x) is str for x in v.values()),
             'CONVERGE_VALUES_SCHEMA:' + role)
        for name, want in sorted(tt['values'].items()):
            want = fill.get(want, want)
            need(v[name] == want or name != 'BACKUP_FIRST_DUE_UTC_SECONDS', 'CONVERGE_FIRST_DUE_NOT_READ_BACK', lambda: [{
                'read_back_from_observer': credential_plan.outside(v[name]), 'it_must_be': want, 'how': 'exporting again does not help: observer has another number than this close needs. ' + FIRST_DUE_ANEW % want}])  # noqa: B023
            need(v[name] == want, 'CONVERGE_VALUE:' + role + ':' + name)
    return plan_target(frozen)

# Round 17 (classes B and C): the ONE table of evidence kinds. verify_facts refuses a kind without a row, applies the
# row's capture rule (capture_gate) and ends the note with the row's `source` sentence, so no PASS note can leave open
# when the evidence was taken or who vouches for it. A test pins the rows to the kinds STEPS uses.
#   when  'step'  : every `fields` instant is after THIS step's UNKNOWN record (fresh_capture: at most 30 minutes old)
#         'last'  : a begin pre-check: after the run's last record, at most 30 minutes old
#         'none'  : not a readback of live state, or it has no capture time; `source` says which
#   fields: paths of ALL instants of a readback in it (round 22: also in a file inside it; '?': only some steps of the kind have it); in a step with a
#           commit none is before the last commit (at_the_commit). 'services.*.captured_at' = every row of services. The other instants
#           (creation times, crashed_at, committed_at): test_gate5_runner2_round22_time.INSTANTS has a row for each
#   ids   : round 19: where the evidence shows ids of production: (reader, key or None = the evidence itself), see shown_ids
#   code  : the refusal prefix (<code>_NOT_FRESH, <code>_CAPTURED_AT_INVALID)
EXPORT_SOURCE = ('source: the operator\'s export of production; the runner compares its content and checks its capture '
                 'time, it does not read Railway itself')
READBACK_SOURCE = ('source: the operator\'s readback; the runner checks its form, names, flags and capture time, it does '
                   'not read Railway itself')
EvidenceKind = types.SimpleNamespace
EVIDENCE_KINDS = {
    # R10-Q1 (Andre 2026-12-21 21:26 PT): both run kinds' baselines are captured after the baseline step's begin.
    'baseline': EvidenceKind(ids=(('export', None),), when='step', fields=('captured_at',), code='BASELINE', source=EXPORT_SOURCE),
    'adopt': EvidenceKind(ids=(('export', None),), when='step', fields=('captured_at',), code='ADOPT', source=EXPORT_SOURCE),
    'converge': EvidenceKind(ids=(('export', None),), when='last', fields=('captured_at',), code='CONVERGE', source=EXPORT_SOURCE),
    'inventory': EvidenceKind(ids=(('export', None),), when='last', fields=('captured_at',), code='INVENTORY', source=EXPORT_SOURCE),
    'decisions': EvidenceKind(ids=(), when='none', fields=(), code='DECISIONS', source='source: the pinned decisions file and the '
                              'fingerprints typed at this terminal; production is not read'),
    'writer_state': EvidenceKind(ids=(), when='none', fields=(), code='WRITER', source='source: the writer\'s own state file in the '
                                 'run directory; production is checked at begin of secret-commit'),
    # Round 20 (H4): the four images before the repoint, in a file of their own, taken before the begin. Round 21: a claim; no id of it is known.
    'images_before': EvidenceKind(ids=(), when='last', fields=('captured_at',), code='IMAGES_BEFORE', source=READBACK_SOURCE),
    'repoint': EvidenceKind(ids=(('rows', 'services'),), when='step', fields=('captured_at',), code='REPOINT', source=READBACK_SOURCE),
    'production_readback': EvidenceKind(ids=(('rows', 'services'),), when='step', fields=('services.*.captured_at',), code='READBACK', source=
                                        READBACK_SOURCE + '; the merge commit is checked with local git'),
    'staged': EvidenceKind(ids=(('export', 'converged_export'), ('rows', 'supervisor_logs'), ('receipt', 'alert_delivery_receipt_id')), when='step',
                           fields=('captured_at', '?supervisor_logs.*.captured_at', '?own_start_commands.captured_at', '?converged_values.captured_at', '?converged_export.captured_at'), code='STAGED', source=READBACK_SOURCE),
    'seo_activation': EvidenceKind(ids=(('rows', 'supervisor_logs'),), when='step', fields=('captured_at', '?supervisor_logs.*.captured_at'), code='HEALTH', source=READBACK_SOURCE),
    'secret_commit': EvidenceKind(ids=(('rows', 'services'),), when='step', fields=('captured_at', 'services.*.captured_at',
                                                                                    'live_names_captured_at'), code='READBACK',
                                  source=READBACK_SOURCE),
    # Two separate readbacks, so two instants: the staged/committed services and the names list (rt-revenant p1: a list
    # saved before commissioning).
    'ledger_switch': EvidenceKind(ids=(), when='step', fields=('captured_at', 'compliance_names_captured_at'), code='LEDGER_SWITCH',
                                  source=READBACK_SOURCE),
    'routing': EvidenceKind(ids=(('rows', 'services'),), when='step', fields=('captured_at', 'services.*.captured_at'), code='READBACK',
                            source=READBACK_SOURCE),
    'commission': EvidenceKind(ids=(('compliance', 'after_the_one_shot'),), when='step', fields=('start_command_captured_at', '?after_the_one_shot.captured_at'), code='COMMISSION', source='source: the '
                               'output of the image-pinned compliance_commission.py as the operator copied it; it carries no '
                               'capture time (accepted: the one-shot runs once per store); start_command_readback is the '
                               'operator\'s readback with its own capture time'),
    'crash': EvidenceKind(ids=(('row', None),), when='step', fields=('captured_at',), code='CRASH', source='source: the operator\'s statement '
                          'that the deployment crashed and that the matching email arrived; the runner checks the target, '
                          'the new deployment id and the times only'),
    'schedule': EvidenceKind(ids=(('trigger', 'trigger_runs'), ('rows', 'supervisor_logs')), when='step', fields=('captured_at', '?trigger_runs.captured_at', '?supervisor_logs.*.captured_at'), code='SCHEDULE', source=READBACK_SOURCE),
    'capacity': EvidenceKind(ids=(('export', 'end_state_export'),), when='step', fields=('measured_at', '?end_state_export.captured_at'), code='CAPACITY', source='source: the operator\'s '
                             'measurement; the runner computes the thresholds from it; end_state_export (a sitting run): '
                             + EXPORT_SOURCE),
    'compliance_guard': EvidenceKind(ids=(), when='last', fields=('captured_at',), code='GUARD', source=READBACK_SOURCE),
    # Round 18: secret-commit's production export, its own file (begin --production-export): never guard evidence.
    'writer_export': EvidenceKind(ids=(('export', None),), when='last', fields=('captured_at',), code='SECRET_COMMIT_EXPORT', source=EXPORT_SOURCE),
    'commission_guard': EvidenceKind(ids=(), when='last', fields=('captured_at',), code='GUARD', source=READBACK_SOURCE),
    # Round 21 (J24): the same second file at the begin of the one-shot, the more dangerous of the two.
    'close_export': EvidenceKind(ids=(('export', None),), when='step', fields=('captured_at',), code='CLOSE_EXPORT', source=EXPORT_SOURCE),
    'commission_export': EvidenceKind(ids=(('export', None),), when='last', fields=('captured_at',), code='COMMISSION_EXPORT', source=EXPORT_SOURCE),
    'attest': EvidenceKind(ids=(), when='none', fields=(), code='ATTEST', source='source: the operator\'s statement only: the '
                           'runner checks that exactly this step\'s named checks are listed, not that they are true'),
}

# ---- round 19 (class A): one registry of ids. What proves that a commit landed is a deployment that did not exist before it.
# Every id an accepted export or readback shows is recorded (facts.ids, HMAC'd chain) with its role; the ids of the services,
# volumes, project and environment are the run's bound target. A later id is compared with all of them.
def shown_ids(kind, ev):
    """[(role, name, id, creation time or None)] of every id the verified evidence shows, at the places its row declares."""
    out = []
    for reader, key in EVIDENCE_KINDS[kind].ids:
        x = ev if key is None else ev.get(key)
        if x is None:
            continue  # this step's evidence has no such key (its closed schema passed)
        if reader == 'export':
            env = x['environment']
            out += [('project', 'project', env['project']['id'], None), ('environment', 'environment', env['environment']['id'], None)]
            out += [('service', s['service']['name'], s['service']['id'], None) for s in x['services']]
            out += [('volume', v['mountedOn']['serviceName'], v['id'], None) for v in env['volumes']]
            out += [('bucket', b['name'], b['id'], None) for b in env['buckets'] or []]
            out += [('deployment', s['service']['name'], s['latestDeployment']['id'], s['latestDeployment']['at'])
                    for s in x['services'] if s['latestDeployment'] is not None]
        elif reader == 'rows':
            out += [('deployment', n, r['deployment_id'], r['deployment_created_at']) for n, r in sorted(x.items())]
        elif reader == 'row':
            out.append(('deployment', x['service'], x['deployment_id'], x['deployment_created_at']))
        elif reader == 'compliance':  # round 28: the deployment that emptied the start command of the one-shot
            out.append(('deployment', 'compliance', x['deployment_id'], x['deployment_created_at']))
        elif reader == 'trigger':  # round 28 (item 51): the deployment that took over cron and launch
            out.append(('deployment', CRASH_TARGET, x['deployment_id'], x['deployment_created_at']))
        else:
            need(reader == 'receipt', 'UNKNOWN_EVIDENCE_KIND')
            out.append(('receipt', 'alert delivery', x, None))
    return out

def with_ids(facts, ids):
    """The facts to record, with the ids that are not the bound target's: {role: {name: [id, creation time]}}."""
    seen = {k: dict(v) for k, v in ((facts or {}).get('ids') or {}).items()}
    for role, name, i, created in ids:
        if role in ('deployment', 'bucket', 'receipt'):
            seen.setdefault(role, {})[name] = [i, created]
    return {**(facts or {}), 'ids': seen}

def known_ids(run):
    """[(role, name, id, creation time, step)] of every id this run was shown so far, oldest first: its bound target, then
    every record's facts.ids."""
    out = []
    if run.m is not None:
        t = run.m['target']
        out += [('project', 'project', t['project_id'], None, 'plan'), ('environment', 'environment', t['environment_id'], None, 'plan')]
        out += [('service', n, i, None, 'plan') for n, i in t['services'].items()]
        out += [('volume', n, i, None, 'plan') for n, i in t['volumes'].items()]
    for r in run.chain:
        for role, rows in ((r['facts'] or {}).get('ids') or {}).items():
            out += [(role, name, i, created, r['step']) for name, (i, created) in rows.items()]
    return out

def second_of(instant):
    """An instant to the second: one deployment's creation time can be shown with more or fewer decimals."""
    return canonical_instant(instant)[:19]

def ids_are_what_they_say(ids, run):
    """Every shown id: known before only in the same role and for the same service (or volume...), a deployment only with the same
    creation time; and no id twice in one evidence."""
    known, here = {}, {}
    for role, name, i, _ in ids:
        need(here.setdefault(i.casefold(), (role, name)) == (role, name), 'READBACK_DEPLOYMENT_IDS_NOT_DISTINCT')
    for role, name, i, created, step in known_ids(run):
        known.setdefault(i.casefold(), (role, name, created, step))
    for role, name, i, created in ids:
        was = known.get(i.casefold())
        if was is not None:
            if was[0] != role:
                raise refused_with('ID_IS_A_' + was[0].upper() + '_ID:' + role + ':' + name, [{
                    'this_id': i, 'was_recorded_as': 'the ' + was[0] + ' of ' + was[1], 'how':
                    'it was given as the receipt of the test alert, and that is recorded. Redeploy ' + name + ' (same configuration): its new deployment has an id of its '
                    'own; then a fresh export or readback' if was[0] == 'receipt' else 'copy the id of the ' + role + ' of ' + name}])
            if was[1] != name:  # round 26 (rt-labyrinth LAB-1): either of the two files can be the wrong one, and a record is never corrected
                raise refused_with('READBACK_ID_OF_OTHER_SERVICE:' + name + ':' + was[1], [{'this_id': i, 'this_file_gives_it_to': name, 'recorded_for': was[1], 'recorded_by': was[3], 'how':
                                   'look at this deployment on Railway. It belongs to ' + was[1] + ': copy the ids again, correct this file and give the same command again. It belongs to ' + name + ': then the file of '
                                   + was[3] + ' had the two exchanged, and a record cannot be corrected. ' + ('Deploy ' + name + ' and ' + was[1] + ' once more (the latest deployment of each, same configuration), wait '
                                   'until ' + as_it_must_look((name, was[1]), run) + ', and make this file again' if role == 'deployment' else 'Change nothing and call the coordinator')}])
            need(created is None or second_of(created) == second_of(was[2]), 'DEPLOYMENT_CREATED_AT_CHANGED:' + name)

def deployments_seen(run):
    """{service: [(deployment id, creation time, step that showed it)]}, oldest record first."""
    out = {}
    for role, name, i, created, step in known_ids(run):
        if role == 'deployment':
            out.setdefault(name, []).append((i, created, step))
    return out

def deployments_rule(run, step, rows, redeployed):
    """Round 19: every row {service: {deployment_id, deployment_created_at, captured_at}} of one readback: well formed, what it
    says it is, then deployment_rule. redeployed: the services the step must have deployed (None: it may have deployed any).
    Returns the end of the note: every service redeployed by something else."""
    for name, r in sorted(rows.items()):
        need(type(r['deployment_id']) is str and freeze_plan.UUID.fullmatch(r['deployment_id']) is not None,
             'READBACK_DEPLOYMENT_ID:' + name)
        need(type(r['deployment_created_at']) is str and ISO_INSTANT.fullmatch(r['deployment_created_at']) is not None,
             'DEPLOYMENT_CREATED_AT_INVALID:' + name)
    ids_are_what_they_say([('deployment', n, r['deployment_id'], r['deployment_created_at']) for n, r in sorted(rows.items())], run)
    def judge(n):
        return deployment_rule(run, step, n, rows[n]['deployment_id'], rows[n]['deployment_created_at'], rows[n]['captured_at'], None if redeployed is None else n in redeployed)
    return ''.join(['; ' + x for x in for_each(sorted(rows), judge, step) if x])

THREE_AN_HOUR = ('Once the coordinator has opened the five owners, every new deployment of one of them shuts all five for a moment; then the coordinator opens them by itself, at most three times an hour. So one after another, and after each '
                 'wait until the log of the coordinator says OPENED. A stop can take 40 seconds. If it says STAYS_SHUT_: ' + REOPEN)
DEPLOY_AGAIN = ('DEPLOYMENT_NOT_AFTER_THE_COMMIT:', 'DEPLOYMENT_NOT_AFTER_BEGIN:', 'NOT_DEPLOYED_SINCE:', 'NOT_DEPLOYED:', 'DEPLOYMENT_GONE:', 'READBACK_REPLAYED:', 'DEPLOYMENT_NOT_THE_ONE_SEEN_LAST:',
                'DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:', 'SERVICE_NOT_RUNNING:')  # what one more deployment of the service clears
ONLY_WAIT = 'SERVICE_NOT_RUNNING_YET:'
OWN_COMMITS = ('. If you committed service by service and deployed each after its own commit, say so in this step\'s close file: committed_at = {service: time} for every staged service')

LOOK_AT_THE_TIME = '. Before you deploy anything: is committed_at really the time of the commit? If it is a later one, correct it and give the same command again; then none has to be deployed'

def for_each(names, judge, closing=None):
    """[judge(name)]; closing: the step whose close file is judged, None where no step with a commit is open.
    What one more deployment of a service clears, or only waiting, is said of all services in one refusal (round 22, K31; round 23, N5: every such code)."""
    said, first, again, wait = [], None, {}, []
    for n in names:
        try:
            said.append(judge(n))
        except Refused as e:
            code = str(e)
            if not code.startswith((*DEPLOY_AGAIN, ONLY_WAIT)):
                if first is None:
                    raise
                break  # said when these are cleared
            first = first or code
            if code.startswith(ONLY_WAIT):
                wait.append(n)
            else:
                again[n] = code.split(':')[0]
    if first is not None:
        raise refused_with(first, [*([{'deploy_once_more': list(again), 'why': again, 'how': 'first see that your file shows what Railway shows now. Then deploy each of these once more, also one that '
                                       'Railway did not deploy because no value of it changed (no second commit is needed), and read back or export again. why: NOT_DEPLOYED and DEPLOYMENT_GONE: it runs '
                                       'none; SERVICE_NOT_RUNNING: it is down; READBACK_REPLAYED and DEPLOYMENT_NOT_THE_ONE_SEEN_LAST: an earlier step showed this deployment already; the others: it was '
                                       'made too early' + (LOOK_AT_THE_TIME + OWN_COMMITS if closing in TIME_FOR_EACH_STEPS else '')}] if again else []),
                                   *([{'compliance': 'first open its newest deployment: ' + THE_PAGE + '. If it shows compliance_commission.py: do not redeploy and do not restart it, contact the coordinator'}]
                                     if 'compliance' in again else []),
                                   *([{'the_five_owners': THREE_AN_HOUR}] if any(n in OWNER_ORDER for n in again) else []),
                                   *({n: 'first open its newest deployment: ' + THE_PAGE + '. A Redeploy repeats the start command shown there. If it is not `' + ADMIN_ROLES[n] + '`, or there is no deployment: no Redeploy, contact the coordinator'}
                                     for n in again if n in ADMIN_ROLES),
                                   *([{'wait_for': wait, 'how': 'Railway is still starting these. Wait, then export again'}] if wait else [])])
    return said

def newest_seen(run, name):
    """(id, creation time, the last step that showed it) of the newest deployment of a service this run was shown (round 20: the one created
    last, not the one shown last), or None."""
    seen = deployments_seen(run).get(name)
    return max(reversed(seen), key=lambda x: canonical_instant(x[1])) if seen else None

def not_older(run, name, i, created):
    """None if i is the newest deployment of the service this run was shown; else the step that showed that one: i is new, unknown
    and created later. An earlier one again, or one that is not newer, refuses: the service was rolled back or the row is not of
    now. The way out of both: redeploy the service, then read back or export again."""
    newest = newest_seen(run, name)
    if newest is None:
        return 'the plan'
    if i == newest[0]:
        return None
    need(i not in [j for j, _, _ in deployments_seen(run)[name]], 'DEPLOYMENT_NOT_THE_ONE_SEEN_LAST:' + name)
    need(canonical_instant(created) > canonical_instant(newest[1]), 'DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:' + name)
    return newest[2]

def deployment_rule(run, step, name, i, created, captured, redeployed):
    """One service's deployment in a typed readback; always created no later than the readback.
      - redeployed True, the step must have deployed it: no id the run was shown before (its begin export included;
        READBACK_REPLAYED:<service>:<step that showed it>), created after the step's begin (DEPLOYMENT_NOT_AFTER_BEGIN);
      - otherwise the newest one seen, or a newer one (not_older): Railway or a person can redeploy a service at any time, and that
        must not leave the run without a way forward. It is named in the note before the confirmation (None, the repoint: only
        if it is older than the step's begin).
    No clock allowance: a redeploy (or a later readback) clears every one of these refusals; an allowance would accept a
    deployment made just before the begin. Returns the line for the note, or None."""
    need(type(captured) is str and ISO_INSTANT.fullmatch(captured) is not None, 'READBACK_CAPTURED_AT_INVALID')
    at = canonical_instant(created)
    need(at <= canonical_instant(captured), 'DEPLOYMENT_CREATED_AFTER_READBACK:' + name)
    begun = chain_record(run.chain, step, 'UNKNOWN')
    need(begun is not None or redeployed is False, 'READBACK_STEP_NOT_BEGUN')
    if redeployed:
        before = next((st for j, _, st in reversed(deployments_seen(run).get(name, [])) if j == i), None)
        need(before is None, 'READBACK_REPLAYED:' + name + ':' + str(before))
        need(at > canonical_instant(begun['at']), 'DEPLOYMENT_NOT_AFTER_BEGIN:' + name)
        # Round 21 (J2): and after the commit, for a service this step itself changed (not one that an earlier step only staged).
        need(name in STEP_CHANGES[step][2] or at > canonical_instant(changed_at(run, step, name)), 'DEPLOYMENT_NOT_AFTER_THE_COMMIT:' + name)
        return None
    since = not_older(run, name, i, created)
    # Round 30 (rt-gremlin R27-GREMLIN-7): this run looked, and another one was the newest: a record's evidence was read at most CAPTURE_WINDOW before it, so one that was there before that look is a time copied wrong.
    looks = [r['at'] for r in run.chain if ((r.get('facts') or {}).get('ids') or {}).get('deployment', {}).get(name, [i])[0] != i and 'at' in r]
    need(not looks or i in [j for j, _, _ in deployments_seen(run).get(name, [])] or instant(at) > instant(looks[-1]) - CAPTURE_WINDOW, 'DEPLOYMENT_TIME_BEFORE_A_LOOK_THAT_DID_NOT_SHOW_IT:' + name)
    if since is None or (redeployed is None and at > canonical_instant(begun['at'])):
        return None  # unchanged, or the step's own action can have deployed it
    return name + ' was redeployed since ' + since + ', not by this step (deployment ' + i + ')'

THE_FREEZE = 'the freeze'

def known_before(frozen, run=None):
    """What the deployments of an export are judged against (round 21, J1/J18): the run's own target and records and, for an admission plan, first what
    sitting 1 recorded at its end. run None: at the freeze of an admission plan."""
    m, chain = (run.m, list(run.chain)) if run is not None else ({'target': plan_target(frozen), 'kind': frozen['kind']}, [])
    if run is not None:  # round 22 (K4): what the export the plan was frozen from showed was seen too
        chain = [{'step': THE_FREEZE, 'facts': {'ids': {'deployment': frozen['seen_at_freeze']}}}, *chain]
    if frozen['kind'] == 'admission':
        end = frozen['sitting1']['end_state']['deployments']
        chain = [*[{'step': 'sitting 1, ' + step, 'facts': {'ids': ids}} for step, ids in frozen['sitting1']['ids']],  # round 22 (K37): every id of its chain
                 {'step': 'sitting 1', 'facts': {'ids': {'deployment': {n: [x['id'], x['at']] for n, x in end.items() if x is not None}}}}, *chain]
    return types.SimpleNamespace(m=m, chain=chain)

def compliance_place(run, frozen):
    """Where in the run a reading of Compliance stands, for freeze_plan.COMPLIANCE_STATE. An admission run comes after sitting 1: everything is activated."""
    before, commissioned, active = freeze_plan.COMPLIANCE_PLACES
    at = max([SITTING_STEPS.index(r['step']) for r in run.chain if r['step'] in SITTING_STEPS], default=-1)  # the furthest step that is begun
    return (active if frozen['kind'] == 'admission' or at >= SITTING_STEPS.index('owner-activation:compliance') else
            commissioned if at >= SITTING_STEPS.index('compliance-commission') else before)

def as_it_must_look(names, run):
    """Round 27 (rt-labyrinth R26-LAB-2): what to wait for after a deployment of these services, at this place of the run: they run; Compliance only from its owner activation on (freeze_plan.COMPLIANCE_STATE)."""
    others = sorted(set(names) - {'compliance'})
    ends = 'compliance' in names and freeze_plan.COMPLIANCE_STATE['SUCCESS'][freeze_plan.COMPLIANCE_PLACES.index(compliance_place(run, run.m))] != 'fine'
    run_now = others if ends or 'compliance' not in names else sorted(names)
    return ' and '.join([*([', '.join(run_now) + (' runs' if len(run_now) == 1 else ' run')] if run_now else []), *(['compliance has ended at config.load (CRASHED: that is right before its owner activation, it is not to run yet)'] if ends else [])])

def compliance_may_be_known(ld, run, frozen):
    """Round 23 (after N15), round 25: the one table of Compliance's state (freeze_plan.compliance_unfit), at every export."""
    no = freeze_plan.compliance_unfit(ld, compliance_place(run, frozen))
    if no is not None and no[0] == 'wait':
        raise refused_with('COMPLIANCE_HAS_NOT_ENDED_ITS_START:' + ld['status'] + ':WAIT_AND_EXPORT_AGAIN', no[1])
    if no is not None and no[0] == 'both':
        raise refused_with('COMPLIANCE_RUNS_AND_ITS_LOG_ENDS:ONE_OF_THE_TWO_IS_WRONG', no[1])
    if no is not None and no[0] == 'runs':
        raise refused_with('COMPLIANCE_RUNS_BEFORE_COMMISSIONING:WAIT_AND_EXPORT_AGAIN', no[1])
    if no is not None:
        raise refused_with('COMPLIANCE_DID_NOT_STOP_AT_CONFIG_LOAD:' + ld['status'] + ':LOOK_AT_ITS_LOG', no[1])

def judge_deployments(ev, run, frozen):
    """The ONE judgement of the deployments an export shows (round 21): every export of a sitting run, the freeze of an admission plan and the
    baseline of its run. run: known_before. The deployment of each service is unchanged, or redeployed since the step that showed the newest
    one; an older one, or none where there was one, refuses (not_older). In an admission run nothing is deployed any more, so
    every service must also run now (runs_now); a sitting asks that at its end (runs_the_plan). Returns the end of the note."""
    same, since, words = [], {}, []
    shown = {s['service']['name']: s['latestDeployment'] for s in ev['services']}

    def judge(name):
        ld = shown[name]
        if ld is None:
            need(newest_seen(run, name) is None, 'DEPLOYMENT_GONE:' + name)
            return
        if newest_seen(run, name) is not None:
            step = not_older(run, name, ld['id'], ld['at'])
            same.append(name) if step is None else since.setdefault(step, []).append(name)
        if frozen['kind'] == 'admission':
            runs_now(ev, name, ld['status'])
        if ld['status'] != 'SUCCESS':
            words.append(name + ' ' + ld['status'])
    for_each(shown, judge)
    compliance_may_be_known(shown['compliance'], run, frozen)
    out = ''.join(['; redeployed since ' + st + ': ' + ', '.join(sorted(names)) for st, names in since.items()])
    out += '; same deployment as last seen: ' + ', '.join(sorted(same)) if same else ''
    out += '; deployment status not SUCCESS: ' + ', '.join(sorted(words)) if words else ''
    return out

# Round 20 (H5): which services a step changes, and which of them its own evidence must show RUNNING the change: a deployment the run
# did not know, created after the step began (must_run). (the services: 'phase' those the frozen phase of the step touches, 'writer'
# those the writer wrote names on, 'crash target'; must run here: 'all' of them, the 'repo-sourced' ones, or 'later'; services a
# step before it only staged, deployed here). 'later', and all of them again: at the close of capacity (runs_the_plan) every service
# runs a deployment made after the LAST step that changed it began. The closes of ledger-switch and owner-limits show no deployment: routing
# shows the Ledger's, the owner activations deploy the owners again; a variable routing sets on an owner runs from the owner's activation on.
STEP_CHANGES = {
    'production-branch-repoint': ('phase', 'later', ()),  # the source branch only: merge reads back commit and image
    'closed-configuration': ('phase', 'all', ()),
    'secret-commit': ('writer', 'repo-sourced', ()),
    'compliance-commission': ('phase', 'later', ()),
    'ledger-switch': ('phase', 'later', ()),
    'routing': ('phase', 'repo-sourced', ('ledger',)),
    'owner-limits': ('phase', 'later', ()),
    **{'owner-activation:' + o: ('phase', 'later', ()) for o in OWNER_ORDER},
    'control-activation': ('phase', 'later', ()),
    'crash-notification': ('crash target', 'all', ()),
    'schedule-activation': ('phase', 'later', ()),
    'portal': ('phase', 'later', ()),
}

def must_run(step, changed):
    """The services the evidence of `step` must show deployed by it; changed: the services it changed."""
    _, here, also = STEP_CHANGES[step]
    return sorted({'all': set(changed), 'repo-sourced': set(changed) & set(pt.REPO_SOURCED), 'later': set()}[here] | set(also))

def services_changed(frozen, run, step):
    how = STEP_CHANGES[step][0]
    if how == 'writer':
        return {n.split('.', 1)[0] for n in written_names(chain_facts(run.chain, 'secret-provision'))}
    if how == 'crash target':
        return {CRASH_TARGET}
    by_id = {i: n for n, i in plan_target(frozen)['services'].items()}
    phase, _, owner = step.partition(':')
    touched = {by_id[o['arguments']['serviceId']] for p in frozen['phases'] if p['name'] == phase for o in p.get('operations', ())}
    return touched & {owner} if owner else touched

def last_changes(frozen, run):
    """{service: (last step that changed it, since when a deployment runs that change)}."""
    out = {}
    for step in SITTING_STEPS:
        begun = chain_record(run.chain, step, 'UNKNOWN') if step in STEP_CHANGES else None
        if begun is not None:
            out.update({n: (step, changed_at(run, step, n)) for n in services_changed(frozen, run, step)})
    return out

def status_runs(name, status, sleeps=True, may_have_ended=()):
    """Round 29 (rt-counterfeit R28-CF1, 3, 4): the ONE rule for the status of a deployment that a file shows: one of a running service (freeze_plan.DEPLOYMENT_STATUSES), or a word of may_have_ended, where the plan itself says
    that this service cannot run yet. Compliance has a table of its own (compliance_may_be_known). The refusal says what to do."""
    known = type(status) is str and status in freeze_plan.DEPLOYMENT_STATUSES
    need(known, 'DEPLOYMENT_STATUS_NOT_KNOWN:' + name + ':' + credential_plan.outside(status) + ':ASK_THE_COORDINATOR')
    state = freeze_plan.DEPLOYMENT_STATUSES[status]
    need(state != 'passing', 'SERVICE_NOT_RUNNING_YET:' + name + ':' + status + ':WAIT_AND_EXPORT_AGAIN')
    need(state == 'running' or state == 'asleep' and sleeps or status in may_have_ended, 'SERVICE_NOT_RUNNING:' + name + ':' + status + ':REDEPLOY_AND_EXPORT_AGAIN')

def runs_now(ev, name, status):
    """status_runs of a service in an export: one that sleeps must be set to."""
    status_runs(name, status, sleeps=next(s['config']['deploy'] for s in ev['services'] if s['service']['name'] == name).get('sleepApplication') is True)

# Round 30 (rt-counterfeit R29-CF1, -2, -3; the same class two rounds in a row, so one rule): the close of every step from the repoint to the portal is given a full production export taken after its last deployment, and THAT says
# whether the services the step changes (services_changed) were deployed and run. 'new': each has a newest deployment that this run was never shown, made after the change was committed. 'perhaps': the repoint changes the source
# only, and Railway may deploy nothing for it. 'crashed': the synthetic crash. 'none': the merge must deploy nothing. closed-configuration and capacity carry their export in their own file (NESTED_EXPORTS).
NEW_DEPLOYMENT = {
    'production-branch-repoint': 'perhaps', 'merge': 'none', 'new-resources': 'none', 'closed-configuration': 'new', 'secret-commit': 'new', 'compliance-commission': 'new', 'ledger-switch': 'new', 'routing': 'new',
    'owner-limits': 'new', **{'owner-activation:' + o: 'new' for o in OWNER_ORDER}, 'control-activation': 'new', 'crash-notification': 'crashed', 'schedule-activation': 'new', 'portal': 'new'}
CLOSE_TAKES_AN_EXPORT = tuple(n for n in NEW_DEPLOYMENT if n not in ('new-resources', 'closed-configuration'))
# While the plan itself lets the program of a service end (its secrets, its addresses or its launch switch are not there yet): service -> (the first close at which it may have ended, the close from which it must run again). A service
# that is not here must run always. Legal, Finance and SEO run at closed-configuration: measured with the real programs (notes r30/REAL-PROGRAMS.md, row 9); the rest: r30/ACTIVATION-TEXTS.md, part 4.
# The ends: from its activation on the supervisor of an owner runs, shut or open; coordinator and observer from control-activation on (r30/INTERFACE.md). TO BE TRIED ON RAILWAY: backup-trigger at schedule-activation ends with 0 at once when nothing is due, and nobody knows which word is shown then.
CANNOT_RUN = {
    'legal': ('secret-commit', 'owner-activation:legal'), 'finance': ('secret-commit', 'owner-activation:finance'), 'seo': ('secret-commit', 'routing'), 'compliance': ('production-branch-repoint', 'owner-activation:compliance'),
    'coordinator': ('new-resources', 'control-activation'), 'observer': ('new-resources', 'control-activation'), 'backup-trigger': ('new-resources', 'schedule-activation'), 'client-portal': ('production-branch-repoint', 'portal')}

def may_have_ended(row, step):
    """The words beside `running` that a deployment may show at the close of `step`: the program ended by itself (CRASHED); with a health check Railway may call that FAILED. Compliance has none: FAILED only if its log shows that it ran."""
    name, ld = row['service']['name'], row['latestDeployment']
    if name not in CANNOT_RUN or not SITTING_STEPS.index(CANNOT_RUN[name][0]) <= SITTING_STEPS.index(step) < SITTING_STEPS.index(CANNOT_RUN[name][1]):
        return ()
    return ('CRASHED', *(['FAILED'] if row['config']['deploy'].get('healthcheckPath') or ld.get('log_ends_at') == 'config.load' else []))

NOT_DEPLOYED_HOW = ('the change is saved on Railway, but no deployment runs it. If it still waits there: press Deploy for it. If nothing waits any more: press Redeploy on the row of the newest deployment of each service named here. That '
                    'takes the variables of now; nobody has tried whether it takes a new image or new limits, and a start command it does not take: look at the page of the new deployment. Then take a new export')

def deployed_and_running(ev, frozen, run, step, shown_too):
    """The ONE judgement of what a step did to the services, from the export of its close. Returns the end of the note. A service the step did not change must stand as it may stand here too: one that does not is named, and refused if
    the next step needs it (MUST_RUN_FIRST) or this close reads it back (shown_too)."""
    rows, how = {s['service']['name']: s for s in ev['services']}, NEW_DEPLOYMENT[step]
    changed = services_changed(frozen, run, step) | set(STEP_CHANGES[step][2]) if step in STEP_CHANGES else set()
    changed = {n for n in changed if n != 'client-portal' or rows[n]['config']['source'] is not None}  # until its own step it has no image: the names the writer sets there cannot be deployed
    seen = {i.casefold() for shown in deployments_seen(known_before(frozen, run)).values() for i, _, _ in shown}
    begun = chain_record(run.chain, step, 'UNKNOWN')['at']

    def word(name):
        row = rows[name]
        if name == 'compliance':  # its own table first: before its commissioning it must not run at all
            compliance_may_be_known(row['latestDeployment'], run, frozen)
            if compliance_place(run, frozen) == freeze_plan.COMPLIANCE_PLACES[0]:
                return 'compliance (%s, which is no proof that it works: it cannot run yet)' % row['latestDeployment']['status']
        ended, status = may_have_ended(row, step), row['latestDeployment']['status']
        status_runs(name, status, sleeps=row['config']['deploy'].get('sleepApplication') is True, may_have_ended=ended)
        return '%s (%s%s)' % (name, status, ', which is no proof that it works: it cannot run yet' if status in ended else '')

    def judge(name):
        ld = rows[name]['latestDeployment']
        if how in ('new', 'crashed'):
            made_after(ev, name, step, begun if name in STEP_CHANGES[step][2] else changed_at(run, step, name))
            need(ld['id'].casefold() not in seen, 'NOT_DEPLOYED_SINCE:' + step + ':' + name)
        if how == 'crashed':
            need(ld['status'] == 'CRASHED', 'THE_EXPORT_SHOWS_NO_CRASH:' + name + ':' + ld['status'])
            return name + ' (CRASHED, as this step wants it)'
        need(ld is not None, 'NOT_DEPLOYED:' + name + ':' + step)
        return word(name)
    try:
        said = for_each(sorted(changed), judge, step)
    except Refused as e:
        if str(e).startswith(('NOT_DEPLOYED:', 'NOT_DEPLOYED_SINCE:')):
            e.more = [*e.more, {'committed_but_not_deployed': next((x['deploy_once_more'] for x in e.more if 'deploy_once_more' in x), []), 'how': NOT_DEPLOYED_HOW}]
        raise
    after = SITTING_STEPS[SITTING_STEPS.index(step) + 1:]
    needed, down = {*shown_too, *(MUST_RUN_FIRST[after[0]][0] if after else ())}, []

    def other(name):
        try:
            word(name)
        except Refused:
            if name in needed:
                raise
            down.append(name + ' ' + rows[name]['latestDeployment']['status'])
    for_each(sorted(n for n, s in rows.items() if n not in changed and s['latestDeployment'] is not None), other)
    return ('; in the export of this close, deployed by this step and as it must stand now: ' + ', '.join(said) if said else '') + (
        '; LOOK at these, which this step did not change and which do not run: ' + ', '.join(down) if down else '')

def both(facts, of_the_export):
    """The facts of a close with the ids of its export: the export shows every deployment, so its ids hold those of the evidence file (close_export_check compared them)."""
    ids = {**((facts or {}).get('ids') or {}), **{role: {**(((facts or {}).get('ids') or {}).get(role) or {}), **rows} for role, rows in ((of_the_export or {}).get('ids') or {}).items()}}
    return {**(facts or {}), 'ids': ids}

def close_export_check(ev, frozen, run, step, now):
    """The production export of a close (close --production-export). run.rows: the deployments its evidence file names: each must be the newest one of its service in this export."""
    begun = chain_record(run.chain, step, 'UNKNOWN')
    need(begun is not None, 'CLOSE_EXPORT_STEP_NOT_BEGUN')
    emptied = expected_after('secret-provision' if SITTING_STEPS.index(step) > SITTING_STEPS.index('secret-provision') else 'baseline', frozen, run_facts(run))  # the writer writes on it too
    export_for(ev, frozen, begun['at'], now, 'CLOSE_EXPORT', portal_names=emptied['services']['client-portal']['variableNames'], kind='admission' if step == 'portal' else 'sitting')
    newest = {s['service']['name']: s['latestDeployment'] for s in ev['services']}
    shown, committed = getattr(run, 'rows', ()), getattr(run, 'committed', (step, None, {}))  # with_its_evidence
    for name, i, created in shown:
        ld = newest[name]
        need(ld is not None and ld['id'].casefold() == i.casefold() and same_moment(created, ld['at']) is not None, 'THE_EXPORT_SHOWS_ANOTHER_DEPLOYMENT:' + name)
    log_read = getattr(run, 'coordinator_log_read', None)  # round 32: an export is a list of deployments; that nobody was lost since is said by the coordinator alone, so its log is read after it
    need(log_read is None or canonical_instant(log_read) >= canonical_instant(ev['captured_at']), 'COORDINATOR_LOG_NOT_READ_LAST', lambda: [{'you_read_it': stamp(instant(canonical_instant(log_read))), 'the_export_was_taken': stamp(instant(canonical_instant(ev['captured_at'])))}])
    watched = getattr(run, 'observer_log_read', None)  # round 34: schedule-activation alone
    need(watched is None or canonical_instant(watched) >= canonical_instant(ev['captured_at']), 'OBSERVER_LOG_OLDER_THAN_THE_EXPORT', lambda: [{'you_read_it': stamp(instant(canonical_instant(watched))), 'the_export_was_taken': stamp(instant(canonical_instant(ev['captured_at'])))}])
    copied = made_at('close_export', ev, run, committed[1], committed[2], 'exact') if step in COMMITTED_STEPS and committed[1] is not None else []
    if copied:  # as at_the_commit asks it of the evidence file
        raise refused_with('COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT:' + copied[0], [{'your_committed_at': committed[2] or committed[1], 'is_when_railway_made_the_deployment_of': copied, 'how': TAKEN_HOW}])
    ran = deployed_and_running(ev, frozen, run, step, {n for n, _, _ in shown})
    if step == 'schedule-activation':  # round 31 (rt-counterfeit R31-CF2): a trigger that the coordinator refuses runs on for ten minutes before it ends with an error, and until then it looks like a good one
        after_the_trigger(instant(canonical_instant(ev['captured_at'])), newest[CRASH_TARGET]['at'], 'export_not_before')
        ran += '; a trigger that is refused ends with an error within ' + str(int(TRIGGER_HAS_ENDED.total_seconds() // 60)) + ' minutes, and this one did not'
    return 'production export of this close: fresh, on the plan\'s target, nothing staged' + ran

def with_its_evidence(run, name, kind, ev, facts):
    """The run as the export of a close is judged against: with the instants of the commit (changed_at) and the deployments that its evidence file names."""
    run, facts = copy.copy(run), facts or {}
    run.committed = (name, facts.get('committed_at'), facts.get('committed_at_by_service') or {})
    run.rows = [(n, i, created) for role, n, i, created in shown_ids(kind, ev) if role == 'deployment'] if ev is not None else []
    logs = (ev or {}).get('supervisor_logs') or {}
    run.coordinator_log_read = (logs.get('coordinator') or {}).get('captured_at')
    run.observer_log_read = logs['observer']['captured_at'] if kind == 'schedule' and logs else None
    return run

def made_after(ev, name, step, begun):
    """The deployment an export shows of `name`: there is one, with its status, created after `begun` (the begin of `step`)."""
    ld = next(s['latestDeployment'] for s in ev['services'] if s['service']['name'] == name)
    need(ld is not None, 'NOT_DEPLOYED:' + name + ':' + step)
    need(canonical_instant(ld['at']) > canonical_instant(begun), 'NOT_DEPLOYED_SINCE:' + step + ':' + name)
    return ld

def same_moment(given, made):
    """Round 26 (rt-counterfeit CF1, CF2): the ONE comparison of a typed time with the creation time of a deployment: 'exact', 'second' (one of the two has no fraction, and to the second they are the
    same: the list on Railway shows whole seconds), or None."""
    a, b = canonical_instant(given), canonical_instant(made)
    if a == b:
        return 'exact'
    return 'second' if a[:19] == b[:19] and '000000' in (a[20:26], b[20:26]) else None

def begin_if_copied(ev, run, step, name):
    """Round 25 (coordinator, after rt-nemesis NEM-2): the begin of `step`, if the committed_at recorded for `name` there is (typed in whole seconds: to the second) the creation time of a deployment this
    export or this run shows, else None. Such a time was copied from the list of deployments, so it is not the time of the commit, and nobody can type it any more: then the creation times themselves
    count, from the begin of the step on. Round 27 (rt-labyrinth R26-LAB-1): for whichever service it was typed, it is compared with the deployments of ALL services."""
    f = chain_facts(run.chain, step) or {}
    own = (f.get('committed_at_by_service') or {}).get(name)
    given = own or f.get('committed_at')
    if step not in COMMITTED_STEPS or given is None:
        return None
    made = [s['latestDeployment']['at'] for s in ev['services'] if s['latestDeployment'] is not None] + [at for rows in deployments_seen(run).values() for _, at, _ in rows]
    return chain_record(run.chain, step, 'UNKNOWN')['at'] if any([same_moment(given, at) for at in made]) else None

COPIED_HOW = ('committed_at of this step is the time of a deployment, to the second: it was probably copied from the list of deployments, and is not the time of the commit. Nothing has to be deployed for that. The runner knows only that these '
              'deployments were made after the step was begun, not that they came after its commit. Look at the activity of the production environment on Railway now: a service that was deployed BEFORE the '
              'commit does not run the change; deploy only that one once more, and export again')

def runs_the_plan(ev, frozen, run):
    """Round 20 (H5): every service of the plan runs a deployment made after the last step that changed it began, and Railway calls it
    neither failed nor unfinished. The way out of each refusal: deploy (or redeploy) that service, then a fresh export."""
    last, by_begin = last_changes(frozen, run), {}

    def judge(name):
        step, since = last[name]
        ld = next(s['latestDeployment'] for s in ev['services'] if s['service']['name'] == name)
        begun = begin_if_copied(ev, run, step, name) if ld is not None else None  # round 26 (CF1): asked of every one: a time in whole seconds is a little older than the deployment it was copied from
        if begun is not None:
            by_begin.setdefault(step, []).append(name)
            since = begun
        ld = made_after(ev, name, step, since)
        runs_now(ev, name, ld['status'])
        return '%s (%s, %s)' % (name, last[name][0], ld['status'])
    said = for_each(sorted(last), judge)
    for s in ev['services']:  # the frozen plan changes every service (tested); one it did not change must run something all the same
        need(s['latestDeployment'] is not None, 'NOT_DEPLOYED:' + s['service']['name'])
    return '. each service runs a deployment created after the last step that changed it began: ' + ', '.join(said) + health_read_before(ev, run) + ''.join(
        ['. LOOK at %s of %s: %s' % (', '.join(sorted(n)), step, COPIED_HOW) for step, n in sorted(by_begin.items())])

def health_read_before(ev, run):
    """Round 22: the services whose health was read (at their activation) before the deployment that runs at the end was made. The close files of those steps name no
    deployment, and a redeploy at the end is allowed: said, not refused."""
    out = []
    for step in HEALTH_STEPS:
        read = (chain_facts(run.chain, step) or {}).get('health_read_at')
        for n in ('coordinator', 'observer') if step == 'control-activation' else (step.split(':')[1],):
            ld = next(s['latestDeployment'] for s in ev['services'] if s['service']['name'] == n)
            if read is not None and ld is not None and canonical_instant(ld['at']) > read:
                out.append(n)
    return '; deployed again after its health was read at its activation, so look at it now: ' + ', '.join(sorted(out)) if out else ''

def capture_values(ev, path):
    """The instants at `path` of an evidence object; a missing one, or no row at all, is None (fresh_capture refuses)."""
    if type(ev) is not dict:
        return [None]
    if path.startswith('?'):  # only some steps of the kind have it
        return capture_values(ev, path[1:]) if path[1:].partition('.')[0] in ev else []
    head, _, rest = path.partition('.')
    if head == '*':
        return [x for row in ev.values() for x in capture_values(row, rest)] or [None]
    v = ev.get(head)
    return capture_values(v, rest) if rest else [v]

def capture_gate(kind, ev, run, step, now):
    """Round 17 (class C; rt-revenant p1_ledger_switch_stale, p4_old_crash): the row's capture rule."""
    row = EVIDENCE_KINDS[kind]
    if row.when == 'none':
        return
    if row.when == 'last':
        after = last_record_at(run)
    else:
        begun = chain_record(run.chain, step, 'UNKNOWN')
        need(begun is not None, row.code + '_STEP_NOT_BEGUN')
        after = begun['at']
    code = 'HEALTH' if step in HEALTH_STEPS and kind != 'close_export' else row.code
    for path in row.fields:
        for value in capture_values(ev, path):
            fresh_capture(value, after, now, code)

def staged_check(ev, step_name, extra=frozenset(), required=None):
    need(type(ev) is dict and set(ev) == STAGED_KEYS | set(extra), 'STAGED_SCHEMA')
    staged = name_list(ev['staged_services'], SERVICE_NAME, 'STAGED_SCHEMA')
    need(is_int(ev['unrelated_staged_changes']) and type(ev['readback_matches_frozen_plan']) is bool,
         'STAGED_SCHEMA')
    need(ev['unrelated_staged_changes'] == 0 and ev['readback_matches_frozen_plan'] is True, 'STAGED_MISMATCH')
    if required is None:
        need(set(staged) == expected_staged(step_name), 'STAGED_SERVICES_NOT_FROZEN_PHASE')
    else:
        # Round 14 (closed-configuration): required (the recorded converge roles) <= staged <= the phase's roles.
        need(set(staged) <= expected_staged(step_name), 'STAGED_SERVICES_NOT_FROZEN_PHASE')
        missing = sorted(set(required) - set(staged))
        need(not missing, 'CONVERGE_STAGED_MISSING:' + ','.join(missing))
    return 'staged/committed services: ' + ','.join(sorted(staged))

FIRST_DUE_ANEW = ('If observer itself has an old number (the day changed after you staged it): note the time, set BACKUP_FIRST_DUE_UTC_SECONDS=%s on observer, commit, deploy observer, read its values and make '
                  'the export again, and close with backup_first_due_utc_seconds the same number; committed_at can be {service: time}, with the new time for observer and the old one for the others')

def first_due_for(now):
    """D12: 11:00 UTC on the calendar day after the America/Los_Angeles date at close time."""
    need(LA_TZ is not None, 'TZDATA_UNAVAILABLE')
    la_date = now.astimezone(LA_TZ).date()
    nxt = la_date + dt.timedelta(days=1)
    return int(dt.datetime(nxt.year, nxt.month, nxt.day, 11, tzinfo=dt.timezone.utc).timestamp())

FIRST_DUE_MARGIN = dt.timedelta(minutes=60)

def first_due_deadline(due):
    """Round 11b (D12, Andre 2026-12-22): the instant by which control-activation and schedule-activation must be
    done: FIRST_DUE_MARGIN before the recorded first due (02:00 PST / 03:00 PDT on the next Los Angeles morning), in
    UTC and in Los Angeles local time."""
    need(is_int(due) and LA_TZ is not None, 'FIRST_DUE_NOT_RECORDED')
    t = dt.datetime.fromtimestamp(due, dt.timezone.utc) - FIRST_DUE_MARGIN
    la = t.astimezone(LA_TZ)
    return {'utc': t.strftime('%Y-%m-%dT%H:%M:%SZ'),
            'america_los_angeles': la.strftime('%Y-%m-%d %H:%M ') + la.tzname()}
FIRST_DUE_STEPS = ('control-activation', 'schedule-activation')  # round 6b: both arm or enable the first due

def first_due_ahead(run, now):
    """Round 6 (rt-nemesis): the observer arms the D12 first due when it first starts, at control-activation, and
    it cannot be changed after that. So at control-activation begin AND close the recorded first due must still be
    at least FIRST_DUE_MARGIN ahead: FIRST_DUE_IN_PAST, or FIRST_DUE_TOO_SOON inside the margin."""
    due = (chain_facts(run.chain, 'closed-configuration') or {}).get('first_due_utc_seconds')
    need(is_int(due), 'FIRST_DUE_NOT_RECORDED')
    left = due - int(now.timestamp())
    need(left > 0, 'FIRST_DUE_IN_PAST')
    need(left >= FIRST_DUE_MARGIN.total_seconds(), 'FIRST_DUE_TOO_SOON')

def image_source_files():
    out = list(IMAGE_SOURCE_FILES)
    for d in IMAGE_SOURCE_DIRS:
        need(is_kind(REPO_ROOT / d, stat.S_ISDIR), 'IMAGE_SOURCE_MISSING:' + d)
        for dirpath, dirnames, filenames in os.walk(REPO_ROOT / d):
            # Round 7 (rt-inquisitor/rt-counterfeit): Docker's COPY would copy all of these, so none may be there: a
            # __pycache__ entry, a symlinked directory, or an empty directory refuses (clean checkout only).
            need('__pycache__' not in dirnames and '__pycache__' not in filenames, 'IMAGE_SOURCE_DRIFT:PYCACHE')
            need(not any(is_kind(Path(dirpath) / n, stat.S_ISLNK) for n in dirnames), 'IMAGE_SOURCE_DRIFT:SYMLINKED_DIR')
            need(dirnames or filenames, 'IMAGE_SOURCE_DRIFT:EMPTY_DIR')
            dirnames.sort()
            for n in filenames:
                out.append(str((Path(dirpath) / n).relative_to(REPO_ROOT)))
    return sorted(out)

def image_source_check():
    """Round 6b: the checkout holds exactly the image's source files, byte for byte (one digest over all of them);
    any added, removed or changed file refuses IMAGE_SOURCE_DRIFT (see git diff f5fa44b6 -- <those paths>)."""
    files = image_source_files()
    need(len(files) == IMAGE_SOURCE_COUNT, 'IMAGE_SOURCE_DRIFT:FILE_SET')
    for f in files:
        need(is_kind(REPO_ROOT / f, stat.S_ISREG), 'IMAGE_SOURCE_DRIFT:' + credential_plan.outside(f))
    digest = sha(canonical({f: sha(snap(REPO_ROOT / f, CODE_LIMIT, 'IMAGE_SOURCE')) for f in files}))
    need(digest == IMAGE_SOURCE_DIGEST, 'IMAGE_SOURCE_DRIFT')

def run_of(d, ctx):
    if ctx is not None:
        return ctx
    m, m_sha = load_manifest(d)
    return Run(d, m, m_sha, load_chain(d, m, m_sha)) if m is not None else Run(d, None, None, [])

def verify(kind, ev, d, frozen, step=None, ctx=None, evidence_sha=None, now=None):
    """Check names-only evidence for one evidence kind. Returns (note) or raises Refused. Facts a later step must
    match are left in VERIFY_FACTS (see verify_facts)."""
    return verify_facts(kind, ev, d, frozen, step, ctx, evidence_sha, now)[0]

# The one step that uses a close-evidence kind (None: several steps use it, so the caller names the step).
STEP_OF_KIND = {k: (next(s['name'] for s in STEPS if s['evidence'] == k)
                    if sum(s['evidence'] == k for s in STEPS) == 1 else None) for k in EVIDENCE_KINDS}

def verify_facts(kind, ev, d, frozen, step=None, ctx=None, evidence_sha=None, now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    need(kind in EVIDENCE_KINDS, 'UNKNOWN_EVIDENCE_KIND')
    committed = None
    closing = step or STEP_OF_KIND[kind]
    if closing in COMMITTED_STEPS and kind == BY_NAME[closing]['evidence'] and type(ev) is dict and 'committed_at' in ev:
        # Asked for by the close command (load_evidence_full); the checks of each kind keep their closed keys.
        ctx, committed = at_the_commit(run_of(d, ctx), closing, kind, ev, now)
        ev = {k: v for k, v in ev.items() if k != 'committed_at'}
    note, facts = _verify_kind(kind, ev, d, frozen, step, ctx, evidence_sha, now)
    if committed is not None:
        note, facts = (note + '; committed at ' + ', '.join([n + ' ' + x for n, x in sorted(committed[1].items())] or [committed[0]]) + ' by the operator\'s clock',
                       {**(facts or {}), 'committed_at': committed[0], **({'committed_at_by_service': committed[1]} if committed[1] else {})})
    ids = shown_ids(kind, ev)
    if ids:
        known = known_before(frozen, run_of(d, ctx))
        ids_are_what_they_say(ids, known)
        for reader, key in EVIDENCE_KINDS[kind].ids:
            if reader == 'export' and (key is None or key in ev):
                note += judge_deployments(ev if key is None else ev[key], known, frozen)
        facts = with_ids(facts, ids)
    if closing == 'control-activation' and kind != 'close_export':  # round 22 (K38): last, because an id of the plan is named by the rule before it
        copied = copied_from(ev['alert_delivery_receipt_id'], known_values(run_of(d, ctx), frozen))
        if copied:
            raise refused_with('ALERT_RECEIPT_REUSED', [{'your_receipt': ev['alert_delivery_receipt_id'], 'this_run_knows': copied, 'how': 'it is, is a part of, or contains a value of this run '
                                                         '(an id, a digest, a commit, a chain head or a name). Take the id of the delivered test alert from the mail provider\'s own page'}])
    capture_gate(kind, ev, None if EVIDENCE_KINDS[kind].when == 'none' else run_of(d, ctx), step or STEP_OF_KIND[kind], now)
    if type(ev) is dict and 'supervisor_logs' in ev:
        read_in_their_order(ev)
    if closing in HEALTH_STEPS and kind != 'close_export':
        facts = {**(facts or {}), 'health_read_at': instant_of(ev['captured_at'])}
    return note + '; ' + EVIDENCE_KINDS[kind].source, facts

def at_the_commit(run, step, kind, ev, now):
    """(run as the checks of this close see it: with the instants of the commits, see changed_at; (the last of them, {service: its own})). Each after the begin; and
    EVERY instant of a readback in the file (the kind's fields) not before the last commit (round 22, K1/K3)."""
    given, begun = typed_commits(ev['committed_at']), chain_record(run.chain, step, 'UNKNOWN')
    need(begun is not None, 'READBACK_STEP_NOT_BEGUN')
    own = given if type(given) is dict else {}
    if own and step not in TIME_FOR_EACH_STEPS:
        raise refused_with('COMMITTED_AT_SERVICES', [{'how': 'this step takes one time, not one for each service: the time just before its last commit'}])
    if own and (type(ev.get('staged_services')) is not list or sorted(own) != sorted(ev['staged_services'])):
        staged = {x for x in ev['staged_services'] if type(x) is str} if type(ev.get('staged_services')) is list else set()
        raise refused_with('COMMITTED_AT_SERVICES', [{'staged_but_without_a_time': [credential_plan.outside(n) for n in sorted(staged - set(own))], 'a_time_but_not_in_staged_services': [
            credential_plan.outside(n) for n in sorted(set(own) - staged)], 'how': 'one time for the whole step, or a time for each service in staged_services and no other'}])
    begin, last = canonical_instant(begun['at']), max(own.values()) if own else given
    if min(own.values(), default=last) <= begin:
        raise commit_refused('COMMITTED_AT_NOT_AFTER_THE_BEGIN')
    reads = [(p, instant_of(v)) for p in EVIDENCE_KINDS[kind].fields for v in capture_values(ev, p)] or [('now', canonical_instant(stamp(now + CAPTURE_SKEW)))]
    for path, read in reads:
        if read is not None and last > read > begin:  # one from before the begin is capture_gate's to refuse
            e = commit_refused('COMMITTED_AT_AFTER_THE_READBACK')
            e.more = [{'read_before_the_commit': path.removeprefix('?'), 'at': read, 'last_commit': last, 'how': 'take this readback again, after the last commit'}, *e.more]
            raise e
    # Round 25 (rt-nemesis NEM-2): a deployment is created after the commit it comes from. A time that IS the creation time of one was copied from the list of deployments.
    taken = made_at(kind, ev, run, last, own, 'exact')
    if taken:
        raise refused_with('COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT:' + taken[0], [{'your_committed_at': last if not own else own, 'is_when_railway_made_the_deployment_of': taken, 'how': TAKEN_HOW}])
    run = copy.copy(run)
    run.committed = (step, last, own)
    return run, (last, own)

def about_the_commit_time(run, name, kind, ev, facts, ex=None):
    """What is shown before the question of EVERY close with a commit (round 27, rt-counterfeit R26-CF2; until then only where the file showed no deployment at all). A deployment made in the same second is
    named and asked about: a commit can be so quick. Whose deployments the file does not show is said: a time copied from one of those rows cannot be seen here."""
    own = facts.get('committed_at_by_service') or {}
    staged = ev.get('staged_services') or {'compliance-commission': ['compliance'], 'portal': ['client-portal']}.get(name, [])
    kind, ev = (kind, ev) if ex is None else ('close_export', ex)  # round 30: it shows every deployment
    same = made_at(kind, ev, run, facts['committed_at'], own, 'second')
    unseen = sorted(set(staged) - {n for role, n, _, _ in shown_ids_of(kind, ev) if role == 'deployment'})
    return {'look_at_committed_at': own or facts['committed_at'], **({'in_the_same_second_railway_made_the_deployment_of': same} if same else {}),
            **({'this_file_shows_no_deployment_of': unseen} if unseen else {}), 'how': NOT_FROM_THE_LIST}

def made_at(kind, ev, run, given, own, how):
    """The services of which a deployment was made at a typed time: 'exact', or in the same 'second'. Round 27 (rt-labyrinth R26-LAB-1): EVERY typed time (own: one for each service; else given) against EVERY
    deployment this close file shows and every one the run was shown before, of whichever service."""
    rows = [(n, created) for role, n, _, created in shown_ids_of(kind, ev) if role == 'deployment'] + [(n, at) for n, seen in deployments_seen(run).items() for _, at, _ in seen]
    return sorted({n for n, created in rows for t in (own.values() if own else [given]) if t is not None and same_moment(t, created) == how})

TAKEN_HOW = ('the time in the file was taken from the list of deployments. A deployment is made after its commit, so the commit was earlier. Do not deploy anything for this. Look at the activity of the '
             'production environment on Railway for the time of the commit, write exactly that as committed_at, and give the same command again. If it does not show one: write no time that you did not see, and contact the coordinator')

def shown_ids_of(kind, ev):
    """shown_ids of a file whose schema is not checked yet: one that cannot be read shows none (its own check refuses it)."""
    try:
        return [x for x in shown_ids(kind, ev) if x[0] != 'deployment' or instant_of(x[3]) is not None]
    except (KeyError, TypeError, AttributeError, ValueError):
        return []

def nothing_to_commit(run, step):
    """Round 22 (K32): the writer sets its variables without a deployment; when the export at the begin of secret-commit shows them live, with nothing staged, there
    is no commit and no time to give: the begin counts instead."""
    begun = chain_record(run.chain, step, 'UNKNOWN') if step == 'secret-commit' else None
    return begun is not None and (begun['facts'] or {}).get('staged_writer_names') == []

def changed_at(run, step, service=None):
    """Since when a deployment of `service` can run what `step` changed: its own commit if the close gives one per service, else the last commit of the step
    (the PASS record, or the file being checked), else the begin of the step. A PASS of a step with a commit has it recorded: without it nothing is assumed."""
    facts = chain_facts(run.chain, step) or {}
    given, own = facts.get('committed_at'), facts.get('committed_at_by_service') or {}
    need(given is not None or step not in (*COMMITTED_STEPS, 'schedule-activation') or chain_state(run.chain).get(step) != 'PASS' or nothing_to_commit(run, step),
         'COMMITTED_AT_NOT_RECORDED:' + step)
    if given is None and getattr(run, 'committed', (None,))[0] == step:
        _, given, own = run.committed
    return own.get(service) or given or chain_record(run.chain, step, 'UNKNOWN')['at']

def seo_audits_are_off(caps):
    need(type(caps) is list and all(type(c) is str for c in caps) and SEO_KILLED <= set(caps), 'SEO_KILL_SWITCH_NOT_ENGAGED')

def read_in_their_order(ev):
    """Each log was read after its deployment was made; that this is the newest one of now: the export of the same close (close_export_check). The log of the coordinator is the last one read: only it says that an owner was lost after
    its own log was read (rt-counterfeit R31-CF1). At schedule-activation it is read when the time
    of a trigger that nobody answers is over (round 32, rt-counterfeit R32-CF1); and it is not older than the export of the same close (close_export_check)."""
    logs = ev['supervisor_logs']
    for name, row in sorted(logs.items()):
        need(canonical_instant(row['deployment_created_at']) <= canonical_instant(row['captured_at']), 'DEPLOYMENT_CREATED_AFTER_READBACK:' + name)
    if 'coordinator' in logs:
        read = canonical_instant(logs['coordinator']['captured_at'])
        for row in logs.values() if 'trigger_runs' in ev else ():  # the observer's too (round 34)
            after_the_trigger(instant(canonical_instant(row['captured_at'])), ev['trigger_runs']['deployment_created_at'], 'log_not_before')
        need(read >= max([canonical_instant(row['captured_at']) for row in logs.values()]), 'COORDINATOR_LOG_NOT_READ_LAST')

def after_the_trigger(read, made, what):
    """Round 31, 32: what is read at schedule-activation shows something only when a trigger that is refused would have ended with an error."""
    until = instant(canonical_instant(made)) + TRIGGER_HAS_ENDED
    need(read >= until, 'THE_TRIGGER_MAY_STILL_ASK', lambda: [{'its_deployment_was_made': stamp(until - TRIGGER_HAS_ENDED), what: stamp(until)}])

def owner_activated(note, ev, step):
    owner = step.split(':')[1]
    boot = owner_is_closed(ev['supervisor_logs'], owner)
    return note + '; the log of its supervisor says CLOSED, not fenced, NEW: it runs and is shut, its application has not started yet (boot ' + boot + ', recorded)' + order_not_proven(ev['supervisor_logs']), {'boots': {owner: boot}}

def restarted(run, boots):
    """The owners that started anew since their activation: allowed, and said."""
    before = {o: ((chain_facts(run.chain, 'owner-activation:' + o) or {}).get('boots') or {}).get(o) for o in OWNER_ORDER}
    again = [o for o in OWNER_ORDER if before[o] not in (None, boots[o])]
    return '; started again since their activation: ' + ', '.join(again) if again else ''

def _verify_kind(kind, ev, d, frozen, step, ctx, evidence_sha, now):
    if kind == 'decisions':
        blockers = open_blockers('decisions')
        need(not blockers, 'OPEN_DECISIONS:' + ','.join(blockers))
        check_inputs(frozen, code_manifest())
        obj, rows = decisions_obj()
        try:
            freeze_plan.check_decision_ids(rows)
        except freeze_plan.Refused as e:
            raise Refused(str(e)) from None
        # Round 10 (B1, rt-counterfeit vacuous-success-condition:1859): ev = the fingerprints Andre typed at this step
        # ({id: fp}), exactly one per row WHATEVER its status; a file with zero rows refuses (DECISIONS_EMPTY).
        need(len(rows) > 0, 'DECISIONS_EMPTY')
        every = {r['id']: decision_fp(r) for r in rows}
        need(type(ev) is dict and ev == every, 'DECISIONS_NOT_CONFIRMED')
        if frozen.get('kind') == 'admission':
            # Round 10: in the admission run no row may still block admission (D14/D16 resolved by then).
            blocking = open_blockers('admission')
            need(not blocking, 'ADMISSION_BLOCKED_BY_DECISIONS:' + ','.join(blocking))
        listed = '; '.join(r['id'] + ' ' + r['status'] + ('' if r['status'] == 'RESOLVED' else
                                                         ' (still blocks ' + ','.join(r['blocks']) + ')') for r in rows)
        return ('all ' + str(len(rows)) + ' decisions shown; founder typed the fp of every one: ' + listed
                + '; decision set pinned; frozen inputs match'), {**decision_set(obj, rows),
                                                                  'founder_typed_fp': dict(sorted(every.items()))}
    if kind == 'writer_state':
        note, names, state_sha = writer_result(run_of(d, ctx), d)
        # Rule 34: a name the inventory showed at the begin was not written, except the maps of callers: the writer adds its own callers to these.
        had = {s + '.' + n for s, x in expected_after('closed-configuration', frozen, run_facts(run_of(d, ctx)))['services'].items() for n in x['variableNames']}
        there = sorted(set(names) & had - {s + '.' + n for s, n in {*credential_plan.CALLERS, credential_plan.LEDGER_MAP}})
        need(not there, 'WRITER_NAMES_THAT_WERE_THERE_BEFORE:' + credential_plan.shortened(','.join(there), 200))
        return note + ' (' + str(len(names)) + ' names)', {'writer_state_sha256': state_sha,
                                                         'completed_names': sorted(names)}
    if kind == 'inventory':
        # R14-Q1 (rt-revenant stale-state-accepted:writer_binding.py:7; brief item 3): the writer binding's names come
        # from this export, which the runner checks itself: the one export model on the plan's target, captured after
        # the run's last record (the closed-configuration PASS) and fresh, nothing staged anywhere (check_baseline:
        # STAGED_CHANGES_PRESENT / STAGED_VOLUME_CHANGES / BASELINE_STAGED). It replaces R7-Q1's typed staged count.
        run = run_of(d, ctx)
        shows_it_ran('secret-provision', ev, plan_target(frozen))
        # Round 15 (rt-revenant stale-state-accepted:2366, brief item 2): production must still be exactly the state
        # the closed-configuration PASS proved (the full comparison model), before READY and the one-time latch.
        # Round 17: captured more than CAPTURE_SKEW after that PASS (a clock up to 60 s ahead cannot carry an export
        # taken before it across).
        return ('inventory export fresh, nothing staged environment-wide (D04); against the closed-configuration state: '
                + proven_export(ev, frozen, 'closed-configuration', run, last_record_at(run), now, 'INVENTORY',
                                'INVENTORY_NOT_CONVERGED', skew_after=True)), None
    if kind == 'baseline':
        return baseline_check(ev, frozen, evidence_sha, now), None  # round 10b/17: after begin (capture_gate)
    if kind == 'capacity':
        need(type(ev) is dict, 'CAPACITY_SCHEMA')
        # Round 7: measured_at is one canonical instant (never only what fromisoformat happens to read).
        need(type(ev.get('measured_at')) is str and ISO_INSTANT.fullmatch(ev['measured_at']) is not None,
             'CAPACITY_MEASURED_AT_NOT_CANONICAL')
        try:
            result = capacity_report.sitting_report({k: v for k, v in ev.items() if k not in set(CAPACITY_CLOSE['sitting']) - set(CAPACITY_MEASURED)}, now, profile=json.loads(gate5_text('capacity_profile.json')),
                                                    future_skew_seconds=CAPTURE_SKEW.total_seconds())  # round 11
        except (ValueError, TypeError, AttributeError, KeyError) as e:
            # Only capacity_report's own codes are shown; any other message (e.g. a fromisoformat error that repeats
            # the evidence value) is never echoed to the operator.
            code = str(e) if isinstance(e, ValueError) and str(e) in CAPACITY_CODES else 'SCHEMA'
            raise Refused('CAPACITY_' + code) from None
        # N24: the answer is capacity_report's own, word for word, here and in the operator's command: every store that holds admission and why, or
        # that today's sizes are below the limits. Growth is not asked for: before opening there is no client who could have caused any.
        if result['refusal'] is not None:
            raise refused_with('CAPACITY_' + result['refusal'], result['ways_out'])
        note = result['note']
        run = run_of(d, ctx)
        if run.m['kind'] != 'sitting':
            extra = sorted(set(ev) - set(CAPACITY_CLOSE[run.m['kind']]))
            if extra:
                raise refused_with('CAPACITY_SCHEMA', [{'take_these_keys_out': [x if x in CAPACITY_CLOSE['sitting'] else credential_plan.outside(x) for x in extra], 'how': 'in an admission run the close file of capacity has exactly ' + ' and '.join(CAPACITY_CLOSE['admission']) +
                                                        ': take the others out and give the same command again'}])
            return note, None
        # Round 19 (class D): sitting 1's last step also proves what sitting 1 left: a full export equal to the plan's end state.
        need('end_state_export' in ev, 'CAPACITY_END_STATE_EXPORT_REQUIRED')
        begun = chain_record(run.chain, step or STEP_OF_KIND[kind], 'UNKNOWN')
        need(begun is not None, 'CAPACITY_STEP_NOT_BEGUN')
        more, end = end_state_check(ev['end_state_export'], frozen, run, begun['at'], now, ev.get('portal_health_read_from'))
        return note + '; end state of sitting 1: ' + more, {'end_state': end}
    if kind == 'adopt':
        # Round 12 (path A, ADOPT): a fresh export after this step's begin. Round 13: compared field by field with the
        # FULL expected state after production-branch-repoint (expected_after); client-portal empty (D01) first.
        run = run_of(d, ctx)
        begun = chain_record(run.chain, 'new-resources', 'UNKNOWN')
        need(begun is not None, 'ADOPT_STEP_NOT_BEGUN')
        # Round 17: client-portal EMPTY (D01) is checked by export_for on every export (ADOPT_PORTAL_NOT_EMPTY here).
        note = proven_export(ev, frozen, 'new-resources', run, begun['at'], now, 'ADOPT', 'ADOPT_INCOMPLETE')
        t = plan_target(frozen)
        return ('adopted 5 services and 3 volumes; against the plan\'s state after the repoint: ' + note + deployed_and_running(ev, frozen, run, 'new-resources', pt.REPO_SOURCED), {'services': {n: t['services'][n] for n in freeze_plan.NEW},
                                              'volumes': {n: t['volumes'][n] for n in freeze_plan.NEW_VOLUMES}})
    if kind == 'converge':
        # Round 12/13 (CONVERGE) at begin: a fresh export (after the run's last record); the per-service differences
        # to the target are the begin screen (converge_table, printed by begin) and a count summary in the note.
        run = run_of(d, ctx)
        diffs, model, expected = converge_begin(ev, frozen, run, now)
        return ('converge: ' + str(len(diffs)) + ' differences, every one removed by a frozen closed-configuration '
                'operation (table above); against the state after them: ' + export_note(ev, model, expected)), None
    if kind == 'staged':
        extra = STAGED_EXTRA.get(step, frozenset())
        owned = {'own_start_commands'} if step == 'closed-configuration' else set()
        need(type(ev) is dict and set(ev) - owned == STAGED_KEYS | extra, 'STAGED_SCHEMA')
        required = None
        if step == 'closed-configuration':
            # Round 14 (rt-nemesis unowned-surface:2186): the services that MUST be staged are the roles whose
            # converge diff (source, settings, deletes) was non-empty at begin (recorded in the begin record); a
            # role whose only change is a value may also be staged. The values are proven by converged_values.
            begun = chain_record(run_of(d, ctx).chain, 'closed-configuration', 'UNKNOWN')
            need(begun is not None, 'CONVERGE_STEP_NOT_BEGUN')
            required = (begun.get('facts') or {}).get('converge_roles')
            need(type(required) is list, 'CONVERGE_ROLES_NOT_RECORDED')
        note = staged_check({k: v for k, v in ev.items() if k not in extra | owned}, step, required=required)
        if step == 'closed-configuration':
            due = ev['backup_first_due_utc_seconds']
            need(is_int(due) and due == first_due_for(now), 'FIRST_DUE_INVALID', lambda: [{
                'your_file': credential_plan.outside(due), 'it_must_be': first_due_for(now), 'how': 'the first due time is 11:00 UTC on the day after the close, by the date in Los Angeles. It is ' + str(first_due_for(now))
                + ' until midnight in Los Angeles. If only the file is wrong, correct it. ' + FIRST_DUE_ANEW % first_due_for(now)}])
            # Round 13 (CONVERGE = full comparison): the export after the commit (not the begin export; captured more
            # than CAPTURE_SKEW after the begin record) equals the FULL expected state of all 12 services and 7
            # volumes; the non-secret values read back equal the plan's, the first due included.
            run = run_of(d, ctx)
            begun = chain_record(run.chain, 'closed-configuration', 'UNKNOWN')
            need(begun is not None, 'CONVERGE_STEP_NOT_BEGUN')
            proven = proven_export(ev['converged_export'], frozen, 'closed-configuration', run, begun['at'], now,
                                   'CONVERGED', 'CONVERGE_INCOMPLETE', skew_after=True)
            need(evidence_identity(ev['converged_export']) != begun['evidence_sha256'], 'CONVERGED_SAME_AS_BEGIN')
            ran = deployed_and_running(ev['converged_export'], frozen, run, step, pt.REPO_SOURCED)  # round 23 (N14): every service of the phase, not only those the file lists as staged
            converge_values(ev['converged_values'], frozen, due, begun['at'], now)
            if 'own_start_commands' in ev:
                note += own_start_commands(ev['own_start_commands'], ev['converged_export'])
            return (note + '; converged: ' + proven + ran
                    + '; the plan\'s non-secret values read back after the begin (converged_values); observer first due '
                    '11:00 UTC the day after the Los Angeles close date (D12), read back and recorded',
                    {'first_due_utc_seconds': due})
        if step == 'control-activation':
            first_due_ahead(run_of(d, ctx), now)
            rid = ev['alert_delivery_receipt_id']
            need(type(rid) is str and RECEIPT_ID.fullmatch(rid) is not None, 'ALERT_RECEIPT_INVALID')
            # Round 15/16: an id already recorded in this run (any earlier record's facts value, note or evidence digest:
            # a deployment id, a commit, a receipt; compared case-insensitively, never against a facts key) refuses.
            # Offline the runner cannot prove the receipt is new to the alert provider; that stays the operator's.
            need(rid.casefold() not in recorded_strings(run_of(d, ctx)), 'ALERT_RECEIPT_REUSED')  # and known_values, after the ids have been named (verify_facts)
            said = supervisor_lines(ev['supervisor_logs'], ('coordinator', 'observer', *OWNER_ORDER))
            boots, told = all_are_open(ev['supervisor_logs'], (chain_facts(run_of(d, ctx).chain, 'closed-configuration') or {}).get('first_due_utc_seconds'), rid)
            logs_of_their_deployments(run_of(d, ctx), ev['supervisor_logs'], said)
            need(is_int(ev['through_the_coordinator']) and ev['through_the_coordinator'] == 200, 'COORDINATOR_DOES_NOT_ANSWER')
            seo_audits_are_off(ev['seo_capabilities_by_env'])
            return (note + '; the logs say: coordinator and all five owners OPEN, observer armed for the recorded first due, test alert ACCEPTED for both addresses; a request through the coordinator answered 200 and shows seo audits killed by env (D16), '
                    'as read back' + restarted(run_of(d, ctx), boots) + also_told(told) + order_not_proven(ev['supervisor_logs']) + '; alert delivery receipt id ' + json.dumps(rid) + ' (compare it with the alert '
                    'mail, not with a deployment) well-formed '
                    'and not one recorded earlier in this run (recorded; its delivery is the operator\'s readback, '
                    'not verified by the runner)', {'alert_delivery_receipt_id': rid, 'boots': boots, 'coordinator_log_began': began(said['coordinator'])})
        if step in HEALTH_STEPS:
            return owner_activated(note, ev, step)
        return note, None
    if kind == 'seo_activation':
        if step is not None:  # every close names its step
            need(type(ev) is dict and set(ev) == STAGED_KEYS | OWNER_LOG_KEYS, 'STAGED_SCHEMA')
            return owner_activated(staged_check({k: v for k, v in ev.items() if k in STAGED_KEYS}, step), ev, step)
        # TO BE REMOVED with r30/TEXTS-B.md, part 3 (OWNER_HEALTH_KEYS).
        need(type(ev) is dict and set(ev) == STAGED_KEYS | {'seo_capabilities_by_env'} | OWNER_HEALTH_KEYS, 'STAGED_SCHEMA')
        seo_audits_are_off(ev['seo_capabilities_by_env'])
        note = staged_check({k: v for k, v in ev.items() if k in STAGED_KEYS}, 'owner-activation:seo')
        need(ev['native_health'] == 'healthy' and ev['control_authentication'] == 'PASS', 'OWNER_NOT_HEALTHY')
        return note, None
    if kind == 'ledger_switch':
        need(type(ev) is dict and set(ev) == STAGED_KEYS | {'compliance_variable_names', 'compliance_names_captured_at'}, 'STAGED_SCHEMA')
        note = staged_check({k: v for k, v in ev.items() if k in STAGED_KEYS}, 'ledger-switch')
        names = name_list(ev['compliance_variable_names'], VARIABLE_NAME, 'LEDGER_SWITCH_SCHEMA')
        need('LEDGER_SERVICE_URL' not in names, 'COMMISSION_LEDGER_URL_STILL_ON_COMPLIANCE')
        # Round 4: the readback must be exactly the names Compliance holds at this point (non-empty), not merely
        # lack LEDGER_SERVICE_URL: an empty, partial or foreign readback refuses.
        expected = expected_compliance_names(run_of(d, ctx))
        need({n for n in names if not n.startswith('RAILWAY_')} == expected, 'LEDGER_SWITCH_COMPLIANCE_NAMES')
        return (note + '; Compliance names read back exactly as expected (' + str(len(expected))
                + '), LEDGER_SERVICE_URL absent'), None
    if kind == 'routing':
        need(type(ev) is dict and set(ev) == STAGED_KEYS | {'services'}, 'STAGED_SCHEMA')
        note = staged_check({k: v for k, v in ev.items() if k != 'services'}, 'routing')
        services = ev['services']
        need(type(services) is dict and set(services) == set(ROUTING_REDEPLOYED) | {'ledger'}, 'READBACK_SERVICE_SET')
        run = run_of(d, ctx)
        led = services['ledger']
        # Round 8: the Ledger row also carries deployment_id and captured_at, fresh like the others, and its id is a
        # new deployment (ledger-switch changed the Ledger after every earlier readback).
        need(type(led) is dict and set(led) == LEDGER_READBACK_FIELDS and led['source'] == 'image'
             and led['image_sha256'] == ledger_owner_digest(), 'READBACK_LEDGER_NOT_OWNER_IMAGE')
        begun = chain_record(run.chain, 'routing', 'UNKNOWN')
        need(begun is not None, 'READBACK_STEP_NOT_BEGUN')
        others, facts = production_readback({k: v for k, v in services.items() if k != 'ledger'}, run,
                                            ROUTING_REDEPLOYED, 'routing', now, must_run('routing', services_changed(frozen, run, 'routing')), led)
        return (note + '; ' + ','.join(ROUTING_REDEPLOYED) + ' read back production@' + PRODUCTION_COMMIT_FULL
                + ' (fresh; new deployment ids); ledger on the owner image set at ledger-switch (fresh; new deployment '
                'id)' + others), facts
    if kind == 'commission':
        note, digest = commission_check(ev), ev['log_sha256']
        need(digest not in known_values(run_of(d, ctx), frozen), 'COMMISSION_LOG_DIGEST_IS_ANOTHER_VALUE_OF_THIS_RUN:COPY_IT_FROM_THE_OUTPUT_OF_THE_ONE_SHOT')
        if 'after_the_one_shot' in ev:
            note += after_the_one_shot(run_of(d, ctx), ev['after_the_one_shot'])
        return note + '; log digest ' + digest + ' as the one-shot printed it', {'log_sha256': digest}
    if kind == 'crash':
        # Round 17 (rt-revenant p4_old_crash): the approved target (D09), a deployment id this run has not recorded
        # before, and a crash after this step's begin.
        need(type(ev) is dict and set(ev) == CRASH_KEYS, 'CRASH_SCHEMA')
        need(ev['service'] == CRASH_TARGET, 'CRASH_TARGET_NOT_APPROVED')
        need(ev['deployment_status'] == 'CRASHED' and ev['matching_email_received'] is True, 'CRASH_EMAIL_NOT_PROVEN')
        i = ev['deployment_id']
        need(type(i) is str and freeze_plan.UUID.fullmatch(i) is not None, 'CRASH_DEPLOYMENT_ID')
        run = run_of(d, ctx)
        begun = chain_record(run.chain, 'crash-notification', 'UNKNOWN')
        need(begun is not None, 'CRASH_STEP_NOT_BEGUN')
        need(type(ev['crashed_at']) is str and ISO_INSTANT.fullmatch(ev['crashed_at']) is not None
             and type(ev['captured_at']) is str and ISO_INSTANT.fullmatch(ev['captured_at']) is not None, 'CRASH_SCHEMA')
        try:
            deployments_rule(run, 'crash-notification', {CRASH_TARGET: {**ev, 'captured_at': ev['crashed_at']}}, must_run('crash-notification', {CRASH_TARGET}))
        except Refused as e:
            if not str(e).startswith(DEPLOY_AGAIN):
                raise
            raise refused_with(str(e), [CRASH_OF_AN_OLD_ONE]) from None
        need(i not in recorded_strings(run), 'CRASH_DEPLOYMENT_ALREADY_RECORDED')
        at = [dt.datetime.fromisoformat(canonical_instant(ev[k]).replace('Z', '+00:00')) for k in ('crashed_at', 'captured_at')]
        need(dt.datetime.fromisoformat(begun['at']) < at[0], 'CRASH_NOT_AFTER_BEGIN')
        need(at[0] <= at[1], 'CRASH_AFTER_THE_READBACK:WAIT_AND_READ_THE_SAME_CRASH_AGAIN')  # round 22 (K35): no second crash is needed
        return ('synthetic crash of ' + CRASH_TARGET + ' (D09) and its email reported; OOM and child-failure delivery '
                'remain unproven', {'crash_deployment_id': i})
    if kind == 'schedule':
        need(type(ev) is dict and set(ev) - {'trigger_runs', 'supervisor_logs'} == SCHEDULE_KEYS, 'SCHEDULE_READBACK')
        need(ev['cron'] == '0 11 * * *' and ev['trigger_launch_enabled'] == '1', 'SCHEDULE_READBACK')
        due = ev['first_due_utc_seconds']
        # D12 round 3: the value is chosen and checked once, at closed-configuration (the observer arms it at its
        # first start); this readback must equal that recorded value, whatever the clock says now.
        recorded = (chain_facts(run_of(d, ctx).chain, 'closed-configuration') or {}).get('first_due_utc_seconds')
        need(is_int(recorded), 'FIRST_DUE_NOT_RECORDED')
        need(is_int(due) and due == recorded, 'FIRST_DUE_INVALID', lambda: [{
            'your_file': credential_plan.outside(due), 'recorded_at_closed_configuration': recorded, 'how': 'read BACKUP_FIRST_DUE_UTC_SECONDS of observer on Railway once more. If it is the recorded number, correct the '
            'file and give the same command again. If it is another one: change nothing, deploy nothing, and contact the coordinator'}])
        # Round 4: and it must still be ahead (a past first due would make the trigger submit a backup at once).
        # Round 6b: with the same 60-minute margin as control-activation.
        first_due_ahead(run_of(d, ctx), now)
        runs = ''
        if 'trigger_runs' in ev:
            fresh_capture(ev['captured_at'], None, now, 'SCHEDULE')  # first: a time copied wrong is no reason to deploy once more
            runs = trigger_runs(run_of(d, ctx), ev['trigger_runs'], ev['captured_at'])
        if 'supervisor_logs' in ev:
            said = supervisor_lines(ev['supervisor_logs'], ('observer', 'coordinator'))
            coordinator_is_open(said['coordinator'])
            told = observer_watches(said['observer'], recorded)
            logs_of_their_deployments(run_of(d, ctx), ev['supervisor_logs'], said)
            runs += '; the log of the coordinator, read after that deployment, says that the business is open, and that of the observer tells no trouble that stands' + also_told(told) + order_not_proven(ev['supervisor_logs'])
        return ('schedule read back; first due equals the value recorded at closed-configuration (D12)' + runs,
                {'committed_at': instant_of(ev['captured_at'])})  # round 21: deployed after this readback, not before it
    if kind == 'images_before':
        return images_before_check(ev, frozen, run_of(d, ctx))
    if kind == 'repoint':
        return repoint_check(ev, frozen, run_of(d, ctx), now)
    if kind == 'production_readback':
        # Round 5 (merge): the step's own named checks, plus merge-only data the runner verifies with git.
        need(type(ev) is dict and set(ev) == {'services', 'result', 'checked', 'main_merge_commit',
                                              'reviewed_head_commit'}, 'READBACK_SCHEMA')
        note = attest_step({k: ev[k] for k in ('result', 'checked')}, 'merge')
        # Round 6: the reviewed head is the one pinned in the frozen plan (freeze_plan --reviewed-head), exactly.
        pinned = frozen.get('reviewed_head_commit')
        need(type(pinned) is str and COMMIT.fullmatch(pinned) is not None, 'MERGE_REVIEWED_HEAD_NOT_PINNED')
        need(ev['reviewed_head_commit'] == pinned, 'MERGE_REVIEWED_HEAD_NOT_PLAN')
        run = run_of(d, ctx)
        begun = chain_record(run.chain, CUSTODY_STEP, 'UNKNOWN')
        since = begun['facts'].get('main_tip') if begun is not None and begun['facts'] else None
        need(type(since) is str and COMMIT.fullmatch(since) is not None, 'MERGE_MAIN_TIP_NOT_RECORDED')
        note += '; ' + merge_commit_check(ev['main_merge_commit'], ev['reviewed_head_commit'], since, getattr(run, 'git', None))
        others, facts = production_readback(ev['services'], run_of(d, ctx), pt.REPO_SOURCED, 'merge', now)  # record only
        return (note + '; production@' + PRODUCTION_COMMIT_FULL + ' read back: ' + ','.join(sorted(ev['services']))
                + others, facts)
    if kind == 'secret_commit':
        return secret_commit_check(ev, d, ctx, now, frozen)
    if kind == 'compliance_guard':
        guard_fatal_first(ev)
        return compliance_guard(ev), None  # its capture time: capture_gate
    if kind == 'writer_export':
        # Round 17 (rt-revenant p2_inventory_expired): before anything the writer wrote is committed, a fresh full
        # export equals the state after the writer: drift during its long preflight or its writes refuses here. A plain
        # refusal: the step is not begun and the export can be taken again. Round 18: the writer's names may be listed as
        # staged (D04): the ORIGINAL passes the closed schema first (plain names, exact flags), then all or none are.
        run = run_of(d, ctx)
        written = written_names(chain_facts(run.chain, 'secret-provision'))
        note = proven_export(ev, frozen, 'secret-provision', run, last_record_at(run), now, 'SECRET_COMMIT_EXPORT',
                             'SECRET_COMMIT_DRIFT', skew_after=True, staged=written)
        # Round 25 (rt-inquisitor INQ-3): a change staged over a value the writer set would replace it, and nobody has the generated ones. A name that was there before the writer
        # (LEDGER_CALLERS) is live in any case.
        before = expected_after('closed-configuration', frozen, run_facts(run))['services']
        over = sorted(n + '.' + x for s in ev['services'] for n in [s['service']['name']] for x in s['stagedChanges'] if x in s['variableNames'] and x not in before[n]['variableNames'])
        need(not over, 'SECRET_COMMIT_STAGED_OVER_LIVE:' + credential_plan.shortened(','.join(over), 200), lambda: [{'staged_again_although_live': over, 'how': STAGED_OVER_HOW}])
        return ('production against the state after secret-provision (names only: a name does not prove its value): '
                + note), {'staged_writer_names': sorted(n for s in ev['services'] for n in
                                                        (s['service']['name'] + '.' + x for x in s['stagedChanges']))}
    if kind == 'close_export':
        return close_export_check(ev, frozen, run_of(d, ctx), step, now), None
    if kind == 'commission_export':
        return commission_export_check(ev, frozen, run_of(d, ctx), now), None
    if kind == 'commission_guard':
        guard_fatal_first(ev, COMMISSION_GUARD_EXTRA)
        note = compliance_guard(ev)
        staged = ev['staged_on_compliance']
        need(staged.get('LEDGER_SERVICE_URL') == pt.COMMISSION_LEDGER_URL, 'COMMISSION_LEDGER_URL_NOT_STAGED')
        need(staged.get('start_command') == COMMISSION_ONE_SHOT, 'COMMISSION_START_COMMAND_NOT_STAGED')
        need(set(staged) == {'LEDGER_SERVICE_URL', 'start_command'} and ev['unrelated_staged_changes'] == 0,
             'COMMISSION_STAGED_MISMATCH')
        # Round 19 (rt-gremlin partial_guard): the whole list, as at ledger-switch: a cut-short one proves no absence.
        run = run_of(d, ctx)
        own = lambda names: {n for n in names if not n.startswith('RAILWAY_')}  # noqa: E731
        want = own(expected_after('secret-provision', frozen, run_facts(run))['services']['compliance']['variableNames'])
        need(own(ev['compliance_variable_names']) == want, 'COMMISSION_GUARD_COMPLIANCE_NAMES')
        return note + '; legacy Ledger URL and one-shot staged on Compliance, nothing else', None
    if kind == 'attest':
        if step == 'admission':
            # Round 11b (B, Andre 2026-12-22; rt-nemesis business-logic-abuse:1542): any number of admission runs may
            # bind one sitting 1, so the admission attestation names its own admission run (admission_run_id = this
            # run's id, printed at begin admission). Its evidence identity is then per run: an evidence marker left
            # by a failed claim in one admission run never blocks the attestation of another.
            need(type(ev) is dict and 'admission_run_id' in ev, 'ADMISSION_RUN_ID_REQUIRED')
            need(ev['admission_run_id'] == run_of(d, ctx).m['run_id'], 'ADMISSION_RUN_ID_NOT_THIS_RUN')
            ev = {k: v for k, v in ev.items() if k != 'admission_run_id'}
        return attest_step(ev, step), None

CRASH_OF_AN_OLD_ONE = {'how': 'the file shows a crash of a deployment that was there before this step. The step needs the crash of a NEW one. First look whether the id and the time were copied from the '
                              'right row. If they were: make the approved crash once more, as the step says, with a new deployment of backup-trigger, wait for its e-mail, and give the file of that '
                              'crash. A new deployment that runs well is no crash and does not help'}
CRASH_TARGET = 'backup-trigger'  # D09 (RESOLVED): the approved synthetic crash target
CRASH_KEYS = frozenset({'service', 'deployment_id', 'deployment_created_at', 'deployment_status', 'crashed_at', 'matching_email_received',
                        'captured_at'})

# Routing redeploys these three (D07); the Ledger is image-sourced after ledger-switch (see questions file).
ROUTING_REDEPLOYED = ('detection', 'orchestrator', 'stripe-gateway')
LEDGER_READBACK_FIELDS = frozenset({'source', 'image_sha256', 'deployment_id', 'deployment_created_at', 'captured_at'})  # round 8/19
# Q3 (Andre, 2026-12-20): routing also reads back the Ledger, which ledger-switch moved to the owner image.

def ledger_owner_digest():
    """sha256 digest of the image the ledger-switch phase sets on the Ledger (phase_templates, manifest-pinned)."""
    phase = next(p for p in templates()['phases'] if p['name'] == 'ledger-switch')
    images = [o['arguments'].get('image') for o in phase['operations'] if o['tool'] == 'connect_service_source'
              and o['arguments'].get('serviceId') == '<service-id:ledger>']
    need(len(images) == 1 and type(images[0]) is str and re.fullmatch(r'[^@\s]+@sha256:[0-9a-f]{64}', images[0]),
         'LEDGER_OWNER_IMAGE_NOT_IN_PLAN')
    return images[0].rsplit(':', 1)[1]

def phase_variable_names(phase_name, role):
    """Variable names a phase sets on one role's service (phase_templates, manifest-pinned)."""
    phase = next(p for p in templates()['phases'] if p['name'] == phase_name)
    out = set()
    for o in phase.get('operations', []):
        a = o['arguments']
        if o['tool'] == 'set_variables' and a.get('serviceId') == '<service-id:' + role + '>':
            out |= set(a.get('variables', {}))
    return out

def expected_compliance_names(run):
    """Compliance's variable names after ledger-switch (every RAILWAY_* name excluded): closed-configuration's
    Compliance variables, the writer's Compliance names recorded at secret-provision, and the commission URL, minus
    LEDGER_SERVICE_URL, which ledger-switch deletes. Non-empty by construction or refused."""
    facts = chain_facts(run.chain, 'secret-provision') or {}
    written = facts.get('completed_names')
    need(type(written) is list and written, 'WRITER_STATE_NOT_RECORDED')
    names = (phase_variable_names('closed-configuration', 'compliance')
             | {n.split('.', 1)[1] for n in written if n.startswith('compliance.')}
             | phase_variable_names('compliance-commission', 'compliance')) - {'LEDGER_SERVICE_URL'}
    names = {n for n in names if not n.startswith('RAILWAY_')}  # Railway's own names are excluded on both sides
    need(names, 'LEDGER_SWITCH_COMPLIANCE_NAMES')
    return names

# Round 7 (rt-gremlin info :1863): a fresh seed commission with the f5fa44b6 image code writes 2 log records in
# the first pass and 3 after the restart (measured with compliance_commission.commission and the compliance-py test
# Ledger fake). 16 leaves room for a Ledger-side difference and still refuses an implausible count.
COMMISSION_LOG_RECORDS_MAX = 16

def commission_check(ev):
    """compliance_commission.py's COMMISSIONED_CLOSED object, exact key set, plus the D11 readback."""
    need(type(ev) is dict, 'COMMISSION_NOT_CLOSED')
    need('deployment_status' not in ev, 'DEPLOYMENT_STATUS_IS_NOT_PROOF')
    need(set(ev) - {'after_the_one_shot'} == COMMISSION_KEYS | {'start_command_readback', 'start_command_captured_at'}, 'COMMISSION_SCHEMA')
    need(ev['state'] == 'COMMISSIONED_CLOSED' and ev['seed_sha256'] == SEED_SHA256 and ev['seed_approved'] is False
         and ev['listener_started'] is False and ev['scheduler_started'] is False
         and type(ev['log_sha256']) is str and HEX64.fullmatch(ev['log_sha256']) is not None, 'COMMISSION_NOT_CLOSED')
    passes = ev['passes']
    need(type(passes) is list and len(passes) == 2 and all(type(p) is dict and set(p) == PASS_KEYS for p in passes),
         'COMMISSION_RESTART_PROOF')
    need(all(type(p['existing_store']) is bool for p in passes)
         and [p['existing_store'] for p in passes] == [False, True]
         and all(type(p['proposal_id']) is str and PROPOSAL_ID.fullmatch(p['proposal_id']) for p in passes)
         and passes[0]['proposal_id'] == passes[1]['proposal_id']
         and all(is_int(p['log_records']) for p in passes)
         and 1 <= passes[0]['log_records'] <= passes[1]['log_records'] <= COMMISSION_LOG_RECORDS_MAX,
         'COMMISSION_RESTART_PROOF')
    # D11: the one-shot start command is gone again (readback null = no start command) before anything else deploys.
    need(ev['start_command_readback'] is None, 'COMMISSION_START_COMMAND_NOT_RESTORED')
    return 'compliance commissioned closed; seed not approved; restart proof consistent; start command back to none'

NOTHING_AFTER_THE_ONE_SHOT = 'COMMISSION_NOTHING_DEPLOYED_AFTER_THE_ONE_SHOT'
AFTER_THE_ONE_SHOT = frozenset({'deployment_id', 'deployment_created_at', 'start_command', 'log_ends_at', 'captured_at'})
NEVER_AGAIN = 'do not redeploy and do not restart Compliance while its newest deployment is the one-shot: it would run again'

def after_the_one_shot(run, row):
    """Round 28 (Andre, 2026-12-25: D11): emptying the start command is deployed too, and this is that deployment. Without it the newest deployment stays the one-shot, a Redeploy or a Restart runs it again, and the settings
    show nothing of it. It is a new one, made after the last commit; its OWN page shows no start command; and its log ends at config.load, because the Legal URL comes at routing. Returns the end of the note."""
    need(type(row) is dict and set(row) == AFTER_THE_ONE_SHOT, 'COMMISSION_SCHEMA')
    if row['start_command'] is not None or type(row['log_ends_at']) is str and 'COMPLIANCE_COMMISSION' in row['log_ends_at'].upper():
        raise refused_with('COMMISSION_ONE_SHOT_WOULD_RUN_AGAIN', [{'compliance': NEVER_AGAIN}])
    need(row['log_ends_at'] == 'config.load', 'COMMISSION_COMPLIANCE_ENDED_ELSEWHERE')
    need(type(row['deployment_id']) is str and freeze_plan.UUID.fullmatch(row['deployment_id']) is not None, 'READBACK_DEPLOYMENT_ID:compliance')
    need(type(row['deployment_created_at']) is str and ISO_INSTANT.fullmatch(row['deployment_created_at']) is not None, 'DEPLOYMENT_CREATED_AT_INVALID:compliance')
    try:
        deployment_rule(run, 'compliance-commission', 'compliance', row['deployment_id'], row['deployment_created_at'], row['captured_at'], True)
    except Refused as e:
        if not str(e).startswith(('READBACK_REPLAYED:', 'DEPLOYMENT_NOT_AFTER_BEGIN:', 'DEPLOYMENT_NOT_AFTER_THE_COMMIT:')):
            raise
        raise refused_with(NOTHING_AFTER_THE_ONE_SHOT, [{'the_deployment_you_gave': credential_plan.shortened(str(e), 200), 'compliance': NEVER_AGAIN}]) from None  # never the advice of for_each: `deploy it once more`
    return '; the start command back to none is deployed: Compliance ends at config.load again'

# Round 28 (item 51; practice project, 2026-12-25): a Redeploy runs the start command of the deployment it repeats, and the settings, so every export, show the new one all the same. Where a step changed a start
# command its close therefore asks what the page of that ONE deployment shows, and compares it with the plan's (freeze_plan.plan_expect: the three admin roles; the owners have none).
SCHEDULE_KEYS = frozenset({'cron', 'trigger_launch_enabled', 'first_due_utc_seconds', 'captured_at'})
# The trigger asks for 600 s, waits 15 s between two tries, and one try takes a few seconds (cold/admin_entrypoint.py); a container needs its time to start. Round 31.
TRIGGER_HAS_ENDED = dt.timedelta(minutes=13)
TRIGGER_RUNS = frozenset({'deployment_id', 'deployment_created_at', 'start_command', 'captured_at'})

ADMIN_ROLES = freeze_plan.plan_expect()['start_command']

def runs_the_plans_command(name, shown):
    planned = ADMIN_ROLES[name]
    if shown != planned:
        raise refused_with('START_COMMAND_NOT_THE_PLANS:' + name, [{name: 'its deployment runs another start command than the plan\'s', 'it_must_be': planned}])

def own_start_commands(ev, export):
    """closed-configuration: the newest deployment of each admin role in converged_export, as its own page shows it. Returns the end of the note."""
    roles = sorted(ADMIN_ROLES)
    need(type(ev) is dict and set(ev) == {'captured_at', 'services'} and type(ev['services']) is dict and sorted(ev['services']) == roles
         and all(type(row) is dict and set(row) == {'deployment_id', 'start_command'} for row in ev['services'].values()), 'OWN_START_COMMANDS_SCHEMA')
    newest = {s['service']['name']: (s['latestDeployment'] or {}).get('id') for s in export['services']}

    def judge(name):
        row = ev['services'][name]
        need(row['deployment_id'] == newest[name], 'START_COMMAND_OF_ANOTHER_DEPLOYMENT:' + name)
        runs_the_plans_command(name, row['start_command'])
    for_each(roles, judge)
    return '; the page of the newest deployment shows the plan\'s start command: ' + ', '.join(roles)

def trigger_runs(run, row, read_at):
    """schedule-activation: the deployment that took cron and launch over, made after their readback, runs the trigger and not what crashed. Returns the end of the note."""
    need(type(row) is dict and set(row) == TRIGGER_RUNS, 'TRIGGER_RUNS_SCHEMA')
    need(type(row['deployment_id']) is str and freeze_plan.UUID.fullmatch(row['deployment_id']) is not None, 'READBACK_DEPLOYMENT_ID:' + CRASH_TARGET)
    need(type(row['deployment_created_at']) is str and ISO_INSTANT.fullmatch(row['deployment_created_at']) is not None, 'DEPLOYMENT_CREATED_AT_INVALID:' + CRASH_TARGET)
    try:
        deployment_rule(run, 'schedule-activation', CRASH_TARGET, row['deployment_id'], row['deployment_created_at'], row['captured_at'], True)
    except Refused as e:
        if not str(e).startswith(('READBACK_REPLAYED:', 'DEPLOYMENT_NOT_AFTER_BEGIN:', 'DEPLOYMENT_NOT_AFTER_THE_COMMIT:')):
            raise
        raise refused_with('TRIGGER_NOT_DEPLOYED_AFTER_THE_READBACK', [{'the_deployment_you_gave': credential_plan.shortened(str(e), 200)}]) from None  # never the advice `redeploy it`: the newest one may be the crash
    need(canonical_instant(row['deployment_created_at']) > canonical_instant(read_at), 'TRIGGER_NOT_DEPLOYED_AFTER_THE_READBACK')
    runs_the_plans_command(CRASH_TARGET, row['start_command'])
    return '; deployed after that readback, and its page shows the plan\'s start command'

def attest_checks(step_name):
    """R4-Q4 (Andre, 2026-12-21): an attestation step's exact named checks, taken from its own action text (each
    action split at '; ', admission's single action at ', ')."""
    sep = ', ' if step_name == 'admission' else '; '
    return tuple(c for a in BY_NAME[step_name]['actions'] for c in a.split(sep))

ATTEST_STEPS = ('merge', 'backup-proof', 'schedule-removal', 'portal', 'admission')

# Round 5 (merge proof): the base the lane was cut from, and the checkout git is asked about (test seams).
MERGE_BASE_COMMIT = '87e98a58580932eef882660318f4117dfe7c4569'
GIT_REPO = REPO_ROOT
COMMIT = re.compile('[0-9a-f]{40}')

def _git(*args):
    """(exit status, stdout) of one local git call. A git that cannot be started or times out refuses."""
    code, out = run_tool(['git', '-C', str(GIT_REPO), *args], 'MERGE_COMMIT_UNVERIFIABLE', ok=(0, 1),
                         env={'PATH': '/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin', 'GIT_CONFIG_NOSYSTEM': '1',
                              'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_NO_REPLACE_OBJECTS': '1', 'GIT_NO_LAZY_FETCH': '1',
                              'HOME': str(Path.home()), 'LC_ALL': 'C'})
    try:
        return code, out.decode('utf-8')
    except UnicodeDecodeError:
        raise Refused('MERGE_COMMIT_UNVERIFIABLE') from None

def git_out(*args):
    """Round 17 (class E): stdout of a git call that must succeed; any other exit is no answer."""
    code, out = _git(*args)
    need(code == 0, 'MERGE_COMMIT_UNVERIFIABLE')
    return out.strip('\n')

def git_yes(*args):
    """Round 17 (class E; rt-blackout error-swallowed:2790): a yes/no git question: exit 0 is yes, exit 1 is no; every
    other exit (128, a signal...) is an error, never an answer."""
    code, _ = _git(*args)
    need(code in (0, 1), 'MERGE_COMMIT_UNVERIFIABLE')
    return code == 0

MAIN_REF = 'refs/remotes/origin/main'  # the fetched main (test seam)
MAIN_LINE_LIMIT = 100_000
PARTIAL_CLONE_KEYS = r'^(extensions\.partialclone|remote\..*\.(promisor|partialclonefilter))$'
CODE_IN_REPO = 'deploy/gate5/'  # where every pinned input is in the repository

def is_ancestor(a, b):
    return git_yes('merge-base', '--is-ancestor', a, b)

def tree_blobs(commit):
    """{path: (mode, blob)} of a commit's whole tree (local git); MERGE_COMMIT_UNVERIFIABLE if git cannot list it."""
    out = git_out('ls-tree', '-r', '-z', '--full-tree', commit)
    blobs = {}
    for line in filter(None, out.split('\0')):
        meta, _, path = line.partition('\t')
        parts = meta.split()
        need(len(parts) == 3 and path, 'MERGE_COMMIT_UNVERIFIABLE')
        blobs[path] = (parts[0], parts[2])
    return blobs

def git_answers(reviewed):
    """Round 17 (class C, "check early"): everything the merge proof needs from local git that exists BEFORE the merge:
    a complete history (not shallow; round 19: nor a partial clone, where git would fetch what is missing), the reviewed
    head, the lane's base, the fetched main, and a lane that changes at least one path. Returns (main's fetched tip, the
    paths the lane changed)."""
    need(git_out('rev-parse', '--is-shallow-repository') == 'false', 'MERGE_COMMIT_UNVERIFIABLE')
    need(not git_yes('config', '--get-regexp', PARTIAL_CLONE_KEYS), 'MERGE_COMMIT_UNVERIFIABLE')
    tip = git_out('rev-parse', '--verify', '-q', MAIN_REF + '^{commit}')
    base = git_out('merge-base', reviewed, MERGE_BASE_COMMIT)
    paths = [x for x in git_out('diff', '--name-only', '--no-renames', '-z', base, reviewed).split('\0') if x]
    need(paths, 'MERGE_LANE_EMPTY')
    return tip, paths

class LocalGit:
    """What merge_commit_check asks of the repository (round 18: one object, so that the rehearsal can add the one commit
    that does not exist yet and run the SAME check on it)."""
    def answers(self, reviewed):
        return git_answers(reviewed)
    def known(self, commit):
        git_out('cat-file', '-e', commit + '^{commit}')
    def main_line(self, tip):
        return git_out('rev-list', '--first-parent', '--max-count=%d' % MAIN_LINE_LIMIT, tip, '^' + MERGE_BASE_COMMIT).split()
    def is_ancestor(self, a, b):
        return is_ancestor(a, b)
    def parents(self, commit):
        out = git_out('rev-list', '--parents', '-n', '1', commit).split()
        need(out[:1] == [commit] and len(out) > 1, 'MERGE_COMMIT_UNVERIFIABLE')  # a parent git does not know refuses below
        return out[1:]
    def tree(self, commit):
        return git_out('rev-parse', commit + '^{tree}')
    def blobs(self, commit):
        return tree_blobs(commit)

def head_holds_this_code(at_head):
    """Round 19 (rt-nemesis stale_head): the plan pins the gate5 files that run AND names the head the review approved. Both
    must be the same code: every pinned file (the snapshot, which check_inputs compared with the plan) has the blob the
    reviewed head has at its path. at_head: tree_blobs of the reviewed head."""
    for n in sorted(freeze_plan.INPUTS):
        data = snap(code_file(n))
        blob = hashlib.sha1(b'blob %d\0' % len(data) + data, usedforsecurity=False).hexdigest()
        need(at_head.get(CODE_IN_REPO + n, (None, None))[1] == blob, 'REVIEWED_HEAD_HAS_OTHER_CODE:' + n)

PLANNED_MERGE = 'f' * 40  # the name of the squash commit that does not exist yet

class PlannedMerge(LocalGit):
    """The local repository plus ONE planned commit: the squash merge of the reviewed head onto the main that is fetched
    now, as GitHub would make it. Refuses at once, by name, what makes any such merge fail: the lane's change is on main
    already (MERGE_ALREADY_ON_MAIN), or main has commits the reviewed head does not contain, so that a squash can never
    have the reviewed head's tree (MAIN_MOVED_NOT_IN_REVIEWED_HEAD). Otherwise the squash tree IS the reviewed tree."""
    def __init__(self, reviewed):
        self.reviewed = reviewed
        self.tip, self.paths = git_answers(reviewed)
        at_tip, at_head = tree_blobs(self.tip), tree_blobs(reviewed)
        head_holds_this_code(at_head)
        need(not is_ancestor(reviewed, self.tip) and not all(at_tip.get(x) == at_head.get(x) for x in self.paths),
             'MERGE_ALREADY_ON_MAIN')
        need(is_ancestor(self.tip, reviewed), 'MAIN_MOVED_NOT_IN_REVIEWED_HEAD')
    def _real(self, commit):
        return self.reviewed if commit == PLANNED_MERGE else commit
    def answers(self, reviewed):
        return PLANNED_MERGE, self.paths
    def known(self, commit):
        super().known(self._real(commit))
    def main_line(self, tip):
        return [PLANNED_MERGE] + super().main_line(self.tip)
    def parents(self, commit):
        return [self.tip] if commit == PLANNED_MERGE else super().parents(commit)
    def tree(self, commit):
        return super().tree(self._real(commit))
    def blobs(self, commit):
        return super().blobs(self._real(commit))

def merge_commit_check(main, reviewed, since=None, git=None):
    """Round 6/7, offline with the local checkout's git. main_merge_commit is on the fetched main's first-parent line
    (after MERGE_BASE_COMMIT), is not the reviewed head, and is THE commit that brought the lane in: its first parent
    descends from (or is) MERGE_BASE_COMMIT and does not contain the reviewed head. Round 7: a true merge (two or more
    parents) must have exactly two, the second being the reviewed head itself. Either form must have the reviewed head's
    tree (round 19: the true merge too). AND the merge's effect must still be on main's fetched tip: the merge commit is an
    ancestor of the tip and, for every path the reviewed lane changed against its base (the merge base of the
    reviewed head and MERGE_BASE_COMMIT), the tip holds exactly the reviewed head's blob (or lacks the path where the
    lane deleted it); a later revert of any of it refuses MERGE_REVERTED_ON_MAIN. Main not fetched, or a commit the
    checkout lacks, refuses MERGE_COMMIT_UNVERIFIABLE. Round 18: since = main's tip recorded at begin of
    production-branch-repoint: a merge commit already contained in it was made before the repoint
    (MERGE_DONE_BEFORE_REPOINT). git: LocalGit, or PlannedMerge in the rehearsal. Accepted residual: that the fetched main is the remote's
    current tip (the operator's readback)."""
    need(type(main) is str and COMMIT.fullmatch(main) is not None and type(reviewed) is str
         and COMMIT.fullmatch(reviewed) is not None, 'READBACK_SCHEMA')
    git = git or LocalGit()
    tip, paths = git.answers(reviewed)
    git.known(main)
    need(main != reviewed, 'MERGE_COMMIT_IS_REVIEWED_HEAD')
    need(main in git.main_line(tip), 'MERGE_COMMIT_NOT_ON_MAIN')
    need(main == tip or git.is_ancestor(main, tip), 'MERGE_COMMIT_NOT_ON_MAIN')
    parents = git.parents(main)
    p1 = parents[0]
    need(git.is_ancestor(MERGE_BASE_COMMIT, p1), 'MERGE_COMMIT_NOT_AFTER_BASE')  # a commit is its own ancestor
    need(not git.is_ancestor(reviewed, p1), 'MERGE_COMMIT_NOT_THE_MERGE')
    need(since is None or git.is_ancestor(since, p1), 'MERGE_DONE_BEFORE_REPOINT')
    if len(parents) > 1:
        need(parents == [p1, reviewed], 'MERGE_SECOND_PARENT_NOT_REVIEWED_HEAD')
    # Round 19 (rt-labyrinth r_merge): a true merge too: a file added while merging was reviewed by nobody. (Main did not move
    # past the reviewed head: MAIN_MOVED_NOT_IN_REVIEWED_HEAD at the repoint, so a clean merge has exactly this tree.)
    need(git.tree(main) == git.tree(reviewed), 'MERGE_DOES_NOT_CONTAIN_REVIEWED_HEAD')
    # Round 22 (K24): and it is the commit that brought that content, not a later one that changed nothing. "The first with this tree" would refuse
    # the second squash after a revert, which the checklist asks for.
    need(git.tree(p1) != git.tree(reviewed), 'MERGE_COMMIT_CHANGED_NOTHING:GIVE_THE_COMMIT_THAT_BROUGHT_THE_LANE')
    # The tree effect is still on the tip.
    at_tip, at_head = git.blobs(tip), git.blobs(reviewed)
    need(all(at_tip.get(x) == at_head.get(x) for x in paths), 'MERGE_REVERTED_ON_MAIN')
    return ('merge commit is on main\'s first-parent line, its tree is exactly the pinned reviewed head\'s and its first parent\'s is not, and main\'s '
            'tip still holds every file the lane changed (local git)')

def attest_step(ev, step_name):
    """attest() plus R4-Q4: `checked` must be exactly the step's named checks; a missing, extra or other check
    refuses ATTESTATION_CHECKS_NOT_STEP."""
    note = attest(ev)
    need(step_name in ATTEST_STEPS, 'ATTESTATION_STEP_UNKNOWN')
    expected = {unicodedata.normalize('NFC', c) for c in attest_checks(step_name)}
    need({unicodedata.normalize('NFC', c) for c in ev['checked']} == expected, 'ATTESTATION_CHECKS_NOT_STEP')
    return note + ' (exactly the step\'s ' + str(len(expected)) + ' named checks)'

def attest(ev):
    need(type(ev) is dict and set(ev) == {'result', 'checked'} and ev['result'] == 'PASS'
         and type(ev['checked']) is list and ev['checked']
         and all(type(c) is str and 0 < len(c) <= 200 and c.strip() == c for c in ev['checked'])
         and len({unicodedata.normalize('NFC', c) for c in ev['checked']}) == len(ev['checked']),
         'ATTESTATION_INCOMPLETE')
    return 'operator attested ' + str(len(ev['checked'])) + ' checks'

def baseline_check(ev, frozen, evidence_sha, now):
    """A malformed export (missing keys, null names, wrong types) is a refusal that leaves the step open, never a
    crash that ends the run."""
    need(type(ev) is dict, 'BASELINE_SCHEMA')
    try:
        return _baseline_check(ev, frozen, evidence_sha, now)
    except Refused:
        raise
    except freeze_plan.Refused as e:
        raise Refused(str(e)) from None
    except (KeyError, TypeError, AttributeError, ValueError, IndexError):
        raise Refused('BASELINE_SCHEMA') from None

def _baseline_check(ev, frozen, evidence_sha, now):
    # Round 12 (B1/B2): the ONE export model, checked against the plan's own expectations (the topology bytes this
    # run pinned); everything below reads only the model. Round 10: the admission run's export has 12 services.
    model = freeze_plan.check_baseline(ev, frozen.get('kind', 'sitting'), json.loads(gate5_text('topology_plan.json')))
    captured = dt.datetime.fromisoformat(ev['captured_at'].replace('Z', '+00:00'))
    need(captured.tzinfo is not None, 'BASELINE_NOT_FRESH')
    age = now - captured
    # Round 10b: the same 60 s clock-skew allowance as every other point-in-time readback (fresh_capture, which the
    # baseline now also passes: captured after the step's UNKNOWN record, at most 30 minutes old).
    need(-CAPTURE_SKEW <= age <= dt.timedelta(hours=2), 'BASELINE_NOT_FRESH', lambda: too_old('BASELINE', captured, None, now, dt.timedelta(hours=2)))
    target = plan_target(frozen)
    need(model['project']['id'] == target['project_id'] and model['environment']['id'] == target['environment_id'],
         'BASELINE_TARGET_NOT_FROZEN')
    for owner, v in model['volumes'].items():
        need(target['volumes'].get(owner) == v['id'], 'BASELINE_VOLUME_ID_DRIFT')
        # Round 4: the volume must be attached to the bound service id, not only to a service of that name.
        need(v['serviceId'] == target['services'].get(owner), 'BASELINE_VOLUME_ATTACHMENT_DRIFT')
    for n, s in model['services'].items():
        need(n in frozen['preserve'], 'BASELINE_SCHEMA')
        need(target['services'].get(n) == s['id'], 'BASELINE_SERVICE_ID_DRIFT:' + n)
        p = frozen['preserve'][n]
        need(s['variableNames'] == p['variableNames'] and s['domains'] == p['domains'], 'BASELINE_DRIFT:' + n)
        need(s['tcpProxies'] == p.get('tcpProxies'), 'BASELINE_TCP_PROXY_DRIFT:' + n)
        # Round 13: every deploy setting (None == absent) as frozen; untouched services are pinned through to close.
        need(s['deploy'] == p.get('deploy'), 'BASELINE_DEPLOY_DRIFT:' + n)
        src = s['source']
        seen = (src.get('repo'), src.get('branch'), src.get('image'))
        need(seen == (p.get('source_repo'), p.get('source_branch'), p.get('source_image')),
             'BASELINE_SOURCE_DRIFT:' + n)
    # Round 14 (brief item 1): after the named checks, the ONE full comparison against the frozen baseline (every
    # field the export model keeps; latestDeployment is not compared: it changes with every deploy).
    left = compare(model, expected_after('baseline', frozen, {}))
    need(not left, 'BASELINE_DRIFT_FIELDS:' + labels_text(left))
    if frozen.get('kind') == 'sitting':
        plan_converges(frozen)
    image_source_check()
    since = []
    if frozen.get('kind') == 'admission':
        since = changes_since(comparable(model), frozen['sitting1']['end_state'])  # round 19: production against sitting 1, not itself
    same = evidence_sha is not None and evidence_sha == frozen.get('baseline_sha256')
    # Round 17 (class B, four attackers :2918): the note is generated from the comparison, like every other export's.
    return ('baseline against the frozen plan (project, environment, service and volume ids equal'
            + ('; same bytes as frozen' if same else '') + '): '
            + ('' if frozen.get('kind') != 'admission' else 'against the end state sitting 1 recorded: '
               + ('; '.join(since) if since else 'equal in every compared field') + '. ')
            + export_note(ev, model, expected_after('baseline', frozen, {}))
            + '; image source files in this checkout match f5fa44b6 (the image itself is not inspected)')

def four_images(images):
    """{service: digest} of the repo-sourced services, well formed and all different: each is built from a Dockerfile of its own
    (docs/deploy/railway.md), so one digest for two services is a row copied from the other one."""
    for n, x in sorted(images.items()):
        need(type(x) is str and HEX64.fullmatch(x) is not None, 'IMAGE_DIGEST:' + n)
        same = sorted(m for m in images if m != n and images[m] == x)
        need(not same, 'IMAGE_DIGEST_OF_TWO_SERVICES:' + n + ':' + ','.join(same))
    return ', '.join(n + ' ' + x for n, x in sorted(images.items()))

def held_images(frozen):
    """{image digest: the services that run it or will} of every image the frozen plan names: those production ran at the baseline and
    those a phase sets."""
    state, by_id, out = expected_after('baseline', frozen, {})['services'], {i: n for n, i in plan_target(frozen)['services'].items()}, {}

    def note(role):
        image = (state[role].get('source') or {}).get('image')
        if type(image) is str and IMAGE_REF.fullmatch(image) is not None:
            out.setdefault(image.rsplit(':', 1)[1], set()).add(role)
    for role in state:
        note(role)
    for p in frozen['phases']:
        for o in p.get('operations', ()):
            if o['tool'] == 'connect_service_source':
                role = by_id[o['arguments']['serviceId']]
                apply_operation(state[role], o['tool'], o['arguments'])
                note(role)
    return out

def image_of_its_own(images, frozen):
    """No digest of {service: digest} is the image of another service (round 21, J19/J17): it was copied from that service's row."""
    held = held_images(frozen)
    for n, x in sorted(images.items()):
        others = sorted(held.get(x, set()) - {n})
        need(not others, 'IMAGE_DIGEST_OF_ANOTHER_SERVICE:' + n + ':' + ','.join(others))

def plan_ledger_path(frozen):
    """The LEDGER_LOG_PATH the frozen plan's ledger-switch sets."""
    sid = plan_target(frozen)['services']['ledger']
    values = [o['arguments']['variables']['LEDGER_LOG_PATH'] for p in frozen['phases'] if p['name'] == 'ledger-switch' for o in p['operations']
              if o['tool'] == 'set_variables' and o['arguments']['serviceId'] == sid and 'LEDGER_LOG_PATH' in o['arguments']['variables']]
    need(len(values) == 1, 'PLAN_LEDGER_LOG_PATH')
    return values[0]

def ledger_path_is_the_plans(path, frozen, begun=False):
    """Round 21 (J12): the live LEDGER_LOG_PATH is the one ledger-switch sets. With another one the Ledger would open a new, empty ledger there.
    begun (round 22, rule 41, K9): at the close, where the begin has already seen the plan's path: whoever changed it since can put it back."""
    need(type(path) is str and LEDGER_PATH.fullmatch(path) is not None and posixpath.normpath(path) == path, 'LEDGER_LOG_PATH_NOT_ON_VOLUME')
    want = plan_ledger_path(frozen)
    if path != want:
        raise refused_with('LEDGER_LOG_PATH_NOT_THE_PLANS', [{
            'in_your_file': path, 'ledger_switch_will_set': want,
            'how': 'look up LEDGER_LOG_PATH of the service ledger on Railway once more. If the file is wrong: correct it. If production has another path now: it was '
                   'changed after the begin, which saw the right one. Put the path back to the one ledger-switch will set, let the ledger deploy, read everything back again and give '
                   'the close once more. The step stays begun meanwhile' if begun else
                   'look up LEDGER_LOG_PATH of the service ledger on Railway once more. If the file is wrong: correct it. If production has another path than '
                   'the plan, the sitting cannot go on: the topology file has to be changed and a new plan frozen; contact the coordinator'}])

def images_before_check(ev, frozen, run):
    """Round 20/21 (H4, J9, J19, J23): before anything is begun, the deployment each of the four services runs and its image, and the Ledger's
    log path. Round 21 (REDESIGN): this file is a gate and a first opinion, never a fact: it is recorded as images_claimed, its ids are not known
    afterwards (known_ids), and no later check refuses because of it. The close states the whole truth itself, and what differs
    from the claim is asked at the terminal (replaced_rows, confirm_replaced)."""
    need(type(ev) is dict and set(ev) == {'services', 'ledger_log_path', 'captured_at'}, 'IMAGES_BEFORE_SCHEMA')
    rows = ev['services']
    need(type(rows) is dict and set(rows) == set(pt.REPO_SOURCED), 'IMAGES_BEFORE_SERVICE_SET')
    need(all(type(r) is dict and set(r) == DEPLOYMENT_ROW | {'deployment_status'} and all(type(v) is str for v in r.values()) for r in rows.values()),
         'IMAGES_BEFORE_SCHEMA')
    for n, r in sorted(rows.items()):
        # The commit that runs now is the one the branch is pinned to (D07): the close demands it after the repoint, with the same image.
        need(r['deployment_commit'] == PRODUCTION_COMMIT_FULL, 'IMAGES_BEFORE_COMMIT:' + n)
        word = r['deployment_status']
        need(freeze_plan.DEPLOYMENT_STATUS.fullmatch(word) is not None, 'IMAGES_BEFORE_SCHEMA')
        state = freeze_plan.DEPLOYMENT_STATUSES.get(word)
        asleep = state == 'asleep' and (frozen['preserve'][n].get('deploy') or {}).get('sleepApplication') is True
        need(state == 'running' or asleep, 'IMAGES_BEFORE_NOT_RUNNING:' + n + ':' + (word if state else credential_plan.outside(word)) + ':TAKE_THE_ROW_OF_THE_DEPLOYMENT_THAT_RUNS')
    images = {n: r['image_sha256'] for n, r in rows.items()}
    shown = four_images(images)
    image_of_its_own(images, frozen)
    ledger_path_is_the_plans(ev['ledger_log_path'], frozen)
    others = deployments_rule(run, CUSTODY_STEP, {n: {**r, 'captured_at': ev['captured_at']} for n, r in rows.items()}, ())
    return ('images before the repoint, as claimed: ' + shown + others + '; LEDGER_LOG_PATH ' + ev['ledger_log_path'] + ', as ledger-switch sets it',
            {'images_claimed': {n: {k: r[k] for k in CLAIMED} for n, r in rows.items()}, 'images_captured_at': instant_of(ev['captured_at']), 'ledger_log_path': ev['ledger_log_path']})

CLAIMED = ('deployment_id', 'deployment_created_at', 'image_sha256')

def same_value(key, a, b):
    """Whether two files give a deployment the same value: an id in any case of letters, a time to the second."""
    return second_of(a) == second_of(b) if key == 'deployment_created_at' else a.casefold() == b.casefold()

def replaced_rows(before, begun, run, now):
    """What the close file says about the deployments that ran at the begin, where an earlier file of this run says otherwise:
    {service: [{field, earlier, source, now}]}. Never a refusal: an earlier file can be a wrong copy, or right and out of date, and a
    true row must always have a way through; the operator confirms each at the terminal (confirm_replaced)."""
    out = {}
    for n, r in sorted(before.items()):
        said = [{'field': k, 'earlier': begun['facts']['images_claimed'][n][k], 'source': 'the file of this begin', 'now': r[k]}
                for k in CLAIMED if not same_value(k, begun['facts']['images_claimed'][n][k], r[k])]
        # Round 22 (K36): an id the begin file gave to another service, here in either row of this one: both services are named.
        for other, c in sorted(begun['facts']['images_claimed'].items()):
            for which, i in (('before', r['deployment_id']), ('now', now[n]['deployment_id'])):
                if other != n and c['deployment_id'].casefold() == i.casefold():
                    said.append({'field': 'deployment_id', 'earlier': 'the deployment of ' + other, 'source': 'the file of this begin', 'now': i, 'row': which})
        for role, name, i, created, step in known_ids(run):
            if i.casefold() != r['deployment_id'].casefold():
                continue
            if (role, name) != ('deployment', n):
                said.append({'field': 'deployment_id', 'earlier': 'the ' + role + ' of ' + name, 'source': step, 'now': r['deployment_id']})
            elif not same_value('deployment_created_at', created, r['deployment_created_at']):
                said.append({'field': 'deployment_created_at', 'earlier': created, 'source': step, 'now': r['deployment_created_at']})
        newest = newest_seen(run, n)
        if newest is not None and not same_value('deployment_id', newest[0], r['deployment_id']) and canonical_instant(newest[1]) >= canonical_instant(r['deployment_created_at']):
            said.append({'field': 'deployment_id', 'earlier': newest[0] + ', created later', 'source': newest[2], 'now': r['deployment_id']})
        if said:
            out[n] = said
    return out

def repoint_check(ev, frozen, run, now):
    """The close of the repoint. Per service: `before`, the deployment that ran when the file of the begin was read, and the row itself, the one that runs now: same
    image, both of the pinned commit. Each hard refusal looks at these rows only, or is cleared by one more deployment of the service; the claim of the
    begin never refuses (images_before_check)."""
    need(type(ev) is dict and set(ev) == {'services', 'ledger', 'unrelated_staged_changes', 'captured_at'}
         and is_int(ev['unrelated_staged_changes']), 'REPOINT_SCHEMA')
    need(type(ev['services']) is dict and set(ev['services']) == set(pt.REPO_SOURCED), 'REPOINT_SERVICE_SET')
    images, before, ids = {}, {}, []
    for name, r in sorted(ev['services'].items()):
        need(type(r) is dict and set(r) == REPOINT_FIELDS and type(r['before']) is dict and set(r['before']) == DEPLOYMENT_ROW
             and all(type(v) is str for v in (*r['before'].values(), *[r[k] for k in REPOINT_FIELDS - {'before'}])), 'REPOINT_SCHEMA:' + name)
        need(r['source_repo'] == pt.REPO and r['source_branch'] == pt.PRODUCTION_BRANCH, 'REPOINT_SOURCE:' + name)
        # Round 6b: the full 40-hex commit only (one spelling, one evidence identity).
        was = before[name] = r['before']
        need(r['branch_head_commit'] == r['deployment_commit'] == was['deployment_commit'] == PRODUCTION_COMMIT_FULL, 'REPOINT_COMMIT:' + name)
        need(HEX64.fullmatch(was['image_sha256']) is not None and was['image_sha256'] == r['image_sha256'], 'REPOINT_IMAGE_CHANGED:' + name)
        images[name] = r['image_sha256']
        need(freeze_plan.UUID.fullmatch(was['deployment_id']) is not None, 'READBACK_DEPLOYMENT_ID:' + name)
        need(ISO_INSTANT.fullmatch(was['deployment_created_at']) is not None, 'DEPLOYMENT_CREATED_AT_INVALID:' + name)
        ids += sorted({r['deployment_id'].casefold(), was['deployment_id'].casefold()})
    need(len(set(ids)) == len(ids), 'READBACK_DEPLOYMENT_IDS_NOT_DISTINCT')
    begun = chain_record(run.chain, CUSTODY_STEP, 'UNKNOWN')
    need(begun is not None and set((begun['facts'] or {}).get('images_claimed') or ()) == set(images) and begun['facts'].get('images_captured_at'), 'IMAGES_BEFORE_NOT_RECORDED')
    shown = four_images(images)
    image_of_its_own(images, frozen)
    need(ev['unrelated_staged_changes'] == 0, 'REPOINT_STAGED_MISMATCH')
    ledger_unchanged(ev['ledger'], frozen)
    # Round 19: the deployment that runs after the repoint: the one the baseline export showed, or a new one.
    others = deployments_rule(run, CUSTODY_STEP, {n: {**r, 'captured_at': ev['captured_at']} for n, r in ev['services'].items()}, None)
    bound = {i.casefold(): role for role, _, i, _, step in known_ids(run) if step == 'plan'}
    for n, r in sorted(ev['services'].items()):
        role = bound.get(before[n]['deployment_id'].casefold())
        need(role is None, 'ID_IS_A_' + str(role).upper() + '_ID:deployment:' + n)
        if same_value('deployment_id', r['deployment_id'], before[n]['deployment_id']):
            need(same_value('deployment_created_at', r['deployment_created_at'], before[n]['deployment_created_at']), 'DEPLOYMENT_CREATED_AT_CHANGED:' + n)
        else:
            need(canonical_instant(r['deployment_created_at']) > canonical_instant(before[n]['deployment_created_at']), 'DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:' + n)
    for n, was in sorted(before.items()):
        # Round 22 (K13), round 23 (N27, rt-counterfeit early_change): what ran BEFORE is what was there when the file of the begin was READ (its captured_at), not when BEGIN
        # was typed: a change made in between has made its deployments by then. One made later cannot be it, whatever its page shows. By the Mac's clock it can look
        # later only if that clock is behind: then the begin file, accepted before the begin, already named this very deployment. By a clock that is ahead (CAPTURE_SKEW is allowed)
        # a change made right after the reading looks earlier than it: so one with another image than the file says counts only from before that allowance.
        read, same_image = begun['facts']['images_captured_at'], same_value('image_sha256', begun['facts']['images_claimed'][n]['image_sha256'], was['image_sha256'])
        read = min(read, canonical_instant(begun['at'])) if same_image else stamp(dt.datetime.fromisoformat(read) - CAPTURE_SKEW)
        said = begun['facts']['images_claimed'][n]
        named = all([same_value(k, said[k], was[k]) for k in ('deployment_id', 'deployment_created_at')])
        if not (named or canonical_instant(was['deployment_created_at']) <= read):
            raise refused_with('BEFORE_WAS_MADE_AFTER_THE_BEGIN:' + n, [{
                'service': n, 'the_file_of_the_begin_was_read': begun['facts']['images_captured_at'], 'begin': begun['at'], 'your_before_was_created': was['deployment_created_at'], 'in_that_file': said, 'how':
                'something was deployed after you read the file of the begin. Give under `before` the deployment that ran when you read it, also if the new one ran by the time you typed BEGIN. If '
                'its image is another one than the image of now: redeploy that earlier deployment, then read back again. If this deployment really ran when you read the file: (up to a '
                'minute before): put the source branch back and start a new run; the repoint is only begun'}])
    replaced = {n: {'differs': rows, 'deployment_id': before[n]['deployment_id'], 'confirmed_by': LOOKED_UP if any([x['field'] == 'image_sha256' for x in rows]) else TYPED_NAME}
                for n, rows in replaced_rows(before, begun, run, ev['services']).items()}
    return ('repointed to production@' + pt.PRODUCTION_COMMIT + ', per service the same image as the deployment that ran when the file of the begin was read: ' + shown
            + '; LEDGER_LOG_PATH ' + ev['ledger']['ledger_log_path'] + ', as ledger-switch sets it'
            + ''.join(['; REPLACED for ' + n + ' (' + x['confirmed_by'] + '): ' + ', '.join([d['field'] + ' ' + d['now'] + ' in place of ' + d['earlier'] + ' (' + d['source'] + ')'
                       for d in x['differs']]) for n, x in sorted(replaced.items())]) + others,
            {'images': images, 'images_before': before, **({'images_replaced': replaced} if replaced else {})})

LOOKED_UP = 'typed: the last 12 characters of its digest, looked up on Railway'
TYPED_NAME = 'typed: REPLACE and the name of the service'
DIGEST_TAIL = 12

def confirm_replaced(run, images, replaced):
    """Round 21: one question per service whose row differs from an earlier file, before the note of the close is shown. A changed image looks exactly
    like a wrong copy of the begin file, so where the DIGEST differs from the claim the answer is something this screen does not
    show: the end of the digest of the deployment that ran at the begin, looked up once more. Any other answer is a plain refusal."""
    for n, x in sorted(replaced.items()):
        hidden = lambda d, k: {**d, k: d[k][:-DIGEST_TAIL] + '*' * DIGEST_TAIL}  # noqa: E731
        rows = [hidden(hidden(d, 'earlier'), 'now') if d['field'] == 'image_sha256' else d for d in x['differs']]
        look = x['confirmed_by'] == LOOKED_UP
        say(run.d, run, CUSTODY_STEP, json.dumps({
            'service': n, 'deployment_that_ran_at_the_begin': x['deployment_id'], 'your_files_disagree': rows,
            'before_you_answer': ('the two digests differ. An image that was changed looks exactly like this. Open this deployment of ' + n + ' on Railway now, '
                                  'not one of your files, and type the last ' + str(DIGEST_TAIL) + ' characters of its image digest') if look else
            'open this deployment of ' + n + ' on Railway and compare it with the close file; the image is the same in both files'}, indent=1))
        with interruptible():
            try:
                if look:
                    need(ask('Last ' + str(DIGEST_TAIL) + ' characters of the digest of deployment ' + x['deployment_id'] + ': ').strip().casefold()
                         == images[n][-DIGEST_TAIL:], 'NOT_APPROVED')
                else:
                    confirm('REPLACE ' + n + ' ' + run.head_code())
            except Refused as e:
                raise refused_with('REPLACEMENT_NOT_CONFIRMED:' + n, [{'service': n, 'how': 'your answer counts as no: this deployment is not confirmed as the one that ran at the begin. If your close file is '
                                   'wrong: correct it from what Railway shows and close again. If Railway itself shows another image than the begin file, or if you are not sure: change nothing on Railway and contact the '
                                   'coordinator'}]) if str(e) == 'NOT_APPROVED' else e from None

CAPTURE_WINDOW = dt.timedelta(minutes=30)
CAPTURE_SKEW = dt.timedelta(seconds=60)

WHAT_WAS_READ = {'GUARD': 'the guard', 'READBACK': 'what the file shows of the four services', 'BASELINE': 'the export', 'ADOPT': 'the export', 'CONVERGE': 'the export', 'CONVERGED': 'the export',
                 'INVENTORY': 'the export', 'SECRET_COMMIT_EXPORT': 'the production export', 'COMMISSION_EXPORT': 'the production export', 'CONVERGED_VALUES': 'the values in converged_values',
                 'HEALTH': 'the health check', 'STAGED': 'the staged changes', 'CAPACITY': 'the sizes of the stores', 'IMAGES_BEFORE': 'the rows of the running deployments'}

def lasted(d):
    """A length of time in words: 45 seconds, 31 minutes, 3 hours 5 minutes."""
    s = int(abs(d.total_seconds()))
    h, m = s // 3600, s % 3600 // 60
    say = lambda n, word: '%d %s%s' % (n, word, '' if n == 1 else 's')
    return say(s, 'second') if s < 60 else say(m, 'minute') if not h else say(h, 'hour') + (' ' + say(m, 'minute') if m else '')

def too_old(code, read, after, now, window=CAPTURE_WINDOW):
    """The line of <code>_NOT_FRESH: what is too old, how old it is and may be, that nothing is lost, and the next command (round 24)."""
    return [{
        'too_old': WHAT_WAS_READ.get(code, 'what the file shows'), 'read_at': read.isoformat(),
        'that_is': lasted(now - read) + (' ago' if read <= now else ' ahead of the clock of this Mac: is that time in UTC?'),
        'it_may_be': 'at most ' + lasted(window) + ' old' + ('' if after is None else ', and read after the last record of this run (' + after + ')'),
        'how': 'read it on Railway again now, write a new file with the time of that reading, and give the same command with it'}]

def fresh_capture(value, after, now, code):
    """Round 7: a point-in-time readback's captured_at is one canonical instant, strictly after `after` (the step's
    UNKNOWN record for a close readback; the run's last record for a begin pre-check), at most CAPTURE_WINDOW before
    now and not in the future (CAPTURE_SKEW of clock difference allowed). Refuses <code>_NOT_FRESH."""
    need(type(value) is str and ISO_INSTANT.fullmatch(value) is not None, code + '_CAPTURED_AT_INVALID')
    t = dt.datetime.fromisoformat(canonical_instant(value).replace('Z', '+00:00'))
    need(after is None or t > dt.datetime.fromisoformat(after), code + '_NOT_FRESH', lambda: too_old(code, t, after, now))
    need(now - CAPTURE_WINDOW <= t <= now + CAPTURE_SKEW, code + '_NOT_FRESH', lambda: too_old(code, t, after, now))
    return t

def last_record_at(run):
    return run.chain[-1]['at'] if run is not None and run.chain else None

# Round 8 (REDESIGN; rt-revenant/rt-counterfeit stale-state/vacuous-success:2155): production readback is checked
# PER SERVICE. Each step names the services it must (re)deploy, from its action text:
#   merge          nothing: a squash merge on main; the four services deploy the production branch (record only)
#   secret-commit  every REPO_SOURCED service in the step's staged set (committing the writer's variables on a
#                  service redeploys it; 'record new rollback deployment IDs')
#   routing        orchestrator, stripe-gateway and detection ('Redeploy CURRENT deployments of ...'), plus the Ledger,
#                  which ledger-switch moved to the owner image (it changed after every earlier readback)
# For each such service its deployment_id must never have been recorded for ANY service by any earlier step of the
# run (round 9; READBACK_REPLAYED:<service>:<earlier step>). In every readback the deployment ids are distinct across
# services (READBACK_DEPLOYMENT_IDS_NOT_DISTINCT): Railway ids are per service, so one id for two services is a
# copied row. Round 19: a service the step does not redeploy shows the deployment seen last or a newer one, which is disclosed (deployment_rule).

def recorded_strings(run):
    """Round 15/16: every string VALUE this run's records hold (facts values at any depth, notes, evidence digests;
    never a facts key: rt-gremlin encoding-confusion:2526), case-folded, for reuse checks."""
    out = set()

    def walk(o, depth=0):
        need(depth <= 64, 'JSON_TOO_DEEP')
        if type(o) is dict:
            for v in o.values():
                walk(v, depth + 1)
        elif type(o) is list:
            for v in o:
                walk(v, depth + 1)
        elif type(o) is str:
            out.add(o.casefold())
    for r in run.chain:
        for x in (r.get('note'), r.get('evidence_sha256')):
            if type(x) is str:
                out.add(x.casefold())
        walk(r.get('facts'))
    return out

def known_values(run, frozen):
    """Round 22 (K38): every value this run knows that could be copied into the place of a new one: what its records hold (recorded_strings), each id, commit and
    sha256 that stands anywhere in its plan, its manifest or its records, its chain head, the seed, and the names of services and steps."""
    text = json.dumps([frozen, run.m, list(run.chain)]).casefold()
    head = getattr(run.chain, 'head_sha', ZERO)
    return {*recorded_strings(run), *KNOWN_MARK.findall(text), head, head[:8],
            SEED_SHA256, *freeze_plan.ALL_SERVICES, *BY_NAME}

MARK_LENGTH = 7  # a short commit; nothing shorter is recognised

def copied_from(value, known):
    """The value of this run that a typed one was copied from, or None: it is that value, or (round 23, N13, rt-labyrinth receipt_forms) a piece of an id, digest, commit or
    chain head, with or without a word before it (deployment:<id>, the first 12 of a digest), or it contains one. An honest receipt of the mail provider is a random UUID: it is one piece, so by chance it is never refused (it would have to be a known id).
    Of another form, with a random piece of 8 hex characters: about 1 in 100,000 (the test counts the places); a new test alert has a new id."""
    v = value.casefold()
    if v in known:
        return v
    marks = {m for k in known if KNOWN_MARK.fullmatch(k) for m in (k, k.replace('-', ''))}
    pieces = [p for p in {v, *re.split('[^0-9a-z-]+', v)} if len(p) >= MARK_LENGTH]
    for m in sorted(marks):
        if m in v or any([p in m for p in pieces]):
            return m
    return None

KNOWN_MARK = re.compile('[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{64}|[0-9a-f]{40}')

def production_readback(services, run, names, step, now, redeployed=(), ledger=None):
    """Per service: repo, production branch, full production commit, the repoint image digest, and its deployment (see
    deployment_rule; the readback's capture time is capture_gate's). `redeployed`: the services this step must have
    (re)deployed. ledger: routing's Ledger row, image-sourced by then, whose deployment is checked with the others. Returns (the end of the note, the
    facts to record: {'readback_deployments': {service: deployment id}})."""
    need(type(services) is dict and set(services) == set(names), 'READBACK_SERVICE_SET')
    images = (chain_facts(run.chain, 'production-branch-repoint') or {}).get('images')
    need(type(images) is dict, 'REPOINT_IMAGES_NOT_RECORDED')
    begun = chain_record(run.chain, step, 'UNKNOWN')
    need(begun is not None, 'READBACK_STEP_NOT_BEGUN')
    for name, r in sorted(services.items()):
        need(type(r) is dict and set(r) == READBACK_FIELDS, 'READBACK_SCHEMA:' + name)
        need(r['source_repo'] == pt.REPO and r['source_branch'] == pt.PRODUCTION_BRANCH
             and r['deployment_commit'] == PRODUCTION_COMMIT_FULL,
             'READBACK_NOT_PRODUCTION_' + pt.PRODUCTION_COMMIT + ':' + name)
        need(type(r['image_sha256']) is str and r['image_sha256'] == images.get(name),
             'READBACK_IMAGE_NOT_REPOINT_IMAGE:' + name)
    rows = {**services, **({'ledger': ledger} if ledger is not None else {})}
    others = deployments_rule(run, step, rows, redeployed)
    ids = {n: r['deployment_id'] for n, r in rows.items()}
    return others, {'readback_deployments': ids}

def state_is_here(d):
    """Round 22 (K29): the writer writes its state file by path. If the path names another directory now, that the run's own has none is no answer."""
    try:
        still_here(d)
    except Refused:
        raise Refused('WRITER_STATE_UNREADABLE') from None

STATE_MISSING = 'WRITER_STATE_MISSING'

def wrote_it_all(run, ended):
    """Rule 28: after an exit that is not 0, a kill or a timeout: nothing of the writer's group is left, its state file says COMPLETE_HOLD with as many names as it
    announced, and two reads, one after the other, find the same bytes."""
    if not getattr(ended, 'gone', False):
        return False
    try:
        return writer_result(run, run.d) == writer_result(run, run.d)
    except Refused:
        return False

def writer_state_to_disk(d):
    """Rule 31 (K16): the writer's own directory sync may have failed for good after its last word: the runner syncs the file and the directory before the PASS."""
    try:
        name, where = inside(d / 'writer-state.json')
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, **where)
        try:
            credential_plan.to_disk(fd)
        finally:
            os.close(fd)
        fsync_dir(d)
    except OSError as e:
        raise Refused('WRITER_STATE_NOT_ON_DISK:' + type(e).__name__ + ':TRY_AGAIN') from None

def writer_state_check(d):
    """(note, completed names, sha256 of the exact writer-state.json bytes). Zero names refuse."""
    if isinstance(d, RehearsedDirectory):
        data = d.writer_state
        need(data is not None, 'WRITER_NOT_COMPLETE')
    else:
        f = d / 'writer-state.json'
        try:
            there = exists(f)  # round 21: no answer is not "not there"
        except OSError:
            raise Refused('WRITER_STATE_UNREADABLE') from None
        if not there:
            state_is_here(d)
        need(there, STATE_MISSING)
        data = bounded_read(f, WRITER_STATE_LIMIT, 'WRITER_STATE')
    text, st = strict_json(data, 'WRITER_STATE')
    secret_scan(text, st, 'WRITER_STATE_MAY_CONTAIN_SECRET')
    need(st.get('status') == 'COMPLETE_HOLD', 'WRITER_NOT_COMPLETE')
    names = name_list(st.get('completed_names'), WRITER_NAME, 'WRITER_STATE_SCHEMA')
    need(len(names) > 0, 'WRITER_STATE_NO_NAMES')
    need(len(names) <= WRITER_NAMES_LIMIT, 'WRITER_STATE_TOO_MANY_NAMES')
    return 'writer COMPLETE_HOLD', names, sha(data)

def writer_result(run, d):
    """writer_state_check of secret-provision's own writer. Round 21 (rt-counterfeit planned_writes): and it did what it announced: as many
    completed names as it said it would write when it asked for GO (recorded with the begin; one name per write), each a name the
    credential plan has. That no name is missing in production afterwards is asked at secret-commit (the whole export)."""
    note, names, state_sha = writer_state_check(d)
    begun = chain_record(run.chain, 'secret-provision', 'UNKNOWN')
    planned = (begun['facts'] or {}).get('planned_writes') if begun is not None else None
    need(is_int(planned), 'WRITER_PLANNED_WRITES_NOT_RECORDED')
    need(len(names) == planned, 'WRITER_NOT_COMPLETE:%d_OF_%d_WRITES' % (len(names), planned))
    strange = sorted(set(names) - {s + '.' + n for s, n in credential_plan.REQUIRED})
    need(not strange, 'WRITER_NAME_NOT_IN_THE_CREDENTIAL_PLAN:' + credential_plan.shortened(','.join(map(credential_plan.outside, strange)), 200))
    return note, names, state_sha

def live_names_check(live, written, frozen, run):
    """Round 18: the names each written service has in production AFTER the commit, read back by the operator, are exactly
    the state after the writer (expected_after): a name the commit dropped, or one nobody planned, refuses by name."""
    need(type(live) is dict and set(live) == {n.split('.', 1)[0] for n in written}, 'SECRET_COMMIT_LIVE_NAMES_SERVICES')
    expected = expected_after('secret-provision', frozen, run_facts(run))['services']
    for role in sorted(live):
        have = set(name_list(live[role], VARIABLE_NAME, 'SECRET_COMMIT_SCHEMA'))
        want = set(expected[role]['variableNames'])
        off = ['missing.' + n for n in sorted(want - have)] + ['extra.' + credential_plan.outside(n) for n in sorted(have - want)]
        need(not off, 'SECRET_COMMIT_LIVE_NAMES:' + role + ':' + credential_plan.shortened(','.join(off), 200))

def secret_commit_check(ev, d, ctx, now, frozen):
    need(type(ev) is dict and set(ev) == STAGED_KEYS | {'staged_names', 'services', 'live_variable_names',
                                                                'live_names_captured_at'},
         'SECRET_COMMIT_SCHEMA')
    # The names come from the secret-provision PASS record (HMAC'd), not from whatever writer-state.json holds now;
    # the file must still be byte-identical to the one that step recorded.
    facts = chain_facts(run_of(d, ctx).chain, 'secret-provision') or {}
    written = facts.get('completed_names')
    need(type(written) is list and written and type(facts.get('writer_state_sha256')) is str,
         'WRITER_STATE_NOT_RECORDED')
    _, on_disk, state_sha = writer_state_check(d)
    need(state_sha == facts['writer_state_sha256'] and sorted(on_disk) == written, 'WRITER_STATE_CHANGED')
    staged_names = name_list(ev['staged_names'], WRITER_NAME, 'SECRET_COMMIT_SCHEMA')
    need(sorted(staged_names) == sorted(written), 'SECRET_COMMIT_NAMES_NOT_WRITER_STATE')
    # Round 18: and, when the begin export listed staged names, exactly those.
    begun = chain_record(run_of(d, ctx).chain, 'secret-commit', 'UNKNOWN')
    at_begin = begun['facts'].get('staged_writer_names') if begun is not None and begun['facts'] else None
    need(not at_begin or sorted(staged_names) == at_begin, 'SECRET_COMMIT_NAMES_NOT_BEGIN_EXPORT')
    staged = name_list(ev['staged_services'], SERVICE_NAME, 'SECRET_COMMIT_SCHEMA')
    need(is_int(ev['unrelated_staged_changes']) and type(ev['readback_matches_frozen_plan']) is bool,
         'SECRET_COMMIT_SCHEMA')
    need(ev['unrelated_staged_changes'] == 0 and ev['readback_matches_frozen_plan'] is True, 'STAGED_MISMATCH')
    need(set(staged) == {n.split('.', 1)[0] for n in written}, 'SECRET_COMMIT_SERVICES_NOT_WRITER_STATE')
    live_names_check(ev['live_variable_names'], written, frozen, run_of(d, ctx))
    # Round 8: the repo-sourced services the commit touches (its staged set) must show new deployment ids.
    redeployed = must_run('secret-commit', staged)
    others, facts = production_readback(ev['services'], run_of(d, ctx), pt.REPO_SOURCED, 'secret-commit', now, redeployed)
    return (str(len(written)) + ' writer names committed, exactly writer-state.json, and read back in production by name (a name '
            'does not prove its value); production@'
            + PRODUCTION_COMMIT_FULL + ' read back (commit, repoint image); deployed after this step began: '
            + (','.join(redeployed) or 'none required (no repo-sourced service staged)') + '; not required to redeploy: '
            + ','.join(sorted(set(pt.REPO_SOURCED) - set(redeployed))) + '; written but not shown here (shown at capacity): '
            + (','.join(sorted(set(staged) - set(pt.REPO_SOURCED))) or 'none')) + others, facts

def ledger_unchanged(led, frozen):
    """The Ledger holds the permanent records on /data: the repoint changes its source branch and nothing else."""
    p = frozen['preserve']['ledger']
    need(type(led) is dict and set(led) == LEDGER_FIELDS, 'LEDGER_SCHEMA')
    vol = p.get('volume') or {}
    need(type(led['volume_id']) is str and led['volume_id'] == vol.get('id')
         and led['volume_mount_path'] == (vol.get('mountedOn') or {}).get('mountPath') == '/data',
         'LEDGER_VOLUME_CHANGED')
    need(type(led['variable_names']) is list and all(type(n) is str for n in led['variable_names'])
         and sorted(led['variable_names']) == p['variableNames'], 'LEDGER_VARIABLES_CHANGED')
    need('LEDGER_LOG_PATH' in p['variableNames'], 'LEDGER_LOG_PATH_ABSENT')
    ledger_path_is_the_plans(led['ledger_log_path'], frozen, begun=True)
    # Round 15 (rt-counterfeit vacuous-success-condition:2966, brief item 5): the restart policy read back before and
    # after the repoint must both be the FROZEN plan's: the Ledger's frozen deploy block's restartPolicyType, and an
    # absent key there means no policy is set (the readback is null). Railway omits unset keys (facts file: the live
    # Ledger has no restartPolicyType). settings_changed is the operator's own readback (an empty list), not a
    # comparison the runner can make: no other setting of the Ledger is in this evidence.
    frozen_policy = (p.get('deploy') or {}).get('restartPolicyType')
    before, after = led['restart_policy_before'], led['restart_policy_after']
    need((frozen_policy is None or type(frozen_policy) is str) and before == frozen_policy and after == frozen_policy
         and (before is None or type(before) is str) and (after is None or type(after) is str)
         and type(led['settings_changed']) is list and led['settings_changed'] == [], 'LEDGER_SETTINGS_CHANGED')

COMMISSION_GUARD_EXTRA = frozenset({'staged_on_compliance', 'unrelated_staged_changes'})

# Round 26 (REDESIGN; NEM-1, NEM-2, INQ-5, GREMLIN-5, PUP-1): ONE table says what a row of the guard means, by the word Railway shows and the place where the deployment ended. Every
# word is typed exactly. Only FATAL is ever asked back, and only a typed phrase then ends the run; no other answer than CLEAN lets a step go on.
#   CLEAN: it never ran past config.load, and nothing more can come. WAIT: not decided yet, it may change by itself: read again. FATAL: the row says that it ran past config.load.
#   UNKNOWN: this word and this place say nothing together (or one of them is no accepted word): the refusal shows the accepted words.
NEVER_STARTED, PAST = 'never started', 'past config.load'
GUARD_PLACES = {
    PAST: 'its log goes further than config.load. That must not be: change nothing on Railway and contact the coordinator',
    '': 'Railway still works on it, so it has not ended yet',
    NEVER_STARTED: 'no process of ours ever ran: its image was not pulled, Railway skipped it, or it waits for an approval',
    'config.load': 'its log ends at config.load'}
# Round 26 (coordinator, 2026-12-25): the one thing that matters stands first on every such screen, before any word that would be a good row.
DID_IT_RUN_PAST = ('Did it run past config.load? Then write exactly: past config.load. If you do not know, look at its log on Railway. If you still cannot tell, call the coordinator')
_IN_WORK = {'config.load': 'WAIT', NEVER_STARTED: 'WAIT', '': 'WAIT', PAST: 'FATAL'}
_IT_RUNS = {'config.load': 'WAIT', NEVER_STARTED: 'UNKNOWN', '': 'WAIT', PAST: 'FATAL'}  # this and REMOVING below: Andre, 2026-12-25 13:56 PT (they were fatal)
_IT_ENDED = {'config.load': 'CLEAN', NEVER_STARTED: 'CLEAN', '': 'UNKNOWN', PAST: 'FATAL'}
_NOT_BEGUN = {'config.load': 'UNKNOWN', NEVER_STARTED: 'CLEAN', '': 'UNKNOWN', PAST: 'FATAL'}
GUARD_TABLE = {
    'SUCCESS': _IT_RUNS, 'SLEEPING': _IT_RUNS,
    'BUILDING': _IN_WORK, 'DEPLOYING': _IN_WORK, 'INITIALIZING': _IN_WORK, 'QUEUED': _IN_WORK, 'WAITING': _IN_WORK, 'REMOVING': _IN_WORK,
    'CRASHED': {**_IT_ENDED, NEVER_STARTED: 'UNKNOWN'},  # a process ran: its log says where it ended
    'FAILED': _IT_ENDED, 'REMOVED': _IT_ENDED,
    'SKIPPED': _NOT_BEGUN, 'NEEDS_APPROVAL': _NOT_BEGUN}  # NEEDS_APPROVAL: Andre, 2026-12-25 10:51 PT

def row_answer(row):
    """What a row of a guard in its form means (GUARD_TABLE). A place that says the fatal fact says it beside any word."""
    status, place = row['deployment_status'], row['stopped_at']
    return 'FATAL' if place == PAST else GUARD_TABLE.get(status, {}).get(place, 'UNKNOWN')

def guard_facts(ev):
    """Every fatal fact a guard in its form states."""
    return [*(['RAILWAY_CONFIG_APPLY_USED'] if ev['railway_config_apply_used'] else []),
            *(['COMPLIANCE_STARTED_PAST_CONFIG_LOAD'] if any([row_answer(x) == 'FATAL' for x in ev['compliance_deployments']]) else [])]

def closed_word(v, words):
    """A word of a closed list as it is; of any other text only its length (rt-gremlin GREMLIN-1: a log line pasted there can hold a login)."""
    return v if v in words else 'a text of %d characters that is not shown' % len(v)

def spelled(word):
    """Round 25 (rt-gremlin GREMLIN-1): a word of the guard without its letter case and outer blanks."""
    return word.strip().casefold()

HARD_TO_SEE = re.compile(r'[^\x20-\x7e]')

def unknown_row(n, row):
    """The line about a row that the table does not know."""
    status, place = row['deployment_status'], row['stopped_at']
    out = {'row': n, 'deployment_status': closed_word(status, GUARD_TABLE), 'stopped_at': closed_word(place, GUARD_PLACES), 'judged': 'no: this row says nothing yet, neither good nor bad'}
    for key, v, words in (('deployment_status', status, GUARD_TABLE), ('stopped_at', place, GUARD_PLACES)):
        right = next((w for w in words if v != w and spelled(v) == spelled(w)), None)
        if right is not None:
            out['your_word'], out['it_must_be'] = credential_plan.outside(v), 'exactly ' + json.dumps(right) + ', in these letters and without a blank'
        elif v not in words:
            out[key + '_must_be'] = 'exactly one of the accepted words'
        if v not in words and HARD_TO_SEE.search(v):
            out['in_' + key] = 'it holds a character that is no plain letter, sign or blank (it may be invisible): type the word by hand'
    if status in GUARD_TABLE and place in GUARD_PLACES:
        out['why'] = {NEVER_STARTED: 'with this status a process of ours runs or ran: its log says how far it came'}.get(place, 'a deployment with this status has ended or never ran: say which')
        out['accepted_beside_this_status'] = [p for p in GUARD_PLACES if row_answer({**row, 'stopped_at': p}) != 'UNKNOWN']
    return out

WAIT_HOW = ('right after a deployment Railway shows such a word for a few minutes, and it changes by itself. Change nothing. Look again in 5 minutes, read the guard and the export again and give the same '
            'begin with the new files. If one of these words still stands there after 15 minutes: do not look again, contact the coordinator, whatever its log says. If its log goes further than config.load, write '
            '"past config.load" as its stopped_at')

def guard_fatal_first(ev, extra=frozenset()):
    """What a guard says, in this order: its form; every fatal fact; rows nobody can judge; rows that are not decided yet. Returns only for a clean one."""
    faults = guard_faults(ev, extra)
    if faults:
        raise refused_with(GUARD_MALFORMED, faults)
    facts = guard_facts(ev)
    need('RAILWAY_CONFIG_APPLY_USED' not in facts, 'RAILWAY_CONFIG_APPLY_USED')
    need('COMPLIANCE_STARTED_PAST_CONFIG_LOAD' not in facts, 'COMPLIANCE_STARTED_PAST_CONFIG_LOAD')
    rows = [(n, x, row_answer(x)) for n, x in enumerate(ev['compliance_deployments'], 1)]
    unknown = [unknown_row(n, x) for n, x, a in rows if a == 'UNKNOWN']
    if unknown:
        raise refused_with(GUARD_MALFORMED, [{'answer_this_first': DID_IT_RUN_PAST}, {'accepted_words_for_stopped_at': GUARD_PLACES, 'for_deployment_status': 'the word Railway shows: ' + ', '.join(GUARD_TABLE)}, *unknown])
    waits = [{'row': n, **x} for n, x, a in rows if a == 'WAIT']
    if waits:
        raise refused_with('COMPLIANCE_IS_STILL_STARTING:WAIT_AND_READ_THE_GUARD_AGAIN', [{'not_decided_yet': len(waits), 'how': WAIT_HOW}, *waits])

GUARD_ROW = frozenset({'deployment_status', 'stopped_at'})

MOST_DEPLOYMENTS = 1000  # round 27 (rt-siphon SI1): more rows than Compliance can have; no row of such a file is looked at

def guard_rows(ev):
    """The rows of a decoded guard, whatever its form; none if there is no list of them, or one that is too long."""
    rows = ev.get('compliance_deployments') if type(ev) is dict else None
    return rows if type(rows) is list and len(rows) <= MOST_DEPLOYMENTS else []

def never_started(row):
    return row['stopped_at'] == NEVER_STARTED and row_answer(row) == 'CLEAN'

def guard_faults(ev, extra):
    """What is wrong with the form of a guard, one line each; empty: exactly its keys, each with its type. Nothing of the file itself is in a line: a row and a key are named by their number."""
    if type(ev) is not dict:
        return [{'wrong': 'the file is no JSON object'}]
    keys, out = GUARD_KEYS | extra, []
    if set(ev) != keys:
        out.append({'wrong': 'the keys of the file', 'missing': sorted(keys - set(ev)), 'not_a_key_of_this_guard': ['key %d of the file' % n for n, k in enumerate(ev, 1) if k not in keys],
                    'exactly_these_keys': sorted(keys)})

    def is_a_time(v):
        try:
            return canonical_instant(v) is not None
        except Refused:
            return False

    def asks(key, ok, what):
        if key in ev and key in keys and not ok(ev[key]):
            out.append({'wrong': key, 'it_must_be': what})
    asks('railway_config_apply_used', lambda v: type(v) is bool, 'true or false, without quotes')
    asks('compliance_deployments', lambda v: type(v) is list and len(v) <= MOST_DEPLOYMENTS, 'a list with one row for each deployment, and at most %d rows' % MOST_DEPLOYMENTS)
    for n, x in enumerate(guard_rows(ev), 1):
        if not (type(x) is dict and set(x) == GUARD_ROW and all(type(v) is str for v in x.values())):
            out.append({'wrong': 'row %d of compliance_deployments: it was not judged' % n, 'it_must_be': 'exactly deployment_status and stopped_at, both text in quotes',
                        'not_a_key_of_a_row': ['key %d of the row' % i for i, k in enumerate(x, 1) if k not in GUARD_ROW] if type(x) is dict else []})
    asks('compliance_variable_names', lambda v: type(v) is list and all(type(n) is str and VARIABLE_NAME.fullmatch(n) for n in v) and len(v) == len(set(v)),
         'a list of the names of variables, each once, names only')
    # Round 8 (rt-inquisitor claim-falsified checklist:669): an impossible instant (2026-02-30T...) is a wrong shape too.
    asks('captured_at', lambda v: type(v) is str and ISO_INSTANT.fullmatch(v) is not None and is_a_time(v), 'the time you read it, such as 2026-12-28T17:05:00Z')
    asks('unrelated_staged_changes', is_int, 'a whole number')
    asks('staged_on_compliance', lambda v: type(v) is dict, 'an object with LEDGER_SERVICE_URL and start_command')
    return out

def names_guard_key(obj):
    """Round 19 (class C): whether strictly parsed JSON has a key of the guard, at any depth, in any letter case or with other
    separators (strict parsing has already decoded its escapes). Keys only: a guard key's name in a value is only text."""
    todo = [obj]
    while todo:
        o = todo.pop()
        if type(o) is dict:
            if any([_mark(k) in _GUARD_MARKS for k in o]):
                return True
            todo.extend(o.values())
        elif type(o) is list:
            todo.extend(o)
    return False

def same_compliance(guard, export):
    """Round 21 (J24): the two files of one begin show the same Compliance: the status of the deployment the export shows is that of a row of the
    guard (no deployment, no row), and the guard's names are the export's (those listed as staged may be left out). Each file alone passes
    its own checks when a row was forgotten or it is older than the other. Plain: nothing is begun, both files are read again."""
    x = next(s for s in export['services'] if s['service']['name'] == 'compliance')
    own = lambda names: {n for n in names if not n.startswith('RAILWAY_')}  # noqa: E731
    ld, rows = x['latestDeployment'], [r['deployment_status'] for r in guard['compliance_deployments']]
    live, staged, named = own(x['variableNames']), own(x['stagedChanges']), own(guard['compliance_variable_names'])
    ends = ld.get('log_ends_at') if ld else None  # round 27 (rt-gremlin GREMLIN-1): where it ended is compared too; the export shows only the latest one
    places = [r['stopped_at'] for r in guard['compliance_deployments'] if ld and r['deployment_status'] == ld['status']]
    for what, ok, theirs, ours in (('status', ld['status'] in rows if ld else not rows, ld['status'] if ld else 'no deployment', rows or 'no deployment'),
                                   ('place', ends is None or ends in places, freeze_plan.place_shown(ends), [closed_word(x, GUARD_PLACES) for x in places]),
                                   ('names', named in (live, live | staged), sorted((live | staged) - named), sorted(named - live - staged))):
        if what == 'status' and ok and ld and not canonical_instant(guard['captured_at']) > canonical_instant(ld['at']):
            # Round 22 (K2): the words agree, but this deployment was made after the guard was read: where it stopped is in no file.
            raise refused_with('GUARD_AND_EXPORT_DISAGREE:GUARD_OLDER_THAN_THE_DEPLOYMENT:READ_BOTH_AGAIN', [
                {'compliance': 'deployment', 'created': ld['at'], 'guard_read_at': guard['captured_at'], 'how': 'read the guard again, then take the export again'}])
        if not ok:
            raise refused_with('GUARD_AND_EXPORT_DISAGREE:' + what + ':READ_BOTH_AGAIN', [
                {'compliance': 'status', 'in_the_export': theirs, 'in_the_guard': ours} if what == 'status' else
                {'compliance': 'place', 'the_latest_deployment': ld['status'], 'its_log_ends_at_in_the_export': theirs, 'stopped_at_in_the_guard': ours, 'look_at': 'open the log of the latest deployment of Compliance on '
                 'Railway: where does it end, or is there no log of ours? One of the two files is wrong'} if what == 'place' else
                {'compliance': 'names', 'only_in_the_export': [credential_plan.outside(n) for n in theirs], 'only_in_the_guard': [credential_plan.outside(n) for n in ours]},  # round 27 (rt-puppeteer PUP-3): a name from a file
                {'how': 'one of the two files is older than the other, or a row or a name was left out. When no deployment of '
                 'Compliance is on its way any more, read the guard and take the export again, one right after the other'}])

def every_compliance_row(guard, export, known):
    """Round 23 (N15, rt-revenant f2_guard_rows): one row for each deployment of Compliance; that a row was left out cannot be seen in the guard. So it has at least as many as
    there are different deployments of Compliance that the freeze, the records of this run (known: known_before) and the accepted export beside it show. Plain: nothing is begun."""
    ld = next(s['latestDeployment'] for s in export['services'] if s['service']['name'] == 'compliance')
    seen = {i.casefold(): (i, at, step) for i, at, step in [*([(ld['id'], ld['at'], 'the export of this begin')] if ld else []), *reversed(deployments_seen(known).get('compliance', []))]}
    rows = len(guard['compliance_deployments'])
    if rows < len(seen):
        raise refused_with('GUARD_HAS_FEWER_ROWS_THAN_COMPLIANCE_HAS_DEPLOYMENTS:%d_OF_%d' % (rows, len(seen)), [
            *[{'compliance_deployment': i, 'created': at, 'first_shown_by': step} for i, at, step in sorted(seen.values(), key=lambda x: canonical_instant(x[1]))],
            {'how': 'the guard has one row for every deployment of Compliance, at least for these. Look at each on Railway: where did it stop? Add its row and read the guard again. One that '
                    'was replaced is REMOVED: deployment_status REMOVED, stopped_at config.load if its log ends there. One that Railway does not list any more: REMOVED, and stopped_at as you read it when it '
                    'was the latest (the guard of the step before). If it never started (no log of ours: its image was not pulled, Railway skipped it, or it waits for an approval): stopped_at "never started". If its log ends elsewhere, or nobody knows where it stopped: give no guard, '
                    'type nothing, leave the step as it is and contact the coordinator. Waiting costs nothing'}])

def compliance_guard(ev):
    """Content checks of guard evidence already parsed by guard_fatal_first (these refusals leave the step open)."""
    deps, names = ev['compliance_deployments'], ev['compliance_variable_names']
    need('COMPLIANCE_LEGAL_URL' not in names, 'COMPLIANCE_LEGAL_URL_PRESENT')
    need(all(n in names for n in LEGAL_TOKENS), 'COMPLIANCE_LEGAL_TOKENS_ABSENT')
    never = sum(map(never_started, deps))
    return (f'compliance guard: {len(deps)} deployment(s), ' + (f'{len(deps) - never} stopped at config.load, {never} never started' if never else 'each stopped at config.load') + '; Legal triple incomplete; '
            'no config apply')

# ------------------------------------------------------------------------------------------------ transitions
STOP_DEADLINE_SECONDS = 60.0  # round 19: the total key-store time of one `stop` (typing is not counted): 30 to load, 30 to halt
HALT_DEADLINE_SECONDS = 30.0  # round 18: the total for the key-store latch, its retries and the STOP and FAIL records

def latch_stop(run):
    """Round 6: the key-store STOP latch of this run (one item, never cleared), retried like a STOP anchor. Returns
    whether it is set."""
    for delay in (*Run.ANCHOR_RETRY_SECONDS, None):
        try:
            run.ks.set_stop(run.m['run_id'])
            run.latched = True
            return True
        except (Refused, OSError):
            if delay is None or not retry_wait(delay):
                return False

def halt(run, name, cause, detail='', revoke=False, revoke_steps=()):
    """Round 6: the ONE function every STOP decision goes through. Round 20: for a cause that has a row in ENDS, and no other. Round 18 order, with signals blocked: FIRST the local marker and
    the plain STOP file (no key store, no lock: they survive a kill or a hung keychain), then, all under one total
    deadline (HALT_DEADLINE_SECONDS), the key-store latch, the chained STOP record and the FAIL of a begun step. If
    neither the marker nor the latch could be written the refusal says NOTHING_DURABLE. A crash between the writes
    leaves a stopped run; the next command (or `stop`) completes the later layers."""
    need(cause in ENDS, 'CAUSE_WITHOUT_A_ROW')
    reason = cause + (':' + detail if detail and detail != cause else '')
    run.halted = True
    name = stop_step(run, name)  # round 18b: `stop`, `init` or a step of the other kind is no step of this run
    with signals_blocked():
        marked = run.sighted(name + ':' + reason, decided=cause)
        filed = write_stop(run.d, name, reason)
        with key_store_deadline(HALT_DEADLINE_SECONDS):
            latched = latch_stop(run)
            # Round 8 (rt-blackout failure-unhandled): the refusal names the record whose write failed: the STOP record,
            # or the FAIL record of step <n> (the STOP record is then chained; `stop` completes the FAIL later).
            writing = 'STOP_RECORD_UNWRITTEN'
            try:
                if not run.chain.stop_recorded:
                    # Round 9 (rt-blackout partial-write-left:2450): a revoke is named in the STOP record itself, so a
                    # `stop` run after the FAIL below could not be written still finds and writes it (revoke_due).
                    revoking = sorted(({name} if revoke else set()) | set(revoke_steps))
                    run.append(name, 'STOP', note=credential_plan.shortened(safe_text(reason), 200), facts={'revoke': revoking} if revoking else None)
                # Round 6b: every open (UNKNOWN) step is FAIL, and a just-committed PASS of `name` when revoke is set.
                # Round 9: also every PASS in revoke_steps (`stop` completing a revoke a halt could not write).
                for n in [n for n, st in chain_state(run.chain).items()
                          if st == 'UNKNOWN' or (st == 'PASS' and ((revoke and n == name) or n in revoke_steps))]:
                    writing = 'FAIL_RECORD_UNWRITTEN:' + n
                    run.append(n, 'FAIL', note=credential_plan.shortened(safe_text(reason), 200))
            except (Refused, OSError) as e:
                code = str(e) if isinstance(e, Refused) else type(e).__name__
                raise refused_with('STEP_FAILED_STOPPED:' + name + ':' + writing + ':' + credential_plan.shortened(safe_text(code), 80) + undurable(marked, latched),
                                   [] if isinstance(e, Refused) or undurable(marked, latched) else [{'the_disk': type(e).__name__, 'how': DISK_REFUSES}]) from None
        if not (latched or filed):
            raise Refused('STEP_FAILED_STOPPED:' + name + ':STOP_NOT_LATCHED' + (undurable(marked) or ':RUN_STOP_COMMAND_FIRST'))  # round 23: kept nowhere: no further command at all

DISK_REFUSES = ('the disk of this Mac is full or refuses: the stop holds already, only its record could not be written. Make room on this Mac (or connect the disk), then give `stop` on this run again until it answers 0. '
                'Do nothing more on Railway for this run. If it has not answered 0 after three tries, do not repeat it: the stop holds all the same. Contact the coordinator')  # round 27 (rt-siphon R26-SI2)

def stop_complete(run):
    """Every layer holds: the key-store latch, the chained STOP record, and no step left open."""
    return run.latched and run.chain.stop_recorded and 'UNKNOWN' not in chain_state(run.chain).values()

def stop_seen(run, name, where, code='RUN_STOPPED', revoke_steps=()):
    """Round 17/18: every command that goes on asks "is this run stopped?" here. Not stopped: returns. Stopped: the
    sighting is already durable (stop_sighted); the key-store latch, the chained STOP record and the FAIL of every open
    step (and of revoke_steps) follow through halt, then `code` refuses. A run whose stop is already complete is only refused."""
    sighting = run.sighted(where)
    if sighting is None and not (run.chain.stopped or run.latched):
        return
    if not stop_complete(run):
        halt(run, name, 'STOP_SEEN', where, revoke_steps=revoke_steps)
    run.halted = True  # Command's exit has nothing to add
    raise Refused(code + undurable(sighting, run.latched))

def stop_seen_unbound(d):
    """Round 17: the same for a run directory that has no manifest yet (init, begin of the first step): there is no run
    to latch; the marker outside the directory stops the directory for good (use a new run directory)."""
    sighting = stop_sighted(d, 'STOP_SEEN_BEFORE_INIT')
    if sighting is not None:
        raise Refused('RUN_STOPPED:USE_A_NEW_RUN_DIRECTORY' + undurable(sighting))

def latch_read(d, run_id, ks, who=None):
    """The key-store STOP latch of a run that is an owner here; one that is set is a stop like any other (round 19: its marker is written)."""
    held = ks.get_stop(run_id)
    if held is None:
        return False
    need(held == 'STOP', 'KEYSTORE_READ_FAILED')  # round 21 (rt-blackout p3): an empty or cut answer is no answer, and no stop
    stop_sighted(d, 'KEY_STORE_LATCH', found=('KEY_STORE',), of=run_id, who=who)
    return True

CANNOT_PRINT = 'CANNOT_PRINT'

def show(text):
    """print; a terminal or pipe that is gone is a refusal that names it, never an exception inside a step."""
    try:
        print(text, flush=True)
    except (OSError, ValueError) as e:
        raise Refused(CANNOT_PRINT + ':' + type(e).__name__) from None

def said_it(text):
    """show, after the phrase of `stop`: a window that is gone does not make it a stop that stopped nothing."""
    try:
        show(text)
    except Refused as e:
        e.exit, e.stands = STOP_EXIT['STOPPING'], credential_plan.STOP_TYPED
        raise

def said(run):
    """What the command says on success, after the frame's last look."""
    for obj, indent in (run.later if run is not None else ()):
        show(json.dumps(obj, indent=indent))

def say(d, run, name, text):
    """Anything a command prints before it is finished: a look first, then the text."""
    stop_seen_unbound(d) if run is None else stop_seen(run, name, 'STOP_SEEN_BEFORE_PRINT')
    show(text)

def show_facts(facts):
    """Round 22 (rule 48): what the record will hold, one fact a line, before the last answer. No line: the fingerprints of files; what is shown and answered
    row by row (the decisions, the custody list); the end state, which equals the frozen plan in every field its note names as compared;
    and the ids of services and volumes, which are the plan's (they are never printed)."""
    bookkeeping = ('services', 'volumes', 'evidence_parts', 'binding_sha256', 'writer_state_sha256', 'decisions_sha256', 'decisions', 'founder_typed_fp', 'custody_confirmed', 'end_state')
    for k, v in sorted((facts or {}).items()):
        if k not in bookkeeping:
            show(json.dumps({'will_be_recorded': k, 'value': v}))

# Round 27 (coordinator, 2026-12-25): which copy is the newest can be found out later only if there are copies.
COPY_NOW = 'before the next command: copy the run directory and the record of used evidence to the other disk, with the command under "The copy after every step" in the checklist'
LANDED = {'PASS': 'PASS_COMMITTED_THEN_', 'UNKNOWN': 'STEP_IS_BEGUN_THEN_'}
SEE_STATUS = {'the_step_is_begun': 'do not begin it again: status --run <run> shows its actions and what comes next'}
SEE_CLOSED = {'the_step_is_closed': 'it is closed PASS and stays so: do not give this command again. status --run <run> shows what comes next'}
ORDERS = frozenset({'how', 'next', 'deploy_once_more', 'wait_for', 'first'})  # keys of a refusal's lines that tell what to do about ITS command

class Command:
    """Round 18: the ONE frame of every command that changes a run (init, begin, close, stop). On entry, BEFORE the lock
    is tried: a sighting (so a RUN_LOCKED refusal leaves its marker too). Then the exclusive run lock, with signals
    trapped. On EVERY way out (return, refusal, interruption, any other exception), still under the lock: a sighting
    again, completed through stop_seen when the run is loaded. seen: [run] once it is loaded. Round 19: what a command
    says on success (a go-ahead, a PASS, INITIALISED) waits in run.later and is printed here, after that last look."""
    def __init__(self, d, name):
        self.d, self.name, self.seen = d, name, []
        self.lock, self.trap, self.had = RunLock(d), signals_trapped(), None
    def __enter__(self):
        sighting = stop_sighted(self.d, 'STOP_SEEN_AT_START_OF_COMMAND')
        try:
            self.lock.__enter__()
        except OSError as e:
            raise Refused('RUN_DIR_UNREADABLE:' + type(e).__name__) from None
        except Refused as e:
            sighting = sighting or stop_sighted(self.d, 'STOP_SEEN_AFTER_LOCK_WAIT')
            raise Refused(str(e) + undurable(sighting)) from None
        try:
            stop_sighted(self.d, 'STOP_SEEN_AFTER_LOCK_WAIT')
            self.trap.__enter__()
        except BaseException:
            self.lock.__exit__()
            raise
        return self.seen
    def __exit__(self, kind, error, tb):
        run = self.seen[0] if self.seen else None
        try:
            with signals_blocked():
                if run is None and kind is not None:
                    self.look_at_the_run()
                blind, sighting = False, None
                try:
                    sighting = stop_sighted(self.d, 'STOP_SEEN_AT_END_OF_COMMAND')
                except Refused:
                    if kind is None:
                        raise
                    blind = True  # the command refuses already, with its own reason
                if run is not None and not run.halted and kind is None and run.landed is not None and self.name != 'stop':
                    look_patiently(run.ask_the_latch)  # before it says that something may be done
                elif run is not None and not run.halted and self.name != 'stop' and isinstance(error, Refused) and not no_answer(str(error)):
                    with contextlib.suppress(Refused):  # round 27 (rt-splitsecond SPLIT-5): while a question waited, a stop may have landed that only the key store took: no "give the same begin" for a stopped run
                        run.ask_the_latch()
                if run is not None and not blind and not run.halted and not stop_complete(run):  # stop_seen looks again
                    stop_seen(run, self.name, 'STOP_SEEN_AT_END_OF_COMMAND', 'RUN_STOPPED_DURING_COMMAND', revoke_steps=self.passed(run))
                left = undurable(sighting, run is not None and run.latched)
                if left and not blind and NOTHING_DURABLE not in str(error):
                    raise Refused((str(error) if isinstance(error, Refused) else 'RUN_STOPPED') + left)
                if kind is None:
                    self.look_at_sitting1(run)
                    said(run)
                elif run is not None and not run.halted and self.name != 'stop' and isinstance(error, Exception) and not no_answer(str(error)):
                    # Round 30 (rt-splitsecond R27-SPLIT-4, R29-SPLIT-2): a refused command too: sitting 1 can have been stopped while a question waited, or while the head was taken back.
                    try:
                        self.look_at_sitting1(run)
                    except Refused:
                        if run.halted:
                            raise  # that is the refusal now; no answer, and the first one stands
        except Refused as e:
            raise self.how_it_stands(run, e) from None
        finally:
            self.trap.__exit__()
            self.lock.__exit__()
        if isinstance(error, Exception):
            raise self.how_it_stands(run, error) from None
        return False

    @staticmethod
    def passed(run):
        return () if run.passed is None else (run.passed,)

    def how_it_stands(self, run, error):
        """Round 20: a refusal of a command that had already committed its record says so. Round 25 (rt-blackout r3_clock_back): it keeps the facts of its lines and loses their orders, which
        are for a command that did nothing; what to do now is what `status` says. And every refusal carries what the command did (what_it_did)."""
        text = str(error) if isinstance(error, Refused) else type(error).__name__
        if run is None or run.halted or run.landed not in LANDED or 'LEFT_OPEN' in text:
            new = error if isinstance(error, Refused) else Refused('NOT_DONE:' + text + ':TRY_AGAIN')
        else:
            new = Refused(LANDED[run.landed] + text)
            facts = [{k: v for k, v in x.items() if k not in ORDERS} for x in getattr(error, 'more', ())]
            new.more = [*[x for x in facts if x], {'what_came_after': credential_plan.about(text)}, SEE_STATUS if run.landed == 'UNKNOWN' else SEE_CLOSED]
        late, held = says_too_late(run) if self.name in BY_NAME else {}, None
        if not late and self.name in BY_NAME and run is not None and not run.halted:
            with contextlib.suppress(Refused, OSError):  # no answer: the refusal stands as it is
                held = held_by(run)
        if held is not None and held['code'] == DONE_BY_HAND and DONE_BY_HAND not in str(new):  # round 28 (rt-usurper R27-USURPER-4): while nobody could rule out a deployment by hand, no refusal orders another one
            new.more = [{'held_by': held}, {'how': held['how']}, *[x for x in [{k: v for k, v in x.items() if k not in ORDERS} for x in getattr(new, 'more', ())] if x]]
        if late and str(new) != late['too_late']['code']:  # round 28 (rt-nemesis R27-NEM-3): it is too late for the way out of a refusal, too: its facts stay, its orders go
            new.more = [{**late, 'how': LATE_HOW}, *[x for x in [{k: v for k, v in x.items() if k not in ORDERS} for x in getattr(new, 'more', ())] if x]]
        new.stands = self.what_it_did(run) or getattr(error, 'stands', None)
        if run is not None and run.accepted and 'STOP_NOT_WRITTEN' not in text:
            new.exit = STOP_EXIT['STOPPING']
        return new

    def what_it_did(self, run):
        """A key of credential_plan.STANDS, what it wrote although no record came of it, or None where it is not proven: a begin or close that committed no record of its own and announced none recorded nothing."""
        if self.name == 'init' and run is not None and not run.halted:
            return 'initialised'  # round 30 (rt-blackout R27-BLACKOUT-3)
        if self.name == 'init' or self.name == 'stop' and not (run is not None and run.accepted):
            return None
        if self.name == 'stop':
            return 'stopped' if stop_complete(run) else credential_plan.STOP_TYPED
        if run is None:
            return 'nothing'  # the run was never loaded: there was nothing to write a record with
        if run.halted or run.chain.pending is not None:
            if not stop_complete(run):
                return None
            return 'stopped' if run.reserved is None or run.status(run.reserved) is not None else credential_plan.STANDS['stopped'] + '. ' + run.reserved + ': ' + reservation_says(True, None)
        if run.landed not in ('UNKNOWN', 'PASS') and run.wrote:
            return credential_plan.NO_STEP_BUT + '; '.join(dict.fromkeys(run.wrote))
        return {'UNKNOWN': 'begun', 'PASS': 'closed'}.get(run.landed, 'nothing')

    def look_at_the_run(self):
        """Round 20 (rt-inquisitor p8): a refusal that came before the run was read (a mistyped plan path, a foreign file) hides no
        stop: the run's own state and its latch are looked at now; a stop is durable when they are. No answer adds nothing."""
        with contextlib.suppress(Refused, OSError):
            key_store_first(self.d, keystore())
            m, m_sha = load_manifest(self.d)
            if m is not None:
                load_chain(self.d, m, m_sha)

    def look_at_sitting1(self, run):
        """Round 20 (rt-splitsecond p16): the last look of an admission run covers sitting 1 too."""
        if run is not None and not run.halted:
            sitting1_goes_on(run, self.name, 'STOP_SEEN_AT_END_OF_COMMAND', self.passed(run))

def sitting1_goes_on(run, name, where, revoke_steps=()):
    """Round 27 (rt-usurper R26-USURPER-1, rt-splitsecond R26-SPLIT-1): the look for a stop of the sitting 1 an admission run is bound to: its STOP file, its markers AND its latch in the key store, wherever the run's own
    are asked: after each record and before the screen speaks (init too). No answer refuses."""
    if run.m['kind'] != 'admission':
        return
    d1, bound = Path(run.m['sitting1']['run_dir']), run.m['sitting1']['run_id']
    who = Owners(bound)
    latched = look_patiently(lambda: latch_read(d1, bound, run.ks, who))
    sighting = stop_sighted(d1, 'STOP_SEEN_BY_ADMISSION_RUN', who=who, found=('KEY_STORE',) if latched else ())
    if sighting is not None:
        halt(run, name, 'SITTING1_STOPPED', where, revoke_steps=revoke_steps)
        raise sitting1_is_stopped(d1, sighting, bound)

def ends_for(run, name, error):
    """Round 20: the ONE decision about an exception that leaves a begin or close once the run is loaded: (cause, detail) of ENDS, or
    None: then the run and the step are as the records say, and the command is run again."""
    if run is None or run.halted:
        return None
    if isinstance(error, Interrupted):
        begun = run.status(name) == 'UNKNOWN' or run.chain.pending is not None
        return ('SIGNAL', str(error)) if begun else None
    detail = str(error) if isinstance(error, Refused) else type(error).__name__
    if run.chain.pending is not None:
        return 'RECORD_UNCERTAIN', detail
    return ('WRITER_UNFINISHED', detail) if run.writer_released else None

def end_or_leave(run, name, error):
    """What a begin or close does with an exception: ends the run for a cause of ENDS, or lets the refusal go. Never returns. A
    refusal or an error while a signal is pending is a signal (round 4)."""
    sig = take_pending() if isinstance(error, Exception) else None  # round 21 (J31): an OSError forgets it no more than a refusal
    ends = ends_for(run, name, error) or (ends_for(run, name, Interrupted(sig)) if sig is not None else None)
    if ends is not None:
        halt(run, name, *ends)
        raise Refused('STEP_FAILED_STOPPED:' + name + ':' + ('Interrupted' if ends[0] == 'SIGNAL' else type(error).__name__)) from None
    raise error

GUARD_KINDS = {'compliance_guard': frozenset(), 'commission_guard': COMMISSION_GUARD_EXTRA}

# Round 22 (Q-b): a key of the guard's own in text that is no JSON says which file this is; it ends nothing by itself (it did from round 10 on).
GUARD_KEY_NAMES = tuple(sorted(GUARD_KEYS | COMMISSION_GUARD_EXTRA | {'deployment_status', 'stopped_at'}))
# Round 19: the keys that make a strictly parsed file guard evidence. captured_at (every export and readback has it) and
# unrelated_staged_changes (every staged readback has it) do not: they say nothing a guard is asked for. Round 23 (N1): nor does deployment_status: a readback has it for four other services.
GUARD_SHARED_KEYS = frozenset({'captured_at', 'unrelated_staged_changes', 'deployment_status'})

def _mark(key):
    """A key in any letter case and with any separators."""
    return re.sub('[^a-z0-9]', '', key.lower())

_GUARD_MARKS = frozenset(_mark(k) for k in GUARD_KEY_NAMES if k not in GUARD_SHARED_KEYS)

_JSON_ESCAPE = re.compile(r'\\(u[0-9A-Fa-f]{4}|.)', re.S)
_JSON_SIMPLE_ESCAPES = {'b': '\b', 'f': '\f', 'n': '\n', 'r': '\r', 't': '\t'}

def json_unescaped(text):
    """Round 11 (rt-inquisitor claim-falsified:2672): the text with every JSON backslash escape decoded, left to right
    (\\uXXXX to its character, \\n and the other one-letter escapes to theirs, \\<any other character> to that
    character), so an escaped key ("railway\\u005fconfig...") is seen by name. Never raises."""
    def one(mo):
        e = mo.group(1)
        return chr(int(e[1:], 16)) if len(e) == 5 and e[0] == 'u' else _JSON_SIMPLE_ESCAPES.get(e, e)
    return _JSON_ESCAPE.sub(one, text)

# Round 20 (rt-gremlin words_halt, rt-inquisitor p1, rt-puppeteer guardtext): in text that is no JSON only a KEY counts: a quoted
# token (its escapes decoded) followed by a colon, never a word in a value. Two readers; a key either of them sees is a key.
#   paired_keys: quoted tokens read left to right, so what stands inside a value is part of that value's token. One quote too many or too
#     few in front turns the pairs round, and every key behind it is lost (round 21: rt-gremlin guard_shift, rt-puppeteer p1).
#   placed_keys (round 21): no pairs: at EVERY quote a token and a colon, where a key can stand: at the start of
#     the text or of a line, or behind { [ } ] , another quote, a number, true, false or null. A word before it: running text; a backslash: inside a value.
# Text so broken that a key is no longer quoted names none: refused, nothing begun.
QUOTED = {'"': re.compile(r'"((?:[^"\\]|\\.)*)"', re.S), "'": re.compile(r"'((?:[^'\\]|\\.)*)'", re.S)}
KEY_COLON = re.compile(r'\s{0,64}:')
ANY_QUOTE = re.compile('["\']')
PLACED = {q: re.compile(r'(?<!\\)(?=' + q + r'((?:[^"\'\\\r\n]|\\.){1,200})' + q + r'\s{0,64}:)') for q in ('"', "'")}
KEY_PLACE = re.compile(r'(?:^|[\r\n{}\[\],"\x27]|[0-9]|true|false|null)[ \t]{0,64}\Z')

def paired_keys(text):
    """[(key, where its value begins)]: every quoted token followed by a colon, escapes decoded. Linear: a quote that never closes is not tried again."""
    kinds, mo = dict(QUOTED), ANY_QUOTE.search(text)
    while mo is not None and kinds:
        token = kinds[mo.group()].match(text, mo.start()) if mo.group() in kinds else None
        if token is None:
            kinds.pop(mo.group(), None)
        elif KEY_COLON.match(text, token.end()):
            yield json_unescaped(token.group(1)), KEY_COLON.match(text, token.end()).end()
        mo = ANY_QUOTE.search(text, mo.end() if token is None else token.end())

def placed_keys(text):
    """[(key, where its value begins)]. Linear: a token ends at the next quote no backslash stands before, and only such a quote starts one. Keys in double quotes; in single ones only where the text's first quote is one (a Python
    print), so that such a print inside a string of a damaged export stays a value."""
    first = ANY_QUOTE.search(text)
    for q in ('"',) if first is None or first.group() == '"' else ('"', "'"):
        for mo in PLACED[q].finditer(text):
            if KEY_PLACE.search(text[max(0, mo.start() - 70):mo.start()]):
                yield json_unescaped(mo.group(1)), KEY_COLON.match(text, mo.end(1) + 1).end()

NEAR_KEY = re.compile(r'(["\x27])([^"\x27\\\r\n]{1,200})\1\s{0,64}:')

def text_marks(text):
    """The keys text shows to any reader; also one wherever it stands, in quotes and before a colon (behind the sign of a mail, after an apostrophe): it says whose file this is, no fact."""
    return {_mark(k) for read in (paired_keys, placed_keys) for k, _ in read(text)} | {_mark(mo.group(2)) for mo in NEAR_KEY.finditer(text)}

def guard_key_named(text):
    """Whether the text has a key of the guard's own (GUARD_SHARED_KEYS are not), in any letter case or with other separators."""
    return not _GUARD_MARKS.isdisjoint(text_marks(text))

NOT_A_GUARD = 'THE_GUARD_FILE_IS_NOT_GUARD_EVIDENCE:NOTHING_BEGUN_GIVE_THE_GUARD_WITH_--evidence'
GUARD_IN_EXPORT = 'THE_EXPORT_FILE_IS_GUARD_EVIDENCE:NOTHING_BEGUN_GIVE_THE_EXPORT_WITH_--production-export'

DOUBT_PHRASES = {'COMPLIANCE_STARTED_PAST_CONFIG_LOAD': 'COMPLIANCE RAN PAST CONFIG.LOAD', 'RAILWAY_CONFIG_APPLY_USED': 'RAILWAY CONFIG APPLY WAS USED'}
DOUBT_CODE = 'THE_GUARD_SAYS_WHAT_MUST_NOT_BE:NOTHING_BEGUN_NOTHING_ENDED'
DOUBT_IN_EXPORT = 'THE_EXPORT_SAYS_WHAT_MUST_NOT_BE:NOTHING_ENDED'
DOUBT_NOT_KEPT = 'THE_GUARD_SAYS_WHAT_MUST_NOT_BE:THE_DOUBT_COULD_NOT_BE_RECORDED:'
DOUBT_LOOK = {'COMPLIANCE_STARTED_PAST_CONFIG_LOAD': 'open the log of every deployment of Compliance on Railway: does one go further than config.load?',
              'RAILWAY_CONFIG_APPLY_USED': 'did anybody give `railway config apply`? Ask whoever worked on the project, and look at the activity of the production environment on Railway'}
DOUBT_ROWS = 20  # rows of one doubt that are shown and kept; what is left out is counted
DOUBT_SCHEMA = 'gate5-guard-doubt-v2'
DOUBT_KEYS = frozenset({'schema', 'run_id', 'n', 'step', 'at', 'kind', 'facts', 'why', 'guard_captured_at', 'file_sha256', 'the_file_says', 'hmac'})
# ASKED: the file states a fatal fact, and the operator was asked. UNJUDGED (coordinator, 2026-12-25): nobody could judge the file, or a row of it; so a wrong word that was true does not
# vanish behind the corrected file. One for each file and step, at most MOST_UNJUDGED in a run; it holds no text of the file.
# HAND_DEPLOYMENT (round 27): no guard file at all: at a close nobody could rule out a rollback or a deployment by hand (nothing_by_hand).
# CLOCK_WAS_AHEAD (coordinator, 2026-12-25): no doubt about a guard, but the line of a jump of the clock: its `at` is the time from which on a guard counts (newer_than_doubts). At most MOST_CLOCK_LINES in a run.
DOUBT_KINDS, MOST_UNJUDGED, MOST_CLOCK_LINES = ('ASKED', 'UNJUDGED', 'HAND_DEPLOYMENT', 'CLOCK_WAS_AHEAD'), 200, 20

def guard_says(ev):
    """What a guard in its form says, the statements that are asked about first: words of the closed lists only, and how many rows are left out."""
    rows = [({'row': n, 'deployment_status': closed_word(x['deployment_status'], GUARD_TABLE), 'stopped_at': closed_word(x['stopped_at'], GUARD_PLACES)}, row_answer(x) == 'FATAL')
            for n, x in enumerate(ev['compliance_deployments'], 1)]
    rows.sort(key=lambda x: not x[1])
    left = rows[DOUBT_ROWS:]
    return [{'railway_config_apply_used': ev['railway_config_apply_used']}, *[x for x, _ in rows[:DOUBT_ROWS]],
            *([{'rows_not_shown': len(left), 'of_these_past_config.load': sum([bad for _, bad in left])}] if left else [])]

def doubt_files(d):
    """The doubt files of a run directory. A disk that gives no answer is a refusal by its name, never `there is none` and never an exception."""
    try:
        return sorted(x for x in names_in(d) if DOUBT_FILE.fullmatch(x))
    except OSError as e:
        raise Refused('RUN_DIR_UNREADABLE:' + type(e).__name__) from None

def write_doubt(run, name, doubt, data):
    """guard-doubt-<n>.json, whole or not at all (written aside, then linked: round 26, SI2 and BLACKOUT-5). Its number is one that is read again (LAB-3). doubt: what this kind of doubt says. Returns the
    file's name; OSError or Refused when it could not be kept."""
    n = 1 + max([int(DOUBT_FILE.fullmatch(e).group(1)) for e in doubt_files(run.d)], default=0)
    need(n <= 9999, 'NO_NUMBER_IS_LEFT')
    file = 'guard-doubt-%04d.json' % n
    r = {'schema': DOUBT_SCHEMA, 'run_id': run.m['run_id'], 'n': n, 'step': name, 'at': dt.datetime.now(dt.timezone.utc).isoformat(), 'file_sha256': sha(data) if type(data) is bytes else data, **doubt}
    tmp = _tmp_with(run.d, (json.dumps({**r, 'hmac': mac(run.key, r)}, sort_keys=True) + '\n').encode(), '.doubt-')
    try:
        link(tmp, run.d / file)
    finally:
        _drop(tmp)
    # Round 27 (rt-blackout, item 38): from here on it stands there under its name, so no caller says that it could not be written. Whether the disk keeps it through a power cut is another question.
    try:
        fsync_dir(run.d)
        run.wrote.append('it wrote down the doubt in ' + file)
    except OSError:
        run.wrote.append('it wrote down the doubt in ' + file + ': it stands there now; whether it survives a power loss is not sure')
    return file

def why_not_kept(e):
    return str(e).split(':')[0] if isinstance(e, Refused) else type(e).__name__

def instant(text):
    """The moment that a canonical instant names."""
    return dt.datetime.fromisoformat(text.replace('Z', '+00:00'))

def read_at(obj):
    """When a guard says that it was read, or None: it does not say it, or names a time ahead of this clock. It is kept in the record of a doubt and shown; nothing is measured by it (round 28)."""
    at = None
    with contextlib.suppress(Refused, KeyError, TypeError):
        at = canonical_instant(obj['captured_at'])
    return at if at is not None and instant(at) <= dt.datetime.now(dt.timezone.utc) + CAPTURE_SKEW else None

def stated(obj):
    """Round 27 (rt-puppeteer PUP-1): the fatal facts that a decoded file states at the guard's own keys, at any depth and in any spelling of key or word, whatever is wrong with the file. They judge nothing: they are kept in
    the record of a file that nobody could judge, and named on its screen, so that they do not vanish behind the corrected file."""
    found, todo = set(), [obj]
    while todo:
        o = todo.pop()
        if type(o) is dict:
            for k, v in o.items():
                if _mark(k) == 'railwayconfigapplyused' and (v is True or is_int(v) and v != 0 or type(v) is str and spelled(v) in ('true', 'yes', '1')):
                    found.add('RAILWAY_CONFIG_APPLY_USED')
                if _mark(k) == 'stoppedat' and type(v) is str and spelled(v) == PAST:
                    found.add('COMPLIANCE_STARTED_PAST_CONFIG_LOAD')
            todo.extend(o.values())
        elif type(o) is list:
            todo.extend(o)
    return sorted(found)

def keep_doubt(run, name, facts, ev, data, found=None):
    """The doubt of a file that states a fatal fact. Returns (file name, what it says)."""
    said, read = (guard_says(ev), read_at(ev)) if found is None else found[1:]
    try:
        return write_doubt(run, name, {'kind': 'ASKED', 'facts': facts, 'why': 'the file states it', 'guard_captured_at': read, 'the_file_says': said}, data), said
    except (OSError, Refused) as e:
        raise refused_with(DOUBT_NOT_KEPT + why_not_kept(e), [{'facts': facts, 'the_file_says': said, 'look_at': [v for k, v in DOUBT_LOOK.items() if k in facts], 'how': 'the file says what must not be, and '
                                                               'the runner could not write that down, so it did not ask you anything. Change nothing on Railway. Contact the coordinator with this screen'}]) from None

def rows_not_judged(obj):
    """[{row, judged: no}]: the rows that have not the form of a row, or that the table does not know; and first, in a file that was not judged for another reason, those that say past config.load."""
    rows = list(enumerate(guard_rows(obj), 1))
    past = {n: None for n, x in rows if type(x) is dict and x.get('stopped_at') == PAST}
    return [*[{'row': n, 'judged': 'no', 'stopped_at': PAST} for n in past], *[{'row': n, 'judged': 'no'} for n, x in rows if n not in past and (
        not (type(x) is dict and set(x) == GUARD_ROW and all(type(v) is str for v in x.values())) or row_answer(x) == 'UNKNOWN')]]

def unjudged(run, name, e, obj, data):
    """The refusal of a guard file that could not be judged, with the name of the record it leaves: when, which step, which rows or why, the file's sha256; no text of the file."""
    rows, facts = rows_not_judged(obj), stated(obj)
    past = [x['row'] for x in rows if 'stopped_at' in x]
    try:
        kept = [r for r in (read_doubt(run, x)[0] for x in doubt_files(run.d)) if r is not None and r['kind'] == 'UNJUDGED']
        same = next((r for r in kept if (r['step'], r['file_sha256']) == (name, sha(data))), None)
        need(same is not None or len(kept) < MOST_UNJUDGED, 'TOO_MANY_FILES_THAT_COULD_NOT_BE_JUDGED')
        file = 'guard-doubt-%04d.json' % same['n'] if same is not None else write_doubt(run, name, {
            'kind': 'UNJUDGED', 'facts': facts, 'why': str(e), 'guard_captured_at': read_at(obj),
            'the_file_says': [*rows[:DOUBT_ROWS], *([{'rows_not_shown': len(rows) - DOUBT_ROWS}] if len(rows) > DOUBT_ROWS else [])]}, data)
        line = {'recorded_as': file, 'as': 'a guard that could not be judged'}
    except (OSError, Refused) as x:
        line = {'could_not_be_recorded': why_not_kept(x), 'so': 'tell the coordinator of it' if str(e) == 'EVIDENCE_MAY_CONTAIN_SECRET' else 'keep this file, and tell the coordinator of it'}
    said = Refused(str(e))
    said.more = [*getattr(e, 'more', ()),  # its lines are bounded and counted already
                 *([{'the_file_also_says': facts, **({'in_rows': past[:DOUBT_ROWS], 'rows_in_all': len(past)} if past else {}), 'nobody_judged_that': 'look at it on Railway now, and tell the coordinator if it is so', 'look_at': [v for k, v in DOUBT_LOOK.items() if k in facts]}] if facts else []),
                 {'before_you_give_it_again': 'read the guard on Railway once more, write the time of that reading as captured_at, and save it as a new file. A guard that was read before now is refused as older, also this '
                  'one with its fault corrected'}, line]
    return said

def nearly(answer, phrases):
    """Whether what was typed is one of the phrases but for letter case, blanks or signs, or a slip of one or two letters."""
    plain = lambda x: re.sub('[^A-Z]', '', x.upper())  # noqa: E731
    return any([difflib.SequenceMatcher(None, plain(answer), plain(p)).ratio() > 0.9 for p in phrases])

def compliance_rows(obj):
    """The latest deployment of Compliance (or that there is none) in every export that an evidence file holds, with the time its export says it was read: [(deployment, captured_at)]. Any form: a file whose schema is not checked yet."""
    out = []
    for x in nodes(obj):
        for y in x['services'] if type(x) is dict and type(x.get('services')) is list else ():
            if type(y) is dict and type(y.get('service')) is dict and y['service'].get('name') == 'compliance':
                out.append((y.get('latestDeployment'), x.get('captured_at')))
    return out

def export_first(run, name, obj, frozen, path):
    """Round 28 (rt-gremlin R27-GREMLIN-1): the fatal words of a guard are as fatal in an export: named, written down, shown at every later command and asked back, at every step that takes an export, before anything else is
    said of the file. Only until the commissioning: from there on Compliance may go further. And an export counts only if it was read after every such doubt that this run wrote down."""
    rows = compliance_rows(obj) if run is not None else []
    if not rows or compliance_place(known_before(frozen, run), frozen) != freeze_plan.COMPLIANCE_PLACES[0]:
        return
    past = [(ld, at) for ld, at in rows if type(ld) is dict and type(ld.get('log_ends_at')) is str and ld['log_ends_at'].strip().casefold() == PAST]
    if past:
        ld, at = past[0]
        guard_doubt(run, name, None, sha(bounded_read(path, EVIDENCE_LIMIT, 'EVIDENCE')), (['COMPLIANCE_STARTED_PAST_CONFIG_LOAD'], [{'compliance_deployment': credential_plan.outside(str(ld.get('id'))), 'log_ends_at': PAST}],
                                                                                          at if instant_of(at) is not None else None))
    for e in doubt_files(run.d):
        r, why = read_doubt(run, e)
        need(why != 'it could not be read', 'GUARD_DOUBT_NOT_READ:GIVE_THE_SAME_COMMAND_AGAIN')
        for _, at in rows if r is not None and r['facts'] else ():
            if instant_of(at) is not None and canonical_instant(at) <= canonical_instant(r['at']):
                raise refused_with('EXPORT_OLDER_THAN_A_DOUBT:READ_PRODUCTION_AGAIN', [{'this_export_read_at': at, 'the_doubt_was_written_at': r['at'], 'recorded_as': e, 'how':
                                   'a file said that Compliance ran past config.load, and this export was read before that. Look at the log of every deployment of Compliance on Railway. None goes further: take a new export and give the same command with it. '
                                   'One does, or you are not sure: change nothing on Railway and contact the coordinator'}])

def after_the_findings(run, *files):
    """Round 30 (rt-revenant R29-REV-1): what a begin is given was read after every finding `deployed by hand` of this run: an older file does not show that deployment, and the begin would go on without a question."""
    for e in doubt_files(run.d) if run is not None else ():
        r, why = read_doubt(run, e)
        need(why != 'it could not be read', 'GUARD_DOUBT_NOT_READ:GIVE_THE_SAME_COMMAND_AGAIN')
        for x in files if r is not None and r['kind'] == 'HAND_DEPLOYMENT' else ():
            at = instant_of(x.get('captured_at')) if type(x) is dict else None  # a file without a time is refused by its own check
            if at is not None and canonical_instant(at) <= canonical_instant(r['at']):
                raise refused_with('FILE_OLDER_THAN_A_FINDING:READ_PRODUCTION_AGAIN', [{'this_file_read_at': x['captured_at'], 'the_finding_was_written_at': r['at'], 'recorded_as': e}])

def guard_doubt(run, name, ev, data, found=None):
    """Round 25 (Andre, 2026-12-25): a guard that is not clean never lets the step go on; it ends the run only when a person has read what the runner read and types that it is so. The doubt is recorded first
    and `status` and every later begin show it. Any other answer, no terminal and Ctrl-C: nothing begun, nothing ended. Round 26: every fact of the file is in the one question (USURPER-2)."""
    facts = guard_facts(ev) if found is None else found[0]  # found: the same of an export (export_first): (facts, what it says, when it was read)
    phrases = {DOUBT_PHRASES[x]: x for x in facts}
    file, said = keep_doubt(run, name, facts, ev, data, found)
    say(run.d, run, name, json.dumps({'the_guard_says_what_must_not_be' if found is None else 'the_export_says_what_must_not_be': facts, 'the_file_says': said, 'recorded_as': file, 'look_at': [v for k, v in DOUBT_LOOK.items() if k in facts],
                                      'what_the_phrase_means': 'you saw it on Railway yourself. It stops this run for good, and nothing takes that back. No step needs it',
                                      'any_other_answer': 'nothing is begun and nothing is ended. That is right whenever you are not sure, or the file is wrong'}, indent=1))
    answer = None
    try:
        with interruptible():
            answer = ask('Type exactly "%s" only if that is what you saw on Railway: ' % '" or "'.join(phrases))
    except Refused as e:
        said_no = str(e)
    else:
        said_no = 'nearly the phrase, but not exactly (mistyped): the run is not stopped' if nearly(answer, phrases) else 'another answer'
    if answer in phrases:
        halt(run, name, phrases[answer], 'TYPED_BY_THE_OPERATOR')
        raise Refused(phrases[answer])
    raise refused_with(DOUBT_CODE if found is None else DOUBT_IN_EXPORT, [{'facts': facts, 'recorded_as': file, 'answer': said_no, 'look_at': [v for k, v in DOUBT_LOOK.items() if k in facts], 'how': 'if '
                                     'the file was wrong: read it again on Railway and give the same command with the new file. If it is as the file says, or you are not sure: change nothing on Railway, '
                                     'leave the step as it is and contact the coordinator. Waiting costs nothing'}])

EXPORT_AND_NO_GUARD = ('baseline', 'new-resources', 'closed-configuration', 'secret-provision')  # before the commissioning; a fatal word in their export is a doubt too (export_first)

def read_doubt(run, file):
    """(the doubt, None), or (None, why not): could not be read is its own answer, never `not ours` (round 26; LAB-1, LAB-2)."""
    try:
        data = bounded_read(run.d / file, RECORD_LIMIT, 'RECORD')
    except Refused as e:
        return None, 'it could not be read' if str(e) == 'RECORD_UNREADABLE' and not no_file_there(run.d / file) else 'it is not as this run wrote it'
    if not data.strip():
        return None, 'it is empty'
    try:
        r = strict_json(data, 'RECORD')[1]
        ours = (set(r) - ({'the_step_was'} if r.get('kind') == 'HAND_DEPLOYMENT' else set()) == DOUBT_KEYS and r.get('the_step_was', 'begun') in ('begun', NOT_BEGUN_THEN) and mac_ok(run.key, r) and r['schema'] == DOUBT_SCHEMA and r['run_id'] == run.m['run_id'] and r['n'] == int(DOUBT_FILE.fullmatch(file).group(1))
                and r['kind'] in DOUBT_KINDS and (r['step'] in BY_NAME if r['kind'] == 'HAND_DEPLOYMENT' else BY_NAME[r['step']]['pre'] in GUARD_KINDS or r['kind'] == 'ASKED' and r['step'] in EXPORT_AND_NO_GUARD) and type(r['facts']) is list and set(r['facts']) <= set(DOUBT_PHRASES)
                and (bool(r['facts']) == (r['kind'] == 'ASKED') or r['kind'] == 'UNJUDGED')
                and all(canonical_instant(x) for x in (r['at'], r['guard_captured_at']) if x is not None))
    except (Refused, KeyError, TypeError, AttributeError, ValueError):
        ours = False
    return (r, None) if ours else (None, 'it is not as this run wrote it')

def own_doubts(run):
    """The doubts recorded in this run; a file under such a name that is none is named as that."""
    out = []
    for e in doubt_files(run.d):
        r, why = read_doubt(run, e)
        out.append({'file': e, 'not_proven': why} if r is None else {k: r[k] for k in ('n', 'at', 'step', 'kind', 'facts', 'why', 'guard_captured_at', 'file_sha256', 'the_file_says')})
    return out

def doubts_of_sitting1(m):
    """The doubts of the sitting 1 that an admission run is bound to (USURPER-3), or that they could not be read; [] for a sitting run."""
    if m['kind'] != 'admission':
        return []
    bound = m['sitting1']
    try:
        who = owners(Path(bound['run_dir']), keystore())  # round 27 (rt-usurper R26-USURPER-4): of its own directory only: another one there has no doubts, and that says nothing
        need(who.own == who.place == bound['run_id'], NOT_THE_RUNS_DIRECTORY)
        return own_doubts(types.SimpleNamespace(d=Path(bound['run_dir']), m=bound, key=keystore().get_key(bound['run_id'])))
    except (Refused, OSError) as e:
        return [{'not_read': 'UNREADABLE:' + credential_plan.shortened(safe_text(e), 100)}]

def guard_doubts(run):
    """Every doubt that is about this run, for `status`: its own, then those of its sitting 1, marked as that."""
    return [*own_doubts(run), *[{'in_sitting_1': x} for x in doubts_of_sitting1(run.m)]]

def held_by(run):
    """Round 28 (rt-usurper R27-USURPER-4): what an open finding of this run leaves to be done: None, or {step, code, how}; how is the ONE order of every screen while it is open. run: .d, .m, .key, .chain.
    HAND_DEPLOYMENT is open until the step it stands at is closed: nothing on Railway, the coordinator. When he has decided, the close of that step asks the question again; so no command refuses because of it.
    A guard that stated a fatal fact (asked, or not judged) is open until its step is begun, which takes a guard that was read after it: until then nothing is ordered but the look on Railway."""
    state, found = chain_state(run.chain), []
    for e in doubt_files(run.d):
        r, why = read_doubt(run, e)
        if why == 'it could not be read':
            return {'step': None, 'code': 'GUARD_DOUBT_NOT_READ:GIVE_THE_SAME_COMMAND_AGAIN', 'how': credential_plan.how_of('GUARD_DOUBT_NOT_READ')}
        if r is not None and (state.get(r['step']) != 'PASS' if r['kind'] == 'HAND_DEPLOYMENT' else r['facts'] and (state.get(r['step']) != 'PASS' if r['step'] in EXPORT_AND_NO_GUARD else r['step'] not in state)):
            found.append(r)
    by_hand = [r for r in found if r['kind'] == 'HAND_DEPLOYMENT']
    if by_hand:
        return {'step': by_hand[-1]['step'], 'code': DONE_BY_HAND, 'how': 'change nothing on Railway: no commit, no rollback, no deploy, no redeploy, also none that this step still orders. Call the coordinator: nobody could rule out that something was '
                'deployed by hand. Only when he says so: ' + ('close this step again' if by_hand[-1]['step'] in state else 'give the same begin again, with files that you read after this finding') + ', or do what he names'}
    if found:
        return {'step': found[-1]['step'], 'code': DOUBT_CODE, 'how': 'a guard file said what must not be (' + ', '.join(found[-1]['facts']) + '). Look on Railway whether it is so. If it is, or if you are not sure: change nothing on Railway and contact the '
                'coordinator. Only if you saw that the file was wrong: read the guard and the production export again, and give the same begin with the new files'}
    return None

DOUBTS_ON_SCREEN = 5

def show_doubts(run):
    """What every begin and every close shows of the doubts, whatever its step. Round 27 (rt-puppeteer PUP-4): BEFORE the step's own screen, one line each, the newest first, and how many more there are; whole they stand in
    `status`. So the step's orders and the question stay together, however many doubts there are."""
    for whose, doubts in (('doubts_of_this_run', own_doubts(run)), ('doubts_of_sitting_1', doubts_of_sitting1(run.m))):
        if doubts:
            show(json.dumps({whose: len(doubts), 'the_newest_first': min(len(doubts), DOUBTS_ON_SCREEN), 'not_shown_here': max(0, len(doubts) - DOUBTS_ON_SCREEN), 'whole': '`status` shows every one'}))
            for x in list(reversed(doubts))[:DOUBTS_ON_SCREEN]:
                show(json.dumps({k: x[k] for k in ('n', 'at', 'step', 'kind', 'facts', 'why') if k in x} or x))

def newer_than_doubts(run, name, ev, data, saved):
    """Round 28 (rt-usurper R27-USURPER-1, rt-revenant R27-REV-4): a doubt counts from the moment the RUNNER wrote it, and a guard counts only if it was read after that. No time that somebody typed into the doubted file is
    used (it was missing, ahead and too early, one round after the other). A second witness beside the typed time of the new guard: its file was not saved before the doubt's own file; the same disk stamped both, so
    a clock that is slow, or a wrong time zone, changes nothing there.
    A doubt whose moment is still ahead was written by a clock that was ahead, or this clock fell back. Then the runner writes a line once and refuses that one time (clock_was_ahead); from there on a guard counts only if it
    was read after the line and not in the CAPTURE_WINDOW before the doubt's own moment: that is where a guard that was read before the doubt lies if this clock fell back."""
    now, seen = dt.datetime.now(dt.timezone.utc), []
    for e in doubt_files(run.d):
        r, why = read_doubt(run, e)
        need(why != 'it could not be read', 'GUARD_DOUBT_NOT_READ:GIVE_THE_SAME_COMMAND_AGAIN')
        if r is not None and r['kind'] != 'HAND_DEPLOYMENT':
            since = canonical_instant(r['at'])
            seen.append(types.SimpleNamespace(n=r['n'], file=e, since=since, line=r['kind'] == 'CLOCK_WAS_AHEAD', ahead=instant(since) > now + CAPTURE_SKEW))
    last = max([x.n for x in seen if x.line and not x.ahead], default=0)
    ahead = [x for x in seen if x.ahead and x.n > last]
    if ahead:
        raise clock_was_ahead(run, name, ahead, sum([x.line for x in seen]), now, data)
    read = canonical_instant(ev['captured_at'])
    for x in seen:
        if x.ahead:
            if instant(read) > instant(x.since) - CAPTURE_WINDOW:
                raise refused_with('GUARD_OLDER_THAN_A_DOUBT:NOT_KNOWN_WHICH_CAME_FIRST', [{
                    'this_guard_read_at': ev['captured_at'], 'the_other_was_given_at': x.since, 'recorded_as': x.file, 'that_is_in': lasted(instant(x.since) - now), 'how': 'the clock of this Mac was changed since that other '
                    'file was given, so nobody can say which of the two was read first. Wait until the time in this line is over. Then read the guard and the production export again, and give the same begin with the new files'}])
        elif read <= x.since or saved < saved_at(run.d / x.file):
            raise refused_with('GUARD_OLDER_THAN_A_DOUBT:READ_THE_GUARD_AGAIN', [{
                'this_guard_read_at': ev['captured_at'], 'the_clock_was_ahead_and_a_guard_counts_only_after' if x.line else 'the_other_was_given_at': x.since, 'recorded_as': x.file,
                **({'this_one_is_older_by': lasted(instant(x.since) - instant(read)) + '. Is captured_at in UTC?'} if read <= x.since else {'this_file': 'was saved on this Mac before the other one was given, whatever time stands in it'})}])

def saved_at(path):
    """When the disk says that a file was written last (nanoseconds)."""
    try:
        return os.stat(path, follow_symlinks=False).st_mtime_ns
    except OSError:
        raise Refused('GUARD_DOUBT_NOT_READ:GIVE_THE_SAME_COMMAND_AGAIN') from None

def clock_was_ahead(run, name, ahead, lines, now, data):
    """Writes the line of a jump of the clock, and returns the refusal. Its time is never earlier than the run's last record: a clock that is behind that one refuses first (clock_goes_on), and nothing is written."""
    clock_goes_on(run, now)
    until = max([x.since for x in ahead])
    said = {'given_with_a_clock_that_was_ahead': [x.file for x in ahead[-DOUBT_ROWS:]], 'ahead_of_now_by': lasted(instant(until) - now)}
    try:
        need(lines < MOST_CLOCK_LINES, 'THE_CLOCK_JUMPED_TOO_OFTEN')
        file = write_doubt(run, name, {'kind': 'CLOCK_WAS_AHEAD', 'at': stamp(now), 'facts': [], 'why': 'the clock was ahead when an earlier file was given: from this time on a guard counts only if it was read after it',
                                       'guard_captured_at': None, 'the_file_says': [{'doubt': x.file, 'its_time': x.since} for x in ahead[-DOUBT_ROWS:]]}, data)
    except (OSError, Refused) as e:
        return refused_with('CLOCK_WAS_AHEAD:NOT_WRITTEN_DOWN:CONTACT_THE_COORDINATOR', [{**said, 'could_not_be_recorded': why_not_kept(e), 'no_guard_counts_as_newer_until': until, 'how': 'when that other file was given, the '
                            'clock of this Mac was ahead of the time it shows now, and the runner could not write that down. So reading again does not help before the time that stands here. Do not change the clock by hand, and '
                            'contact the coordinator'}])
    return refused_with('GUARD_OLDER_THAN_A_DOUBT:THE_CLOCK_WAS_AHEAD', [{**said, 'a_guard_counts_only_if_read_after': stamp(now), 'recorded_as': file, 'how': 'when that '
                        'other file was given, the clock of this Mac was ahead of the time it shows now. See that the clock is right now (set automatically); do not change it by hand. If it is not right, contact the '
                        'coordinator. If it is: read the guard and the production export again now, and give the same begin with the new files'}])

NOT_JUDGED = {'judged': 'nothing: no row of this file was looked at, and none of its text is shown or kept. So look on Railway yourself: ' + ' And: '.join(DOUBT_LOOK.values()) + ' If yes, contact the coordinator'}

ANY_DIGEST = re.compile(r'\b[0-9a-f]{16,64}\b')  # whole, or cut off with the file

def guard_in_form(data, kind):
    """The guard that these bytes hold. In this order: clean UTF-8, secret scan, form; a file that fails one of them is refused (GREMLIN-1, GREMLIN-3). Another file given by mistake is named as that,
    by content (names_guard_key; round 19, class C). Returns (the decoded file, the refusal or None)."""
    obj = None
    try:
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            text = None
        if text is None or '\x00' in text:
            raise refused_with('EVIDENCE_NOT_UTF8', [{**NOT_JUDGED, 'how': 'the file is not saved as plain UTF-8 text. Open it in the editor, save it again with the encoding UTF-8 (without a mark), and give the same begin again'}])
        if text.startswith('\ufeff'):
            raise refused_with('EVIDENCE_HAS_A_BYTE_ORDER_MARK:SAVE_IT_WITHOUT_ONE', [NOT_JUDGED])
        try:
            obj = strict_json(data, 'EVIDENCE')[1]
        except Refused as e:
            if secretish(ANY_DIGEST.sub('', json_unescaped(text))):  # a digest cannot be told from a key where the keys cannot be read; nothing of the file is shown or kept in either case
                raise refused_with('EVIDENCE_MAY_CONTAIN_SECRET', [NOT_JUDGED]) from None
            hidden = {'the_character': 'a character that nobody sees stands in it, often from a copy out of a web page or a chat: type the words by hand'} if str(e) == 'EVIDENCE_BAD_CHARACTER' else {}
            raise refused_with(str(e), [{**NOT_JUDGED, **hidden, 'how': 'this file cannot be read as it stands. Correct it (a comma, a quote, a line cut off, a key that stands there twice) and '
                                         'give the same begin again'}] + ([] if guard_key_named(text) else [
                                             {'which_file': 'it shows no key of the Compliance guard. The guard belongs behind --evidence: what you read of the deployments and variables of Compliance'}])) from None
        not_one_of_ours(obj)
        try:
            secret_scan(text, obj)
        except Refused as e:
            raise refused_with(str(e), [{**NOT_JUDGED, **rows_with_a_secret(obj)}]) from None
        need(names_guard_key(obj), NOT_A_GUARD)
        faults = guard_faults(obj, GUARD_KINDS[kind])
        if faults:
            other = next(k for k in GUARD_KINDS if k != kind)
            need(guard_faults(obj, GUARD_KINDS[other]), 'THIS_IS_THE_GUARD_OF_' + next(x['name'] for x in STEPS if x['pre'] == other) + ':NOTHING_BEGUN_GIVE_THE_GUARD_OF_THIS_STEP')
            raise refused_with(GUARD_MALFORMED, [{'answer_this_first': DID_IT_RUN_PAST}, *faults])
        evidence_identity(obj)  # what refuses there refuses here, before anything is asked
        return obj, None
    except Refused as e:
        return obj, e
    except Exception as e:  # noqa: BLE001
        return obj, Refused('EVIDENCE_MALFORMED:' + type(e).__name__)

def guard_first(run, name, evidence, kind):
    """At begin of a guarded step: the guard file, read ONCE (round 26, R25-S4), is judged before anything else: size, then guard_in_form, then the table (GUARD_TABLE). A fatal fact is recorded and
    asked back, and only a typed phrase halts (guard_doubt). A file or a row that nobody can judge is refused and leaves a record (unjudged); one that is not decided yet is only refused.
    Returns (the decoded guard, its identity): what was judged is what is recorded."""
    data = bounded_read(evidence, EVIDENCE_LIMIT, 'EVIDENCE')
    saved = saved_at(evidence)
    obj, wrong = guard_in_form(data, kind)
    if wrong is not None:
        raise wrong if str(wrong) in (NOT_A_GUARD, 'THIS_IS_A_FILE_OF_THE_RUNNER') else unjudged(run, name, wrong, obj, data) from None  # another file is no guard: nothing in it was said of Compliance
    if guard_facts(obj):
        guard_doubt(run, name, obj, data)
    try:
        guard_fatal_first(obj, GUARD_KINDS[kind])
    except Refused as e:
        raise unjudged(run, name, e, obj, data) if str(e) == GUARD_MALFORMED else e from None
    newer_than_doubts(run, name, obj, data, saved)
    return obj, evidence_identity(obj)

def rows_with_a_secret(obj):
    """Where in a guard the scan found it: the numbers of the rows, never a word of them."""
    bad = [n for n, x in enumerate(guard_rows(obj), 1) if any([secretish(s) for s in strings(x)])]
    return {'it_stands_in': 'row ' + ', '.join(map(str, bad[:DOUBT_ROWS])) + ' of compliance_deployments' if bad else 'the file, but in no row of compliance_deployments',
            'stopped_at_takes_only': list(GUARD_PLACES)}

def verify_pre(run, name, kind, ev, d, frozen, ev_sha):
    """verify_facts() of pre-evidence at begin (a guard was judged by guard_first already); an unexpected error is a plain refusal (nothing is begun)."""
    try:
        return verify_facts(kind, ev, d, frozen, step=name, ctx=run, evidence_sha=ev_sha)
    except Refused:
        raise
    except Exception as e:  # noqa: BLE001
        raise Refused('EVIDENCE_MALFORMED:' + type(e).__name__) from None

# R6-Q1 (A1): steps that may start at most once per Railway target, in any run: a one-way latch in the key store keyed
# by step + target project + environment ids (never a path or HOME), written before the UNKNOWN record (round 18; it was after it) and before the
# action. No continuation path exists: a second begin refuses ONE_TIME_STEP_ALREADY_STARTED.
ONE_TIME_STEPS = ('secret-provision', 'compliance-commission')

def onetime_id(run, name):
    t = run.m['target']
    return sha((name + ':' + t['project_id'] + ':' + t['environment_id']).encode())

def reservation_says(stopped, late):
    """Round 27 (rt-nemesis R26-NEM-4, rt-inquisitor R26-INQ-4): what a one-time step that a run holds without having begun it can still become. The ONE sentence of status, `stop` and every refusal."""
    if stopped is True or late:
        return ('it was reserved for this run and never started. This run ' + ('is stopped' if stopped is True else 'can no longer be completed') + ', so the step can never begin here, and no other run can begin it either. '
                'Change nothing and contact the coordinator (his page: docs/deploy/gate5-coordinator-page.md)')
    if stopped is not False:
        return 'it is reserved for this run and not begun. Whether this run is stopped is not known now: give `status` again before anything else'
    return 'a begin was cut off before its record. It is not begun, and only this run can begin it'

def reserved_by(run):
    """The one-time steps this run holds and has not begun; nothing where the key store does not answer (`status` says that)."""
    with contextlib.suppress(Refused):
        return [n for n in ONE_TIME_STEPS if n in KIND_STEPS[run.m['kind']] and run.status(n) is None and onetime_holder(run, n) == run.m['run_id']]
    return []

def can_begin_here(run, names, stopped, late):
    """Round 28 (rt-inquisitor INQ-4, rt-usurper USURPER-2): whether a one-time step that this run holds can still begin in it. False only where that is proven; where something gave no answer: NOT_KNOWN. The begin asks the same."""
    if stopped is True or late:
        return False
    try:
        for n in names if stopped is False else ():
            not_begun_elsewhere(run, n)
    except Refused as e:
        return False if str(e) == 'ONE_TIME_STEP_BEGUN_IN_ANOTHER_DIRECTORY' else NOT_KNOWN
    return True if stopped is False else NOT_KNOWN

NOT_KNOWN = 'NOT_KNOWN'

def still_reserved(run):
    """What `stop` says of a one-time step that this run holds and never began."""
    names = reserved_by(run)
    return {'reserved_for_this_run': {'steps': names, 'can_begin_here': False, 'what_it_means': reservation_says(True, None)}} if names else {}

ROOM_NEEDED = 100_000_000  # bytes free on the disk of the run directory before a step that starts once: its record, its claims, the state of the writer

def room_on_the_disk(run):
    """Round 28 (rt-siphon R27-SIPHON-1): with the last kilobytes the record still fits and the state file of the writer does not: the step would be spent for nothing."""
    if isinstance(run.d, Path):
        try:
            disk = os.statvfs(held(run.d))
        except OSError as e:
            raise Refused('RUN_STATE_UNREADABLE:' + type(e).__name__) from None
        free = disk.f_bavail * disk.f_frsize
        if free < ROOM_NEEDED:
            raise refused_with('TOO_LITTLE_ROOM_ON_THE_DISK', [{'free_megabytes': free // 1_000_000, 'needed_megabytes': ROOM_NEEDED // 1_000_000, 'how': 'Make room on this Mac, but touch nothing below ~/.codex/private. Then give the same command again'}])

def onetime_free(run, name):
    """Free, or held by this very run (its begin was killed between the latch and the record; nothing was started). Whether
    this run already began the step is step_ready's question (STEP_ALREADY_BEGUN_NO_RETRY)."""
    if name in ONE_TIME_STEPS:
        need_the_latch(name, onetime_holder(run, name) or run.m['run_id'], run.m['run_id'])
        room_on_the_disk(run)
        not_begun_elsewhere(run, name)

def every_directory(top):
    """Every directory below top, at any depth: (path, its entries, or None where it could not be read). Round 28 (rt-labyrinth LAB-3): below the runner's own two as well, and what a link points to, but nothing below
    that (a link can lead anywhere)."""
    todo = [(Path(top), False)]
    while todo:
        d, linked = todo.pop()
        try:
            names = sorted(os.listdir(d) if linked else names_in(d))
            for n in () if linked else names:
                if is_kind(d / n, stat.S_ISDIR):
                    todo.append((d / n, False))
                elif is_kind(d / n, stat.S_ISLNK) and is_kind(d / n, stat.S_ISDIR, follow=True):
                    todo.append((d / n, True))
        except FileNotFoundError:
            continue  # it went away meanwhile
        except OSError:
            names = None
        yield d, names

# Round 28: the files of a run, of the record of used evidence and of any copy of them, also under the names that Finder gives a copy ("rec-0013 2.json") and in other letters.
LIKE_OURS = re.compile(r'\.?(?:rec-([0-9]{4})|new-[0-9a-f]{8}|guard-doubt|writer-state|[0-9a-f]{64}).*', re.IGNORECASE | re.DOTALL)

def first_record_of(name):
    """The lowest number that the record of a step's begin can have: every step before it needs two records, its begin and its PASS."""
    return 2 * SITTING_STEPS.index(name) + 1

def trace_in(n, data, name):
    """What the file n with these bytes says of the one-time step: 'begun', 'damaged' (it could be a record of it, and nobody can read it) or None. Round 28 (rt-revenant REV-3, rt-labyrinth LAB-3): EVERY trace counts, not
    only the step's own record: a later step that was begun, evidence used for it, the state of the writer, the finding of its own close (one that does not say when it was asked counts as that). A file that is no copy of ours says nothing."""
    try:
        r = strict_json(data or b'', 'RECORD')[1]
    except (Refused, RecursionError):
        r = {}
    if n.lower().startswith('writer-state'):
        return 'begun' if name == 'secret-provision' else None  # whatever stands in it: only a writer that was given its GO makes it
    seq = LIKE_OURS.fullmatch(n).group(1)
    step = r.get('step')
    if step not in SITTING_STEPS:
        # Prepared bytes that were cut off came never to a record, and so never to GO. A record whose number is too low for the step is a record of an earlier one, whatever became of it (rt-inquisitor INQ-3).
        return 'damaged' if 'step' not in r and seq is not None and int(seq) >= first_record_of(name) else None
    if step != name:
        return 'begun' if SITTING_STEPS.index(step) > SITTING_STEPS.index(name) and r.get('status') != 'STOP' else None
    return 'begun' if 'WRITER_UNFINISHED' in str(r.get('facts')) + str(r.get('note')) or r.get('status') in ('UNKNOWN', 'PASS', 'FAIL') or r.get('kind') == 'HAND_DEPLOYMENT' and r.get('the_step_was') != NOT_BEGUN_THEN or set(r) == {'run_id', 'step', 'n', 'prev'} else None

def prepared_here(d):
    """The bytes that a cut-off begin prepared in this directory: a copy of the run that shows the same ones knows no more than the run itself (round 28, rt-usurper R27-USURPER-2)."""
    return {whole_file(d / n) for n in names_in(d) if PREPARED.fullmatch(n)}

def begun_there(d, names, name, target, mine=frozenset()):
    """(what the directory d says of the one-time step, the run it names): 'begun' (a trace of it, for this production or for one that nobody can name), 'unread', 'damaged', or
    None. A warning and no proof: the key of that run may be gone with the keychain, so no signature is asked for."""
    found, of_run = None, None
    for n in [n for n in names if LIKE_OURS.fullmatch(n)]:
        try:
            data = whole_file(d / n)
        except Refused:
            return 'unread', None
        what = None if PREPARED.fullmatch(n) and data in mine else trace_in(n, data, name)
        if what == 'begun':
            with contextlib.suppress(Refused, RecursionError):
                its = strict_json(data or b'', 'RECORD')[1].get('run_id')
                of_run = of_run if its is None else safe_text(its)[:8]
        found = 'begun' if 'begun' in (what, found) else what or found
    if found is not None:
        try:
            of = strict_json(whole_file(d / MANIFEST) or b'', 'MANIFEST')[1].get('target')
        except (Refused, RecursionError):
            of = None
        ids = ('project_id', 'environment_id')
        if type(of) is dict and all([type(of.get(k)) is str and freeze_plan.UUID.fullmatch(of[k]) for k in ids]) and any([of[k] != target[k] for k in ids]):
            return None, None  # the run of another production
    return found, of_run

NOT_READ_THERE = 'Look whether its disk is connected and whether this user may read it (Finder: Get Info, Sharing & Permissions; change nothing there), and give the same command again'

def not_begun_elsewhere(run, name):
    """Round 27 (rt-revenant R26-REV-2): before a one-time step takes its latch, every directory below the private root is asked too. With the keychain and the record of used evidence both older than a begin,
    only the files of that run still say that the step was given its GO. A copy of this run counts like any other run. It can never be complete: what production itself shows (shows_it_ran) is the first witness."""
    if not isinstance(run.d, Path):
        return  # a rehearsal: no directory is its own; the repoint asks this for the real run (repoint_readiness)
    root, mine, own_id = PRIVATE_ROOT.resolve(), prepared_here(run.d), safe_text(run.m['run_id'])[:8]
    for d, names in every_directory(root):
        if names is not None and same_file(d, run.d) or d in (root / REGISTRY_NAME, root / STOP_MARKERS):
            continue  # the record of used evidence that is in force has its own check (onetime_not_lost)
        what, of_run = ('unread', None) if names is None else begun_there(d, names, name, run.m['target'], mine)
        if what == 'begun':
            raise refused_with('ONE_TIME_STEP_BEGUN_IN_ANOTHER_DIRECTORY', [{'step': name, 'begun_by_run': of_run or 'not named there', 'its_directory': str(d), **({'that_is': 'a copy of the directory of this very run. It shows more than this run knows itself'} if of_run == own_id else {})},
                                                                               *ask_railway(name, 'a trace of it stands in this other directory')])
        if what is not None:
            raise refused_with('ONE_TIME_STEP_NOT_KNOWN_FROM_ANOTHER_DIRECTORY', [{'step': name, 'its_directory': str(d), 'how': (
                'this directory gave no answer, so nobody can say whether the step was begun there. ' + NOT_READ_THERE + '. If it stays so: contact the coordinator' if what == 'unread' else
                'a record in this directory is damaged, and by its number it can be the one of this step, so nobody can say whether the step was begun there. The coordinator decides. ' + NOTHING_BACK[0].upper() + NOTHING_BACK[1:])}])

LATCH_LOST = 'ONE_TIME_LATCH_LOST'

RECORD_GONE = 'ONE_TIME_STEP_WAS_BEGUN_ITS_RECORD_IS_GONE'

def onetime_not_lost(ks, target, claims, run=None):
    """Round 22: a step that starts once per project was begun, and the key store does not know it any more (it was put back from an older copy, or reset). The latch is
    taken BEFORE the evidence is claimed, and the claims are files on this disk: a claim of any run for such a step without a latch proves the loss.
    run: this run too: it holds the latch and claims for the step and has no record of it. Either every begin was cut off before its record (then the bytes each of them prepared
    are still here: they are removed only when the record is in place, before GO), or the record was there and is gone: then GO may have been given. Round 23 (N16, rt-revenant
    f4_go_twice): so each claim needs the bytes that made it, not any bytes; each try makes one of its own (Run._write).
    Asked at every load, at init and right before the latch is taken. No way is offered: only production can say what the step did."""
    of = types.SimpleNamespace(m={'target': target}, ks=ks)
    for name in ONE_TIME_STEPS:
        claimed = {i: mk['run_id'] for i, mk in claims.items() if mk['step'] == name}
        if claimed and onetime_holder(of, name) is None:
            raise refused_with(LATCH_LOST + ':' + name, ask_railway(name, 'the key store does not know it any more: the keychain is an older one, or it was reset'))
        if run is not None and run.status(name) is None and {i for i, r in claimed.items() if r == run.m['run_id']}.difference(*cut_off(run.d, run.key, run.m['run_id']).get(name, {}).values()):
            raise refused_with(RECORD_GONE + ':' + name, ask_railway(name, 'its record is not here any more: a file of this run was removed, or the run and the keychain are older ones'))

def ask_railway(name, how_so):
    return [{'first': 'look on Railway, before anything else: ' + ('did the credential writer run? Which names of the credential plan are set on the services, and since when?'
                                                                   if name == 'secret-provision' else 'did the one-shot of Compliance run? Is its store still empty?'),
             'what_it_means': name + ' was begun once, and ' + how_so + '. It must not start again',
             'how': NOTHING_BACK}]

def cut_off(d, key, run_id):
    """The one-time steps whose begin was cut off before its record was in place: {step: {the name of the bytes it prepared: the claims they account for, the evidence they
    name and their own sha256}}. Bytes that cannot be read refuse: without them nobody can say whether the step was begun."""
    out = {}
    for n in names_in(d):
        r = own_record(d, n, key, run_id) if PREPARED.fullmatch(n) else None
        if r is not None and r['step'] in ONE_TIME_STEPS and r['status'] == 'UNKNOWN':
            out.setdefault(r['step'], {})[n] = {*record_identities(r), sha(canonical(r))}
    return out

def onetime_holder(run, name):
    """The run id the latch holds, or None."""
    return run.ks.get_onetime(onetime_id(run, name))

def latch_onetime(run, name, tell=lambda: None, look=None):
    """Create the latch if it is free, then READ IT BACK (round 21, rt-splitsecond J30: between a look and the create another run can
    take it): the run id it holds now. create_onetime never replaces an item, so whoever reads its own id holds it for good. tell: called right before it is written; look: after every read, before tell (a begin: last_look)."""
    free = onetime_holder(run, name) is None
    if look is not None:
        look()
    elif free:
        writer_lives()
    if free:
        tell()
        run.ks.create_onetime(onetime_id(run, name), run.m['run_id'])
    return onetime_holder(run, name)

def take_onetime(run, name):
    """Round 18: the latch is taken BEFORE the UNKNOWN record (it was after it), so that no kill leaves a begun one-time step
    that another run cannot see. A failure to write it is a plain refusal: nothing is begun, and if the write did land it
    holds this run's id, so this run can begin again. Another run's value refuses. Never released, never cleared: a run
    that stops between the latch and the record keeps every other run out."""
    if name in ONE_TIME_STEPS:
        # Round 27 (rt-nemesis R26-NEM-1, rt-splitsecond R26-SPLIT-2): minutes can lie between the begin and here (the writer's hidden entries). What can have changed is asked again before anything is taken that is never given back.
        room_on_the_disk(run)
        # Round 28 (rt-splitsecond R27-SPLIT-1, -2): what takes long first (the registry, the search); the stop, the clock and a waiting signal last (last_look, in latch_onetime).
        onetime_not_lost(run.ks, run.m['target'], registry_guard(lambda: evidence_claims(run.ks), run.ks, run.m['target'], run), run)
        again = name + ' (a step that starts once per production) for this run in the key store: begin it again in THIS run, for no other run can'
        not_begun_elsewhere(run, name)
        holder = latch_onetime(run, name, lambda: run.wrote.append('it may have reserved ' + again), lambda: last_look(run, name))
        need_the_latch(name, holder, run.m['run_id'])
        run.wrote[:], run.reserved = ['it reserved ' + again], name
        need(take_pending() is None, 'INTERRUPTED_NOTHING_BEGUN')  # a Ctrl-C while the keychain asked for its password: reserved, and still free to begin here

def last_look(run, name):
    """Round 28 (rt-splitsecond R27-SPLIT-1 to -3, rt-nemesis): the ONE last look of every begin, directly before the first thing it writes: for a one-time step its latch, for any other its record. In this order: a
    stop that only the key store holds, a stop file, the clock, whether the writer still waits, a waiting signal. It prints nothing. Refused: nothing is taken and nothing begun."""
    look_patiently(run.ask_the_latch)
    stop_seen(run, name, 'STOP_SEEN_AT_RECORD')
    step_in_time(run, name, dt.datetime.now(dt.timezone.utc))
    writer_lives()  # round 23 (N17): after the reads, so that a password the keychain asks for is given by then
    need(take_pending() is None, 'INTERRUPTED_NOTHING_BEGUN')

def need_the_latch(name, holder, run_id):
    """Round 26 (rt-inquisitor INQ-2): the refusal names the run that holds the step: it may have been cut off right before its begin, and then the step is begun there and nowhere else."""
    if holder in (None, run_id):
        need(holder is not None, 'KEYSTORE_READ_FAILED')
        return
    own, at_home, copies, unknown = directories_of(holder)
    how, says = 'look on Railway what the step did, change nothing and call the coordinator', None
    if own is not None:
        with contextlib.suppress(Refused, OSError):
            says = status(own)
    held = (says or {}).get('reserved_for_this_run') or {}
    if name in held.get('steps', ()):  # round 27 (rt-nemesis R26-NEM-4): what that run says of itself, not what it may have been
        how = 'its own `status` says: ' + held['what_it_means'] + ('. So begin it there, with the directory above' if held['can_begin_here'] is True else '')
    raise refused_with('ONE_TIME_STEP_ALREADY_STARTED', [{'step': name, 'held_by_run': holder[:8], 'its_directory': str(own) if own is not None else 'not found: none below ' + str(PRIVATE_ROOT.resolve()) + ' is proven to be its own',
                                                          **({} if at_home else {'that_is': 'its own directory, but not at its own place: it was renamed or moved. It is no copy'}),
                                                          **({'copies_of_it': copies} if copies else {}), **({'nobody_can_say_what_these_are': unknown} if unknown else {}), 'how': how}])

def directories_of(run_id):
    """Every directory below the private root that names this run: (its own one, or None; whether that stands at its own place; the copies; those of which nobody could say). Round 27 (rt-labyrinth R26-LAB-3, rt-inquisitor
    R26-INQ-8, rt-usurper R26-USURPER-3): its own is the one the key store and the inode say (owners); a copy has the same manifest, and nothing can be begun or learned there. Round 28 (rt-labyrinth R27-LAB-2): the
    original stays the original where it was renamed or moved to, and without an answer of the key store nothing is called a copy."""
    own, at_home, copies, unknown = None, True, [], []
    for d, names in every_directory(PRIVATE_ROOT.resolve()):
        if MANIFEST in (names or ()):
            m, who = {}, None
            with contextlib.suppress(Refused, OSError):
                m = _load_manifest(d)[0] or {}
                who = owners(d, keystore()) if m.get('run_id') == run_id else None
            if m.get('run_id') == run_id:
                if who is not None and who.own == run_id:
                    own, at_home = d, path_key(m['run_dir']) == dir_id(d)
                else:
                    (copies if who is not None and who.copy_of == run_id else unknown).append(str(d))
    return own, at_home, copies, unknown

def repair_onetime(run, best_effort=False):
    """Round 18 (rt-blackout latch_gap): at every load, under the run lock, before anything else: a one-time step of THIS run
    that has an UNKNOWN record but no latch (the key-store item was lost) gets its latch now, with this run's id. A latch
    held by another run refuses. A latch is never released or cleared. best_effort: `stop` must always work."""
    for name in ONE_TIME_STEPS:
        if run.status(name) not in ('UNKNOWN', 'PASS'):
            continue  # never begun, or FAIL (closed by a halt that let nothing start)
        try:
            back, before = 'it wrote the mark in the key store anew that ' + name + ' was begun by this run', len(run.wrote)
            need(latch_onetime(run, name, lambda back=back: run.wrote.append(back)) == run.m['run_id'], 'ONE_TIME_LATCH_HELD_BY_ANOTHER_RUN:' + name)
            if len(run.wrote) > before:  # round 28 (rt-usurper R27-USURPER-6): never in silence: `status` said that it was lost
                with contextlib.suppress(Refused):
                    show(json.dumps({'the_key_store_had_lost': name, 'what_was_done': 'the record of this run proves that it was begun here, so this command wrote the mark again',
                                     'how': 'the keychain may be an older one, or something in it was deleted. Tell the coordinator before the next step is begun'}))
        except (Refused, OSError):
            if not best_effort:
                raise

def stop(d):
    """The `stop` command: whether the stop is complete ('STOPPED'), or holds and another command has something left to do ('STOPPING'); a refusal: this command
    stopped nothing. Round 22 (L4, L8, L13): the operator's word is the proof, so nothing that is locked, missing, damaged or silent keeps it from being written down."""
    with contextlib.suppress(OSError, ValueError):  # `stop` works without a terminal to say it to
        print('stop: reading the key store; macOS may ask for the keychain password. All key-store calls together end within %d '
              'seconds.' % STOP_DEADLINE_SECONDS, file=sys.stderr, flush=True)
    with key_store_deadline(STOP_DEADLINE_SECONDS):
        try:
            return _stop(d)
        except Interrupted:
            raise left_the_question(d, None, 'INTERRUPTED_NOTHING_STOPPED') from None  # round 24: here too; after the typed answer the signals wait
        except Refused as e:
            if str(e).split(':')[0] not in ('RUN_LOCKED', 'RUN_DIR_UNREADABLE', 'STOP_FILE_UNREADABLE'):
                raise
            try:
                with signals_trapped(), opened(d):
                    return stop_without_the_records(d, str(e))  # the run directory is another command's, away, or cannot be opened
            except Interrupted:
                raise left_the_question(d, None, 'INTERRUPTED_NOTHING_STOPPED') from None  # before its question

def left_the_question(d, who, code):
    """Round 25 (rt-splitsecond R24-S1): the refusal of a `stop` that was left at its question, or before it: this command stopped nothing, but another `stop` or a STOP file may have. That is
    looked at once more, and said, so that nobody believes that his first stop did not work. That a run is being stopped is said only of runs that are proven (who: what owners() answered);
    before that (None) only what lies at this path, and nothing is written."""
    if who is None or not who.runs:
        lies = [n for n, there in (('STOP_FILE', _there(Path(d) / STOP_FILE)), ('MARKER_OF_THIS_PATH', _there(PRIVATE_ROOT.resolve() / STOP_MARKERS / dir_id(d)))) if there]
        return refused_with(code, [{'lies_at_this_path': lies, 'how': credential_plan.how_of(code), 'what_it_means':
                                    'it was not found out whose it is, so nothing about any run is known from it. `status` says how the run itself stands'}]) if lies else Refused(code)
    try:
        latched = latches(d, who, keystore(), None)  # round 26 (rt-splitsecond R25-S3): the key store may be the only one that took it
        sighting = stop_sighted(d, 'STOP_SEEN', who=who, found=('KEY_STORE',) if 'SET' in latched.values() else ())
        need(sighting is not None or set(latched.values()) == {'NOT_SET'}, 'KEYSTORE_READ_FAILED')
    except Refused:
        return refused_with(code, [{'how': credential_plan.how_of(code), 'an_earlier_stop': 'whether one holds could not be read now: `status` says it'}])
    if sighting is None:
        return Refused(code)
    lines, everyone = whose_stop(who, sighting, latched)
    if not everyone:  # it holds one of two runs, or one of them could not be asked: said by name
        return refused_with(code, [{**lines, 'how': credential_plan.how_of(code)}])
    held = sorted({x for layers in (sighting.layers, *sighting.held.values()) for x in layers})
    return refused_with('THE_EARLIER_STOP_HOLDS:' + code.split('_')[0], [{'stop_held_by': held, 'how': credential_plan.how_of('THE_EARLIER_STOP_HOLDS')}])

def _stop(d):
    """R4-Q2: `stop` with the run directory. Under the lock, once the key store works again: anchor a record that is
    past the head (STOP_NOT_ANCHORED), then make sure a chained STOP record exists and every begun step is FAIL.
    Also usable to chain a plain STOP file. Typed confirmation `STOP <head>`. Round 8 (rt-blackout
    partial-write-left:2328): it also completes a halt that wrote its STOP record but not the FAIL of an open step
    (an anchored FAIL intent without its record, or no FAIL at all), and then removes crash-leftover temporary files
    of the runner's own name pattern (STRAY_TMP), so the run reads stopped with a committed chain. Round 22 (K10, K33): it asks for no plan, and a run whose files or
    key-store items are damaged or gone can be stopped too (stop_without_the_records)."""
    with Command(d, 'stop') as seen:
        with key_store_deadline(HALT_DEADLINE_SECONDS):  # the halt below keeps its own half
            try:
                run, _, _, _ = open_run(d, None, stopping=True)
            except Refused as e:
                if str(e) == 'RUN_NOT_INITIALISED':  # round 26 (rt-gremlin GREMLIN-4): a mistyped name, and the directory made for it
                    raise refused_with(str(e), [{'runs_beside_it': runs_below(d.parent), 'how': 'there is no run in this directory. Look at the name letter by letter, and give `stop` with the directory of the run you mean'}]) from None
                if str(e).split(':')[0] == 'INIT_HALF_DONE_USE_A_NEW_RUN_DIRECTORY':
                    raise
                return stop_without_the_records(d, str(e))
            except OSError as e:  # round 25 (BLACKOUT-5): a disk that gives no answer is no reason not to ask either
                return stop_without_the_records(d, 'RUN_STATE_UNREADABLE:' + type(e).__name__)
            seen.append(run)
            claims, anchored = stop_claims(run)
            revoke = revoke_due(run, claims, anchored)  # round 9
        unanchored = run.chain.tail == UNANCHORED_RECORD
        run.sighted('STOP_COMMAND')
        # Round 7: an uncommitted tail (intent without record) can always be stopped. Round 8:
        # also with a STOP record already chained (the FAIL that should follow it is missing).
        uncommitted = run.chain.tail == INTENT_WITHOUT_RECORD
        open_steps = [n for n, st in chain_state(run.chain).items() if st == 'UNKNOWN']
        # Round 22: a run that is not stopped yet is stopped by it. Round 23 (N4, rt-inquisitor p51, rt-splitsecond race_stop_again): when every layer of a stop is there
        # already, by whichever command, that is the answer (0), not a refusal: nothing is typed and nothing written.
        if not (unanchored or uncommitted or open_steps or revoke or not run.latched or not run.chain.stop_recorded):
            run.later.append(({'run': 'STOPPED', 'anchored': True, 'nothing_left_to_write': 'the STOP record, the FAIL of every begun step and the latch in the key store are there', **still_reserved(run), **gone_back(run.chain, run.m['kind'])}, None))
            return 'STOPPED'
        with interruptible():
            confirm('STOP ' + run.head_code())
        run.accepted = True
        run.sighted('STOP_COMMAND', decided='STOP_COMMAND')  # round 18: typed and accepted: durable before anything else
        if unanchored:
            last = run.chain[-1]
            with key_store_deadline(HALT_DEADLINE_SECONDS):
                run._anchor(len(run.chain), run.chain.head_sha, last['status'])
            run.chain.tail = COMMITTED
        name = stop_step(run, None, revoke)
        halt(run, name, 'STOP_COMMAND', revoke_steps=revoke)
        written = 'COMPLETE'
        try:
            repair_claims(run, claims)  # round 9: best effort; the evidence of every committed record marked used
        except (Refused, OSError) as e:
            written = 'NOT_WRITTEN:' + credential_plan.shortened(safe_text(str(e) if isinstance(e, Refused) else type(e).__name__), 80)
        with contextlib.suppress(Refused, OSError):
            clear_leftovers(run)
        fsync_dir(d)
        run.later.append(({'run': 'STOPPED', 'anchored': True, 'step': name, 'revoked': sorted(revoke),
                           'evidence_claims': written, **still_reserved(run), **gone_back(run.chain, run.m['kind'])}, None))
    return 'STOPPED'

def stop_without_the_records(d, code):
    """Round 21/22 (J6, K10, L4, L8, L13): no record can be written now: the run's files or key-store items are gone, damaged or cannot be read, another directory stands at
    its path or none, or another command holds it. A person can stop the run all the same: the markers, the key-store latch and, in the run's own directory, the
    STOP file. Round 23 (N12): the runs are the owners (owners); the question names each of them. If none is proven (the key store does not
    answer, or was reset), the stop is of this PATH: its marker and the STOP file; no id a file claims is marked. While a run could not be asked, this is not the end of it (exit 3).
    Before the phrase: only what is the matter and what the phrase does. That a stop holds, and by what, is said when it is written."""
    ks = keystore()
    who = owners(d, ks)
    need(who.runs or who.error is not None or _there(d / MANIFEST) is True, code)  # nothing says that a run was ever here
    if not who.runs and who.copy_of is not None and not who.unproven:  # N28: nothing to stop here, and nothing is written
        raise refused_with('THIS_IS_A_COPY_OF_A_RUN_DIRECTORY:NO_RUN_WAS_STOPPED', [{'a_copy': A_COPY % who.copy_of[:8], 'its_own_directory': load_manifest(d)[0]['run_dir']}])
    locked = code.split(':')[0] == 'RUN_LOCKED'
    silent = no_answer(code) and not code.endswith(':FileNotFoundError')  # round 23 (N11, rt-siphon stop_slow), round 26 (rt-blackout BLACKOUT-3): the key store or the disk: the records can still be written, by another `stop`
    ids = [x[:8] for x in who.runs]
    named = {'run_id': who.runs[0]} if len(ids) == 1 else {'run_directory': str(d)} if not ids else {
        'the_runs_it_stops': {who.own[:8]: 'the run whose directory this is', who.place[:8]: 'the run whose place this is: its own directory is elsewhere'}}
    show(json.dumps({'why_no_record_can_be_written': code, **named, 'what_it_means':
                     'another command is running in this run directory. Type the phrase to put your STOP beside it: that command then ends the run before its next record, before it lets the writer start, and before it says that '
                     'something may be done. While the credential writer runs: within a second if the disk takes your stop; if the disk is full, only Ctrl-C in its own terminal ends it' if locked else
                     'the phrase stops BOTH of these runs. If only one of them is to stop: do not answer, and contact the coordinator' if len(ids) == 2 else
                     'the key store or the disk gave no answer in time, or refused. That says nothing about the run. Type the phrase to stop it now, without its records' if silent else
                     'this run cannot go on as it is. If this is not the Mac and the user it was begun with: go to those. Otherwise stop it '
                     'here and contact the coordinator'}))
    try:
        with interruptible():
            confirm('STOP ' + (' '.join(ids) or dir_id(d)[:8]))
    except Interrupted:
        raise left_the_question(d, who, 'INTERRUPTED_NOTHING_STOPPED') from None  # after the question the signals wait
    except Refused as e:
        raise left_the_question(d, who, str(e)) from None
    sighted = stop_sighted(d, 'STOP_COMMAND', decided='STOP_COMMAND', who=who)
    held_by = latches(d, who, ks, sighted)
    # The file goes into the run's own directory at its place, and with one whose run could not be asked: not into a copy, nor into what is proven to stand at a run's place for a while.
    filed = holds(d) and (who.own == who.place or who.place is None or bool(who.unproven)) and (write_stop(d, 'stop', 'STOP_COMMAND:' + code) or 'STOP_FILE' in sighted.layers)
    latched = 'SET' in held_by.values()
    need(sighted.durable or latched or filed, 'STOP_NOT_WRITTEN' + undurable(sighted))
    lines, everyone = whose_stop(who, sighted, held_by)
    done = everyone and not locked and not silent
    said_it(json.dumps({'run': 'STOPPED' if done else 'STOPPING' if who.runs else 'NO_RUN_IS_PROVEN_TO_BE_STOPPED', 'anchored': False, 'why': code,
                     'held_by': (['MARKER' if who.runs else 'MARKER_OF_THIS_PATH'] if sighted.durable else []) + (['KEY_STORE'] if latched else []) + (['STOP_FILE'] if filed else []),
                     **(lines if away(who) or not who.runs or not everyone else {}),
                     **({'next': 'when the other command has ended: give `stop` again, it writes the records', **({} if sighted.durable or filed else {'the_disk_did_not_take_it':
                         'the disk is full or refuses, so only the key store holds this stop. The credential writer does not see that while it runs: if it is running just now, press Ctrl-C in its terminal. Every other command sees it before its next record. Make room on this Mac'})} if locked else
                        {'next': 'the records are not written yet: unlock the keychain, look whether the disk is connected and has room, and give `stop` again until it answers 0: it writes them (STOP, and FAIL for a begun step). If it has not answered 0 after three tries, do not repeat it: the stop holds all the same. Contact the coordinator'} if silent else
                        {'next': 'the stop holds without its records: they cannot be written while files of the run, or its items in the keychain, are missing or not what the runner wrote. Giving `stop` again changes nothing until '
                                 'then. Contact the coordinator'} if done else {})}))
    return 'STOPPING'  # round 26: 0 only when the stop and its records stand

def stop_claims(run):
    """Round 19: the ONE registry load of `stop` (registry_claims), or (None, 0) when the registry cannot be read."""
    try:
        return registry_claims(run.ks)
    except (Refused, OSError, ValueError):
        return None, 0

def revoke_due(run, claims, anchored):
    """Round 9 (rt-blackout partial-write-left:2450): steps whose latest record is a PASS that a halt revoked, or
    should have revoked, without its FAIL landing: (a) the step a chained STOP record names in facts.revoke; (b) a
    PASS whose evidence is not claimed in the cross-run registry by this run and step, with the marker covered by the
    registry's key-store anchor (registry_claims; an evidence claim right after
    the commit failed, and so did the halt; a crash between commit and claim gives the same picture, and `stop`
    then revokes that PASS too: the run is being stopped). If the registry cannot be read, (b) is applied to the
    chain's last PASS-with-evidence only when it is the last record before any STOP/FAIL (an earlier PASS was
    re-claimed by every later command's open_run)."""
    state = chain_state(run.chain)
    due = set()
    for r in run.chain:
        if r['status'] == 'STOP' and type(r['facts']) is dict and type(r['facts'].get('revoke')) is list:
            due.update(n for n in r['facts']['revoke'] if type(n) is str)
    live = [r for r in run.chain if r['status'] in ('UNKNOWN', 'PASS')]
    for r in run.chain:
        if r['status'] != 'PASS' or r['evidence_sha256'] is None or state.get(r['step']) != 'PASS':
            continue
        for identity in record_identities(r):
            mk = claims.get(identity) if claims is not None else None
            if claims is None:
                if live[-1] is r:
                    due.add(r['step'])
            elif mk is None or mk['n'] > anchored or mk['run_id'] != run.m['run_id'] or mk['step'] != r['step']:
                due.add(r['step'])
    return {n for n in due if state.get(n) == 'PASS'}

def railway_version():
    """What `railway --version` prints in this terminal, or None. No value, no project and no network of ours is given to it."""
    try:
        return run_tool(['railway', '--version'], SILENT_COMMAND_LINE, env={k: v for k, v in os.environ.items() if k in ('PATH', 'HOME', 'USER', 'LANG', 'LC_ALL')})[1].decode('utf-8')
    except (Refused, UnicodeDecodeError):
        return None

SILENT_COMMAND_LINE = 'RAILWAY_COMMAND_LINE_DOES_NOT_ANSWER'
NEEDS_THE_COMMAND_LINE = ('production-branch-repoint', 'closed-configuration')  # the last begin before something that cannot be undone, and the step whose close needs the readback after its commit; the writer looks itself

def the_command_line_fits():
    """Round 28 (rt-puppeteer R27-PUP-1): another version was refused only after the commit of closed-configuration, with `the same command again` for ever. So `init` of a sitting asks first of all, before anything is written."""
    no = credential_plan.railway_cli(railway_version())
    if no is not None:
        raise refused_with(no[0], [no[1]])

def init(d, plan_path, sitting1=None):
    """Round 10: an admission run (admission plan) is created only here, with --sitting1 <completed sitting-1 run
    dir>; a sitting run refuses --sitting1."""
    with Command(d, 'init') as seen:
        run, frozen, plan_sha, code = open_run(d, plan_path, create=True)
        need(run is None, 'RUN_ALREADY_INITIALISED')
        plan_pinned(frozen)  # round 8
        kind = frozen['kind']
        need(kind == 'admission' or sitting1 is None, 'SITTING1_ONLY_FOR_ADMISSION_RUN')
        need(kind == 'sitting' or sitting1 is not None, 'ADMISSION_RUN_INIT_REQUIRED')
        if kind == 'sitting':
            the_command_line_fits()
        binding = None
        if kind == 'admission':
            own = False
            with contextlib.suppress(Refused, OSError):  # one that is not there, or cannot be read, is refused by name below
                own = dir_id(run_dir(sitting1)) == dir_id(d)
            need(not own, 'SITTING1_IS_THIS_RUN')  # before its lock, which this very command holds
            given = sitting1_for_plan(sitting1, plan_target(frozen))
            binding = given['binding']
            planned = frozen['sitting1']
            if given != planned and type(planned) is dict and type(planned.get('binding')) is dict and given == {**planned, 'binding': {**planned['binding'], 'run_dir': binding['run_dir']}}:  # round 26 (rt-labyrinth LAB-4)
                raise refused_with('SITTING1_NOT_THE_PLANS', [{'you_gave': credential_plan.outside(binding['run_dir']), 'the_plan_says': credential_plan.outside(str(planned['binding'].get('run_dir'))), 'how':
                                   'this is the same directory, written in another way (capital letters, for example). Give --sitting1 letter for letter as the plan says, and the same command again'}])
            need(given == planned, 'SITTING1_NOT_THE_PLANS')  # round 19: the run and end state the plan was frozen from
        m, m_sha = create_manifest(d, plan_sha, frozen, code, binding)
        run = Run(d, m, m_sha, [])
        seen.append(run)
        copy = keep_plan(d, plan_path, plan_sha)
        run.later.append(({'run': 'INITIALISED', 'kind': kind, 'steps': list(KIND_STEPS[kind]), 'plan_copy': copy, **not_confirmed(d)}, None))
    return m['run_id']

def not_confirmed(d):
    """Round 30 (rt-blackout R27-BLACKOUT-2): {} once the disk has confirmed the names in the run directory; else what `INITIALISED` must not hide."""
    try:
        fsync_dir(d)
    except OSError as e:
        return {'the_disk_did_not_confirm_it': type(e).__name__, 'how': 'the run is there, but if this Mac loses power now, it can be gone. Nothing is begun in it. Look at the disk, then give `status`: if it shows this run, go on. If it '
                                                                        'does not, make a new, empty directory and give init with that one'}
    return {}

def keep_plan(d, path, plan_sha):
    """A copy of the plan file in the run directory, or why there is none: it is a help for the day the file is gone, never a reason to refuse."""
    try:
        data = bounded_read(path, PLAN_LIMIT, 'PLAN')
        need(sha(data) == plan_sha, 'PLAN_CHANGED')
        tmp = _tmp_with(d, data, '.new-')
        try:
            link(tmp, d / PLAN_COPY)
        finally:
            _drop(tmp)
        fsync_dir(d)
        return str(d / PLAN_COPY)
    except (Refused, OSError) as e:
        with contextlib.suppress(Refused, OSError):  # round 30 (rt-blackout R27-BLACKOUT-3): only the disk's last word is missing (not_confirmed says that)
            if sha(bounded_read(d / PLAN_COPY, PLAN_LIMIT, 'PLAN')) == plan_sha:
                return str(d / PLAN_COPY)
        return 'NOT_WRITTEN:' + (str(e) if isinstance(e, Refused) else type(e).__name__) + ':KEEP_A_COPY_OF_THE_PLAN_YOURSELF'

def registry_is_sound(ks):
    """Round 22 (K18): before a new run writes anything, that the registry of used evidence can serve it. A key store that was reset lost more than the
    registry's anchor: the latches of the one-time steps (R6-Q1) were in it too, and the old registry is their last trace. So no way is offered
    (round 27: also not when no claim of such a step is seen in it)."""
    try:
        return registry_check(ks, create=False)
    except Refused as e:
        code = str(e)
        if code not in REGISTRY_DAMAGE:
            raise
    raise refused_with(code + ':NOTHING_WAS_WRITTEN', registry_line())

def begin(d, name, frozen_path, binding=None, evidence=None, export=None):
    try:
        with Command(d, name) as seen:
            try:
                return _begin(d, name, frozen_path, binding, evidence, seen, export)
            except Interrupted:
                raise Refused('INTERRUPTED_NOTHING_BEGUN') from None
    except Refused as e:
        raise while_staged(name, e)

# Round 29 (rt-inquisitor R28-INQ-1): the begin of compliance-commission is asked while the one-shot is staged, and Railway's Deploy commits everything that is staged. An order to deploy
# in a refusal there would start the one-shot before its begin is recorded, and it runs once. So every refusal of that begin says this line first, and orders no Deploy before the discard.
ONE_SHOT_IS_STAGED = ('the one-shot may be staged on Compliance now: the button Deploy would start it, and it can run only once. Press no Deploy and no Redeploy while it is staged. If a line '
                      'below asks for one: discard the staged changes first, look that nothing is staged any more, then do what the line says, look at Compliance and the Ledger again, stage LEDGER_SERVICE_URL and '
                      'the start command again, make both files new and give this command again')
# Round 30: at secret-commit it is the other way round: what the writer staged must not be discarded, for he writes only once.
NAMES_ARE_STAGED = ('the names that the writer set may be staged now: the button Deploy would bring them to life before this step is begun. Press no Deploy, and discard nothing: the writer runs only once. If a line below '
                    'asks for a deployment: press Redeploy on the row of the newest deployment of that service. That leaves out what is only staged. Nobody has tried it yet: look afterwards that the staged changes are still '
                    'there. If they are not, contact the coordinator')
WHILE_STAGED = {'compliance-commission': (ONE_SHOT_IS_STAGED, 'only after you discarded the staged changes, as the first line says: '), 'secret-commit': (NAMES_ARE_STAGED, 'by Redeploy on its row, as the first line says: ')}

def while_staged(name, error):
    """The refusal of a begin as it is said while the one-shot is staged."""
    text = str(error)
    if name not in WHILE_STAGED or text.startswith(('STEP_ALREADY_BEGUN_NO_RETRY', *LANDED.values())):  # begun (round 30, rt-inquisitor R29-INQ-3): then `status` says what to do
        return error
    first, before = WHILE_STAGED[name]
    lines = credential_plan.with_how(text, list(getattr(error, 'more', ())))
    said = [{k: before + v if type(v) is str and 'deploy' in v.casefold() and k in ORDERS else v for k, v in x.items()} for x in lines]
    error.more = [{'before_anything_else': first}, *said]
    return error

def step_ready(run, frozen, kind, name, now):
    """Every check begin makes on the order, the plan, the decisions and the clock, before any evidence (round 18: ONE
    function, used by begin and by the rehearsal). run is None for the first step."""
    chain = run.chain if run is not None else Chain([], ZERO, False, COMMITTED)
    state = chain_state(chain)
    need(name not in state, 'STEP_ALREADY_BEGUN_NO_RETRY')
    need(all(state.get(n) == 'PASS' for n in step_needs(kind, name)), 'PREVIOUS_STEP_NOT_PASS')
    if name in PINNED_PLAN_STEPS:
        plan_pinned(frozen)  # round 8: before the first production write
    if name == 'decisions' and kind == 'admission':
        # Round 10: before anything is begun, no decision may still block admission (checked again at the PASS).
        blocking = open_blockers('admission')
        need(not blocking, 'ADMISSION_BLOCKED_BY_DECISIONS:' + ','.join(blocking))
    step_in_time(run, name, now)

def what_now(run, kind, stopped, now=None):
    """Round 27 (rt-nemesis R26-NEM-1, 3, 4): the ONE answer to what may be done next in a run, for every step of both kinds: opened (the step that is begun, or None), step (that one, or the next), and late (None, or
    why nothing more may be done: the lines `status` shows). What a refusal of begin or close says about time comes from the same rules (in_time, lost_by_time, the age of the baseline)."""
    now, state = now or dt.datetime.now(dt.timezone.utc), chain_state(run.chain)
    opened = next((n for n, st in state.items() if st == 'UNKNOWN'), None)
    at, late = opened or next((n for n in KIND_STEPS[kind] if state.get(n) != 'PASS'), None), None
    if stopped is False and at is not None:
        code = too_late(run, at)
        if code is not None:
            late = {'step': at, 'code': code, 'how': credential_plan.how_of(code) or LATE_HOW}
        elif old_baseline(run, at, now):
            late = {'step': at, 'code': BASELINE_TOO_OLD, 'how': credential_plan.how_of(BASELINE_TOO_OLD)}
        else:
            code = lost_by_time(run, now)
            if code is not None:
                late = {'step': at, 'code': code, **lost_line(code), 'how': 'begin nothing more. ' + LATE_HOW[0].upper() + LATE_HOW[1:]}
    return types.SimpleNamespace(opened=opened, step=at, late=late)

# Round 28 (rt-nemesis R27-NEM-1, -2, -4): the ONE table of the rules of time: kind of run -> rule -> the steps it holds for. A rule that is not in the row of a kind does not hold there.
CLOCK_RULES = {
    'sitting': {'baseline for the repoint': SITTING_STEPS[:SITTING_STEPS.index('production-branch-repoint') + 1], 'six hours': ('closed-configuration',), 'first due': FIRST_DUE_STEPS, 'reserve': ONE_TIME_STEPS},
    'admission': {'baseline for the repoint': (), 'six hours': ('admission',), 'first due': (), 'reserve': ()}}

def holds_for(rule, run, name):
    return name in CLOCK_RULES[run.m.get('kind', 'sitting') if run is not None else 'sitting'][rule]

# Minutes that each step from the first one-time step on takes until its close. The checklist has times for its phases only ("Estimates exclude unexpected failures"); the upper ones are divided here over their steps: secrets and
# commissioning 25, rollout 30, the crash notification 10. It has none for the schedule: 18, because its export is taken 13 minutes after the trigger's deployment (TRIGGER_HAS_ENDED).
STEP_MINUTES = {'secret-provision': 10, 'secret-commit': 5, 'compliance-commission': 10,
                'ledger-switch': 3, 'routing': 5, 'owner-limits': 2, **{'owner-activation:' + o: 3 for o in OWNER_ORDER}, 'control-activation': 10,
                'crash-notification': 10, 'schedule-activation': 18}

def reserve_of(name):
    """What the steps from this one to schedule-activation need, plus a third."""
    ahead = SITTING_STEPS[SITTING_STEPS.index(name):SITTING_STEPS.index(FIRST_DUE_STEPS[-1]) + 1]
    return dt.timedelta(minutes=math.ceil(sum([STEP_MINUTES[n] for n in ahead]) * 4 / 3))

def reserve_ahead(run):
    """(the next step that starts once and is not begun, the instant until which it may begin), or None: before closed-configuration has recorded a first due, and when none is left."""
    state, due = chain_state(run.chain), (chain_facts(run.chain, 'closed-configuration') or {}).get('first_due_utc_seconds')
    name = next((n for n in ONE_TIME_STEPS if state.get(n) is None), None)
    if name is None or state.get('closed-configuration') != 'PASS' or not is_int(due) or not holds_for('reserve', run, name):
        return None
    return name, dt.datetime.fromtimestamp(due, dt.timezone.utc) - FIRST_DUE_MARGIN - reserve_of(name)

def may_begin_until(run, now):
    """The line of `status` and of every begin screen between closed-configuration and the last step that starts once; {} when there is nothing to say."""
    ahead = reserve_ahead(run)
    if ahead is None:
        return {}
    name, until = ahead
    minutes = int(reserve_of(name).total_seconds() // 60)
    return {'starts_only_once_and_may_begin_until': {
        'step': name, 'until': until.strftime('%Y-%m-%dT%H:%M UTC') + ' (' + until.astimezone(LA_TZ).strftime('%H:%M') + ' in Los Angeles)', 'why': 'from this step to the close of schedule-activation %d minutes are reserved. Later it is refused' % minutes,
        **({'time_is_short': 'less than twice the reserve is left: make no pause before its begin'} if now > until - reserve_of(name) else {})}}

def old_baseline(run, name, now):
    """Whether the baseline is too old for the repoint, and the repoint is still to come (round 26, INQ-9; round 27, rt-inquisitor R26-INQ-14: also while a step before it is the next one). Round 28: of a sitting only."""
    state = chain_state(run.chain)
    return state.get('baseline') == 'PASS' and state.get(CUSTODY_STEP) is None and holds_for('baseline for the repoint', run, name) and not baseline_young_enough(run, now)

def step_in_time(run, name, now):
    """The clock rules of a begin (repeated after the typed confirmation, which has no time limit)."""
    if run is not None:
        clock_goes_on(run, now)
    in_time(run, name, now)
    if holds_for('reserve', run, name) and run is not None:  # round 26 (rt-nemesis NEM-4): not spent for a run that can no longer be completed. Only the begin: what was started is closed as it is
        code = lost_by_time(run, now)
        if code is not None:
            raise refused_with(code, [lost_line(code), {'how': 'do not begin this step: it starts once per production, and this run can no longer be completed. ' + LATE_HOW[0].upper() + LATE_HOW[1:]}])

TOO_LITTLE_TIME = 'TOO_LITTLE_TIME_FOR_THE_STEPS_AHEAD'

def lost_line(code):
    """Why a run can no longer be completed, in the words of every screen."""
    return {'this_run_cannot_be_completed_any_more': (
        'the steps from the next one that starts only once to schedule-activation need more time than is left before the first due that closed-configuration recorded' if code == TOO_LITTLE_TIME else
        'the first due that closed-configuration recorded is over, or less than an hour away: the activations that are still to come (control-activation, schedule-activation) will refuse' if code.startswith('FIRST_DUE_') else
        'more than 6 hours lie between a reading of production and now, and the last step (admission) will refuse')}

def lost_by_time(run, now=None):
    """Round 26 (rt-nemesis NEM-4), round 28 (R27-NEM-1, -4): why this run can no longer be completed, whatever step is next, or None. A sitting from closed-configuration on: the first due is over or too near, or the time that
    is reserved for the steps from the next one-time step on is not left. An admission run: the refusal its last step would give now."""
    now, state = now or dt.datetime.now(dt.timezone.utc), chain_state(run.chain)
    try:
        if run.m.get('kind') == 'admission':
            six_hours_of_admission(run, now)
            return None
        if state.get('closed-configuration') != 'PASS' or all([state.get(n) == 'PASS' for n in FIRST_DUE_STEPS]):
            return None
        first_due_ahead(run, now)
    except Refused as e:
        return str(e) if str(e).split(':')[0] in TOO_LATE else None
    ahead = reserve_ahead(run)
    return TOO_LITTLE_TIME if ahead is not None and now > ahead[1] else None

TOO_LATE = ('BASELINE_STALE', 'ADMISSION_BASELINE_STALE', 'ADMISSION_CAPACITY_STALE', 'FIRST_DUE_IN_PAST', 'FIRST_DUE_TOO_SOON', TOO_LITTLE_TIME)

LATE_HOW = 'activate, commit and deploy nothing more, and contact the coordinator'

def says_too_late(run):
    """{'too_late': ...} for the run as it is now, or {}: the ONE line that status, every begin, every PASS and every refusal of a begin or close say (round 28, rt-nemesis R27-NEM-3)."""
    late = what_now(run, run.m['kind'], False).late if run is not None and not run.halted else None
    return {'too_late': late} if late is not None else {}

def in_time(run, name, now=None):
    """Round 25 (rt-nemesis NEM-3): the ONE rule whether it is too late for this step (TOO_LATE): begin and close ask it before and after the typed confirmation, and `status` says its answer."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if holds_for('six hours', run, name):
        # The no-pause block starts here: the baseline must be fresh (record time is HMAC'd with the chain).
        six_hour_rule(run, name, now)
    if holds_for('first due', run, name):
        first_due_ahead(run, now)  # round 6/6b

def too_late(run, name):
    """The refusal begin and close of this step give now because it is too late, or None."""
    try:
        in_time(run, name)
    except Refused as e:
        return str(e) if str(e).split(':')[0] in TOO_LATE else None
    return None

# Rule 33 (K30): for every step, the services its action needs running before it, and what else to know. compliance-commission is checked at its begin: only there a
# service that is down spends something that cannot be repeated. The repoint checks its four by its own file. Elsewhere a failed try is repeated in the same step, so
# the screen says it and no file is asked for.
_CORE = (*OWNER_ORDER, 'coordinator', 'observer', 'backup-trigger')
MUST_RUN_FIRST = {
    'baseline': ((), ''), 'decisions': ((), ''),
    'production-branch-repoint': (tuple(sorted(pt.REPO_SOURCED)), 'checked from the file of this begin'),
    'merge': ((), ''), 'new-resources': ((), ''), 'closed-configuration': ((), ''), 'secret-provision': ((), ''), 'secret-commit': ((), ''),
    'compliance-commission': (('ledger',), 'checked in the export of this begin. A service that runs is not yet healthy: look at the health of the ledger right before you commit the '
                                           'one-shot. It can be started only once: with the ledger down it is spent for nothing'),
    'ledger-switch': ((), ''), 'routing': ((), 'deploy the ledger first and look at its health, then the other three'), 'owner-limits': ((), ''),
    **{'owner-activation:' + o: (OWNER_ORDER[:i], 'their supervisors run and they are shut; the coordinator is still off: both are right. A supervisor that did not start may be deployed again in this step') for i, o in enumerate(OWNER_ORDER)},
    'control-activation': (OWNER_ORDER, 'shut, and not fenced by their logs. The coordinator first, then the observer. A first start that opened nothing may be repeated in this step; an owner whose log says fenced true is deployed again before that'),
    'crash-notification': (('observer',), 'its alerts; a try that fails is repeated in this step'), 'schedule-activation': (('coordinator', 'observer'), 'and all five are open: if the coordinator does not answer, the trigger asks for up to ten minutes before it ends'),
    'backup-proof': (_CORE, 'a run of the schedule that is missed costs a day. At the due all five must be open: the trigger asks for ten minutes, then the day is missed and a mail says so. During the copy all five are shut, and open again by themselves. If they stay shut, or the mail says that the backup failed: ' + REOPEN + '. '
                     'docs/runbooks/cold-backup.md has the whole way. Folders named leftovers and given-up in a control folder: delete nothing. After the good backup you keep the line selection of the mail BACKUP DONE outside Railway, beside the password: without it nobody '
                     'finds the backup in B2 when all volumes are lost (how: the checklist)'), 'schedule-removal': ((), ''), 'portal': (('legal', 'coordinator'), ''),
    'capacity': (tuple(sorted(freeze_plan.KIND_SERVICES['admission'])), 'checked in the export of the close. ' + THREE_AN_HOUR), 'admission': ((), '')}

def must_run_first(name):
    services, more = MUST_RUN_FIRST[name]
    return {**({'these_must_run_before_you_act': list(services)} if services else {}), **({'about_the_services': more} if more else {})}

# Round 22, rule 47 (K25): the same words for both steps.
STARTS_ONLY_ONCE = ('this step can be begun only once for this project, in this run or any other. Once it is begun, nothing gives a second start: not a new run, not `stop`, not a FAIL. If it goes wrong '
                    'after that, only the coordinator can plan what comes next. If you are not ready to finish it now, do not type the phrase')

def first_due_shown(now):
    """Round 25 (rt-inquisitor INQ-2): the number to stage, and how long it is the right one."""
    midnight = dt.datetime.fromtimestamp(first_due_for(now), dt.timezone.utc).astimezone(LA_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    return {'BACKUP_FIRST_DUE_UTC_SECONDS_of_observer': first_due_for(now), 'right_if_you_close_before': midnight.isoformat(),
            'how': 'if the close comes later than that, the number of the next day is needed: then set it on observer anew, commit and deploy observer before you close'}

# Round 27 (rt-nemesis R26-NEM-5): the keys of the close file of capacity, by the kind of the run: the begin screen, the check at the close and the examples come from here.
CAPACITY_MEASURED = ('measured_at', 'stores')
CAPACITY_CLOSE = {'sitting': (*CAPACITY_MEASURED, 'end_state_export', 'portal_health_read_from'), 'admission': CAPACITY_MEASURED}

BACK_FROM = ('routing', 'owner-limits', *('owner-activation:' + o for o in OWNER_ORDER))

def way_back(name):
    """Round 29 (rt-inquisitor R28-INQ-2): what the begin, the FAIL and `status` say of the way back of a step. After ledger-switch the rollback of one step alone sends the callers to an address where no Ledger answers: so the
    whole way stands there, the latest step first. It holds as long as no backup runs (control-activation starts them)."""
    own = {'rollback': BY_NAME[name]['rollback']}
    at, switch = SITTING_STEPS.index(name) if name in SITTING_STEPS else -1, SITTING_STEPS.index('ledger-switch')
    if at <= switch:
        return own
    if name not in BACK_FROM:
        return {**own, 'further_back': 'this rollback is for this step only. Do not go back further than that by yourself: from control-activation on, backups stop and start the services. Contact the coordinator'}
    return {**own, 'the_whole_way_back': [{'step': s, 'rollback': BY_NAME[s]['rollback']} for s in reversed(SITTING_STEPS[switch:at + 1])],
            'about_the_way_back': 'to go back behind this step, do all of these, from the first to the last, and leave none out. After the rollback of routing the callers look for the Ledger at its old address, and it answers there only '
                                  'after the rollback of ledger-switch: do that one at once. Nobody has tried yet whether the old image starts on a volume that the new one has used: look at the log and the health of the Ledger after it. Not sure whether to go back at all: change nothing and contact the coordinator'}

def gone_back(chain, kind):
    """Round 30 (rt-inquisitor R29-INQ-4): the way back of the step a stopped sitting stood at, for `stop` and `status`: after the owner's own stop no other screen shows it. {} if no step after the baseline was begun."""
    state = chain_state(chain)
    last = next((n for n in reversed(SITTING_STEPS) if n in state), None)
    return {'if_you_have_to_go_back': {'step': last, **way_back(last)}} if kind == 'sitting' and last not in (None, 'baseline', 'decisions') else {}

def actions_of(name, kind):
    """The actions of a step as this kind of run does them."""
    if name == 'capacity' and kind == 'admission':
        return (BY_NAME[name]['actions'][0], 'Close evidence: exactly ' + ' and '.join(CAPACITY_CLOSE[kind]) + ' (docs/deploy/gate5-examples/admission.capacity.close.json). No end_state_export and no '
                'portal_health_read_from: they belong to the sitting, whose end state the baseline of this run has compared already')
    return BY_NAME[name]['actions']

TWO_FILES = ('--evidence, as this step says it, and --production-export: a full export of production, made with the same command as at every other step, after your last deployment of this step has come to its end (SUCCESS, or the word that '
             'is right here). The runner reads from it whether every service this step changes was deployed and how it stands')

def begin_screen(name, kind, head, pre):
    """What every begin shows before its typed confirmation: the step's actions and rollback, word for word."""
    s = BY_NAME[name]
    return {'step': name, 'run_kind': kind, 'chain_head': head, 'actions': actions_of(name, kind) + ((ADMISSION_RUN_NOTE,) if kind == 'admission' else ()),
            **way_back(name), 'pre_check': pre, 'forbidden_during_sitting': list(FORBIDDEN_DURING_SITTING),
            **({'starts_only_once': STARTS_ONLY_ONCE} if name in ONE_TIME_STEPS else {}),
            **({'before_you_commit': note_the_time(name)} if name in COMMITTED_STEPS else {}), **({'the_close_takes_two_files': TWO_FILES} if name in CLOSE_TAKES_AN_EXPORT else {}), **must_run_first(name),
            **({'first_due': first_due_shown(dt.datetime.now(dt.timezone.utc))} if name == 'closed-configuration' else {}),
            **({'the_close_wants_a_new_deployment_of': sorted(expected_staged(name)), 'about_the_new_deployments': ALL_NEW} if name == 'closed-configuration' else {})}

# Round 23 (N14, rt-revenant f1_old_deployments).
ALL_NEW = ('each of these must show, in converged_export, a deployment made after your commit, also one that you do not list in staged_services. Railway may deploy nothing for a service whose values '
           'did not change. Then open its newest deployment (' + THE_PAGE + '): a Redeploy repeats the start command that this page shows, and nobody knows whether it brings a new image or new limits. '
           'coordinator, observer and backup-trigger: never Redeploy a deployment that does not show their start command of the table. If it is missing there, or if there is no deployment at all: contact the coordinator, he says which '
           'staged change you press Deploy for. Any other service: Redeploy on the row of its newest deployment, no second commit, if that one has the image of the table; otherwise contact the coordinator too. Compliance stops at config.load by design: its new deployment may be CRASHED')

def _begin(d, name, frozen_path, binding, evidence, seen, export=None):
    s = BY_NAME.get(name); need(s is not None, 'UNKNOWN_STEP')
    # Round 10: the run kind (from the plan) decides which steps exist; admission is never a step of a sitting run.
    kind = plan_of(d, frozen_path)[0]['kind']
    need(name in KIND_STEPS[kind], 'ADMISSION_NOT_IN_SITTING1:USE_AN_ADMISSION_RUN' if name == 'admission'
         else 'STEP_NOT_IN_ADMISSION_RUN')
    # open_decisions.json is parsed from the same snapshot bytes the code manifest hashes (no check/use window).
    # (This gate stays first: main test test_open_and_recommended_decisions_block_begin pins OPEN_DECISIONS.)
    blockers = open_blockers(name)
    need(not blockers, 'OPEN_DECISIONS:' + ','.join(blockers))
    # Round 7: open_run verifies the run and the shared evidence registry (a STOP condition) before any step check.
    run, frozen, plan_sha, code = open_run(d, frozen_path, create=True)  # STOP_NOT_ANCHORED is reported first
    if run is not None:
        seen.append(run)
    need(run is not None or frozen['kind'] == 'sitting', 'ADMISSION_RUN_INIT_REQUIRED')
    need(frozen['kind'] == kind, 'PLAN_CHANGED')
    decisions_pinned(run, frozen)  # round 9: DECISIONS_CHANGED
    if run is not None:
        stop_seen(run, name, 'STOP_SEEN_AT_BEGIN')  # round 6b/17: durable before refusing
    sitting1_check(run, name)  # round 11: after this run's own STOP-file halt (again at the record, under sitting 1's lock)
    step_ready(run, frozen, kind, name, dt.datetime.now(dt.timezone.utc))
    if name in NEEDS_THE_COMMAND_LINE:
        the_command_line_fits()
    need(run is None or name == CUSTODY_STEP or not old_baseline(run, name, dt.datetime.now(dt.timezone.utc)), BASELINE_TOO_OLD)  # round 27 (rt-inquisitor R26-INQ-14); the repoint asks it itself, with all it needs (repoint_readiness)
    pre, pre_sha, pre_ev, exp, exp_facts, pre_facts, parts = None, None, None, None, None, None, []
    need(export is None or s['pre_export'], 'STEP_TAKES_NO_PRODUCTION_EXPORT')
    if s['pre']:
        need(evidence is not None, 'PRE_EVIDENCE_REQUIRED')
        if s['pre'] in GUARD_KINDS:
            pre_ev, pre_sha = guard_first(run, name, evidence, s['pre'])  # round 6b: before anything else; round 26: the file is read once
        else:
            pre_ev, pre_sha = load_evidence(evidence)
            export_first(run, name, pre_ev, frozen, evidence)
        after_the_findings(run, pre_ev)
        pre, pre_facts = verify_pre(run, name, s['pre'], pre_ev, d, frozen, pre_sha)
        if s['pre_export']:
            need(export is not None, EVIDENCE_KINDS[s['pre_export']].code + '_REQUIRED')
            exp, exp_sha = load_evidence(export)
            need(not names_guard_key(exp), GUARD_IN_EXPORT)
            export_first(run, name, exp, frozen, export)
            after_the_findings(run, exp)
            more, exp_facts = verify_close(s['pre_export'], exp, run, frozen, name, exp_sha)
            same_compliance(pre_ev, exp)
            every_compliance_row(pre_ev, exp, known_before(frozen, run))
            pre, parts = pre + '; ' + more, [exp_sha]
        if s['pre'] == 'converge':
            # Round 13 (rt-puppeteer): the readable begin screen, one row per difference (current vs target).
            begun = converge_begin(pre_ev, frozen, run, dt.datetime.now(dt.timezone.utc))
            say(d, run, name, converge_table(*begun, frozen))
            idle = never_deployed_and_equal(pre_ev, begun[0])
            if idle:
                say(d, run, name, json.dumps({'may_have_nothing_to_deploy': idle, 'how': 'look at this BEFORE you type the phrase, nothing is begun yet. These services never had a deployment, and this export shows no difference '
                                              'for them. If their values are the plan\'s already, nothing is staged for them. Nobody has tried whether Railway deploys them then, and without a new deployment of each this step cannot be closed. '
                                              'You cannot see on Railway that each of them can be deployed: do not type the phrase, contact the coordinator'}))
            pre_facts = {**pre_facts, 'converge_roles': converge_roles(begun[0])}
    else:
        need(evidence is None, 'STEP_TAKES_NO_PRE_EVIDENCE')
    if run is not None:
        onetime_free(run, name)
        if pre_sha is not None:
            evidence_unused(run, [pre_sha, *parts], name)  # round 17: before anything is typed
    if name == CUSTODY_STEP:
        pre_facts = {**pre_facts, 'main_tip': repoint_readiness(run, frozen)}
    if s['kind'] == 'writer':
        need(binding is not None, 'BINDING_REQUIRED')
        b = Path(binding)
        need(b.is_absolute() and str(b.resolve()).startswith(str(PRIVATE_ROOT.resolve()) + '/')
             and is_kind(b, stat.S_ISREG), 'BINDING_MUST_BE_PRIVATE')
        need(not exists(d / 'writer-state.json'), 'WRITER_STATE_ALREADY_PRESENT')
        asks = []
        writer_target_check(run, b, asks, inventory=pre_ev)
    head = run.head_code() if run is not None else ZERO[:8]
    export_shown = exp if s['pre_export'] else pre_ev if s['pre'] in ('converge', 'inventory') else None
    shown = begin_screen(name, kind, head, without_export_words(pre, export_shown))
    if name == 'secret-commit' and (exp_facts or {}).get('staged_writer_names') == []:
        shown['before_you_commit'] = NO_COMMIT_HERE
    if run is not None:
        late = says_too_late(run)
        shown = {**late, **shown, **({} if late else may_begin_until(run, dt.datetime.now(dt.timezone.utc))), **({'before_you_type': LATE_HOW} if late else {})}
    if name == 'admission':
        shown['admission_run_id'] = run.m['run_id']  # round 11b: the close evidence must carry it
    custody = None
    if name == CUSTODY_STEP and kind == 'sitting':
        existing, new = custody_list(frozen_names(frozen))
        custody = existing + new
        shown['custody_check'] = {
            'existing_values_the_writer_may_ask_for': existing, 'new_values_the_writer_will_ask_for': new,
            'note': ('Before this first step that cannot be undone, confirm you hold a copy (password manager) of each '
                     'value. The runner cannot see which existing values are Sealed, so every existing credential the '
                     'writer could have to ask for at secret-provision is listed. Type HELD <name> <chain head> for '
                     'each; anything else refuses CUSTODY_NOT_CONFIRMED and nothing is begun.')}
    if s['kind'] == 'writer':
        # Round 13/14: the operator-entered values (from names). The writer itself prints the COMPLETE list (Sealed
        # existing values included: only a read can tell) on this terminal before its first prompt.
        shown['writer_will_ask_for'] = asks
        shown['writer_will_ask_for_note'] = ('every value the writer could ask for: each existing credential it may be '
                                             'unable to read back (Sealed) and the new values (new); every one was '
                                             'confirmed held at production-branch-repoint; the writer lists the '
                                             'prompts it will actually make (writer_will_ask_for (complete)) before '
                                             'the first one')
        shown['writer_budget'] = {**writer_budget(), 'inventory_export_max_age_seconds_at_ready':
                                  int(inventory_max_age_at_ready().total_seconds())}
    if run is not None:
        show_doubts(run)  # Round 25 (Andre, 2026-12-25): he sees them before he confirms; round 26: at every step
    show_export_words(export_shown)
    say(d, run, name, json.dumps(shown, indent=1))
    show_facts(exp_facts if s['pre_export'] else pre_facts)
    if run is not None and s['pre']:
        unexplained = deployed_by_nobody(run, frozen, [*shown_ids_of(s['pre'], pre_ev), *(shown_ids_of(s['pre_export'], exp) if s['pre_export'] else ())])
        if unexplained:
            nothing_by_hand(run, name, pre_sha, unexplained)
    with interruptible():
        confirm('BEGIN ' + name + ' ' + head)
    need(take_pending() is None, 'INTERRUPTED_NOTHING_BEGUN')
    if custody is not None:
        with interruptible():
            confirm_custody(custody, head)
        need(take_pending() is None, 'INTERRUPTED_NOTHING_BEGUN')
    typed = None
    if name == 'decisions':
        # Round 9 (REDESIGN C): every decision printed; round 10 (B1): Andre types the fp of EVERY row, whatever its
        # status; a mismatch refuses
        # NOT_APPROVED before anything is recorded (the step stays open).
        stop_seen(run, name, 'STOP_SEEN_BEFORE_PRINT') if run is not None else stop_seen_unbound(d)
        typed = confirm_decisions(decisions())
        need(take_pending() is None, 'INTERRUPTED_NOTHING_BEGUN')
    # Round 5 (check-then-confirm): the confirmation has no time limit, so every check that depends on the clock or
    # on a file the operator could change is repeated now, immediately before the record.
    step_in_time(run, name, dt.datetime.now(dt.timezone.utc))
    begin_facts = None
    if name == CUSTODY_STEP:
        begin_facts = {**verify_pre(run, name, s['pre'], pre_ev, d, frozen, pre_sha)[1], 'main_tip': repoint_readiness(run, frozen)}
        need(begin_facts == pre_facts, 'EVIDENCE_CHANGED_AT_CONFIRMATION')
    elif s['pre']:
        begin_facts = verify_pre(run, name, s['pre'], pre_ev, d, frozen, pre_sha)[1]  # round 19: the ids it shows
        if s['pre'] == 'converge':
            # Round 14: the roles whose converge diff is non-empty are recorded; the close must stage at least these.
            diffs, _, _ = converge_begin(pre_ev, frozen, run, dt.datetime.now(dt.timezone.utc))
            begin_facts = {**begin_facts, 'converge_roles': converge_roles(diffs)}
        need(begin_facts == pre_facts, 'EVIDENCE_CHANGED_AT_CONFIRMATION')
        if s['pre_export']:
            begin_facts = verify_close(s['pre_export'], exp, run, frozen, name, parts[0])[1]
            need(begin_facts == exp_facts, 'EVIDENCE_CHANGED_AT_CONFIRMATION')
    if custody is not None:
        begin_facts['custody_confirmed'] = custody
    binding_sha = None
    if s['kind'] == 'writer':
        # Round 7 (rt-splitsecond toctou-window:2283): the sha256 of the exact bytes validated now is bound in the
        # UNKNOWN record and handed to the writer, which refuses BINDING_SHA_MISMATCH before any call.
        binding_sha = writer_target_check(run, Path(binding), inventory=pre_ev)
    if run is not None:
        onetime_free(run, name)
    # One guarded region (round 4): from the UNKNOWN intent on, a signal, an uncertain record or an unfinished writer ends the
    # run (ends_for). Signals stay blocked except in interruptible windows.
    try:
        if run is None:
            m, m_sha = create_manifest(d, plan_sha, frozen, code)
            run = Run(d, m, m_sha, [])
            seen.append(run)
            keep_plan(d, frozen_path, plan_sha)
        if s['kind'] == 'writer':
            # R14-Q1: the UNKNOWN record and the one-time latch come only when the writer's preflight reports READY.
            return _run_writer(run, frozen, name, str(Path(binding).resolve()), binding_sha, pre_sha, pre,
                               captured=pre_ev['captured_at'], ids=begin_facts)
        if name in ONE_TIME_STEPS:
            take_onetime(run, name)
        else:
            last_look(run, name)
        run.append(name, 'UNKNOWN', evidence_sha=pre_sha, note=pre, facts=with_parts(begin_facts, parts))
        sig = take_pending()
        if sig is not None:
            raise Interrupted(sig)
        if name == 'decisions':
            return _close_locked(run, frozen, name, 'PASS', None, confirmed=True, typed=typed)
    except BaseException as e:
        if (isinstance(e, Refused) and str(e) == 'SITTING1_LOCKED' and run is not None and run.chain.pending is None
                and run.status(name) == 'UNKNOWN' and not signal.sigpending() & set(TRAP) and not _HELD):
            # Round 12 (rt-inquisitor claim-falsified:checklist:976): sitting 1 locked past the wait at the PASS of
            # decisions inside begin refused before anything was anchored: a plain retryable refusal. The step stays
            # UNKNOWN (nothing else was written); `close decisions --result PASS` asks for the fps again.
            raise Refused('SITTING1_LOCKED:' + name + '_LEFT_OPEN:RETRY_WITH_CLOSE_PASS') from None
        end_or_leave(run, name, e)  # round 20: only a cause of ENDS ends the run
    late = says_too_late(run)
    run.later.append(({**late, 'step': name, 'status': 'UNKNOWN', 'next': LATE_HOW if late else 'perform actions, then close with evidence'}, None))
    return 'UNKNOWN'

BINDING_LIMIT = 2_000_000

def writer_target_check(run, binding_path, asks=None, inventory=None):
    """binding_check on the exact bytes of the private binding file."""
    writer_target_is_the_runs(run)
    return binding_check(run, bounded_read(binding_path, BINDING_LIMIT, 'BINDING'), asks, inventory)

def writer_target_is_the_runs(run):
    auth, target = provision_operator.AUTHORIZED_TARGET, run.m['target']
    need(auth.get('project_id') == target['project_id'] and auth.get('environment_id') == target['environment_id'],
         'WRITER_TARGET_NOT_RUN_TARGET')

def binding_check(run, data, asks=None, inventory=None):
    """R4-Q1 (Andre, 2026-12-21), before anything is begun: (B4) the writer's hard-coded AUTHORIZED_TARGET must be
    the run's bound target (project and environment); the binding must pass the writer's own validator (from the
    hashed snapshot) and name, for every existing service, exactly the run's bound service id; for the new roles,
    exactly the ids recorded at new-resources when that close recorded them. Returns the sha256 of the exact
    binding bytes it validated (round 7)."""
    target = run.m['target']
    writer_target_is_the_runs(run)
    _, binding = strict_json(data, 'BINDING')
    try:
        provision_operator.validate(binding)
    except (provision_operator.Refused, ValueError, TypeError, KeyError, AttributeError):
        raise Refused('BINDING_INVALID') from None
    rows = binding['services']
    need(all(rows[n]['id'] == i for n, i in target['services'].items() if n in rows), 'BINDING_NOT_RUN_TARGET')
    recorded = (chain_facts(run.chain, 'new-resources') or {}).get('services')
    if recorded is not None:
        need(type(recorded) is dict and all(rows.get(n, {}).get('id') == i for n, i in recorded.items()),
             'BINDING_NOT_NEW_RESOURCES')
    # Round 13 (rt-nemesis unowned-surface:3202): everything the writer would refuse on the binding's NAMES is
    # refused here, before the UNKNOWN record and the one-time latch (this check runs before and after the typed
    # confirmation): a dead end costs nothing.
    names = {n: r['names'] for n, r in rows.items()}
    if inventory is not None:
        # R14-Q1: the binding lists exactly the inventory export's names, service by service.
        try:
            model = freeze_plan.check_baseline(inventory, 'sitting', json.loads(gate5_text('topology_plan.json')))
        except freeze_plan.Refused as e:
            raise Refused('INVENTORY_' + str(e)) from None
        for n, r in sorted(rows.items()):
            need(n in model['services'] and sorted(r['names']) == model['services'][n]['variableNames'],
                 'BINDING_NOT_INVENTORY:' + n)
    problems = credential_plan.names_precheck(names)
    need(not problems, 'WRITER_PRECHECK:' + labels_text(problems, 240, ','))
    if inventory is not None:
        # Round 15 (Nemesis list-and-confirm): every value the writer could ask for now was confirmed held at
        # production-branch-repoint, before anything that cannot be undone.
        held = custody_confirmed(run)
        existing, new = custody_list(names)
        missing = [x for x in existing + new if held is None or x not in held]
        need(not missing, 'CUSTODY_NOT_CONFIRMED:' + credential_plan.shortened(','.join(missing), 200))
    if asks is not None:
        # Round 13 (option A) / round 15 (rt-nemesis unowned-surface:241): EVERY value the writer could ask for (names
        # only, shown at begin): every existing credential it may be unable to read (Sealed) and the operator-entered
        # new values, from credential_plan.writer_asks (the function the writer's preflight uses).
        existing, new = custody_list(names)
        asks.extend(existing + [x + ' (new)' for x in new])
    return sha(data)

CUSTODY_STEP = 'production-branch-repoint'

# ------------------------------------------------------------------------------------------------ rehearsal (round 18)
# Class A, REDESIGN: production-branch-repoint is the first step that cannot be undone. Before it (and at freeze), every
# later step is REHEARSED in memory: the evidence an honest operator would present, built from the state production will
# be in, goes through the step's own begin and close checks (the same functions; no copy of a rule). The state is carried
# forward by applying the frozen plan's own operations to it, never by asking a check what it expects. Any refusal is
# NOT_READY:<step>:<code>. It writes nothing and has nothing to write to: no run directory, record file, latch, claim, key
# store or network. What it cannot know (docs/deploy/gate5-sitting-checklist.md, Round 18, "What the rehearsal cannot know"):
# everything only production or people can say later.
REHEARSAL_PAUSE = dt.timedelta(seconds=62)  # between two instants: just over CAPTURE_SKEW, so 'after' is always clear
# Time (decision (a)): the 6 h between two full comparisons must also hold across the repoint. From its begin to the
# new-resources PASS there are three steps; allowed: repoint 60 min (stage, approve, commit, perhaps a redeploy of four
# services, readback), merge 60 min (CI on the exact head, approval, squash, fetch, readback), new-resources 30 min (one
# export; its capture window is 30 min). An allowance, not a measurement.
REPOINT_TIME_RESERVE = dt.timedelta(minutes=60 + 60 + 30)

def stamp(t):
    return t.strftime('%Y-%m-%dT%H:%M:%S.%fZ')

class RehearsedDirectory:
    """Stands where a run directory would: it holds only the writer's state bytes. Any path use fails."""
    writer_state = None

class RehearsedLatches:
    """The key store as the rehearsal sees it: only the one-time latches, as read before it started."""
    def __init__(self, taken):
        self.taken = dict(taken)
    def get_onetime(self, lid):
        return self.taken.get(lid)

class RehearsedRun:
    """A run in memory: a chain of records (a real run's so far, or none), its target, and the planned git."""
    KEY = b'rehearsal'
    def __init__(self, frozen, run=None, latches=(), git=None):
        self.m = {'kind': frozen['kind'], 'target': plan_target(frozen), 'run_id': run.m['run_id'] if run else 'rehearsal',
                  'plan_sha256': ZERO, 'code': {}}
        self.chain = Chain(list(run.chain) if run else [], ZERO, False, COMMITTED)
        self.d, self.ks, self.git = RehearsedDirectory(), RehearsedLatches(latches), git
    def record(self, name, status, at, facts=None, evidence_sha=None, note=None):
        """Round 20 (rt-siphon siphon_record): the record's bytes are built and judged by the loader's own check (read_record), so that
        a record too large to be written refuses at the freeze, not at the step."""
        r = {'schema': RECORD_SCHEMA, 'run_id': self.m['run_id'], 'plan_sha256': ZERO, 'code_sha256': sha(canonical({})),
             'seq': len(self.chain) + 1, 'step': name, 'status': status, 'evidence_sha256': None, 'note': note, 'facts': facts,
             'at': at.isoformat(), 'prev_record_sha256': ZERO}
        r['hmac'] = mac(self.KEY, r)
        read_record(canonical(r), self.m, self.KEY, r['seq'], ZERO, chain_state(self.chain), False, set())
        self.chain.append({**r, 'evidence_sha256': evidence_sha})

def evidence_fits(ev):
    """An evidence object as a file of the operator's: within the limits load_evidence_full keeps."""
    data = json.dumps(ev, indent=1).encode()
    need(len(data) <= EVIDENCE_LIMIT, 'EVIDENCE_TOO_LARGE')
    secret_scan(*strict_json(data, 'EVIDENCE'))

class Rehearsal:
    """One rehearsal: the run, the clock and `state`, what production holds (the export model's comparable shape)."""
    def __init__(self, frozen, run, now):
        self.frozen, self.run, self.now = frozen, run, now
        self.state = expected_after('baseline', frozen, {})
        self.compliance_ran = {i for i, _, _ in deployments_seen(known_before(frozen, run)).get('compliance', [])}  # round 23: every deployment of Compliance there was
        self.times, self.opened_by = {}, None  # how often each service was deployed; the deployment of the coordinator that opened the business
        self.redeploy(self.state['services'])
        self.values = {}

    def tick(self):
        self.now += REHEARSAL_PAUSE
        return stamp(self.now)

    def checked_at(self):
        """The instant a close is checked at, once its evidence is complete (round 19: the first due is chosen for exactly
        this instant, so no Los Angeles midnight can pass between the choice and the check)."""
        return self.now + dt.timedelta(seconds=1)

    def redeploy(self, names):
        active = chain_record(self.run.chain, 'owner-activation:compliance', 'UNKNOWN') is not None  # until then Compliance ends by itself (r30/ACTIVATION-TEXTS.md, part 4)
        for n in names:
            e = self.state['services'][n]
            up = n != 'compliance' or active
            self.times[n] = self.times.get(n, 0) + 1
            e['latestDeployment'] = {'id': str(uuid.uuid4()), 'at': stamp(self.now), 'status': 'SUCCESS' if up else 'CRASHED'} if e['source'] else None
            if n == 'compliance' and e['latestDeployment']:
                self.compliance_ran.add(e['latestDeployment']['id'])

    # ---- the state production is in
    def apply(self, phase, only=None):
        """The frozen phase's operations (of one service: only), as Railway applies them, on the state (names only) and on the
        values they set. Returns the services they touch."""
        by_id = {i: n for n, i in self.run.m['target']['services'].items()}
        touched = set()
        for o in next((p['operations'] for p in self.frozen['phases'] if p['name'] == phase), ()):
            a, tool = o['arguments'], o['tool']
            role = by_id[a['serviceId']]
            if only not in (None, role):
                continue
            e = self.state['services'][role]
            touched.add(role)
            apply_operation(e, tool, a)
            if tool == 'set_variables':
                self.values.setdefault(role, {}).update(a['variables'])
        self.redeploy(touched)
        return sorted(touched)

    def export(self):
        """The state as the operator's export shows it (freeze_plan's closed export schema)."""
        t, env = self.run.m['target'], self.state['env']
        services = []
        for n, e in sorted(self.state['services'].items()):
            deploy = dict(e['deploy'])
            limits = {k: deploy.pop(k) for k in ('cpu', 'memoryBytes') if k in deploy}
            if limits:
                deploy['limitOverride'] = {'containers': limits}
            services.append({
                'service': {'id': t['services'][n], 'name': n, 'state': e['state']}, 'staged': False, 'stagedChanges': [],
                'config': {'source': e['source'] or None, 'build': e['build'], 'deploy': deploy,
                           'volumeMounts': {i: {'mountPath': p} for i, p in e['mounts'].items()}},
                'volumes': [{'id': i, 'mountPath': p} for i, p in e['mounts'].items()], 'variableNames': list(e['variableNames']),
                'domains': e['domains'], 'tcpProxies': e['tcpProxies'], 'latestDeployment': e['latestDeployment']})
        named = lambda rows: rows if rows is None else [{'id': i, 'name': n} for i, n in rows]  # noqa: E731
        return {'schema': 1, 'captured_at': self.tick(), 'authority': 'rehearsal', 'limitations': [], 'services': services,
                'environment': {
                    'project': {'id': t['project_id'], 'name': 'zbm-zbc', 'workspaceName': env['workspaceName']},
                    'environment': {'id': t['environment_id'], 'name': 'production', 'isEphemeral': env['isEphemeral']},
                    'staged': False, 'region': env['region'], 'buckets': named(env['buckets']),
                    'sharedVariableNames': env['sharedVariableNames'],
                    'services': [{'id': i, 'name': n} for n, i in t['services'].items()],
                    'volumes': [{'id': v['id'], 'region': v['region'], 'sizeMB': v['sizeMB'], 'stagedChangeCount': 0,
                                 'name': v['name'], 'state': v['state'],
                                 'mountedOn': {'serviceId': v['serviceId'], 'serviceName': n, 'mountPath': v['mountPath']}}
                                for n, v in self.state['volumes'].items()]}}

    def names(self, role):
        return list(self.state['services'][role]['variableNames'])

    # ---- what the operator reads back or copies
    def deployed(self, names):
        images = chain_facts(self.run.chain, CUSTODY_STEP)['images']
        out, at = {}, self.tick()
        for n in names:
            e = self.state['services'][n]
            out[n] = {'source_repo': e['source'].get('repo'), 'source_branch': e['source'].get('branch'),
                      'deployment_commit': PRODUCTION_COMMIT_FULL, 'image_sha256': images[n],
                      'deployment_id': e['latestDeployment']['id'], 'deployment_created_at': e['latestDeployment']['at'],
                      'captured_at': at}
        return out

    def guard(self):
        now = self.state['services']['compliance']['latestDeployment']  # every other one was replaced, so Railway calls it REMOVED; each stopped at config.load by design
        return {'compliance_deployments': [{'deployment_status': x, 'stopped_at': 'config.load'} for x in (now['status'], *['REMOVED' for _ in self.compliance_ran - {now['id']}])],
                'compliance_variable_names': self.names('compliance'),
                'railway_config_apply_used': False, 'captured_at': self.tick()}

    def staged(self, roles, **more):
        return {'staged_services': sorted(roles), 'unrelated_staged_changes': 0, 'readback_matches_frozen_plan': True,
                'captured_at': self.tick(), **more}

    def attest(self, name):
        return {'result': 'PASS', 'checked': list(attest_checks(name))}

    def begin_evidence(self, name):
        """(evidence, production export) of a begin, for the kinds STEPS names."""
        pre = BY_NAME[name]['pre']
        if pre is None:
            return None, None
        if pre in ('converge', 'inventory'):
            return self.export(), None
        if pre == 'compliance_guard':
            return self.guard(), self.export()
        if pre == 'images_before':
            running = {n: self.state['services'][n]['latestDeployment'] for n in pt.REPO_SOURCED}
            return {'captured_at': self.tick(), 'ledger_log_path': plan_ledger_path(self.frozen), 'services': {n: {
                'deployment_commit': PRODUCTION_COMMIT_FULL, 'image_sha256': sha(n.encode()), 'deployment_id': x['id'], 'deployment_created_at': x['at'],
                'deployment_status': x['status']} for n, x in running.items()}}, None
        need(pre == 'commission_guard', 'REHEARSAL_HAS_NO_EVIDENCE')
        return {**self.guard(), 'unrelated_staged_changes': 0, 'staged_on_compliance': {
            **self.planned('compliance-commission', 'compliance'), 'start_command': COMMISSION_ONE_SHOT}}, self.export()

    def planned(self, phase, role):
        """{name: value} of the variables the frozen phase stages on a service, not committed yet."""
        sid, out = self.run.m['target']['services'][role], {}
        for o in next((p['operations'] for p in self.frozen['phases'] if p['name'] == phase), ()):
            if o['tool'] == 'set_variables' and o['arguments']['serviceId'] == sid:
                out.update(o['arguments']['variables'])
        return out

    def close_evidence(self, name):
        """The honest close evidence of a step, after its actions were applied to the state; with the instant of its commit."""
        if name not in COMMITTED_STEPS:
            return self.closing(name)
        self.now += dt.timedelta(seconds=1)
        at = stamp(self.now)
        self.now += dt.timedelta(seconds=1)
        return {**self.closing(name), 'committed_at': at}

    def closing(self, name):
        kind = BY_NAME[name]['evidence']
        if kind in ('baseline', 'adopt'):
            return self.export()
        if kind == 'decisions':
            return {r['id']: decision_fp(r) for r in decisions()}
        if kind == 'repoint':
            claimed = chain_record(self.run.chain, name, 'UNKNOWN')['facts']['images_claimed']
            self.apply(name)
            e = self.state['services']['ledger']
            policy = e['deploy'].get('restartPolicyType')
            v = self.state['volumes']['ledger']
            running = {n: self.state['services'][n]['latestDeployment'] for n in pt.REPO_SOURCED}
            return {'captured_at': self.tick(), 'unrelated_staged_changes': 0, 'services': {
                n: {'source_repo': self.state['services'][n]['source'].get('repo'),
                    'source_branch': self.state['services'][n]['source'].get('branch'),
                    'branch_head_commit': PRODUCTION_COMMIT_FULL, 'deployment_commit': PRODUCTION_COMMIT_FULL,
                    'image_sha256': sha(n.encode()), 'deployment_id': running[n]['id'], 'deployment_created_at': running[n]['at'],
                    'before': {'deployment_commit': PRODUCTION_COMMIT_FULL, **claimed[n]}} for n in pt.REPO_SOURCED},
                'ledger': {'volume_id': v['id'], 'volume_mount_path': v['mountPath'], 'ledger_log_path': plan_ledger_path(self.frozen),
                           'variable_names': self.names('ledger'), 'restart_policy_before': policy,
                           'restart_policy_after': policy, 'settings_changed': []}}
        if kind == 'production_readback':
            return {**self.attest(name), 'services': self.deployed(pt.REPO_SOURCED), 'main_merge_commit': PLANNED_MERGE,
                    'reviewed_head_commit': self.frozen['reviewed_head_commit']}
        if kind == 'writer_state':
            return None
        if kind == 'secret_commit':
            written = written_names(chain_facts(self.run.chain, 'secret-provision'))
            roles = sorted({n.split('.', 1)[0] for n in written})
            self.redeploy(roles)
            return self.staged(roles, staged_names=list(written), services=self.deployed(pt.REPO_SOURCED),
                               live_variable_names={n: self.names(n) for n in roles}, live_names_captured_at=self.tick())
        if kind == 'commission':
            self.apply(name)
            row = {'proposal_id': 'rehearsal', 'log_records': 1}
            return {'state': 'COMMISSIONED_CLOSED', 'seed_sha256': SEED_SHA256, 'log_sha256': sha(b'rehearsal: the log'), 'seed_approved': False,
                    'listener_started': False, 'scheduler_started': False,
                    'start_command_readback': self.state['services']['compliance']['deploy'].get('startCommand'),
                    'start_command_captured_at': self.tick(), 'after_the_one_shot': self.after_the_one_shot(),
                    'passes': [{**row, 'existing_store': False}, {**row, 'existing_store': True}]}
        if kind == 'ledger_switch':
            staged = self.staged(self.apply(name))
            return {**staged, 'compliance_variable_names': self.names('compliance'), 'compliance_names_captured_at': self.tick()}
        if kind == 'routing':
            staged = self.staged(self.apply(name))
            self.redeploy((*ROUTING_REDEPLOYED, 'ledger'))
            e = self.state['services']['ledger']
            return {**staged, 'services': {**self.deployed(ROUTING_REDEPLOYED), 'ledger': {
                'source': 'image', 'image_sha256': e['source'].get('image', '').rsplit(':', 1)[-1],
                'deployment_id': e['latestDeployment']['id'], 'deployment_created_at': e['latestDeployment']['at'],
                'captured_at': self.tick()}}}
        if kind in ('staged', 'seo_activation'):
            return self.staged_step(name)
        if kind == 'crash':
            self.redeploy([CRASH_TARGET])
            new = self.state['services'][CRASH_TARGET]['latestDeployment']
            new['status'] = 'CRASHED'
            return {'service': CRASH_TARGET, 'deployment_id': new['id'], 'deployment_created_at': new['at'],
                    'deployment_status': 'CRASHED', 'crashed_at': self.tick(), 'matching_email_received': True,
                    'captured_at': self.tick()}
        if kind == 'schedule':
            self.apply(name)
            due = chain_facts(self.run.chain, 'closed-configuration')['first_due_utc_seconds']
            read = {'cron': self.state['services']['backup-trigger']['deploy'].get('cronSchedule'), 'trigger_launch_enabled': self.values.get('backup-trigger', {}).get('BACKUP_LAUNCH_ENABLED'),
                    'first_due_utc_seconds': due, 'captured_at': self.tick()}
            self.now += dt.timedelta(minutes=2)
            self.redeploy([CRASH_TARGET])  # after the readback, as the step says
            e = self.state['services'][CRASH_TARGET]
            runs = {'deployment_id': e['latestDeployment']['id'], 'deployment_created_at': e['latestDeployment']['at'], 'start_command': e['deploy']['startCommand'], 'captured_at': self.tick()}
            self.now = max(self.now, instant(canonical_instant(runs['deployment_created_at'])) + TRIGGER_HAS_ENDED)  # the export of this close is not taken before
            return {**read, 'trigger_runs': runs, 'supervisor_logs': self.logs([*self.observer_says(read['first_due_utc_seconds']), *self.coordinator_says()])}
        if kind == 'capacity':
            return {'end_state_export': self.export(), 'portal_health_read_from': 'https://' + self.state['services']['client-portal']['domains']['serviceDomains'][0].split(':')[0] + '/health', 'measured_at': self.tick(), 'stores': {
                m: {'source_bytes': 1, 'source_files': 1, 'available_bytes': 2 ** 32} for m in capacity_report.MEMBERS}}
        need(kind == 'attest', 'REHEARSAL_HAS_NO_EVIDENCE')
        self.apply(name)
        if name == 'portal':  # the two values the plan leaves open, as they could come back
            portal = self.state['services']['client-portal']
            if portal['source'].get('image') == PORTAL_UNKNOWN['image']:
                portal['source'] = {'image': 'rehearsal/portal@sha256:' + sha(b'portal')}
            if portal['domains']['serviceDomains'] == [PORTAL_UNKNOWN['domain']]:
                portal['domains'] = {'serviceDomains': ['rehearsal.example.com' + PORTAL_DOMAIN_PORT], 'customDomains': []}
        return self.attest(name)

    def after_the_one_shot(self):
        self.now += dt.timedelta(seconds=1)
        self.redeploy(['compliance'])
        new = self.state['services']['compliance']['latestDeployment']
        return {'deployment_id': new['id'], 'deployment_created_at': new['at'], 'start_command': None, 'log_ends_at': 'config.load', 'captured_at': self.tick()}

    def logs(self, said):
        """supervisor_logs with these lines, [(service, its words)], as the repaired images write them."""
        out = {}
        for n, words in said:
            ld = self.state['services'][n]['latestDeployment']
            boot = sha((n + str(self.times[n])).encode())[:32]  # every deployment has its own
            line = {**({'boot': boot, 'fenced': False, 'member': n} if n in OWNER_ORDER else {}), **words, 'who': 'owner' if n in OWNER_ORDER else n}
            if n not in out:
                out[n] = {'deployment_id': ld['id'], 'deployment_created_at': ld['at'], 'captured_at': self.tick(), 'lines': []}
            out[n]['lines'].append('ZBM_BACKUP ' + json.dumps(line, sort_keys=True))
        return out

    @staticmethod
    def observer_says(due):
        """Its log at both activations: it was not started anew between them."""
        return [('observer', {'expected_due': due, 'reason': 'ARMED'}),
                ('observer', {'event': 'test-0001', 'primary': 'ACCEPTED', 'provider_message_ids': ['rehearsal-receipt', 'rehearsal-second'], 'reason': 'ALERT', 'secondary': 'ACCEPTED'})]

    def coordinator_says(self):
        """Its log: of the deployment that opened the business, or of a later one that found it open."""
        now = self.state['services']['coordinator']['latestDeployment']['id']
        self.opened_by = self.opened_by or now
        words = {'member': None, 'run': 'cold-' + '0' * 32}
        return [('coordinator', {**words, 'open': False, 'phase': 'INITIALIZING', 'reason': 'FIRST_START'}), ('coordinator', {**words, 'open': True, 'phase': 'OPEN', 'reason': 'OPENED'})] if now == self.opened_by else [
            ('coordinator', {**words, 'open': True, 'phase': 'OPEN', 'reason': 'FOUND_OPEN'})]

    def staged_step(self, name):
        phase, _, owner = name.partition(':')
        touched = self.apply(phase, owner or None)  # each owner is its own step: only what the plan has for it
        if owner:
            return self.staged(touched, supervisor_logs=self.logs([(owner, {'phase': 'CLOSED', 'reason': 'NEW'})]))
        if name == 'control-activation':
            killed = self.values.get('seo', {}).get('SEO_KILLED_CAPABILITIES', '').split(',')
            due = chain_facts(self.run.chain, 'closed-configuration')['first_due_utc_seconds']
            return self.staged(touched, through_the_coordinator=200, seo_capabilities_by_env=killed, alert_delivery_receipt_id='rehearsal-receipt', supervisor_logs=self.logs([
                *self.observer_says(due),
                *[(o, x) for o in OWNER_ORDER for x in ({'phase': 'CLOSED', 'reason': 'NEW'}, {'phase': 'OPEN', 'reason': 'PUBLISH'})], *self.coordinator_says()]))
        if name != 'closed-configuration':
            return self.staged(touched)
        export, read = self.export(), self.tick()
        out = self.staged(touched, converged_export=export)
        due = first_due_for(self.checked_at())
        fill = {'<approved-first-due-unix-seconds>': str(due)}
        # The values the frozen operations set so far (never the values the check wants): a plan that sets another one, or
        # not all of them, refuses here.
        values = {'captured_at': read, 'roles': {r: {k: fill.get(v, v) for k, v in vs.items()} for r, vs in self.values.items()}}
        own = {n: {'deployment_id': e['latestDeployment']['id'], 'start_command': e['deploy']['startCommand']} for n, e in self.state['services'].items() if e['deploy'].get('startCommand') is not None}
        return {**out, 'backup_first_due_utc_seconds': due, 'converged_values': values, 'own_start_commands': {'captured_at': read, 'services': own}}

    # ---- the writer
    def binding(self, export):
        rows = {n: {'id': i, 'complete_names': True, 'names': self.names(n)} for n, i in self.run.m['target']['services'].items()}
        return canonical({**provision_operator.AUTHORIZED_TARGET, 'services': rows})

    def write_secrets(self, binding):
        """The writer's own preflight (names, rulebook, plan) on stand-in values for the names production has; its planned
        writes become the writer's state and join production's names. Values are digests of the names: none is a secret."""
        _, b = strict_json(binding, 'BINDING')
        c, names = credential_plan, {n: set(r['names']) for n, r in b['services'].items()}
        value = lambda role: sha(('rehearsal:' + '.'.join(role)).encode())  # noqa: E731
        have = {(s, n) for s, ns in names.items() for n in ns}
        exists = lambda role: bool(c.slots(role) & have)  # noqa: E731
        slot = {}
        for k in have & set(c.REQUIRED):
            slot[k] = value(c.role_of(k))
        for k, callers in c.CALLERS.items():
            if k in have:
                slot[k] = json.dumps({n: value(r) for n, r in callers.items() if exists(r) or r not in c.GENERATED})
        slot[c.LEDGER_MAP] = json.dumps({sha(value(r).encode()): c.grant(*g) for r, g in c.LEDGER.items() if exists(r)})
        slot[('backup-trigger', 'BACKUP_LAUNCH_ENABLED')] = '0'

        def read(service):
            return {**{n: slot.get((service, n), 'x') for n in names[service]},
                    'RAILWAY_PROJECT_ID': b['project_id'], 'RAILWAY_ENVIRONMENT_ID': b['environment_id'],
                    'RAILWAY_PROJECT_NAME': b['project_name'], 'RAILWAY_ENVIRONMENT_NAME': b['environment_name'],
                    'RAILWAY_SERVICE_ID': b['services'][service]['id'], 'RAILWAY_SERVICE_NAME': service}
        made = iter(range(10 ** 6))
        try:
            _, changes = provision_operator.preflight(
                b, read, lambda label: value(tuple(label.split(' ')[0].split('.', 1))), lambda: sha(b'%d' % next(made)))
        except (provision_operator.Refused, credential_plan.Refused):
            raise Refused('WRITER_PREFLIGHT') from None
        done = sorted('.'.join(k) for k in changes)
        for s, n in changes:
            self.state['services'][s]['variableNames'] = sorted(set(self.names(s)) | {n})
        self.run.d.writer_state = canonical({'status': 'COMPLETE_HOLD', 'completed_names': done, 'attempted_name': None})
        return len(done)

    # ---- one step
    def step(self, name):
        s, run, frozen = BY_NAME[name], self.run, self.frozen
        blockers = open_blockers(name)
        need(not blockers, 'OPEN_DECISIONS:' + ','.join(blockers))
        self.tick()
        onetime_free(run, name)
        step_ready(run if run.chain else None, frozen, run.m['kind'], name, self.now)
        ev, export = self.begin_evidence(name)
        facts, ids, notes = None, [], []
        for kind, e in ((s['pre'], ev), (s['pre_export'], export)):
            if e is not None:
                evidence_fits(e)
                ids.append(evidence_identity(e))
                note, facts = verify_facts(kind, e, run.d, frozen, step=name, ctx=run, now=self.now)
                notes.append(note)
        if export is not None:
            same_compliance(ev, export)
            every_compliance_row(ev, export, known_before(frozen, run))
        if s['pre'] == 'converge':
            facts = {**facts, 'converge_roles': converge_roles(converge_begin(ev, frozen, run, self.now)[0])}
        if name == CUSTODY_STEP:
            existing, new = custody_list(frozen_names(frozen))
            facts = {**facts, 'custody_confirmed': existing + new, 'main_tip': run.git.tip if run.git else ZERO[:40]}
        if s['kind'] == 'writer':
            data = self.binding(ev)
            binding_check(run, data, inventory=ev)
            facts = {**(facts or {}), 'planned_writes': self.write_secrets(data)}  # announced with READY, before the record
        self.tick()
        run.record(name, 'UNKNOWN', self.now, with_parts(facts, ids[1:]), ids[0] if ids else None, '; '.join(notes) or None)
        self.tick()
        note, facts = None, None if s['evidence'] is None else facts
        if s['evidence'] == 'production_readback' and run.git is None:
            # At freeze without a usable checkout: the merge proof is rehearsed at begin of production-branch-repoint.
            ids = shown_ids(s['evidence'], self.close_evidence(name))
            facts = with_ids({'readback_deployments': {n: i for _, n, i, _ in ids}}, ids)
        elif s['evidence']:
            ev = self.close_evidence(name)
            export = self.export() if name in CLOSE_TAKES_AN_EXPORT else None
            if export is not None:
                evidence_fits(export)
                for n in ('observer', 'coordinator') if 'coordinator' in ev.get('supervisor_logs', {}) else ():
                    ev['supervisor_logs'][n]['captured_at'] = self.tick()  # read after the export
            self.now = self.checked_at()
            six_hour_rule(run, name, self.now)
            if ev is not None:
                evidence_fits(ev)
            note, facts = verify_facts(s['evidence'], ev, run.d, frozen, step=name, ctx=run, now=self.now)
            if name in CLOSE_TAKES_AN_EXPORT:
                more = verify_facts('close_export', export, run.d, frozen, step=name, ctx=with_its_evidence(run, name, s['evidence'], ev, facts), now=self.now)
                note, facts = note + '; ' + more[0], both(facts, more[1])
        run.record(name, 'PASS', self.now, facts, None, note)

def rehearse(frozen, run=None, first='baseline', latches=(), git=None, now=None):
    """Rehearse every step of a sitting from `first` on (see above). run: the real run so far (None at freeze). latches:
    {latch id: run id} read by the caller. git: PlannedMerge, or None (freeze without the repository: the merge proof is
    then left out). Refuses NOT_READY:<step>:<code>; returns the rehearsed run."""
    need(frozen['kind'] == 'sitting', 'REHEARSAL_IS_FOR_A_SITTING')
    r = Rehearsal(frozen, RehearsedRun(frozen, run, latches, git), now or dt.datetime.now(dt.timezone.utc))
    for name in SITTING_STEPS[SITTING_STEPS.index(first):]:
        try:
            r.step(name)
        except (Refused, freeze_plan.Refused) as e:
            raise Refused('NOT_READY:' + name + ':' + str(e)) from None
        except Exception as e:  # noqa: BLE001 - a rehearsal that cannot run is never "ready"
            raise Refused('NOT_READY:' + name + ':REHEARSAL_FAILED:' + type(e).__name__) from None
    return r.run

def rehearse_at_freeze(frozen):
    """What is knowable at freeze: every step of the sitting on the frozen plan, and the merge proof if this checkout can
    answer it (the reviewed head and the fetched main are here). Returns what freeze_plan prints."""
    try:
        git = PlannedMerge(frozen['reviewed_head_commit'])
    except Refused as e:
        if str(e) != 'MERGE_COMMIT_UNVERIFIABLE':
            raise Refused('NOT_READY:merge:' + str(e)) from None
        git = None
    rehearse(frozen, git=git)
    return {'steps_rehearsed': len(SITTING_STEPS), 'merge_proof': 'REHEARSED' if git else
            'NOT_REHEARSED:this checkout has no fetched main or reviewed head; production-branch-repoint checks it'}

BASELINE_TOO_OLD = 'NOT_READY:production-branch-repoint:BASELINE_TOO_OLD_FOR_THE_STEPS_AHEAD'

def baseline_young_enough(run, now):
    at = last_full_comparison(run)
    return at is not None and now - at <= BASELINE_MAX_GAP - REPOINT_TIME_RESERVE

def repoint_readiness(run, frozen, now=None):
    """Before the first step that cannot be undone (before and after its typed confirmations): enough of the 6 h is left
    (REPOINT_TIME_RESERVE), and the whole rest of the sitting passes in rehearsal, on this run's own records, the one-time
    latches as they are and the fetched main as it is. Returns main's fetched tip (recorded: the merge must be newer)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    need(baseline_young_enough(run, now), BASELINE_TOO_OLD)
    need(not exists(run.d / 'writer-state.json'), 'NOT_READY:secret-provision:WRITER_STATE_ALREADY_PRESENT')
    latches = {}
    for n in ONE_TIME_STEPS:
        not_begun_elsewhere(run, n)
        lid = onetime_id(run, n)
        latches[lid] = run.ks.get_onetime(lid)
    try:
        git = PlannedMerge(frozen['reviewed_head_commit'])
    except Refused as e:
        raise Refused('NOT_READY:merge:' + str(e)) from None
    rehearse(frozen, run, CUSTODY_STEP, latches, git, now)
    return git.tip

def custody_list(names):
    """Round 15 (rt-nemesis unowned-surface:241; coordinator 13:26 PT list-and-confirm): every value the writer could
    ask for, from credential_plan.writer_asks (the ONE function the writer's preflight uses) with NOTHING readable:
    the runner cannot see which existing values are Sealed, so every existing credential the writer might have to ask
    for is listed, plus the operator-entered new values. Returns (existing, new) as 'service.NAME' strings."""
    roles = sorted({s for s, _ in credential_plan.REQUIRED | set(credential_plan.URLS)})
    existing, new = credential_plan.writer_asks({s: list(names.get(s, [])) for s in roles})
    return ['.'.join(k) for k in existing], ['.'.join(k) for k in new]

def frozen_names(frozen):
    return {s: p['variableNames'] for s, p in frozen['preserve'].items()}

def confirm_custody(labels, head):
    """One typed confirmation per value: HELD <service.NAME> <chain head>; anything else refuses (nothing begun)."""
    for x in labels:
        try:
            confirm('HELD ' + x + ' ' + head)
        except Refused as e:
            raise refused_with('CUSTODY_NOT_CONFIRMED:' + x, [{'the_question': credential_plan.about(str(e)), 'how': 'if you have this value at hand: the same command, given in a Terminal window, shows every '
                               'question once more. If you do not find it, or are not sure: do not go on to the writer, call the coordinator'}]) from None

def custody_confirmed(run):
    """The values confirmed held at production-branch-repoint begin (its UNKNOWN record), or None."""
    r = chain_record(run.chain, CUSTODY_STEP, 'UNKNOWN') if run is not None else None
    held = ((r or {}).get('facts') or {}).get('custody_confirmed') if r else None
    return set(held) if type(held) is list and all(type(x) is str for x in held) else None

ADMISSION_BASELINE_STALE = 'ADMISSION_BASELINE_STALE:RERUN_AS_A_NEW_ADMISSION_RUN'
ADMISSION_CAPACITY_STALE = 'ADMISSION_CAPACITY_STALE:RERUN_AS_A_NEW_ADMISSION_RUN'

# Round 18 (Andre, decision (a) of the round-18 brief): the steps whose PASS records that production, in full, was the
# expected state. closed-configuration's 6 hours count from the latest of them.
FULL_COMPARISON_STEPS = ('baseline', 'new-resources')

def six_hour_rule(run, name, now=None):
    """closed-configuration: BASELINE_STALE (sitting 1). Round 14 (Andre 08:36 PT "Then yes, it is."; rt-revenant
    stale-state-accepted admission_stale_reads): the admission step of an admission run refuses at begin and close,
    before and after the typed confirmation, when its baseline PASS or its capacity PASS is more than BASELINE_MAX_GAP
    (6 h) old: the founder GO must rest on reads of production at most 6 hours old. Recovery: a new admission run."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if name == 'closed-configuration':
        return baseline_fresh(run, now)
    if name == 'admission' and run is not None and run.m.get('kind') == 'admission':
        need(all([chain_state(run.chain).get(step) == 'PASS' for step in ('baseline', 'capacity')]), 'PREVIOUS_STEP_NOT_PASS')
        six_hours_of_admission(run, now)

def six_hours_of_admission(run, now):
    """The same of what an admission run has read so far, until its last step is PASS."""
    if chain_state(run.chain).get('admission') != 'PASS':
        for step, code in (('baseline', ADMISSION_BASELINE_STALE), ('capacity', ADMISSION_CAPACITY_STALE)):
            at = [r['at'] for r in run.chain if (r['step'], r['status']) == (step, 'PASS')]
            if at:
                within_six_hours(dt.datetime.fromisoformat(at[-1]), now, code)

def last_full_comparison(run):
    """The instant of the latest PASS that compared production in full (None if there is none)."""
    at = [r['at'] for r in (run.chain if run is not None else ()) if r['status'] == 'PASS' and r['step'] in FULL_COMPARISON_STEPS]
    return dt.datetime.fromisoformat(at[-1]) if at else None

def baseline_fresh(run, now=None):
    """BASELINE_STALE: at most BASELINE_MAX_GAP between the latest full comparison (round 18: baseline or new-resources)
    and now (begin AND close of closed-configuration, round 4: the no-pause block cannot pause after its start either)."""
    at = last_full_comparison(run)
    need(at is not None, 'PREVIOUS_STEP_NOT_PASS')
    within_six_hours(at, now or dt.datetime.now(dt.timezone.utc), BASELINE_STALE)

def clock_goes_on(run, now):
    """Round 22 (K34): at every begin and close, and as each PASS or UNKNOWN record is written: the clock is not behind the run's last record (its init, before the
    first). No allowance: every "later than" of this run rests on it. (now: an aware datetime.)"""
    clock_not_before(dt.datetime.fromisoformat(run.chain[-1]['at'] if run.chain else run.m['created_at']), now, limits_of(run))

def limits_of(run):
    """The instants after which this run cannot be completed any more, as far as they are known: [(what, instant)]."""
    state, out = chain_state(run.chain), []
    due = (chain_facts(run.chain, 'closed-configuration') or {}).get('first_due_utc_seconds')
    if is_int(due) and any([state.get(n) != 'PASS' for n in FIRST_DUE_STEPS]):
        out.append(('control-activation and schedule-activation must be closed one hour before the first due', dt.datetime.fromtimestamp(due, dt.timezone.utc) - FIRST_DUE_MARGIN))
    if run.m.get('kind') == 'sitting' and state.get('closed-configuration') != 'PASS' and last_full_comparison(run) is not None:
        out.append(('closed-configuration must be closed within 6 hours of the last full comparison', last_full_comparison(run) + BASELINE_MAX_GAP))
    return out

WHICH_CLOCK = 'IF_THE_NETWORK_SAYS_THE_SAME_TIME_WAIT_AND_NEVER_SET_IT'

def clock_not_before(last, now, limits=()):
    """Round 23 (N25, rt-nemesis clock_set_right): the run cannot know which of the two was wrong: the clock now (it is behind the network), or the clock when the last
    record was written (it was ahead, and is right now). Only the network says it. Setting a right clock to please this rule makes every later comparison with Railway wrong."""
    if now < last:
        wait, until = math.ceil((last - now).total_seconds()), last.replace(microsecond=0) + dt.timedelta(seconds=1)
        shown = {'utc': stamp(until), **({'america_los_angeles': until.astimezone(LA_TZ).strftime('%Y-%m-%d %H:%M:%S %Z')} if LA_TZ is not None else {})}
        costs = [{'if_you_wait': what, 'by_utc': stamp(at), 'left_then': '%d minutes' % ((at - until).total_seconds() // 60) if at > until else
                  'none: this run cannot be completed. Do not set the clock, change nothing on Railway and contact the coordinator'} for what, at in limits]
        raise refused_with('CLOCK_IS_BEHIND_THE_LAST_RECORD:' + ('WAIT_%d_SECONDS_AND_TRY_AGAIN' % wait if wait <= 120 else WHICH_CLOCK), [
            {'clock_now': now.isoformat(), 'last_record': last.isoformat(),
             'first': 'compare the clock of this computer with https://time.gov or a phone'},
            {'if_they_differ': 'this clock is wrong: turn on "Set time and date automatically" (System Settings), so that it shows the time of the network'},
            {'if_they_agree': 'this clock is right, and it was ahead when the last record was written. NEVER set it to another time than the network\'s: what Railway shows would then be older '
                              'than your steps, and they could not be closed. Wait until the time below', 'wait_until': shown,
             'afterwards': 'what you read, committed or deployed before that time counts as older than the last record: read it again then, and where the close asks for it, deploy once more (never the one-shot of compliance-commission)'},
            *costs, {'how': 'then give the same command again'}])

def within_six_hours(at, now, code):
    clock_not_before(at, now)
    need(now - at <= BASELINE_MAX_GAP, code)

def writer_argv(run, binding, binding_sha):
    # From the per-process snapshot (the bytes the manifest check hashed): no second read in this process. The
    # bootstrap, a separate process, reads both files once more and checks them against the manifest itself.
    for n in ('provision_operator.py', 'credential_plan.py'):
        need(sha(snap(ROOT / n)) == run.m['code'][n], 'WRITER_CODE_DRIFT:' + n)
    return [sys.executable, '-I', '-B', '-c', WRITER_BOOTSTRAP, str(ROOT), run.m['code']['provision_operator.py'],
            run.m['code']['credential_plan.py'], str(os.getpid()), '--apply', '--binding', binding,
            '--binding-sha256', binding_sha, '--state', str(run.d / 'writer-state.json'),
            *['--confirm-' + f for f in WRITER_FLAGS]]

WRITER_GRACE_SECONDS = 5

def _kill_group(p):
    """SIGTERM the writer's whole process group (its handler kills its in-flight CLI call's group), then SIGKILL."""
    for sig, grace in ((signal.SIGTERM, WRITER_GRACE_SECONDS), (signal.SIGKILL, None)):
        try:
            os.killpg(p.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            p.wait(timeout=grace)
            return
        except subprocess.TimeoutExpired:
            continue

WRITER_STOP_POLL_SECONDS = 0.1
STOP_DURING_WRITER = 'STOP_DURING_WRITER'

STOP_LOOK_PATIENCE_SECONDS = 2.0

def look_patiently(look):
    """A look after a record has landed: one that gets no answer is repeated for STOP_LOOK_PATIENCE_SECONDS."""
    end = time.monotonic() + STOP_LOOK_PATIENCE_SECONDS
    while True:
        try:
            return look()
        except Refused as e:
            if not no_answer(str(e)) or time.monotonic() >= end:
                raise
        time.sleep(WRITER_STOP_POLL_SECONDS)

class StopWatch:
    """The look for a stop every WRITER_STOP_POLL_SECONDS while the writer runs. Round 20: a look that gets no answer is repeated; no
    answer for STOP_LOOK_PATIENCE_SECONDS ends the writer (a stop could not be seen any more). Round 27: the disk only. A stop that only the key store took (a full disk) is not seen here: whoever gives it is
    told to press Ctrl-C in the writer's terminal. (Round 26 asked the key store from a second thread: descriptors, signals and the terminal had to be right for two at once.)"""
    def __init__(self, d):
        self.d, self.blind_since = d, None
    def look(self):
        if self.d is None:
            return
        try:
            seen = stop_sighted(self.d, STOP_DURING_WRITER) is not None
        except Refused:
            self.blind_since = self.blind_since or time.monotonic()
            need(time.monotonic() - self.blind_since < STOP_LOOK_PATIENCE_SECONDS, STOP_UNREADABLE)
            return
        self.blind_since = None
        need(not seen, STOP_DURING_WRITER)

def _wait_watching_stop(p, timeout, stop_dir):
    """Round 5: while the writer runs, a plain STOP file in the run directory (out of band, unlocked) ends it: the
    group is killed and the runner fails the step. Without a run directory this is a plain wait."""
    if stop_dir is None:
        return p.wait(timeout=timeout)
    deadline, watch = time.monotonic() + timeout, StopWatch(stop_dir)
    while True:
        watch.look()
        try:
            return p.wait(timeout=min(WRITER_STOP_POLL_SECONDS, max(0.0, deadline - time.monotonic())))
        except subprocess.TimeoutExpired:
            if time.monotonic() >= deadline:
                raise

# Round 23 (N17, rt-blackout q1_ready_window): READY says that the writer lived then. Right before the one-time latch and right before the head that names the record the
# runner asks it once more, over the two pipes there are: ASK <number>, and the writer, which waits for GO, answers HERE <number>. Until then nothing is begun.
WRITER_ANSWER_SECONDS = 5.0
_WRITER = [None]  # while on_ready runs for a writer that was started: the question to it (WriterQuestion)

def writer_lives():
    """Refuses, plainly, unless the writer this command started lives and answers now (nothing to ask where none was started)."""
    if _WRITER[0] is not None:
        _WRITER[0].ask()

class WriterQuestion:
    """ASK <number> to the writer, HERE <the same number> from it within WRITER_ANSWER_SECONDS. Anything else on the pipe is no answer: one that came too late
    for the question before stands there with that question's number."""
    def __init__(self, p, ready_r, go_w):
        self.p, self.ready_r, self.go_w, self.n = p, ready_r, go_w, 0
    def ask(self):
        self.n += 1
        want, got, end = b'HERE %d\n' % self.n, b'', time.monotonic() + WRITER_ANSWER_SECONDS
        if self.p.poll() is not None:
            raise self.refusal('IT_ENDED_BEFORE_ITS_START')
        try:
            os.write(self.go_w, b'ASK %d\n' % self.n)
        except BrokenPipeError:
            raise self.refusal('IT_ENDED_BEFORE_ITS_START') from None
        while got != want:
            if not select.select([self.ready_r], [], [], max(0.0, end - time.monotonic()))[0]:
                raise self.refusal('IT_DOES_NOT_ANSWER')
            chunk = os.read(self.ready_r, len(want) - len(got))
            if not chunk:
                raise self.refusal('IT_ENDED_BEFORE_ITS_START')
            got += chunk
            need(want.startswith(got), 'WRITER_READY_INVALID')
    @staticmethod
    def refusal(why):
        return refused_with('WRITER_PREFLIGHT_NOTHING_BEGUN:' + why, [{
            'writer': 'it got no GO and no value was written; the step is not begun',
            'how': 'give the same command again, in this run (Ctrl-C and Ctrl-Z reach the writer, not the runner). It asks for the hidden values again'}])

READY_LINE = re.compile(rb'READY (0|[1-9][0-9]{0,3})\n')

def group_gone(pid):
    """Whether no process of the writer's group is left. Only "there is none" is a yes; one that is a zombie, or may not be signalled, is there."""
    end = time.monotonic() + WRITER_GONE_SECONDS
    while True:
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            pass
        if time.monotonic() >= end:
            return False
        time.sleep(0.05)

WRITER_GONE_SECONDS = 2.0

def run_writer_process(args, timeout, on_ready=None, write_seconds=None):
    """Start the writer in its OWN process group (setpgid), made the terminal's foreground group when there is a
    terminal so its hidden prompts still work (a new session would lose the controlling terminal). Round 4: TERM/HUP/
    INT are blocked while the child is created, so a signal can only arrive once the Popen object exists; the child
    unblocks them before exec. Wait with a deadline; on timeout or on any exception (a trapped signal included) kill
    the whole group before returning. R14-Q1: with on_ready, the writer gets two pipes (--ready-fd it writes
    `READY <n>` to after its preflight, --go-fd it reads `GO` from); on_ready(n) runs with signals blocked and, when it
    returns True, GO is written; if on_ready raises, the pipe is closed (the writer exits without writing) and the
    group is killed. Round 15: `timeout` runs until READY; from GO the write phase has its own deadline,
    write_seconds(planned writes) (default writer_write_seconds). Round 22: a refusal carries `gone`, the result too: whether nothing of the writer's
    group is left, so that what its state file says now is its last word."""
    try:
        tty = sys.stdin.fileno() if sys.stdin is not None and sys.stdin.isatty() else None
    except (ValueError, OSError):
        tty = None
    def child():
        signal.pthread_sigmask(signal.SIG_UNBLOCK, TRAP)
        os.setpgid(0, 0)
        if tty is not None:
            old = signal.signal(signal.SIGTTOU, signal.SIG_IGN)
            try:
                os.tcsetpgrp(tty, os.getpgrp())
            finally:
                signal.signal(signal.SIGTTOU, old)
    # The run directory is the parent of the writer's --state file (the seam's signature stays (args, timeout)).
    stop_dir = Path(args[args.index('--state') + 1]).parent if '--state' in args[:-1] else None
    fds = []
    if on_ready is not None:
        ready_r, ready_w = os.pipe()
        go_r, go_w = os.pipe()
        fds = [ready_r, ready_w, go_r, go_w]
        args = list(args) + ['--ready-fd', str(ready_w), '--go-fd', str(go_r)]
    old_mask = signal.pthread_sigmask(signal.SIG_BLOCK, TRAP)
    p = None
    try:
        p = subprocess.Popen(args, preexec_fn=child, pass_fds=tuple(fds[1:3]) if fds else ())
        if fds:
            for fd in (ready_w, go_r):  # the writer's ends; round 27 (rt-splitsecond R26-SPLIT-3): a number that is closed belongs to nobody here any more
                fds.remove(fd)
                os.close(fd)
            rc = _wait_ready(p, timeout, stop_dir, ready_r, go_w, on_ready, write_seconds or writer_write_seconds)
        else:
            with interruptible():
                rc = _wait_watching_stop(p, timeout, stop_dir)
    except BaseException as e:
        if p is not None:
            _kill_group(p)
            e.gone = group_gone(p.pid)
        raise
    finally:
        for fd in fds:
            try:
                os.close(fd)
            except OSError:
                pass
        signal.pthread_sigmask(signal.SIG_SETMASK, old_mask)
        if tty is not None:
            old = signal.signal(signal.SIGTTOU, signal.SIG_IGN)
            try:
                os.tcsetpgrp(tty, os.getpgrp())
            except OSError:
                pass
            finally:
                signal.signal(signal.SIGTTOU, old)
    return types.SimpleNamespace(returncode=rc, gone=group_gone(p.pid))

def _wait_ready(p, timeout, stop_dir, ready_r, go_w, on_ready, write_seconds=None):
    """R14-Q1: wait for the writer, watching the STOP file and the deadline (interruptible windows of at most
    WRITER_STOP_POLL_SECONDS); the first complete `READY <n>` line runs on_ready (signals blocked) and answers GO.
    Anything else on the pipe refuses WRITER_READY_INVALID (the caller kills the group). Round 15 (rt-blackout
    partial-write-left:3654): READY after the preflight deadline refuses WRITER_TIMEOUT before on_ready (nothing is
    recorded, no latch, no GO); round 23: while on_ready runs, writer_lives asks this writer; when GO is answered a new deadline starts: write_seconds(n) for the n planned writes."""
    deadline, buf, answered, watch = time.monotonic() + timeout, b'', False, StopWatch(stop_dir)
    while True:
        watch.look()
        need(time.monotonic() < deadline, 'WRITER_TIMEOUT')
        with interruptible():
            readable = select.select([ready_r] if not answered else [], [], [], WRITER_STOP_POLL_SECONDS)[0]
        if readable:
            chunk = os.read(ready_r, 64)
            buf += chunk
            need(len(buf) <= 32, 'WRITER_READY_INVALID')
            if chunk and buf.endswith(b'\n'):
                m = READY_LINE.fullmatch(buf)
                need(m is not None, 'WRITER_READY_INVALID')
                need(time.monotonic() < deadline, 'WRITER_TIMEOUT')  # round 15: never record past the deadline
                n = int(m.group(1))
                _WRITER[0] = WriterQuestion(p, ready_r, go_w)
                try:
                    need(on_ready(n) is True, 'WRITER_NOT_RELEASED')
                finally:
                    _WRITER[0] = None
                deadline = time.monotonic() + (write_seconds or writer_write_seconds)(n)  # the write phase's own
                os.write(go_w, b'GO\n')
                answered = True
        rc = p.poll()
        if rc is not None:
            return rc

WRITER_SETTLE_SECONDS = 0.3

def launch_guard(run, name='secret-provision'):
    """Round 5, immediately before the writer (the only external action after a committed record): the run must not
    be stopped (chained STOP, plain STOP file, stop marker), the key-store head must still be this process's last
    record, and no signal may be pending; otherwise the caller ends the step FAIL + STOP without a launch."""
    # Settle window: an out-of-band STOP issued as the begin record lands (the plain STOP file takes no lock) is
    # seen before the launch; a STOP after this point is caught by the 0.1 s watch while the writer runs.
    time.sleep(WRITER_SETTLE_SECONDS)
    stop_seen(run, name, 'STOP_SEEN_BEFORE_WRITER', 'RUN_STOPPED_BEFORE_WRITER')
    last = run.chain[-1]
    need(run.ks.get_head(run.m['run_id']) == head_value(len(run.chain), run.chain.head_sha, last['status']),
         'CHAIN_HEAD_MOVED_BEFORE_WRITER')
    sig = take_pending()
    if sig is not None:
        raise Interrupted(sig)

def _run_writer(run, frozen, name, binding, binding_sha, pre_sha, pre, captured=None, ids=None):
    """R14-Q1 (brief item 3; rt-splitsecond toctou-window:3396): the writer is launched BEFORE anything is recorded.
    It runs its read-only preflight (every read, names check, hidden entry and the plan) and then reports
    `READY <planned writes>` on a pipe. Only then does the runner, in on_ready: check the run is not stopped and its
    head has not moved, take the one-time latch (round 18: first), append the UNKNOWN record (binding sha, planned
    writes), and answer GO. A writer that ends without READY has begun nothing: no record, no latch, no writer-state.json; begin refuses
    WRITER_PREFLIGHT_NOTHING_BEGUN:<rc> and the step can be begun again."""
    need(type(binding_sha) is str and HEX64.fullmatch(binding_sha) is not None, 'BINDING_SHA_MISSING')
    args = writer_argv(run, binding, binding_sha)
    launch_guard(run, name)
    budget = provision_operator.call_budget()
    begun = []

    def on_ready(writes):
        need(is_int(writes) and 0 <= writes <= budget['max_writes'], 'WRITER_READY_INVALID')
        if captured is not None:
            age = dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(canonical_instant(captured).replace('Z', '+00:00'))
            need(age <= inventory_max_age_at_ready(), 'INVENTORY_EXPIRED_AT_READY')  # nothing recorded, no latch
        launch_guard(run, name)  # not stopped, head unchanged, no signal pending: before anything is recorded
        take_onetime(run, name)
        run.append(name, 'UNKNOWN', evidence_sha=pre_sha, note=pre,
                   facts={**(ids or {}), 'binding_sha256': binding_sha, 'planned_writes': writes})
        begun.append(writes)
        sig = take_pending()
        if sig is not None:
            raise Interrupted(sig)
        with contextlib.suppress(Refused):  # round 20: a line nobody can see is no reason to end a step that took its latch
            show(json.dumps({'step': name, 'status': 'UNKNOWN', 'latch': 'taken', 'planned_writes': writes}))
        # An out-of-band STOP that landed with the record: no GO (the step then fails FAIL + STOP). Round 28 (rt-splitsecond R27-SPLIT-3): the last thing before GO; a terminal that holds the line above holds no look.
        look_patiently(run.ask_the_latch)  # round 26: a stop that only the key store took
        look_patiently(lambda: stop_seen(run, name, 'STOP_SEEN_BEFORE_GO', 'STEP_FAILED_STOPPED:' + name + ':RUN_STOPPED_BEFORE_GO'))
        look_patiently(lambda: still_here(run.d))  # round 22: the writer reserves its state file by path. Behind the look for a stop, which takes longer (round 28)
        sig = take_pending()
        if sig is not None:
            raise Interrupted(sig)
        run.writer_released = True
        return True

    ended = None
    try:
        ended = run_writer_process(args, timeout=writer_budget()['timeout_seconds'], on_ready=on_ready)
        rc = ended.returncode
    except Refused as e:
        if str(e) == STOP_DURING_WRITER and not begun:
            # Round 17: the 0.1 s watch saw the STOP file during the preflight. Nothing is begun, but the run is
            # stopped durably even if the file is gone by now. (Once begun, _begin's own handler does FAIL + STOP.)
            halt(run, name, 'STOP_SEEN', STOP_DURING_WRITER)
        # Round 22 (rules 28, 29): out of time, or an error of the runner's own while it waited. A STOP or a signal ends the step whatever the writer did.
        if not (run.writer_released and str(e) != STOP_DURING_WRITER and wrote_it_all(run, e)):
            raise
        ended, rc = e, 0
    if begun and rc != 0 and wrote_it_all(run, ended):
        rc = 0
    if not begun:
        if exists(run.d / 'writer-state.json'):
            # Only a writer that ignored the protocol could leave a state file without GO: stop, never retry.
            halt(run, name, 'WRITER_UNFINISHED', 'WRITER_STATE_WITHOUT_LATCH')
            raise Refused('WRITER_STATE_WITHOUT_LATCH_RUN_STOPPED')
        raise Refused('WRITER_PREFLIGHT_NOTHING_BEGUN:' + str(rc))
    if rc != 0:
        return _close_locked(run, frozen, name, 'FAIL', None, confirmed=True, reason='WRITER_EXIT_' + str(rc))
    # Round 22 (K15): the state file decides, not how the process ended: its last look at production is in it (COMPLETE_HOLD), and nothing replaces that word.
    # Round 20: the writer ended well. If its result cannot be read or recorded now, the step stays open: close it by hand. Round 21
    # (rt-blackout p2_stat): from here only what its state file SAYS can end the step, never a look that got no answer.
    run.writer_released = False
    try:
        writer_result(run, run.d)
    except Refused as e:
        if str(e) != 'WRITER_STATE_UNREADABLE':  # none at all right after its end is this command's own sight of a writer that did not finish (approved, Q1)
            return _close_locked(run, frozen, name, 'FAIL', None, confirmed=True, reason=str(e))
    return _close_locked(run, frozen, name, 'PASS', None, confirmed=True)

def close(d, name, result, evidence, frozen_path, confirmed=False, export=None):
    """Round 4: the whole close runs with TERM/HUP/INT blocked (delivered only at the typed confirmation, or found
    pending right after the run is verified), so a signal anywhere after the run is loaded, open_run included,
    closes the begun step FAIL and writes STOP. A refusal leaves the step open; a refusal while a signal is pending
    is a signal."""
    with Command(d, name) as seen:
        return _close(d, name, result, evidence, frozen_path, confirmed, seen, export)

def _close(d, name, result, evidence, frozen_path, confirmed, seen, export=None):
    run = None
    try:
        s = BY_NAME.get(name); need(s is not None, 'UNKNOWN_STEP')
        run, frozen, _, _ = open_run(d, frozen_path)
        seen.append(run)
        decisions_pinned(run, frozen)  # round 9: DECISIONS_CHANGED
        need(name in KIND_STEPS[run.m['kind']], 'STEP_NOT_IN_RUN_KIND')
        need(run.status(name) == 'UNKNOWN', 'STEP_NOT_OPEN')
        sig = take_pending()
        if sig is not None:
            raise Interrupted(sig)
        need(result in ('PASS', 'FAIL'), 'RESULT')
        if result == 'PASS' and s['kind'] == 'writer' and not exists(d / 'writer-state.json'):
            state_is_here(d)
            raise refused_with(STATE_MISSING, [{'file': 'writer-state.json', 'how': next_of(name, None)}])  # round 22 (L14): a file that is not there is no verdict
        if result == 'PASS':
            stop_seen(run, name, 'STOP_SEEN_AT_CLOSE')  # round 6b/17: durable before refusing
            # Round 11: after the STOP-file halt above; again at the PASS record under sitting 1's lock. A FAIL
            # close does not read sitting 1 (a FAIL is always allowed, like `stop`).
            sitting1_check(run, name)
            # Blockers are re-checked at close, from the same snapshot bytes the manifest check just hashed.
            blockers = open_blockers(name)
            need(not blockers, 'OPEN_DECISIONS:' + ','.join(blockers))
        return _close_locked(run, frozen, name, result, evidence, confirmed, export=export)
    except BaseException as e:
        end_or_leave(run, name, e)  # a refused close leaves the step open: fix the evidence and close again

def verify_close(kind, ev, run, frozen, name, raw_sha):
    """Round 6b: malformed close evidence is a refusal that leaves the step open (EVIDENCE_MALFORMED), never an
    exception that the close turns into FAIL + STOP (close evidence is never a guard kind)."""
    try:
        return verify_facts(kind, ev, run.d, frozen, step=name, ctx=run, evidence_sha=raw_sha)
    except Refused:
        raise
    except Exception as e:  # noqa: BLE001
        raise Refused('EVIDENCE_MALFORMED:' + type(e).__name__) from None

def _close_locked(run, frozen, name, result, evidence, confirmed, reason=None, typed=None, export=None):
    """typed (round 9): the decision fingerprints Andre typed at begin of decisions; a PASS close of decisions by
    hand (e.g. after a crash) asks for them again here, before the CLOSE confirmation."""
    s = BY_NAME[name]
    note, facts, ev_sha, ev, parts, ex = reason, None, None, None, [], None
    if result == 'PASS':
        clock_goes_on(run, dt.datetime.now(dt.timezone.utc))
    if result == 'PASS':
        # Round 13 (rt-inquisitor claim-falsified:1069): the rule of time FIRST, before any evidence is read, so a stale
        # sitting always sees the stop-and-contact refusal (again before and after the confirmation below).
        in_time(run, name)
    if result == 'PASS' and s['evidence'] == 'decisions':
        need(evidence is None, 'STEP_TAKES_NO_EVIDENCE')
        if typed is None:
            typed = confirm_decisions(decisions())
        note, facts = verify_facts('decisions', typed, run.d, frozen, step=name, ctx=run)
    elif result == 'PASS' and s['evidence']:
        if s['evidence'] == 'writer_state':
            need(evidence is None, 'STEP_TAKES_NO_EVIDENCE')
            note, facts = verify_facts(s['evidence'], None, run.d, frozen, step=name, ctx=run)
        else:
            need(evidence is not None, 'EVIDENCE_REQUIRED')
            ev, ev_sha, raw_sha = load_evidence_full(evidence, name, not nothing_to_commit(run, name))
            export_first(run, name, ev, frozen, evidence)
            note, facts = verify_close(s['evidence'], ev, run, frozen, name, raw_sha)
            # Round 18: identities only of evidence whose closed schema passed; still before anything is typed.
            parts = nested_exports(s['evidence'], ev)
            evidence_unused(run, [ev_sha, *parts], name)
            need(export is None or name in CLOSE_TAKES_AN_EXPORT, 'STEP_TAKES_NO_PRODUCTION_EXPORT')
            if name in CLOSE_TAKES_AN_EXPORT:
                need(export is not None, 'CLOSE_EXPORT_REQUIRED')
                ex, ex_sha = load_evidence(export)
                export_first(run, name, ex, frozen, export)
                more = verify_close('close_export', ex, with_its_evidence(run, name, s['evidence'], ev, facts), frozen, name, ex_sha)
                note, facts, parts = note + '; ' + more[0], both(facts, more[1]), [*parts, ex_sha]
                evidence_unused(run, [ex_sha], name)
            if s['evidence'] == 'repoint':
                confirm_replaced(run, facts['images'], facts.get('images_replaced') or {})  # round 21: before the note, which shows the digests
    if result == 'PASS':
        in_time(run, name)
    if not confirmed:
        show_doubts(run)
        if result == 'PASS':
            show_export_words(ex if ex is not None else ev if s['evidence'] in ('baseline', 'adopt') else next((ev[k] for k in NESTED_EXPORTS.get(s['evidence'], ()) if ev and k in ev), None))
            # Round 17 (class B): what the PASS will record (what was compared, what was not, the export's own
            # limitations, whose statement it is) is on the screen before it is confirmed.
            say(run.d, run, name, json.dumps({'step': name, 'pass_will_record': note}))
            show_facts(facts)
            unexplained = deployed_by_nobody(run, frozen, [*shown_ids_of(s['evidence'], ev), *(shown_ids_of('close_export', ex) if ex is not None else ())]) if ev is not None else ()
            if unexplained or asks_by_hand(run, name):
                nothing_by_hand(run, name, raw_sha, unexplained)
            if (facts or {}).get('committed_at') and name in COMMITTED_STEPS:  # behind that question, so that "answer no" means the last one
                show(json.dumps(about_the_commit_time(run, name, s['evidence'], ev, facts, ex)))
        with interruptible():
            confirm(f'CLOSE {name} {result} {run.head_code()}')
        if result == 'FAIL':
            # Round 18: a typed and accepted FAIL is durable before anything else happens (a kill cannot lose it).
            run.sighted('OPERATOR_FAIL:' + name, decided='OPERATOR_FAIL')
    if result == 'PASS':
        # Round 5 (check-then-confirm): every verifier runs again with the clock at the commit instant (D12 first
        # due, BASELINE_STALE, freshness windows, files on disk); a different outcome refuses and leaves the step open.
        in_time(run, name)  # round 12: the rule of time first (it names the stop-and-contact advice)
        if s['evidence'] == 'decisions':
            again = verify_facts('decisions', typed, run.d, frozen, step=name, ctx=run)
        elif s['evidence'] == 'writer_state':
            writer_state_to_disk(run.d)
            again = verify_facts(s['evidence'], None, run.d, frozen, step=name, ctx=run)
        elif s['evidence']:
            again = verify_close(s['evidence'], ev, run, frozen, name, raw_sha)
            if ex is not None:
                again = (again[0], both(again[1], verify_close('close_export', ex, with_its_evidence(run, name, s['evidence'], ev, again[1]), frozen, name, ex_sha)[1]))
        else:
            again = (note, facts)
        need(again[1] == facts, 'EVIDENCE_CHANGED_AT_CONFIRMATION')
        in_time(run, name)
    # A signal held since the confirmation is a signal (FAIL + STOP through the caller), on every PASS path.
    sig = take_pending()
    if sig is not None:
        raise Interrupted(sig)
    if result == 'FAIL':
        halt(run, name, 'OPERATOR_FAIL' if reason is None else 'WRITER_UNFINISHED', reason or '')
        run.later.append(({'step': name, 'status': 'FAIL', 'stop': True, **way_back(name)}, 1))
    else:
        run.append(name, 'PASS', evidence_sha=ev_sha, note=note, facts=with_parts(facts, parts))
        run.passed = name
        out = {**says_too_late(run), 'step': name, 'status': 'PASS', 'note': note, 'copy_now': COPY_NOW}
        if name == 'closed-configuration':
            # Round 11b (D12): the control/schedule-activation deadline, printed when the first due is recorded.
            out['control_schedule_activation_deadline'] = first_due_deadline((facts or {}).get('first_due_utc_seconds'))
        st = chain_state(run.chain)
        if run.m['kind'] == 'sitting' and all(st.get(n) == 'PASS' for n in SITTING_STEPS):
            # Round 10: the terminal state of sitting 1; admission is a separate admission run.
            out.update(run='SITTING1_COMPLETE', next='freeze_plan --kind admission on a fresh baseline, then init an '
                       'admission run in a new run directory with --sitting1 <this run directory>')
        run.later.append((out, None))
    return result

EXIT = {'PASS': 0, 'UNKNOWN': 0, 'FAIL': 2}
STOP_EXIT = {'STOPPED': 0, 'STOPPING': 3}  # round 22 (L4): 2 is a refusal: this `stop` stopped nothing. 3: it holds, and `stop` is to be given again

def main(argv=None):
    ap = credential_plan.Arguments(description=__doc__, allow_abbrev=False)
    sub = ap.add_subparsers(dest='cmd')
    for c in ('status', 'init', 'begin', 'close', 'stop'):
        p = sub.add_parser(c, allow_abbrev=False); p.add_argument('--run', required=True)
        if c in ('init', 'stop'):
            p.add_argument('--plan', required=c == 'init', help=None if c == 'init' else 'not needed: a run is stopped whatever became of its plan')
        if c == 'init':
            p.add_argument('--sitting1', help='admission run only (round 10): the completed sitting-1 run directory')
        if c in ('begin', 'close'):
            p.add_argument('step'); p.add_argument('--plan', required=True)
        if c == 'begin':
            p.add_argument('--binding')
            p.add_argument('--evidence', help='pre-check evidence, only for steps that need it')
            p.add_argument('--production-export', help='secret-commit and compliance-commission: the fresh production export, its own file')
        if c == 'close':
            p.add_argument('--result', required=True); p.add_argument('--evidence')
            p.add_argument('--production-export', help='from the repoint to the portal: the fresh production export, taken after the last deployment of the step; its own file')
    a = ap.parse_args(argv)
    if a.cmd is None:
        print('HOLD: sitting runner is dormant. Steps: ' + ', '.join(s['name'] for s in STEPS)); return 0
    d = run_dir(a.run, stopping=a.cmd == 'stop')
    if a.cmd == 'status':
        st = status(d)
        print(json.dumps(st, indent=1))
        if st['stopped'] is not False or st['stop_latch'].startswith('UNREADABLE') or st['chain'] not in ('VALID', 'BUSY'):
            return 2
        return 3 if 'BUSY' in (st['chain'], st.get('registry'), st.get('sitting1')) else 0
    if a.cmd == 'init':
        init(d, a.plan, a.sitting1); return 0
    if a.cmd == 'stop':
        return STOP_EXIT[stop(d)]
    if a.cmd == 'begin':
        return EXIT[begin(d, a.step, a.plan, a.binding, a.evidence, a.production_export)]
    return EXIT[close(d, a.step, a.result, a.evidence, a.plan, export=a.production_export)]

if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Refused as e:
        # Refusal text is escaped: no newline or control character from a file name or evidence reaches the terminal.
        for line in credential_plan.screen(str(e), getattr(e, 'more', ()), getattr(e, 'stands', None)):
            print(json.dumps(line), file=sys.stderr)
        print('SITTING_REFUSED: ' + credential_plan.shortened(safe_text(e), 300), file=sys.stderr); raise SystemExit(e.exit)
    except BaseException as e:  # noqa: BLE001 - no traceback paths, ever
        for line in credential_plan.screen('UNEXPECTED', ()):
            print(json.dumps(line), file=sys.stderr)
        print('SITTING_REFUSED: unexpected ' + type(e).__name__ + '; run status', file=sys.stderr)
        raise SystemExit(2)
