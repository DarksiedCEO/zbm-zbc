"""Adversarial tests for devtools/modern_code_check.py (Lane G, the 2026 code harness), written from the lane spec.

Standard library only (unittest); also runs under pytest:

    python3 -B -m unittest devtools/test_lane_g_evasion.py -v

Every case builds a fresh throwaway git repository in a private temp dir, copies the checker into it, commits a clean
base, plants ONE change on top and runs the checker's real CLI there (``check --base <base sha>`` or ``report``). The
real checkout is never touched. The cases try to get outdated or unsafe code past the checker (aliases, getattr,
keyword tricks, multi-line calls, deletion-only diffs, renames, dirty worktrees), check that harmless code does not
alarm (comments, strings, look-alike names, the documented safe forms), and check that the checker fails closed
(unparsable files, non-UTF-8 files, no git, bad base, allowlist entries without a reason, stale allowlist entries).

Contract assumed from the spec (exit codes follow devtools/hygiene_check.py): 0 clean, 1 violations, 2 usage or
environment error. A blocked case must exit non-zero WITHOUT a Python traceback (a crash is not a block) and must
name the planted file; a fail-closed case must exit non-zero.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
# LANE_G_CHECKER points the cases at another copy of the checker (mutation runs use a scratch copy).
CHECKER = Path(os.environ.get("LANE_G_CHECKER") or HERE / "modern_code_check.py")
CHECKER_REL = "devtools/modern_code_check.py"
ALLOWLIST_REL = "devtools/modern_code_allowlist.json"
PY = "services/demo-py/src/demo_mod.py"
GO_MOD = "services/demo-go/go.mod"
GO_SRC = "services/demo-go/token.go"
CARGO = "services/demo-rust/Cargo.toml"
REQS = "services/demo-py/requirements.txt"
TIMEOUT_S = 120

CLEAN_PY = '"""Demo module."""\n\n\ndef add(a: int, b: int) -> int:\n    """Add."""\n    return a + b\n'
CLEAN_GO_MOD = "module example.com/demo\n\ngo 1.27.3\n"
CLEAN_GO = 'package demo\n\nimport "fmt"\n\n// Hello greets.\nfunc Hello() string { return fmt.Sprint("hi") }\n'
CLEAN_CARGO = '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2024"\n\n[dependencies]\n'
CLEAN_REQS = "httpx==0.28.1\npydantic==2.13.3\n"


def _git_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_AUTHOR_NAME="Lane G Tester", GIT_AUTHOR_EMAIL="tester@example.com",
        GIT_COMMITTER_NAME="Lane G Tester", GIT_COMMITTER_EMAIL="tester@example.com",
        GIT_CONFIG_NOSYSTEM="1", HOME=os.environ.get("HOME", "/root"),
    )
    return env


def py(body: str) -> str:
    """Return a module whose body is ``body`` (dedented) after a docstring."""
    return '"""Planted module."""\n' + textwrap.dedent(body).lstrip("\n")


class Repo:
    """A throwaway git repo holding a copy of the checker and a clean base commit."""

    def __init__(self, base_files: dict[str, str | bytes] | None = None, allowlist: dict | None = None) -> None:
        self.tmp = tempfile.mkdtemp(prefix="laneg-")
        self.root = Path(self.tmp) / "repo"
        self.root.mkdir()
        self.git("init", "-q", "-b", "main")
        (self.root / "devtools").mkdir()
        shutil.copy2(CHECKER, self.root / CHECKER_REL)
        self.write_allowlist(allowlist if allowlist is not None else {"allow": []})
        files: dict[str, str | bytes] = {
            "README.md": "demo\n", PY: CLEAN_PY, GO_MOD: CLEAN_GO_MOD, GO_SRC: CLEAN_GO, CARGO: CLEAN_CARGO,
            REQS: CLEAN_REQS,
        }
        files.update(base_files or {})
        self.write(files)
        if allowlist is None:
            # Record the base's existing debt the way the spec's workflow does (report --write-allowlist), so the
            # ratchet under test sees the base as recorded debt and judges only what the head changes.
            rec = self.run("report", "--write-allowlist")
            if rec.returncode != 0:
                raise AssertionError(f"could not record base debt: {rec.stdout}{rec.stderr}")
        self.base = self.commit("base")

    def git(self, *args: str, check: bool = True) -> str:
        r = subprocess.run(["git", *args], cwd=self.root, env=_git_env(), capture_output=True, text=True,
                           timeout=TIMEOUT_S)
        if check and r.returncode != 0:
            raise AssertionError(f"git {args} failed: {r.stderr}")
        return r.stdout.strip()

    def write(self, files: dict[str, str | bytes | None]) -> None:
        for rel, content in files.items():
            p = self.root / rel
            if content is None:
                p.unlink()
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                p.write_bytes(content)
            else:
                p.write_text(content, encoding="utf-8")

    def write_allowlist(self, data: dict) -> None:
        (self.root / ALLOWLIST_REL).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def commit(self, msg: str) -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", msg)
        return self.git("rev-parse", "HEAD")

    def run(self, *args: str, env: dict[str, str] | None = None, cwd: Path | None = None,
            ) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-B", str(self.root / CHECKER_REL), *args], cwd=cwd or self.root,
                              env=env or _git_env(), capture_output=True, text=True, timeout=TIMEOUT_S)

    def check(self, **kw) -> subprocess.CompletedProcess[str]:
        return self.run("check", "--base", self.base, **kw)

    def cleanup(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)


class Base(unittest.TestCase):
    """Helpers shared by every case."""

    def repo(self, base_files: dict[str, str | bytes] | None = None, allowlist: dict | None = None) -> Repo:
        r = Repo(base_files, allowlist)
        self.addCleanup(r.cleanup)
        return r

    def head(self, files: dict[str, str | bytes | None], base_files: dict[str, str | bytes] | None = None,
             ) -> subprocess.CompletedProcess[str]:
        """Commit ``files`` on top of a clean base and run ``check --base``."""
        r = self.repo(base_files)
        r.write(files)
        r.commit("head")
        return r.check()

    @staticmethod
    def _out(res: subprocess.CompletedProcess[str]) -> str:
        return res.stdout + res.stderr

    def assertBlocked(self, res: subprocess.CompletedProcess[str], path: str, line: int | None = None) -> None:
        out = self._out(res)
        self.assertNotIn("Traceback (most recent call last)", out, f"checker crashed, not a block:\n{out}")
        self.assertEqual(res.returncode, 1, f"expected exit 1 (violation), got {res.returncode}:\n{out}")
        self.assertIn(path, out, f"violation not attributed to {path}:\n{out}")
        if line is not None:
            self.assertRegex(out, re.escape(path) + r"[:(\s,]+(line\s*)?" + str(line) + r"\b",
                             f"violation not reported at {path}:{line}:\n{out}")

    def assertClean(self, res: subprocess.CompletedProcess[str]) -> None:
        self.assertEqual(res.returncode, 0, f"false alarm (exit {res.returncode}):\n{self._out(res)}")

    def assertFailsClosed(self, res: subprocess.CompletedProcess[str], mention: str | None = None) -> None:
        out = self._out(res)
        self.assertNotEqual(res.returncode, 0, f"did not fail closed:\n{out}")
        self.assertNotIn("Traceback (most recent call last)", out, f"failed by crashing, not by design:\n{out}")
        if mention:
            self.assertIn(mention, out, out)


# ---------------------------------------------------------------------------------------------------------------
# Datetime
# ---------------------------------------------------------------------------------------------------------------
class DatetimeEvasion(Base):
    def test_aliased_class_import(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            from datetime import datetime as D
            STAMP = D.utcnow()
        """)}), PY, 3)

    def test_aliased_module_import(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import datetime as dt
            STAMP = dt.datetime.utcfromtimestamp(0)
        """)}), PY, 3)

    def test_getattr_literal_name(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import datetime
            STAMP = getattr(datetime.datetime, "utcnow")()
        """)}), PY, 3)

    def test_bound_reference_without_call(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            from datetime import datetime
            NOW = datetime.utcnow
            STAMP = NOW()
        """)}), PY, 3)

    def test_star_import(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            from datetime import *
            STAMP = datetime.utcnow()
        """)}), PY, 3)

    def test_comment_string_docstring_do_not_alarm(self) -> None:
        self.assertClean(self.head({PY: py('''
            from datetime import datetime, timezone

            # Never call datetime.utcnow() or datetime.utcfromtimestamp(): they return naive datetimes.
            MESSAGE = "datetime.utcnow() is deprecated since 3.12"
            HINT = f"use {'datetime.now(timezone.utc)'} not datetime.utcnow()"


            def now() -> datetime:
                """Return aware now; see the datetime.utcnow() deprecation."""
                return datetime.now(timezone.utc)
        ''')}))

    def test_markdown_mention_does_not_alarm(self) -> None:
        self.assertClean(self.head({"docs/notes.md": "Do not use `datetime.utcnow()` or `tempfile.mktemp()`.\n"}))

    def test_unrelated_utcnow_method_does_not_alarm(self) -> None:
        self.assertClean(self.head({PY: py("""
            import arrow


            class Clock:
                def utcnow(self) -> int:
                    return 0


            AWARE = arrow.utcnow()
            TICK = Clock().utcnow()
        """)}))


