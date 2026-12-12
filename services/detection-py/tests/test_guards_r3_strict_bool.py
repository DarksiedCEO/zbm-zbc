"""Round 3, rt-gremlin p63: WireBool as a Cookie. Starlette parses the Cookie header the way RFC 6265 section 5.2
tells a user agent to (leading and trailing whitespace of a cookie value is removed), so ``flag= true`` reaches
the validator as ``"true"``. That is the cookie's value on the wire, not a lax form; the module docstring says so
and this test pins both halves: the trimmed value is accepted, every other non-wire form is still refused."""

from __future__ import annotations

from typing import Annotated

import pytest
from fastapi import Cookie, FastAPI
from fastapi.testclient import TestClient

from zbm_guards import strict_bool
from zbm_guards.strict_bool import WireBool

app = FastAPI()


@app.get("/c")
def c(flag: Annotated[WireBool, Cookie()] = False):
    return {"v": flag}


def _get(raw_header: str) -> tuple[int, str]:
    r = TestClient(app).get("/c", headers={"cookie": raw_header})
    return r.status_code, r.text


@pytest.mark.parametrize("raw", ["flag=true", "flag= true", "flag=true ", "flag=\ttrue"])
def test_cookie_whitespace_is_trimmed_by_the_cookie_parser_per_rfc_6265(raw):
    assert _get(raw) == (200, '{"v":true}')


@pytest.mark.parametrize("raw", ["flag=TRUE", "flag=1", "flag=yes", "flag=on", "flag=t rue", "flag=zzCANARY7"])
def test_other_non_wire_cookie_forms_are_refused_and_not_echoed(raw):
    status, text = _get(raw)
    assert status == 422 and raw.split("=", 1)[1] not in text


def test_the_docstring_states_the_cookie_rule():
    doc = strict_bool.__doc__ or ""
    assert "RFC 6265" in doc and "Cookie" in doc
