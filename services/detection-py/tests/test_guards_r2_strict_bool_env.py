"""Round 2 rules for zbm_guards.strict_bool and zbm_guards.env, from the red team on 465b214. Rules first.

- rt-gremlin (p62): ``flag: WireBool = Query(False)`` / ``= Header(False)`` (the repo's house style) dropped the
  validator, so "TRUE", "1", "yes", "on" read as True. WireBool and StrictBool are now real types that carry their
  own pydantic schema, so no FastAPI parameter style can drop them. A lint flags the lax forms that remain
  possible elsewhere (pydantic's own StrictBool, Annotated aliases, plain bool) with ``= Query(...)``-style defaults.
- rt-gremlin info (p60): a refused value is never echoed in a 422 body ("input" is a fixed placeholder).
- rt-gremlin info (p60): env_number compares the exact decimal with the range (no rounding into range) and never
  returns -0.0.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Annotated

import pytest
from fastapi import Cookie, FastAPI, Header, Query
from fastapi.testclient import TestClient
from pydantic import BaseModel, ValidationError

from zbm_guards.env import EnvValueError, env_number
from zbm_guards.strict_bool import REFUSED_PLACEHOLDER, StrictBool, WireBool, wire_bool

DEVTOOLS = Path(__file__).resolve().parents[1] / "devtools"
ECHOED = "echo-canary-555-0188"


def _app() -> FastAPI:
    app = FastAPI()

    @app.get("/query-default")
    def query_default(apply: WireBool = Query(False)):
        return {"apply": apply}

    @app.get("/header-default")
    def header_default(x_apply: WireBool = Header(False)):
        return {"apply": x_apply}

    @app.get("/cookie-default")
    def cookie_default(apply: WireBool = Cookie(False)):
        return {"apply": apply}

    @app.get("/annotated")
    def annotated(apply: Annotated[WireBool, Query()] = False):
        return {"apply": apply}

    @app.get("/strict-query-default")
    def strict_query_default(apply: StrictBool = Query(False)):
        return {"apply": apply}

    @app.get("/custom")
    def custom(apply: wire_bool({"on": True, "off": False}) = Query(False)):
        return {"apply": apply}
    return app


C = TestClient(_app())
LAX = ("TRUE", "True", "1", "yes", "on", "0", "", " true", ECHOED)


@pytest.mark.parametrize("path", ["/query-default", "/annotated"])
@pytest.mark.parametrize("raw", LAX)
def test_wirebool_query_forms_refuse_non_wire_values(path, raw):
    r = C.get(path, params={"apply": raw})
    assert r.status_code == 422, (path, raw, r.text)
    assert ECHOED not in r.text and r.json()["detail"][0]["input"] == REFUSED_PLACEHOLDER


@pytest.mark.parametrize("path", ["/query-default", "/annotated"])
def test_wirebool_query_forms_accept_wire_values_and_default(path):
    assert C.get(path, params={"apply": "true"}).json() == {"apply": True}
    assert C.get(path, params={"apply": "false"}).json() == {"apply": False}
    assert C.get(path).json() == {"apply": False}


@pytest.mark.parametrize("raw", ("TRUE", "1", "yes", "on", ECHOED))
def test_wirebool_header_and_cookie_defaults_refuse(raw):
    r = C.get("/header-default", headers={"x-apply": raw})
    assert r.status_code == 422 and ECHOED not in r.text
    assert C.get("/header-default", headers={"x-apply": "true"}).json() == {"apply": True}
    C.cookies.set("apply", raw)
    try:
        assert C.get("/cookie-default").status_code == 422
    finally:
        C.cookies.clear()


@pytest.mark.parametrize("raw", ("true", "false", "TRUE", "1", "yes"))
def test_strictbool_refuses_every_string_even_in_query_style(raw):
    assert C.get("/strict-query-default", params={"apply": raw}).status_code == 422
    assert C.get("/strict-query-default").json() == {"apply": False}


def test_custom_wire_type_in_query_style():
    assert C.get("/custom", params={"apply": "on"}).json() == {"apply": True}
    assert C.get("/custom", params={"apply": "off"}).json() == {"apply": False}
    assert C.get("/custom", params={"apply": "true"}).status_code == 422


class _Body(BaseModel):
    flag: StrictBool
    wire: WireBool = False


def test_models_keep_working_and_never_echo_the_refused_value():
    assert _Body.model_validate_json('{"flag": true, "wire": "true"}').model_dump() == {"flag": True, "wire": True}
    with pytest.raises(ValidationError) as e:
        _Body.model_validate({"flag": ECHOED})
    assert ECHOED not in str(e.value) and e.value.errors()[0]["input"] == REFUSED_PLACEHOLDER
    with pytest.raises(ValidationError):
        _Body.model_validate({"flag": True, "wire": "yes"})
    assert _Body.model_json_schema()["properties"]["flag"]["type"] == "boolean"
    assert _Body.model_json_schema()["properties"]["wire"]["type"] == "boolean"


def test_values_are_real_bools():
    m = _Body.model_validate({"flag": False, "wire": "true"})
    assert m.flag is False and m.wire is True


# ---- lint: lax booleans in = Query(...) style ------------------------------------------------------------------

LINT = DEVTOOLS / "guards_lint.py"


def _lint(tmp_path: Path, src: str) -> subprocess.CompletedProcess:
    f = tmp_path / "routes.py"
    f.write_text(textwrap.dedent(src), encoding="utf-8")
    return subprocess.run([sys.executable, "-I", str(LINT), str(f)], capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("src", [
    "from fastapi import Query\ndef r(apply: bool = Query(False)): ...\n",
    "import fastapi\ndef r(apply: bool = fastapi.Header(False)): ...\n",
    "from fastapi import Query\nfrom pydantic import StrictBool\ndef r(apply: StrictBool = Query(False)): ...\n",
    "from fastapi import Query\nimport pydantic\ndef r(apply: pydantic.StrictBool = Query(False)): ...\n",
    "from typing import Annotated\nfrom fastapi import Form\nFlag = Annotated[bool, 1]\n"
    "def r(a: Flag = Form(False)): ...\n",
    "from fastapi import Cookie\nasync def r(*, apply: bool = Cookie(None)): ...\n",
])
def test_lint_flags_lax_booleans_in_fieldinfo_default_style(tmp_path, src):
    r = _lint(tmp_path, src)
    assert r.returncode == 1 and "GUARDS-L1" in r.stdout and "routes.py:" in r.stdout, (r.stdout, r.stderr)


@pytest.mark.parametrize("src", [
    "from fastapi import Query\nfrom zbm_guards.strict_bool import WireBool\ndef r(a: WireBool = Query(False)): ...\n",
    "from fastapi import Query\nfrom zbm_guards.strict_bool import StrictBool\n"
    "def r(a: StrictBool = Query(False)): ...\n",
    "from typing import Annotated\nfrom fastapi import Query\ndef r(a: Annotated[bool, Query()] = False): ...\n",
    "def r(apply: bool = False): ...\n",
    "from fastapi import Query\ndef r(limit: int = Query(10)): ...\n",
])
def test_lint_passes_safe_forms(tmp_path, src):
    r = _lint(tmp_path, src)
    assert r.returncode == 0 and r.stdout == "", (r.stdout, r.stderr)


def test_lint_reports_every_site_with_its_line(tmp_path):
    r = _lint(tmp_path, "from fastapi import Query, Header\n"
                        "def a(x: bool = Query(False)): ...\n"
                        "def b(y: bool = Header(False)): ...\n")
    assert r.returncode == 1 and r.stdout.count("GUARDS-L1") == 2 and "routes.py:2" in r.stdout
    assert "routes.py:3" in r.stdout


def test_lint_refuses_unreadable_input(tmp_path):
    (tmp_path / "bad.py").write_text("def (:\n", encoding="utf-8")
    r = subprocess.run([sys.executable, "-I", str(LINT), str(tmp_path / "bad.py")], capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 2
    r = subprocess.run([sys.executable, "-I", str(LINT)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 2


def test_lint_scans_directories(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("from fastapi import Query\ndef r(x: bool = Query(False)): ...\n",
                                           encoding="utf-8")
    r = subprocess.run([sys.executable, "-I", str(LINT), str(tmp_path)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 1 and "a.py:2" in r.stdout


def test_detection_py_src_has_no_lax_boolean_parameters():
    """Pinned: main's detection-py routes have none today, so any new one fails here."""
    src = Path(__file__).resolve().parents[1] / "src"
    r = subprocess.run([sys.executable, "-I", str(LINT), str(src)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and r.stdout == "", r.stdout


# ---- env_number: exact range, no -0.0 -----------------------------------------------------------------------------

@pytest.mark.parametrize("raw", ["10.0000000000000001", "-0.0000000000000000001", "10.00000000000000000000001",
                                 "-0.000000001"])
def test_env_number_refuses_literals_that_would_round_into_range(raw):
    with pytest.raises(EnvValueError):
        env_number({"N": raw}, "N", default=5.0, lo=0.0, hi=10.0)


@pytest.mark.parametrize("raw", ["-0", "-0.0", "-00", "-.0", "+0", "0"])
def test_env_number_never_returns_negative_zero(raw):
    v = env_number({"N": raw}, "N", default=5.0, lo=0.0, hi=10.0)
    assert v == 0.0 and str(v) == "0.0"


def test_env_number_clamp_uses_the_exact_value():
    assert env_number({"N": "10.0000000000000001"}, "N", default=5.0, lo=0.0, hi=10.0, clamp=True) == 10.0
    assert str(env_number({"N": "-0"}, "N", default=5.0, lo=-1.0, hi=10.0, clamp=True)) == "0.0"
    assert env_number({"N": "-0.5"}, "N", default=5.0, lo=0.0, hi=10.0, clamp=True) == 0.0


def test_the_types_cannot_be_instantiated():
    for t in (StrictBool, WireBool, wire_bool({"on": True})):
        with pytest.raises(TypeError):
            t()