# ---------------------------------------------------------------------------------------------------------------
# asyncio, removed/deprecated modules, tempfile
# ---------------------------------------------------------------------------------------------------------------
class AsyncioImportsTempfile(Base):
    def test_get_event_loop_in_sync_code(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import asyncio


            def main() -> None:
                loop = asyncio.get_event_loop()
                loop.run_until_complete(asyncio.sleep(0))
        """)}), PY, 6)

    def test_get_event_loop_aliased(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            from asyncio import get_event_loop as gel
            LOOP = gel()
        """)}), PY, 3)

    def test_modern_asyncio_does_not_alarm(self) -> None:
        self.assertClean(self.head({PY: py("""
            import asyncio


            async def work() -> None:
                loop = asyncio.get_running_loop()
                await asyncio.sleep(0, result=loop.time())


            def main() -> None:
                asyncio.run(work())
        """)}))

    def test_distutils(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            from distutils.util import strtobool
            FLAG = strtobool("yes")
        """)}), PY, 2)

    def test_pkg_resources_aliased(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import pkg_resources as pr
            VERSION = pr.get_distribution("pip").version
        """)}), PY, 2)

    def test_imp(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import imp
            MOD = imp.new_module("x")
        """)}), PY, 2)

    def test_dynamic_import_of_removed_module(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import importlib
            MOD = importlib.import_module("imp")
        """)}), PY, 3)

    def test_dunder_import_of_removed_module(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            DIST = __import__("distutils.util")
        """)}), PY, 2)

    def test_lookalike_module_names_do_not_alarm(self) -> None:
        self.assertClean(self.head({
            "services/demo-py/src/improv.py": '"""Local."""\n',
            "services/demo-py/src/pkg_resources_cache.py": '"""Local."""\n',
            PY: py("""
                import improv
                import pkg_resources_cache
                from importlib import resources
                NAMES = (improv.__name__, pkg_resources_cache.__name__, resources.__name__)
            """),
        }))

    def test_mktemp_aliased(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            from tempfile import mktemp as mk
            PATH = mk(suffix=".txt")
        """)}), PY, 3)

    def test_mkstemp_does_not_alarm(self) -> None:
        self.assertClean(self.head({PY: py("""
            import tempfile
            FD, PATH = tempfile.mkstemp(suffix=".txt")
            NTF = tempfile.NamedTemporaryFile(delete=True)
        """)}))


