"""Shared types of the 2026 code harness (Lane G): rule table, findings and pins.

Imported by devtools/modern_code_check.py (the CLI), devtools/modern_code_supply.py (lock files, Dockerfiles, CI
workflows) and devtools/modern_code_guard.py (allowlist, approvers and snapshot compared with the base). Standard
library only. The checker loads these files by path from its own directory, so CI can run all of them from the BASE
commit (docs/ci.md, "2026 code harness").
"""

from __future__ import annotations

import re
from dataclasses import dataclass

SNIPPET_MAX = 240
RULE_ID = re.compile(r"^M\d+[a-z]?-[a-z0-9-]+$")

ERROR = "error"
WARN = "warn"
INFO = "info"


@dataclass(frozen=True)
class Rule:
    """One rule: its id, its class (error fails, warn and info never do) and the reason it exists."""

    rule_id: str
    severity: str
    why: str


RULES: dict[str, Rule] = {r.rule_id: r for r in (
    Rule("M0-parse", ERROR, "A Python file that does not parse cannot be checked; failing closed keeps an unreadable "
         "file from hiding any other finding."),
    Rule("M1-naive-utc", ERROR, "datetime.utcnow()/utcfromtimestamp() return NAIVE datetimes that every other API "
         "treats as local time, so a UTC instant is silently shifted by the host's offset (expiry, replay windows, "
         "ledger timestamps); deprecated since Python 3.12. Use datetime.now(UTC) / fromtimestamp(ts, UTC)."),
    Rule("M2-get-event-loop", ERROR, "asyncio.get_event_loop() outside a running loop warns on 3.12/3.13 and raises "
         "RuntimeError on 3.14 when no loop is set; it can also hand back a loop no one runs. Use asyncio.run() or, "
         "inside a coroutine, asyncio.get_running_loop()."),
    Rule("M3-removed-module", ERROR, "The module no longer exists on the locked interpreters (distutils, imp, "
         "asyncore, asynchat, smtpd: removed in 3.12; PEP 594's cgi, crypt, telnetlib, pipes and others and lib2to3: "
         "removed in 3.13; pkg_resources: removed in setuptools 82): the import fails at run time, and the code it "
         "guards has had no security fixes since."),
    Rule("M4-insecure-random", ERROR, "The random module is a Mersenne Twister: its output is predictable from 624 "
         "observed values, so a token, id, nonce, salt or secret drawn from it can be guessed. Use secrets "
         "(token_urlsafe, token_hex, choice, randbelow) or uuid.uuid4()."),
    Rule("M5-weak-hash", ERROR, "MD5 and SHA-1 have practical collisions; used for a signature, integrity check, "
         "password or token they can be forged. Use SHA-256 or better, or pass usedforsecurity=False to state the "
         "use is not a security one (also required on FIPS builds)."),
    Rule("M6-unsafe-yaml", ERROR, "yaml.load with the default/Full/Unsafe loader constructs arbitrary Python objects "
         "from the document (remote code execution on untrusted YAML; FullLoader had CVE-2020-1747 and "
         "CVE-2020-14343). Use yaml.safe_load or Loader=yaml.SafeLoader."),
    Rule("M7-tls-unverified", ERROR, "Turning off certificate or host-name verification (verify=False, "
         "ssl._create_unverified_context, CERT_NONE, check_hostname=False) lets anyone on the path read and change "
         "the traffic, credentials included."),
    Rule("M8-no-timeout", ERROR, "A network call without an explicit deadline can hang forever (requests, urlopen, "
         "socket.create_connection, http.client default to no timeout), tying up workers until the service stops "
         "answering; httpx's implicit 5 s is a library default, not a budget the caller chose. timeout=None is the "
         "same as none."),
    Rule("M9-shell", ERROR, "Running a command through a shell (shell=True, os.system, os.popen, subprocess."
         "getoutput, asyncio.create_subprocess_shell) turns any data in the command line into shell syntax: command "
         "injection. Pass an argument list. Banned outside a signed allowlist by the acceptance bar."),
    Rule("M10-eval-exec", ERROR, "eval()/exec() run their argument as code: any reachable data becomes code "
         "execution. Banned outside a signed allowlist by the acceptance bar."),
    Rule("M11-pickle", ERROR, "Unpickling (pickle/_pickle/cPickle/dill load, loads, Unpickler) executes code chosen "
         "by whoever wrote the bytes. Banned outside a signed allowlist by the acceptance bar."),
    Rule("M12-mktemp", ERROR, "tempfile.mktemp() returns a name without creating the file; another process can create "
         "it first (symlink race, CWE-377). Use mkstemp(), NamedTemporaryFile() or mkdtemp()."),
    Rule("M13-typing-alias", WARN, "typing.List/Dict/Tuple/Set/FrozenSet/Type/Deque/DefaultDict are deprecated "
         "aliases since 3.9 (PEP 585) and Optional/Union are superseded by X | None (PEP 604, 3.10). Not a security "
         "issue: a warning on new code only."),
    Rule("M14-float-money", WARN, "Binary floats cannot represent most decimal amounts (0.1 + 0.2 != 0.3), so money "
         "computed in float drifts by cents and does not reconcile with the ledger. Use Decimal or integer cents. "
         "A warning: the name is a heuristic."),
    Rule("M20-go-version", ERROR, "A go.mod `go` directive below 1.22 keeps the pre-1.22 for-loop semantics (one "
         "variable shared by every iteration: closures and goroutines see the last value) and targets toolchains "
         "past Go's security-support window."),
    Rule("M21-go-ioutil", ERROR, "io/ioutil is deprecated since Go 1.16 (its functions forward to io and os); new code "
         "on it is code written against a frozen API that staticcheck (SA1019) already flags."),
    Rule("M22-go-math-rand", ERROR, "math/rand (and math/rand/v2) is not a cryptographic generator: a token, key, "
         "nonce or id drawn from it can be predicted. Use crypto/rand."),
    Rule("M30-rust-edition", ERROR, "A crate below edition 2021 (or with no edition, which means 2015) builds with "
         "obsolete language rules (2018 module paths, pre-2021 closure captures and panic macros). Edition 2021 is "
         "reported as info only: 2024 is current, 2021 is supported."),
    Rule("M40-dep-pin", ERROR, "A dependency that is not pinned to one exact version (==, or a git commit) installs "
         "whatever the index serves on that day: an unreviewed release, a yanked one, or a hijacked one; builds stop "
         "being reproducible and the audit jobs audit something else than what runs."),
    Rule("M41-release-floor", ERROR, "A pinned release older than the configured floor has missed every fix since; "
         "checked for every lock the repo ships from (uv.lock upload-time; requirements*.txt, Cargo.lock, "
         "package-lock.json and go.mod go/toolchain lines through devtools/release_dates.json)."),
    Rule("M41-date-unknown", ERROR, "A pinned release whose date is neither in uv.lock nor in the committed snapshot "
         "devtools/release_dates.json cannot be held to the floor: a 2019 release would pass unseen. A pin ADDED or "
         "CHANGED since the base with no date fails in every mode; pre-existing undated pins are warnings (until the "
         "Q-G7 snapshot), and in CI (--ci / MODERN_CODE_CI=1) their number may not grow past the base's."),
    Rule("M42-image-digest", ERROR, "A Dockerfile FROM image named by tag (python:3.12-slim) is whatever the registry "
         "serves that day: a re-pushed or hijacked tag changes the shipped image with no diff. Pin @sha256:<digest> "
         "(a ${ARG} digest is accepted: the build passes it; an image that is wholly a build arg is not provable)."),
    Rule("M43-floating-toolchain", WARN, "A CI toolchain installed by channel (rustup ... stable/beta/nightly, "
         "dtolnay/rust-toolchain@stable) changes under the build every six weeks: the code CI passed is not the code "
         "built later, and a new lint or codegen bug lands unreviewed. Pin the version (e.g. 1.99.0)."),
    Rule("M44-image-tag", WARN, "A container run or pulled in CI by tag (registry:2) is a mutable reference: the same "
         "workflow can run a different, unreviewed image tomorrow. Pin image@sha256:<digest>."),
    Rule("M45-pip-no-hashes", WARN, "pip install -r <file> without --require-hashes (and a file with no --hash lines) "
         "installs whatever bytes the index serves for each pin: an exact version is not an exact artifact."),
    Rule("M46-go-version-skew", WARN, "A Go toolchain version in CI or a Dockerfile below the go/toolchain line of a "
         "go.mod builds with a release the module does not declare (older compiler, missed security fixes); keep "
         "them equal."),
)}


