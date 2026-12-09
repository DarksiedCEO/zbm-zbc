"""Self-test of devtools/modern_code_check.py (Lane G, the 2026 code harness). Standard library only (unittest):

    python3 -B -m unittest devtools/test_modern_code_check.py -v

Every rule has a positive case (the planted construct is found) and a negative case (the modern or safe form is
not). The CLI cases build a throwaway git repository in a private temp directory, commit a base, change it, and run
the checker's real entrypoint (``python3 devtools/modern_code_check.py check|report``) against it, so the real
checkout is never touched."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECKER = HERE / "modern_code_check.py"
sys.path.insert(0, str(HERE))
import modern_code_check as mcc  # noqa: E402


def rules_of(findings: list) -> list[str]:
    return [f.rule for f in findings]


def py(src: str) -> list[str]:
    return rules_of(mcc.check_python("x.py", textwrap.dedent(src)))


class PythonRules(unittest.TestCase):
    """One positive and one negative case per Python rule."""

    def test_m0_parse(self):
        self.assertEqual(py("def f(:\n"), ["M0-parse"])
        self.assertEqual(py("def f():\n    return 1\n"), [])

    def test_m1_naive_utc(self):
        self.assertEqual(py("import datetime\ndatetime.datetime.utcnow()\n"), ["M1-naive-utc"])
        self.assertEqual(py("from datetime import datetime as D\nD.utcfromtimestamp(0)\n"), ["M1-naive-utc"])
        self.assertEqual(py("import datetime as dt\ndt.datetime.utcnow()\n"), ["M1-naive-utc"])
        self.assertEqual(py("from datetime import datetime, UTC\ndatetime.now(UTC)\n"), [])
        self.assertEqual(py("import arrow\narrow.utcnow()\n"), [])

    def test_m2_get_event_loop(self):
        self.assertEqual(py("import asyncio\nloop = asyncio.get_event_loop()\n"), ["M2-get-event-loop"])
        self.assertEqual(py("import asyncio\nasync def f():\n    def g():\n        asyncio.get_event_loop()\n"),
                         ["M2-get-event-loop"])
        self.assertEqual(py("import asyncio\nasync def f():\n    return asyncio.get_event_loop()\n"), [])
        self.assertEqual(py("import asyncio\nasyncio.run(main())\n"), [])

    def test_m3_removed_module(self):
        for src in ("import distutils.core\n", "from imp import reload\n", "import pkg_resources\n",
                    "import cgi\n", "from telnetlib import Telnet\n", "import asyncore\n"):
            with self.subTest(src=src):
                self.assertEqual(py(src), ["M3-removed-module"])
        self.assertEqual(py("import importlib.metadata\nfrom shutil import which\n"), [])

    def test_m4_insecure_random(self):
        self.assertEqual(py("import random\ntoken = random.choice('ab')\n"), ["M4-insecure-random"])
        self.assertEqual(py("from random import randint\nf(request_id=randint(0, 9))\n"), ["M4-insecure-random"])
        self.assertEqual(py("import random\ndef new_nonce():\n    return str(random.getrandbits(64))\n"),
                         ["M4-insecure-random"])
        self.assertEqual(py("import random\nd = {'apiKey': ''.join(random.choices('ab', k=9))}\n"),
                         ["M4-insecure-random"])
        self.assertEqual(py("import random\ndelay = random.uniform(0, 1)\n"), [])
        self.assertEqual(py("import secrets\ntoken = secrets.token_urlsafe(32)\n"), [])

    def test_m5_weak_hash(self):
        self.assertEqual(py("import hashlib\nhashlib.md5(b'x')\n"), ["M5-weak-hash"])
        self.assertEqual(py("import hashlib\nhashlib.new('SHA1', b'x')\n"), ["M5-weak-hash"])
        self.assertEqual(py("from hashlib import sha1\nsha1(b'x')\n"), ["M5-weak-hash"])
        self.assertEqual(py("import hashlib\nhashlib.md5(b'x', usedforsecurity=False)\n"), [])
        self.assertEqual(py("import hashlib\nhashlib.sha256(b'x')\nhashlib.new('sha256')\n"), [])

    def test_m6_unsafe_yaml(self):
        self.assertEqual(py("import yaml\nyaml.load(s)\n"), ["M6-unsafe-yaml"])
        self.assertEqual(py("import yaml\nyaml.load(s, Loader=yaml.FullLoader)\n"), ["M6-unsafe-yaml"])
        self.assertEqual(py("import yaml\nyaml.unsafe_load(s)\n"), ["M6-unsafe-yaml"])
        self.assertEqual(py("import yaml\nyaml.load(s, Loader=yaml.SafeLoader)\nyaml.safe_load(s)\n"), [])
        self.assertEqual(py("import yaml\nfrom yaml import CSafeLoader\nyaml.load(s, CSafeLoader)\n"), [])

    def test_m7_tls_unverified(self):
        self.assertEqual(py("import requests\nrequests.get(u, timeout=5, verify=False)\n"), ["M7-tls-unverified"])
        self.assertEqual(py("s.post(u, verify=False)\n"), ["M7-tls-unverified"])
        self.assertEqual(py("import ssl\nctx = ssl._create_unverified_context()\n"), ["M7-tls-unverified"])
        self.assertEqual(py("import ssl\nctx.verify_mode = ssl.CERT_NONE\n"), ["M7-tls-unverified"])
        self.assertEqual(py("ctx.check_hostname = False\n"), ["M7-tls-unverified"])
        self.assertEqual(py("import requests\nrequests.get(u, timeout=5, verify='/ca.pem')\n"), [])
        self.assertEqual(py("h.contact(email='a@example.com', verify=False)\n"), [])   # a domain flag, not TLS

    def test_m8_no_timeout(self):
        self.assertEqual(py("import requests\nrequests.get(u)\n"), ["M8-no-timeout"])
        self.assertEqual(py("import requests\nrequests.post(u, timeout=None)\n"), ["M8-no-timeout"])
        self.assertEqual(py("import httpx\nhttpx.Client(base_url=u)\n"), ["M8-no-timeout"])
        self.assertEqual(py("from urllib.request import urlopen\nurlopen(u)\n"), ["M8-no-timeout"])
        self.assertEqual(py("import socket\nsocket.create_connection((h, p))\n"), ["M8-no-timeout"])
        self.assertEqual(py("import requests\nrequests.get(u, timeout=5)\n"), [])
        self.assertEqual(py("from urllib.request import urlopen\nurlopen(u, None, 3)\n"), [])
        self.assertEqual(py("import socket\nsocket.create_connection((h, p), 2)\n"), [])
        self.assertEqual(py("import httpx\nhttpx.get(u, **kw)\n"), ["M8-no-timeout"])    # opaque: fail closed
        self.assertEqual(py("import httpx\nhttpx.get(u, **{'timeout': 5})\n"), [])
        self.assertEqual(py("import requests\nwith requests.Session() as s:\n    s.get(u)\n"), ["M8-no-timeout"])
        self.assertEqual(py("import smtplib\nsmtplib.SMTP('mail.example.com', 587)\n"), ["M8-no-timeout"])
        self.assertEqual(py("import smtplib\nsmtplib.SMTP('mail.example.com', 587, timeout=10)\n"), [])

    def test_m9_shell(self):
        self.assertEqual(py("import subprocess\nsubprocess.run(cmd, shell=True)\n"), ["M9-shell"])
        self.assertEqual(py("import subprocess\nsubprocess.Popen(cmd, shell=flag)\n"), ["M9-shell"])
        self.assertEqual(py("import os\nos.system('ls')\n"), ["M9-shell"])
        self.assertEqual(py("import subprocess\nsubprocess.run(['ls'], check=True)\n"), [])
        self.assertEqual(py("import subprocess\nsubprocess.run(['ls'], shell=False)\n"), [])

    def test_m10_eval_exec(self):
        self.assertEqual(py("eval(s)\n"), ["M10-eval-exec"])
        self.assertEqual(py("exec(code, ns)\n"), ["M10-eval-exec"])
        self.assertEqual(py("model.eval()\nimport ast\nast.literal_eval(s)\n"), [])

    def test_m11_pickle(self):
        self.assertEqual(py("import pickle\npickle.loads(b)\n"), ["M11-pickle"])
        self.assertEqual(py("from pickle import load\nload(f)\n"), ["M11-pickle"])
        self.assertEqual(py("import pickle\npickle.dumps(x)\nimport json\njson.loads(s)\n"), [])

    def test_m12_mktemp(self):
        self.assertEqual(py("import tempfile\ntempfile.mktemp()\n"), ["M12-mktemp"])
        self.assertEqual(py("import tempfile\ntempfile.mkstemp()\ntempfile.mkdtemp()\n"), [])

    def test_m13_typing_alias_is_a_warning(self):
        found = mcc.check_python("x.py", "from typing import List, Optional, Any\nimport typing\nx: typing.Dict\n")
        self.assertEqual(rules_of(found), ["M13-typing-alias", "M13-typing-alias"])
        self.assertTrue(all(f.severity == mcc.WARN for f in found))
        self.assertEqual(py("from typing import Any, Protocol\nx: list[int] | None = None\n"), [])

    def test_m14_float_money_is_a_warning(self):
        for src in ("price = 9.99\n", "total = amount * 1.07\n", "x = float(total_cents)\n",
                    "def f(amount: float):\n    pass\n", "unit_price: float = 0\n"):
            with self.subTest(src=src):
                found = mcc.check_python("x.py", src)
                self.assertEqual(rules_of(found), ["M14-float-money"])
                self.assertEqual(found[0].severity, mcc.WARN)
        self.assertEqual(py("from decimal import Decimal\nprice = Decimal('9.99')\nratio = 0.5 * x\n"), [])


class RoundOneEvasions(unittest.TestCase):
    """Forms the tester found in round 1 (Lane G findings): each is now seen; its safe twin is not flagged."""

    def test_indirect_names(self):
        self.assertEqual(py("import datetime\ngetattr(datetime.datetime, 'utcnow')()\n"), ["M1-naive-utc"])
        self.assertEqual(py("from datetime import *\ndatetime.utcnow()\n"), ["M1-naive-utc"])
        self.assertEqual(py("from datetime import datetime\nNOW = datetime.utcnow\n"), ["M1-naive-utc"])
        self.assertEqual(py("import hashlib\ngetattr(hashlib, 'md5')(b'x')\n"), ["M5-weak-hash"])
        self.assertEqual(py("from datetime import datetime, UTC\nNOW = datetime.now\nNOW(UTC)\n"), [])

    def test_dynamic_imports(self):
        self.assertEqual(py("import importlib\nimportlib.import_module('imp')\n"), ["M3-removed-module"])
        self.assertEqual(py("__import__('distutils.util')\n"), ["M3-removed-module"])
        self.assertEqual(py("import importlib\nimportlib.import_module('json')\n"), [])

    def test_hash_forms(self):
        self.assertEqual(py("import hashlib\nhashlib.new(name='md5', data=b'x')\n"), ["M5-weak-hash"])
        self.assertEqual(py("import hashlib, hmac\nhmac.new(b'k', b'm', digestmod=hashlib.md5)\n"), ["M5-weak-hash"])
        self.assertEqual(py("import hmac\nhmac.new(b'k', b'm', 'sha1')\n"), ["M5-weak-hash"])
        self.assertEqual(py("import hashlib, hmac\nhmac.new(b'k', b'm', hashlib.sha256)\n"), [])

    def test_tls_through_names(self):
        self.assertEqual(py("import requests\nC = False\nrequests.get(u, timeout=5, verify=C)\n"),
                         ["M7-tls-unverified"])
        self.assertEqual(py("import requests\nO = {'verify': False}\nrequests.get(u, timeout=5, **O)\n"),
                         ["M7-tls-unverified"])
        self.assertEqual(py("import requests\nC = True\nrequests.get(u, timeout=5, verify=C)\n"), [])
        src = "import httpx\nkw: dict = dict(timeout=5, verify=True)\nkw['x'] = 1\nhttpx.Client(**kw)\n"
        self.assertEqual(py(src), [])

    def test_local_safeloader_is_not_yaml_safeloader(self):
        src = "import yaml\nclass SafeLoader(yaml.UnsafeLoader):\n    pass\nyaml.load(s, Loader=SafeLoader)\n"
        self.assertEqual(py(src), ["M6-unsafe-yaml"])

    def test_random_through_a_local(self):
        src = "import random\ndef new_session_token():\n    n = random.getrandbits(128)\n    return f'{n:x}'\n"
        self.assertEqual(py(src), ["M4-insecure-random"])
        src = "import random\ndef backoff():\n    n = random.random()\n    return n * 2\n"
        self.assertEqual(py(src), [])

    def test_round_two_forms(self):
        self.assertEqual(py("import datetime\ndt = datetime.datetime\ndt.utcnow()\n"), ["M1-naive-utc"])
        self.assertEqual(py("import requests\nhttp = requests\nhttp.get(u)\n"), ["M8-no-timeout"])
        self.assertEqual(py("import hashlib\nh = hashlib\nh.md5(b'x')\n"), ["M5-weak-hash"])
        self.assertEqual(py("import datetime\ngetattr(datetime.datetime, 'utc' + 'now')()\n"), ["M1-naive-utc"])
        self.assertEqual(py("import urllib3\nurllib3.PoolManager(cert_reqs='CERT_NONE')\n"), ["M7-tls-unverified"])
        self.assertEqual(py("import urllib3\nurllib3.PoolManager(cert_reqs='CERT_REQUIRED')\n"), [])
        self.assertEqual(py("import random\npicked_user_id = random.choice(user_ids)\n"), [])
        self.assertEqual(py("import random, string\nsession_id = ''.join(random.choices(string.ascii_letters))\n"),
                         ["M4-insecure-random"])
        self.assertEqual(py("import random\napi_key = random.choice(keys)\n"), ["M4-insecure-random"])

    def test_go_forms(self):
        dot = 'package x\n\nimport . "math/rand"\n\nfunc NewSecret() int64 { return Int63() }\n'
        self.assertEqual(rules_of(mcc.check_go("a.go", dot)), ["M22-go-math-rand"])
        own_line = 'package x\n\nimport mr "math/rand"\n\nfunc NewSessionToken() int64 {\n\tn := mr.Int63()\n' \
                   '\treturn n\n}\n'
        self.assertEqual(rules_of(mcc.check_go("a.go", own_line)), ["M22-go-math-rand"])
        acronym = 'package x\n\nimport r2 "math/rand/v2"\n\nfunc NewAPISecret() uint64 { return r2.Uint64() }\n'
        self.assertEqual(rules_of(mcc.check_go("a.go", acronym)), ["M22-go-math-rand"])
        jitter = 'package x\n\nimport mr "math/rand"\n\nfunc Backoff() int {\n\treturn mr.Intn(9)\n}\n'
        self.assertEqual(mcc.check_go("a.go", jitter), [])

    def test_manifest_forms(self):
        root = '[workspace]\nmembers = ["a"]\n[workspace.package]\nedition = "2024"\n'
        member = '[package]\nname = "a"\nedition.workspace = true\n'
        files = {"ws/Cargo.toml": root}
        self.assertEqual(mcc.check_cargo_toml("ws/a/Cargo.toml", member, files.get), [])
        files["ws/Cargo.toml"] = root.replace("2024", "2018")
        self.assertEqual(rules_of(mcc.check_cargo_toml("ws/a/Cargo.toml", member, files.get)), ["M30-rust-edition"])
        for rel in ("svc/dev-requirements.txt", "svc/requirements/base.txt", "svc/requirements-dev.txt"):
            self.assertEqual(mcc._kind(rel), "req", rel)
        self.assertIsNone(mcc._kind("svc/notes.txt"))


class GoRustRules(unittest.TestCase):
    """go.mod, .go files and Cargo.toml."""

    def test_m20_go_version(self):
        self.assertEqual(rules_of(mcc.check_go_mod("go.mod", "module x\n\ngo 1.21\n")), ["M20-go-version"])
        self.assertEqual(rules_of(mcc.check_go_mod("go.mod", "module x\n")), ["M20-go-version"])
        self.assertEqual(mcc.check_go_mod("go.mod", "module x\n\ngo 1.22\n"), [])
        self.assertEqual(mcc.check_go_mod("go.mod", "module x\n\ngo 1.27.3\n"), [])

    def test_m21_go_ioutil(self):
        src = 'package x\n\nimport (\n\t"fmt"\n\t"io/ioutil"\n)\n'
        self.assertEqual(rules_of(mcc.check_go("a.go", src)), ["M21-go-ioutil"])
        self.assertEqual(rules_of(mcc.check_go("a.go", 'package x\nimport "io/ioutil"\n')), ["M21-go-ioutil"])
        self.assertEqual(mcc.check_go("a.go", 'package x\n\nimport (\n\t"io"\n\t"os"\n)\n'), [])

    def test_m22_go_math_rand(self):
        bad = 'package x\n\nimport "math/rand"\n\nfunc f() {\n\tsessionToken := rand.Int63()\n}\n'
        self.assertEqual(rules_of(mcc.check_go("a.go", bad)), ["M22-go-math-rand"])
        jitter = 'package x\n\nimport "math/rand"\n\nfunc f() {\n\tdelay := rand.Intn(100)\n}\n'
        self.assertEqual(mcc.check_go("a.go", jitter), [])
        crypto = 'package x\n\nimport "crypto/rand"\n\nfunc f() {\n\trand.Read(tokenBytes)\n}\n'
        self.assertEqual(mcc.check_go("a.go", crypto), [])

    def test_m30_rust_edition(self):
        old = mcc.check_cargo_toml("Cargo.toml", '[package]\nname = "x"\nedition = "2018"\n')
        self.assertEqual([(f.rule, f.severity) for f in old], [("M30-rust-edition", mcc.ERROR)])
        none = mcc.check_cargo_toml("Cargo.toml", '[package]\nname = "x"\n')
        self.assertEqual([f.severity for f in none], [mcc.ERROR])
        info = mcc.check_cargo_toml("Cargo.toml", '[package]\nname = "x"\nedition = "2021"\n')
        self.assertEqual([f.severity for f in info], [mcc.INFO])
        self.assertEqual(mcc.check_cargo_toml("Cargo.toml", '[package]\nname = "x"\nedition = "2024"\n'), [])
        self.assertEqual(mcc.check_cargo_toml("Cargo.toml", '[workspace]\nmembers = ["a"]\n'), [])


class DependencyRules(unittest.TestCase):
    """M40 pins and M41 release floor."""

    def test_m40_requirements(self):
        bad = "fastapi>=0.1\nhttpx\n-e ./local\nfoo @ https://example.com/foo.tar.gz\nbar==1.*\n"
        found, pins = mcc.check_requirements("requirements.txt", bad)
        self.assertEqual(rules_of(found), ["M40-dep-pin"] * 5)
        self.assertEqual(pins, [])
        good = ("# comment\n-r base.txt\npydantic==2.13.3\nuvicorn[standard]==0.46.0 ; python_version >= '3.12'\n"
                "annotated-doc==0.0.5 \\\n    --hash=sha256:" + "a" * 64 + "\n"
                "lib @ git+https://example.com/lib.git@" + "0" * 40 + "\n")
        found, pins = mcc.check_requirements("requirements.txt", good)
        self.assertEqual(found, [])
        self.assertEqual([(p.name, p.version) for p in pins],
                         [("pydantic", "2.13.3"), ("uvicorn", "0.46.0"), ("annotated-doc", "0.0.5")])

    def test_m40_pyproject(self):
        bad = textwrap.dedent('''\
            [project]
            dependencies = ["fastapi>=0.141", "gitdep"]
            [dependency-groups]
            dev = ["pytest"]
            [tool.uv.sources]
            gitdep = { git = "https://example.com/g.git", rev = "main" }
            ''')
        found, _ = mcc.check_pyproject("pyproject.toml", bad)
        self.assertEqual(len(found), 4, [f.detail for f in found])
        good = textwrap.dedent(f'''\
            [project]
            dependencies = ["fastapi==0.141.1", "gitdep"]
            [tool.uv.sources]
            gitdep = {{ git = "https://example.com/g.git", rev = "{'1' * 40}" }}
            [tool.uv]
            override-dependencies = ["unwanted ; sys_platform == 'never'", "websockets==16.0"]
            ''')
        found, pins = mcc.check_pyproject("pyproject.toml", good)
        self.assertEqual(found, [])
        self.assertEqual(sorted(p.name for p in pins), ["fastapi", "websockets"])

    def test_m41_release_floor(self):
        lock = textwrap.dedent('''\
            version = 1
            [[package]]
            name = "oldpkg"
            version = "1.0"
            source = { registry = "https://pypi.org/simple" }
            sdist = { url = "u", hash = "h", upload-time = "2019-05-01T00:00:00Z" }
            [[package]]
            name = "newpkg"
            version = "2.0"
            source = { registry = "https://pypi.org/simple" }
            wheels = [{ url = "u", hash = "h", upload-time = "2026-01-01T00:00:00Z" }]
            ''')
        dates, pins = mcc.uv_lock_dates("uv.lock", lock)
        self.assertEqual(dates, {("oldpkg", "1.0"): "2019-05-01", ("newpkg", "2.0"): "2026-01-01"})
        texts = {"uv.lock": lock.splitlines()}
        found = mcc.check_release_floor(pins, dates, "2020-01-01", texts)
        self.assertEqual([(f.rule, f.line, f.severity) for f in found], [("M41-release-floor", 3, mcc.ERROR)])
        self.assertEqual(mcc.check_release_floor(pins, dates, None, texts), [])
        unknown = mcc.check_release_floor([mcc.Pin("x", "1", "requirements.txt", 1)], {}, "2020-01-01", {})
        self.assertEqual([f.severity for f in unknown], [mcc.INFO])


# ---------------------------------------------------------------------------------------------------- the CLI

def run(*args: str, cwd: Path) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run([sys.executable, "-B", str(CHECKER), *args], cwd=cwd, capture_output=True, text=True,
                          timeout=120, env=env, check=False)


def g(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True, timeout=60).stdout


class CommandLine(unittest.TestCase):
    """The real entrypoint over a throwaway repository: base commit with debt, then a change."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="mcc-test-")
        self.repo = Path(self._tmp.name)
        g(self.repo, "init", "-q", "-b", "main")
        g(self.repo, "config", "user.email", "test@example.com")
        g(self.repo, "config", "user.name", "test")
        g(self.repo, "config", "commit.gpgsign", "false")
        (self.repo / "devtools").mkdir()
        (self.repo / "svc").mkdir()
        (self.repo / "svc" / "old.py").write_text("import requests\n\nrequests.get('http://example.com')\n")
        (self.repo / "svc" / "requirements.txt").write_text("httpx==0.28.1\n")
        self.allow = self.repo / "devtools" / "modern_code_allowlist.json"
        r = run("report", "--repo", str(self.repo), "--write-allowlist", "--release-floor", "", cwd=self.repo)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        g(self.repo, "add", "-A")
        g(self.repo, "commit", "-q", "-m", "base")
        self.base = g(self.repo, "rev-parse", "HEAD").strip()

    def tearDown(self):
        self._tmp.cleanup()

    def check(self, *extra: str) -> subprocess.CompletedProcess:
        return run("check", "--repo", str(self.repo), "--base", self.base, *extra, cwd=self.repo)

    def test_report_records_debt_and_clean_base_passes(self):
        data = json.loads(self.allow.read_text())
        self.assertEqual([(e["rule"], e["path"], e["count"]) for e in data["allow"]],
                         [("M8-no-timeout", "svc/old.py", 1)])
        self.assertTrue(data["allow"][0]["reason"].strip())
        r = self.check("--strict-allowlist")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_new_violation_in_new_file_fails(self):
        (self.repo / "svc" / "new.py").write_text("import pickle\npickle.loads(b'')\n")
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("HYGIENE M11-pickle svc/new.py:2:", r.stdout)
        self.assertIn("new or changed since the base", r.stdout)

    def test_touching_an_allowlisted_line_fails_until_fixed(self):
        (self.repo / "svc" / "old.py").write_text("import requests\n\nrequests.get('http://example.com/v2')\n")
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("M8-no-timeout svc/old.py:3", r.stdout)
        (self.repo / "svc" / "old.py").write_text("import requests\n\nrequests.get('http://example.com/v2', "
                                                  "timeout=5)\n")
        self.assertEqual(self.check().returncode, 0)

    def test_untouched_debt_passes_while_other_lines_change(self):
        (self.repo / "svc" / "old.py").write_text("import requests\nX = 1\nrequests.get('http://example.com')\n")
        r = self.check()
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_committed_change_is_seen_too(self):
        (self.repo / "svc" / "c.py").write_text("import tempfile\ntempfile.mktemp()\n")
        g(self.repo, "add", "-A")
        g(self.repo, "commit", "-q", "-m", "c")
        r = self.check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("M12-mktemp svc/c.py:2", r.stdout)

    def test_unpinned_dependency_added_fails(self):
        (self.repo / "svc" / "requirements.txt").write_text("httpx==0.28.1\nrequests>=2\n")
        r = self.check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("M40-dep-pin svc/requirements.txt:2", r.stdout)

    def test_warnings_print_but_do_not_fail(self):
        (self.repo / "svc" / "w.py").write_text("from typing import List\nprice = 1.5\n")
        r = self.check()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("MODERN-WARN M13-typing-alias svc/w.py:1", r.stdout)
        self.assertIn("MODERN-WARN M14-float-money svc/w.py:2", r.stdout)
        self.assertNotIn("HYGIENE", r.stdout)

    def test_stale_entry_fails_strict_and_regenerating_shrinks_it(self):
        (self.repo / "svc" / "old.py").write_text("X = 1\n")
        self.assertEqual(self.check().returncode, 0)
        r = self.check("--strict-allowlist")
        self.assertEqual(r.returncode, 1)
        self.assertIn("covers 1 more than exist", r.stdout)
        self.assertEqual(run("report", "--repo", str(self.repo), "--write-allowlist", cwd=self.repo).returncode, 0)
        self.assertEqual(json.loads(self.allow.read_text())["allow"], [])
        self.assertEqual(self.check("--strict-allowlist").returncode, 0)

    def test_allowlist_growth_needs_approved_by(self):
        (self.repo / "svc" / "e.py").write_text("eval('1')\n")
        g(self.repo, "add", "-A")
        g(self.repo, "commit", "-q", "-m", "e")
        data = json.loads(self.allow.read_text())
        entry = {"rule": "M10-eval-exec", "path": "svc/e.py", "contains": "eval('1')", "count": 1,
                 "reason": "test"}
        data["allow"].append(dict(entry))
        self.allow.write_text(json.dumps(data))
        r = self.check("--strict-allowlist")
        self.assertEqual(r.returncode, 1)
        self.assertIn("grew from 0 to 1 since the base without approved_by", r.stdout)
        self.assertIn("HYGIENE M10-eval-exec svc/e.py:1", r.stdout)      # a changed line needs approval too
        data["allow"][-1]["approved_by"] = "Founder, review 2026-12-08"
        self.allow.write_text(json.dumps(data))
        r = self.check("--strict-allowlist")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_fails_closed(self):
        r = run("check", "--repo", str(self.repo), "--base", "f" * 40, cwd=self.repo)
        self.assertEqual(r.returncode, 2)
        self.allow.write_text("{not json")
        self.assertEqual(self.check().returncode, 2)
        self.allow.write_text(json.dumps({"allow": [{"rule": "M8-no-timeout", "path": "svc/old.py",
                                                     "contains": "x", "count": 1, "reason": ""}]}))
        self.assertEqual(self.check().returncode, 2)
        self.allow.unlink()
        self.assertEqual(self.check().returncode, 2)

    def test_unparseable_python_fails(self):
        (self.repo / "svc" / "broken.py").write_text("def f(:\n")
        r = self.check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("M0-parse svc/broken.py:1", r.stdout)

    def test_moved_or_renamed_debt_is_not_new(self):
        (self.repo / "svc" / "old.py").write_text("import requests\n\n\ndef f():\n    pass\n\n\n"
                                                  "requests.get('http://example.com')\n")
        self.assertEqual(self.check().returncode, 0, self.check().stdout)
        g(self.repo, "add", "-A")
        g(self.repo, "commit", "-q", "-m", "move")
        g(self.repo, "mv", "svc/old.py", "svc/renamed.py")
        r = self.check("--strict-allowlist")
        self.assertEqual(r.returncode, 0, r.stdout)
        (self.repo / "svc" / "renamed.py").write_text((self.repo / "svc" / "renamed.py").read_text() +
                                                      "requests.get('http://example.com')\n")
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout)        # a copy of debt is new debt

    def test_changed_file_that_cannot_be_checked_fails(self):
        (self.repo / "svc" / "bad.py").write_bytes(b'"""Caf\xe9."""\n')
        g(self.repo, "add", "-A")
        g(self.repo, "commit", "-q", "-m", "bad")
        run("report", "--repo", str(self.repo), "--write-allowlist", cwd=self.repo)
        g(self.repo, "commit", "-q", "-am", "record")
        self.base = g(self.repo, "rev-parse", "HEAD").strip()
        self.assertEqual(self.check().returncode, 0)
        self.assertEqual(run("report", "--repo", str(self.repo), cwd=self.repo).returncode, 1)
        (self.repo / "svc" / "bad.py").write_bytes(b'"""Caf\xe9."""\nimport pickle\npickle.loads(b"")\n')
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("cannot be checked", r.stdout)

    def test_git_missing_fails_closed(self):
        env = {"PATH": str(Path(sys.executable).parent) if Path(sys.executable).parent != Path("/usr/bin")
               else "/nonexistent"}
        r = subprocess.run([sys.executable, "-B", str(CHECKER), "check", "--repo", str(self.repo), "--base",
                            self.base], capture_output=True, text=True, timeout=60, env=env, check=False)
        if r.returncode == 0:
            self.skipTest("a git binary sits next to this interpreter")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_report_lists_stale_entries(self):
        (self.repo / "svc" / "old.py").write_text("X = 1\n")
        r = run("report", "--repo", str(self.repo), cwd=self.repo)
        self.assertEqual(r.returncode, 0)
        self.assertIn("MODERN-STALE", r.stdout)

    def test_external_allowlist_for_another_checkout(self):
        other = Path(self._tmp.name) / "allow-copy.json"
        other.write_text(self.allow.read_text())
        r = run("check", "--repo", str(self.repo), "--base", self.base, "--allowlist", str(other),
                "--strict-allowlist", cwd=Path(tempfile.gettempdir()))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_report_counts_per_rule_and_service(self):
        r = run("report", "--repo", str(self.repo), "--summary-only", cwd=self.repo)
        self.assertEqual(r.returncode, 0)
        self.assertIn("M8-no-timeout", r.stdout)
        self.assertIn("svc", r.stdout)
        self.assertIn("1 error, 0 warning", r.stdout)


class RealTree(unittest.TestCase):
    """The repository itself: every rule has a reason, and the committed allowlist is well-formed."""

    def test_every_rule_states_its_reason(self):
        for rule in mcc.RULES.values():
            with self.subTest(rule=rule.rule_id):
                self.assertGreater(len(rule.why), 60)
                self.assertIn(rule.severity, (mcc.ERROR, mcc.WARN))

    def test_committed_allowlist_is_valid(self):
        data = mcc.load_allowlist(HERE / "modern_code_allowlist.json")
        self.assertEqual(data["release_date_floor"], "2020-01-01")


if __name__ == "__main__":
    unittest.main()