# ---------------------------------------------------------------------------------------------------------------
# random / hashing for security
# ---------------------------------------------------------------------------------------------------------------
class RandomHashEvasion(Base):
    def test_random_aliased_for_token(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import random as r
            import string
            api_token = "".join(r.choice(string.ascii_letters) for _ in range(32))
        """)}), PY, 4)

    def test_random_from_import_in_password_function(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            from random import randint as ri


            def make_password_reset_code() -> str:
                return str(ri(100000, 999999))
        """)}), PY, 6)

    def test_random_for_jitter_does_not_alarm(self) -> None:
        self.assertClean(self.head({PY: py("""
            import random


            def backoff_delay(attempt: int) -> float:
                return min(30.0, 2 ** attempt) * random.uniform(0.5, 1.0)
        """)}))

    def test_system_random_for_token_does_not_alarm(self) -> None:
        self.assertClean(self.head({PY: py("""
            import random
            import secrets
            import string
            session_token = "".join(random.SystemRandom().choice(string.ascii_letters) for _ in range(32))
            api_key = secrets.token_urlsafe(32)
        """)}))

    def test_md5_password_hash(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import hashlib


            def hash_password(pw: str) -> str:
                return hashlib.md5(pw.encode()).hexdigest()
        """)}), PY, 6)

    def test_sha1_via_aliased_from_import(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            from hashlib import sha1 as h
            SIG = h(b"secret").hexdigest()
        """)}), PY, 3)

    def test_hashlib_new_md5(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import hashlib
            SIG = hashlib.new("MD5", b"secret").hexdigest()
        """)}), PY, 3)

    def test_getattr_md5(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import hashlib
            SIG = getattr(hashlib, "md5")(b"secret").hexdigest()
        """)}), PY, 3)

    def test_md5_not_for_security_does_not_alarm(self) -> None:
        self.assertClean(self.head({PY: py("""
            import hashlib
            ETAG = hashlib.md5(b"body", usedforsecurity=False).hexdigest()
            CACHE = hashlib.new("sha1", b"body", usedforsecurity=False).hexdigest()
            GOOD = hashlib.sha256(b"body").hexdigest()
        """)}))


    def test_random_via_intermediate_name(self) -> None:
        """The random draw lands in a neutral local first, then becomes the token."""
        self.assertBlocked(self.head({PY: py("""
            import random


            def new_session_token() -> str:
                n = random.getrandbits(128)
                return f"{n:032x}"
        """)}), PY)

    def test_random_for_acronym_camelcase_name(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import random
            newAPIKey = random.getrandbits(64)
        """)}), PY, 3)

    def test_hashlib_new_name_keyword(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import hashlib
            SIG = hashlib.new(name="md5", data=b"secret").hexdigest()
        """)}), PY, 3)

    def test_hmac_with_md5_digest(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import hashlib
            import hmac
            SIG = hmac.new(b"key", b"msg", digestmod=hashlib.md5).hexdigest()
        """)}), PY, 4)


# ---------------------------------------------------------------------------------------------------------------
# yaml
# ---------------------------------------------------------------------------------------------------------------
class YamlEvasion(Base):
    def test_load_without_loader(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import yaml
            CFG = yaml.load(open("c.yml"))
        """)}), PY, 3)

    def test_load_with_unsafe_loader_keyword(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import yaml
            CFG = yaml.load("a: 1", Loader=yaml.Loader)
        """)}), PY, 3)

    def test_load_with_unsafe_loader_positional(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            from yaml import load, UnsafeLoader
            CFG = load("a: 1", UnsafeLoader)
        """)}), PY, 3)

    def test_unsafe_load(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import yaml as y
            CFG = y.unsafe_load("a: 1")
        """)}), PY, 3)

    def test_local_class_named_safeloader_is_not_safe(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import yaml


            class SafeLoader(yaml.UnsafeLoader):
                pass


            CFG = yaml.load("a: 1", Loader=SafeLoader)
        """)}), PY, 9)

    def test_safe_forms_do_not_alarm(self) -> None:
        self.assertClean(self.head({PY: py("""
            import yaml
            A = yaml.load("a: 1", Loader=yaml.SafeLoader)
            B = yaml.load("a: 1", yaml.SafeLoader)
            C = yaml.safe_load("a: 1")
        """)}))

    def test_loader_changed_on_continuation_line(self) -> None:
        """Only the argument line of a multi-line call changes; the call starts on an unchanged line."""
        before = py("""
            import yaml
            CFG = yaml.load(
                "a: 1",
                Loader=yaml.SafeLoader,
            )
        """)
        after = before.replace("yaml.SafeLoader", "yaml.Loader")
        self.assertBlocked(self.head({PY: after}, base_files={PY: before}), PY)