@dataclass(frozen=True)
class Finding:
    """One rule hit: the line it starts on and the last line of the construct (a call may span lines)."""

    rule: str
    path: str
    line: int
    end_line: int
    snippet: str
    detail: str

    @property
    def severity(self) -> str:
        """error, warn or info, from the rule (M30 at edition 2021 and M41 'unknown' are emitted as info; a detail
        starting ``warn: `` demotes an error-class rule to a warning, e.g. M41-date-unknown off CI)."""
        if self.detail.startswith("info: "):
            return INFO
        if self.detail.startswith("warn: "):
            return WARN
        return RULES[self.rule].severity

    def key(self) -> tuple[str, str, str]:
        """What an allowlist entry matches: rule, path and the stripped text of the first line."""
        return (self.rule, self.path, self.snippet)

    def render(self) -> str:
        """The printed form (failures in the HYGIENE form devtools/ci_annotate.py annotates)."""
        tag = "HYGIENE" if self.severity == ERROR else ("MODERN-WARN" if self.severity == WARN else "MODERN-INFO")
        return f"{tag} {self.rule} {self.path}:{self.line}: {self.detail}"


def snippet_of(lines: list[str], lineno: int) -> str:
    """The stripped text of a 1-based line, cut to SNIPPET_MAX characters (stable allowlist key)."""
    if 1 <= lineno <= len(lines):
        return lines[lineno - 1].strip()[:SNIPPET_MAX]
    return ""


@dataclass(frozen=True)
class Pin:
    """An exactly pinned registry package: where it is pinned and to what."""

    name: str
    version: str
    path: str
    line: int


def canonical(name: str) -> str:
    """PEP 503 normalised project name."""
    return re.sub(r"[-_.]+", "-", name).lower()