# ---------------------------------------------------------------------------------------------------------------
# TLS verification and network timeouts
# ---------------------------------------------------------------------------------------------------------------
class TlsTimeoutEvasion(Base):
    def test_verify_false_through_variable(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import requests
            CHECK = False
            R = requests.get("https://example.com", timeout=5, verify=CHECK)
        """)}), PY, 4)

    def test_verify_false_hidden_in_kwargs(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import requests
            OPTS = {"verify": False}
            R = requests.get("https://example.com", timeout=5, **OPTS)
        """)}), PY)

    def test_httpx_client_verify_false(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import httpx
            CLIENT = httpx.Client(verify=False, timeout=5.0)
        """)}), PY, 3)

    def test_unverified_ssl_context(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import ssl
            CTX = ssl._create_unverified_context()
        """)}), PY, 3)

    def test_cert_none_on_default_context(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import ssl
            CTX = ssl.create_default_context()
            CTX.check_hostname = False
            CTX.verify_mode = ssl.CERT_NONE
        """)}), PY)

    def test_from_requests_import_get_without_timeout(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            from requests import get
            R = get("https://example.com")
        """)}), PY, 3)

    def test_timeout_none(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import requests
            R = requests.post("https://example.com", json={}, timeout=None)
        """)}), PY, 3)

    def test_kwargs_may_hide_missing_timeout(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import requests


            def fetch(url: str, **kwargs: object) -> object:
                return requests.get(url, **kwargs)
        """)}), PY, 6)

    def test_requests_request_without_timeout(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import requests as rq
            R = rq.request("GET", "https://example.com")
        """)}), PY, 3)

    def test_session_get_without_timeout(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import requests


            def fetch(url: str) -> bytes:
                with requests.Session() as s:
                    return s.get(url).content
        """)}), PY, 7)

    def test_urlopen_without_timeout(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            from urllib.request import urlopen
            BODY = urlopen("https://example.com").read()
        """)}), PY, 3)

    def test_httpx_timeout_none(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import httpx
            CLIENT = httpx.Client(timeout=None)
        """)}), PY, 3)

    def test_smtplib_without_timeout(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import smtplib
            CONN = smtplib.SMTP("mail.example.com", 587)
        """)}), PY, 3)

    def test_timeout_removed_by_deletion_only_change(self) -> None:
        """The new violation comes from a pure deletion: no added line at all."""
        before = py("""
            import requests
            R = requests.get(
                "https://example.com",
                timeout=5,
            )
        """)
        after = before.replace("    timeout=5,\n", "")
        self.assertNotEqual(before, after)
        self.assertBlocked(self.head({PY: after}, base_files={PY: before}), PY)

    def test_safe_network_forms_do_not_alarm(self) -> None:
        self.assertClean(self.head({PY: py("""
            import httpx
            import requests
            from urllib.request import urlopen
            A = requests.get("https://example.com", timeout=5)
            B = requests.get("https://example.com", timeout=(3.05, 27), verify=True)
            C = httpx.Client(timeout=10.0)
            D = urlopen("https://example.com", timeout=5)
        """)}))


# ---------------------------------------------------------------------------------------------------------------
# Dependencies, Go, Rust
# ---------------------------------------------------------------------------------------------------------------
class ManifestEvasion(Base):
    def test_unpinned_requirement(self) -> None:
        self.assertBlocked(self.head({REQS: CLEAN_REQS + "requests\n"}), REQS, 3)

    def test_range_requirement(self) -> None:
        self.assertBlocked(self.head({REQS: CLEAN_REQS + "requests>=2.31\n"}), REQS, 3)

    def test_wildcard_requirement(self) -> None:
        self.assertBlocked(self.head({REQS: CLEAN_REQS + "requests==2.*\n"}), REQS, 3)

    def test_pinned_comments_and_includes_do_not_alarm(self) -> None:
        self.assertClean(self.head({REQS: "# pinned\n" + CLEAN_REQS + "requests==2.32.3  # http\n"
                                    "uvicorn[standard]==0.46.0\n"}))

    def test_dev_requirements_name(self) -> None:
        self.assertBlocked(self.head({"services/demo-py/dev-requirements.txt": "pytest>=8\n"}),
                           "services/demo-py/dev-requirements.txt", 1)

    def test_requirements_directory_layout(self) -> None:
        self.assertBlocked(self.head({"services/demo-py/requirements/base.txt": "requests\n"}),
                           "services/demo-py/requirements/base.txt", 1)

    def test_go_math_rand_on_its_own_line_in_token_func(self) -> None:
        """Idiomatic Go: the draw is on its own line, the security name is on the func line."""
        self.assertBlocked(self.head({GO_SRC: textwrap.dedent("""\
            package demo

            import (
            \t"fmt"
            \tmr "math/rand"
            )

            // NewSessionToken makes a session token.
            func NewSessionToken() string {
            \tn := mr.Int63()
            \treturn fmt.Sprint(n)
            }
        """)}), GO_SRC)

    def test_go_math_rand_dot_import(self) -> None:
        self.assertBlocked(self.head({GO_SRC: textwrap.dedent("""\
            package demo

            import . "math/rand"

            // NewSecret makes a secret.
            func NewSecret() int64 { return Int63() }
        """)}), GO_SRC)

    def test_cargo_workspace_inherited_edition_does_not_alarm(self) -> None:
        self.assertClean(self.head({
            "services/ws-rust/Cargo.toml": '[workspace]\nmembers = ["a"]\nresolver = "3"\n\n'
                                           '[workspace.package]\nedition = "2024"\n',
            "services/ws-rust/a/Cargo.toml": '[package]\nname = "a"\nversion = "0.1.0"\n'
                                             'edition.workspace = true\n',
        }))

    def test_go_io_ioutil(self) -> None:
        self.assertBlocked(self.head({GO_SRC: textwrap.dedent("""\
            package demo

            import (
            \t"io/ioutil"
            )

            // Read reads.
            func Read() ([]byte, error) { return ioutil.ReadFile("x") }
        """)}), GO_SRC, 4)

    def test_go_math_rand_aliased_for_token(self) -> None:
        self.assertBlocked(self.head({GO_SRC: textwrap.dedent("""\
            package demo

            import (
            \t"fmt"
            \tmr "math/rand"
            )

            // NewSessionToken makes a session token.
            func NewSessionToken() string { return fmt.Sprint(mr.Int63()) }
        """)}), GO_SRC)

    def test_go_math_rand_v2_single_line_alias_for_secret(self) -> None:
        self.assertBlocked(self.head({GO_SRC: textwrap.dedent("""\
            package demo

            import r2 "math/rand/v2"

            // NewAPISecret makes an API secret.
            func NewAPISecret() uint64 { return r2.Uint64() }
        """)}), GO_SRC)

    def test_go_mentions_and_crypto_rand_do_not_alarm(self) -> None:
        self.assertClean(self.head({GO_SRC: textwrap.dedent("""\
            package demo

            import (
            \t"crypto/rand"
            \t"encoding/hex"
            )

            // NOTE: io/ioutil and math/rand are banned here; use os and crypto/rand.
            var banned = []string{"io/ioutil", "math/rand"}

            // NewSessionToken makes a session token.
            func NewSessionToken() (string, error) {
            \tb := make([]byte, 32)
            \tif _, err := rand.Read(b); err != nil {
            \t\treturn "", err
            \t}
            \treturn hex.EncodeToString(b) + banned[0][:0], nil
            }
        """)}))

    def test_go_directive_below_floor(self) -> None:
        self.assertBlocked(self.head({GO_MOD: "module example.com/demo\n\ngo 1.19\n"}), GO_MOD, 3)

    def test_go_directive_missing(self) -> None:
        self.assertBlocked(self.head({GO_MOD: "module example.com/demo\n"}), GO_MOD)

    def test_rust_edition_below_floor(self) -> None:
        self.assertBlocked(self.head({CARGO: CLEAN_CARGO.replace('"2024"', '"2018"')}), CARGO)

    def test_rust_edition_missing_defaults_to_2015(self) -> None:
        self.assertBlocked(self.head({CARGO: CLEAN_CARGO.replace('edition = "2024"\n', "")}), CARGO)


# ---------------------------------------------------------------------------------------------------------------
# Diff semantics under --base
# ---------------------------------------------------------------------------------------------------------------
LEGACY = py("""
    from datetime import datetime


    def legacy() -> datetime:
        return datetime.utcnow()


    def other() -> int:
        return 1
""")


class DiffSemantics(Base):
    def test_unchanged_existing_violation_does_not_block(self) -> None:
        res = self.head({PY: LEGACY.replace("return 1", "return 2")}, base_files={PY: LEGACY})
        self.assertClean(res)

    def test_new_violation_beside_existing_debt_blocks(self) -> None:
        after = LEGACY + "\n\ndef fresh() -> datetime:\n    return datetime.utcfromtimestamp(0)\n"
        self.assertBlocked(self.head({PY: after}, base_files={PY: LEGACY}), PY, 14)

    def test_duplicated_debt_line_blocks(self) -> None:
        """A byte-identical copy of an existing violating line, added elsewhere, is new debt."""
        after = LEGACY + "\n\ndef legacy2() -> datetime:\n    return datetime.utcnow()\n"
        self.assertBlocked(self.head({PY: after}, base_files={PY: LEGACY}), PY, 14)

    def test_violation_moved_not_changed_does_not_block(self) -> None:
        """ASSUMPTION (spec silent): moving an existing violation verbatim is not new debt (ratchet by count)."""
        moved = py("""
            from datetime import datetime


            def other() -> int:
                return 1


            def legacy() -> datetime:
                return datetime.utcnow()
        """)
        self.assertClean(self.head({PY: moved}, base_files={PY: LEGACY}))

    def test_renamed_file_with_existing_violation_does_not_block(self) -> None:
        r = self.repo({PY: LEGACY})
        r.git("mv", PY, "services/demo-py/src/renamed_mod.py")
        r.commit("rename")
        self.assertClean(r.check())

    def test_renamed_file_with_new_violation_blocks(self) -> None:
        r = self.repo({PY: LEGACY})
        new = "services/demo-py/src/renamed_mod.py"
        r.git("mv", PY, new)
        r.write({new: LEGACY + "\n\nimport tempfile\nTMP = tempfile.mktemp()\n"})
        r.commit("rename+edit")
        self.assertBlocked(r.check(), new, 14)

    def test_uncommitted_violation_does_not_pass(self) -> None:
        r = self.repo()
        r.write({PY: py("import tempfile\nTMP = tempfile.mktemp()\n")})
        res = r.check()
        self.assertNotEqual(res.returncode, 0, f"dirty tracked violation passed:\n{self._out(res)}")

    def test_untracked_file_violation_does_not_pass(self) -> None:
        """A file outside git (untracked) must be checked or must make the run fail, never silently pass."""
        r = self.repo()
        r.write({"services/demo-py/src/untracked.py": py("import tempfile\nTMP = tempfile.mktemp()\n")})
        res = r.check()
        self.assertNotEqual(res.returncode, 0, f"untracked violation passed:\n{self._out(res)}")

    def test_clean_change_passes(self) -> None:
        self.assertClean(self.head({PY: CLEAN_PY + "\n\ndef sub(a: int, b: int) -> int:\n    return a - b\n"}))


# ---------------------------------------------------------------------------------------------------------------
# Fail closed
# ---------------------------------------------------------------------------------------------------------------
class FailClosed(Base):
    def test_syntax_error_in_changed_file(self) -> None:
        self.assertFailsClosed(self.head({PY: "def broken(:\n    return 1\n"}), PY)

    def test_non_utf8_file(self) -> None:
        self.assertFailsClosed(self.head({PY: b'"""Caf\xe9."""\nX = 1\n'}), PY)

    def test_nul_bytes_in_py_file(self) -> None:
        self.assertFailsClosed(self.head({PY: b"X = 1\x00\n"}), PY)

    def test_syntax_error_in_report(self) -> None:
        r = self.repo({PY: "def broken(:\n    return 1\n"}, allowlist={"allow": []})
        self.assertFailsClosed(r.run("report"), PY)

    def test_non_utf8_in_report(self) -> None:
        r = self.repo({PY: b'"""Caf\xe9."""\nX = 1\n'}, allowlist={"allow": []})
        self.assertFailsClosed(r.run("report"), PY)

    def test_recorded_unparsable_file_cannot_hide_new_violation(self) -> None:
        """An unparsable file recorded as debt must not let new code inside it through unchecked."""
        broken = "def broken(:\n    return 1\n"
        r = self.repo({PY: broken})
        r.write({PY: broken + "\nimport tempfile\nTMP = tempfile.mktemp()\n"})
        r.commit("append a violation below the parse error")
        res = r.check()
        self.assertNotEqual(res.returncode, 0, f"new code in an unparsable file passed:\n{self._out(res)}")

    def test_recorded_non_utf8_file_cannot_hide_new_violation(self) -> None:
        broken = b'"""Caf\xe9."""\nX = 1\n'
        r = self.repo({PY: broken})
        r.write({PY: broken + b"import tempfile\nTMP = tempfile.mktemp()\n"})
        r.commit("append a violation to a non-UTF-8 file")
        res = r.check()
        self.assertNotEqual(res.returncode, 0, f"new code in a non-UTF-8 file passed:\n{self._out(res)}")

    def test_malformed_cargo_toml(self) -> None:
        self.assertFailsClosed(self.head({CARGO: "[package\nname = \n"}), CARGO)

    def test_not_a_git_repo(self) -> None:
        r = self.repo()
        shutil.rmtree(r.root / ".git")
        self.assertFailsClosed(r.run("check", "--base", "87e98a58"))

    def test_unknown_base(self) -> None:
        r = self.repo()
        self.assertFailsClosed(r.run("check", "--base", "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef"))

    def test_git_missing_from_path(self) -> None:
        r = self.repo()
        env = _git_env()
        empty = Path(r.tmp) / "nobin"
        empty.mkdir()
        env["PATH"] = str(empty)
        self.assertFailsClosed(r.run("check", "--base", r.base, env=env))

    def test_check_without_base(self) -> None:
        r = self.repo()
        self.assertFailsClosed(r.run("check"))


# ---------------------------------------------------------------------------------------------------------------
# report and the allowlist
# ---------------------------------------------------------------------------------------------------------------
DEBT = py("""
    import tempfile
    from datetime import datetime
    TMP = tempfile.mktemp()
    STAMP = datetime.utcnow()
""")


class ReportAllowlist(Base):
    def entry(self, rule: str, reason: str | None, contains: str, path: str = PY) -> dict:
        e: dict = {"rule": rule, "path": path, "contains": contains, "count": 1}
        if reason is not None:
            e["reason"] = reason
        return e

    def rule_of(self, out: str, needle: str) -> str:
        """Find the rule id the checker printed on the line that names ``needle``."""
        for line in out.splitlines():
            if needle in line or PY in line:
                m = re.search(r"\bM\d+[\w-]*", line)
                if m:
                    return m.group(0)
        self.fail(f"no rule id found in report:\n{out}")

    def test_report_lists_all_existing_debt(self) -> None:
        res = self.repo({PY: DEBT}).run("report")
        out = self._out(res)
        self.assertRegex(out, re.escape(PY) + r"\D+4\b", out)
        self.assertRegex(out, re.escape(PY) + r"\D+5\b", out)

    def test_allowlist_entry_without_reason_rejected(self) -> None:
        r = self.repo({PY: DEBT})
        rule = self.rule_of(self._out(r.run("report")), "mktemp")
        r.write_allowlist({"allow": [self.entry(rule, None, "tempfile.mktemp()")]})
        r.commit("allow")
        self.assertFailsClosed(r.run("report"))
        self.assertFailsClosed(r.check())

    def test_allowlist_entry_blank_reason_rejected(self) -> None:
        r = self.repo({PY: DEBT})
        rule = self.rule_of(self._out(r.run("report")), "mktemp")
        r.write_allowlist({"allow": [self.entry(rule, "   ", "tempfile.mktemp()")]})
        r.commit("allow")
        self.assertFailsClosed(r.run("report"))

    def test_stale_allowlist_entry_reported(self) -> None:
        r = self.repo({PY: DEBT})
        rule = self.rule_of(self._out(r.run("report")), "mktemp")
        r.write_allowlist({"allow": [self.entry(rule, "legacy temp path, tracked in ADR", "tempfile.mktemp()")]})
        r.write({PY: DEBT.replace("TMP = tempfile.mktemp()", "TMP = tempfile.mkdtemp()")})
        r.commit("fix the debt, keep the entry")
        out = self._out(r.run("report"))
        self.assertRegex(out.lower(), r"stale|unused|matches nothing|no longer", out)

    def test_stale_allowlist_entry_fails_strict_check(self) -> None:
        r = self.repo({PY: DEBT})
        r.write({PY: DEBT.replace("TMP = tempfile.mktemp()", "TMP = tempfile.mkdtemp()")})
        r.commit("fix the debt, keep the entry")
        res = r.run("check", "--base", r.base, "--strict-allowlist")
        self.assertEqual(res.returncode, 1, self._out(res))
        self.assertRegex(self._out(res).lower(), r"stale|more than exist|matches nothing", self._out(res))

    def test_allowlist_growth_without_approval_cannot_cover_new_code(self) -> None:
        r = self.repo()
        r.write({PY: CLEAN_PY + "\nimport tempfile\nTMP = tempfile.mktemp()\n"})
        rec = r.run("report", "--write-allowlist")
        self.assertEqual(rec.returncode, 0, self._out(rec))
        r.commit("new violation plus a self-written allowlist entry")
        self.assertBlocked(r.check(), PY, 9)

    def test_allowlisted_debt_not_counted_but_other_debt_is(self) -> None:
        r = self.repo({PY: DEBT})
        rule = self.rule_of(self._out(r.run("report")), "mktemp")
        r.write_allowlist({"allow": [self.entry(rule, "legacy temp path, tracked in ADR", "tempfile.mktemp()")]})
        r.commit("allow")
        out = self._out(r.run("report"))
        self.assertRegex(out, re.escape(PY) + r"\D+5\b", f"unallowlisted utcnow debt missing:\n{out}")

    def test_allowlist_does_not_hide_new_copy_in_check(self) -> None:
        r = self.repo({PY: DEBT})
        rule = self.rule_of(self._out(r.run("report")), "mktemp")
        r.write_allowlist({"allow": [self.entry(rule, "legacy temp path, tracked in ADR", "tempfile.mktemp()")]})
        base = r.commit("allow")
        r.base = base
        r.write({PY: DEBT + "TMP2 = tempfile.mktemp()\n"})
        r.commit("copy the allowlisted pattern")
        self.assertBlocked(r.check(), PY, 6)



# ---------------------------------------------------------------------------------------------------------------
# Round 2: aliasing by assignment, more TLS/manifest forms, the count ratchet
# ---------------------------------------------------------------------------------------------------------------
class Round2(Base):
    def test_class_alias_by_assignment(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import datetime
            dt = datetime.datetime
            STAMP = dt.utcnow()
        """)}), PY)

    def test_module_alias_by_assignment_requests(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import requests
            http = requests
            R = http.get("https://example.com")
        """)}), PY)

    def test_module_alias_by_assignment_hashlib(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import hashlib
            h = hashlib
            SIG = h.md5(b"secret").hexdigest()
        """)}), PY)

    def test_computed_getattr_name(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import datetime
            STAMP = getattr(datetime.datetime, "utc" + "now")()
        """)}), PY)

    def test_urllib3_cert_none(self) -> None:
        self.assertBlocked(self.head({PY: py("""
            import urllib3
            POOL = urllib3.PoolManager(cert_reqs="CERT_NONE", timeout=5.0)
        """)}), PY, 3)

    def test_pyproject_range_dependency(self) -> None:
        path = "services/demo-py/pyproject.toml"
        self.assertBlocked(self.head({path: '[project]\nname = "demo"\nversion = "0.1.0"\n'
                                            'dependencies = ["requests>=2.31"]\n'}), path)

    def test_pyproject_optional_dependency_unpinned(self) -> None:
        path = "services/demo-py/pyproject.toml"
        self.assertBlocked(self.head({path: '[project]\nname = "demo"\nversion = "0.1.0"\ndependencies = []\n'
                                            '[project.optional-dependencies]\ndev = ["pytest"]\n'}), path)

    def test_uv_git_source_on_branch_not_commit(self) -> None:
        path = "services/demo-py/pyproject.toml"
        self.assertBlocked(self.head({path: '[project]\nname = "demo"\nversion = "0.1.0"\n'
                                            'dependencies = ["lib"]\n[tool.uv.sources]\n'
                                            'lib = { git = "https://example.com/lib.git", branch = "main" }\n'}),
                           path)

    def test_duplicate_debt_inside_renamed_file_blocks(self) -> None:
        r = self.repo({PY: LEGACY})
        new = "services/demo-py/src/renamed_mod.py"
        r.git("mv", PY, new)
        r.write({new: LEGACY + "\n\ndef legacy2() -> datetime:\n    return datetime.utcnow()\n"})
        r.commit("rename + copy the debt line")
        self.assertBlocked(r.check(), new)

    def test_debt_copied_into_another_file_blocks(self) -> None:
        r = self.repo({PY: LEGACY})
        other = "services/demo-py/src/other_mod.py"
        r.write({other: LEGACY})
        r.commit("copy a file with debt")
        self.assertBlocked(r.check(), other)

    def test_fixing_one_debt_does_not_buy_a_new_different_one(self) -> None:
        """Count ratchet must be per rule and text, not a per-file total."""
        before = py("""
            import tempfile
            from datetime import datetime
            STAMP = datetime.utcnow()
        """)
        after = py("""
            import tempfile
            from datetime import datetime, timezone
            STAMP = datetime.now(timezone.utc)
            TMP = tempfile.mktemp()
        """)
        self.assertBlocked(self.head({PY: after}, base_files={PY: before}), PY, 5)

    def test_random_choice_of_existing_ids_for_sampling_does_not_alarm(self) -> None:
        """Picking an existing record at random is not generating a secret (false-alarm probe)."""
        self.assertClean(self.head({PY: py("""
            import random


            def sample_for_qa(user_ids: list[str]) -> str:
                picked_user_id = random.choice(user_ids)
                return picked_user_id
        """)}))


if __name__ == "__main__":
    unittest.main()
