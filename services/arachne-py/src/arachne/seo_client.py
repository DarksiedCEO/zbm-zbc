"""The door to our own seo-py, and to nothing else: one address, given by the operator, never one from a page.

Signed like our other services: the service's bearer token and this caller's own token. No redirect is followed, no
proxy is used, and neither a token nor an answer's text ever reaches a message or a log."""

from __future__ import annotations

import ipaddress
import json
import re
import time
from urllib.parse import urlsplit

import httpx

CALLER_HEADER = "X-SEO-Caller-Token"
TOKENS = ("ARACHNE_SEO_TOKEN", "ARACHNE_SEO_CALLER_TOKEN")
ANSWER_MAX = 8 * 1024 * 1024
_ADDRESS = re.compile(r"https?://([A-Za-z0-9.-]{1,253}|\[[0-9a-f:]+\])(:[0-9]{1,5})?(/[A-Za-z0-9._~-]+)*/?")
_TOKEN = re.compile(r"[\x21-\x7e]{32,512}")
_CODE = re.compile(r"[A-Z][A-Z0-9_]{2,59}")


class NoAnswer(Exception):
    """Nothing that can be read came back. Whether the request took effect is not known."""


class Refusal(Exception):
    """An answer that is not a yes. ``code`` is seo-py's reason, or HTTP_<status> when it gave none."""

    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status, self.code = status, code


def _is_near(host: str) -> bool:
    """This machine or our private network: the only places where the tokens may travel without TLS."""
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return host == "localhost" or host.endswith(".internal")


class SeoClient:
    def __init__(self, address: str, token: str, caller_token: str, timeout_s: float = 20.0, answer_s: float = 60.0):
        if not _ADDRESS.fullmatch(address):
            raise ValueError("the address of seo-py must be http(s)://host[:port] without credentials or a query")
        if address.startswith("http:") and not _is_near(urlsplit(address).hostname or ""):
            raise ValueError("seo-py is reached by https, or by http on this machine or the private network only")
        if not (_TOKEN.fullmatch(token) and _TOKEN.fullmatch(caller_token)) or token == caller_token:
            raise ValueError(" and ".join(TOKENS) + " must be two different tokens of 32 to 512 characters")
        self.base, self.timeout_s, self.answer_s = address.rstrip("/") + "/seo/v1/tenants/", timeout_s, answer_s
        self._headers = {"Authorization": f"Bearer {token}", CALLER_HEADER: caller_token,
                         "Accept": "application/json", "Accept-Encoding": "identity"}

    @classmethod
    def from_env(cls, address: str, env: dict[str, str]) -> SeoClient:
        return cls(address, *((env.get(name) or "").strip() for name in TOKENS))

    def uploads(self, tenant: str) -> list[dict]:
        got = self._ask("GET", f"{tenant}/crawls", None)
        if not isinstance(got, list) or not all(map(_is_view, got)):
            raise NoAnswer
        return got

    def post(self, tenant: str, path: str, body: dict) -> dict:
        """``path``: "" opens an upload, "/<upload>/pieces" and "/<upload>/finish" go on with it."""
        got = self._ask("POST", f"{tenant}/crawls{path}", body)
        if not _is_view(got):
            raise NoAnswer
        return got

    def _ask(self, method: str, path: str, body: dict | None) -> object:
        end, got = time.monotonic() + self.answer_s, bytearray()
        try:
            with httpx.Client(timeout=self.timeout_s, follow_redirects=False, trust_env=False) as client, \
                    client.stream(method, self.base + path, json=body, headers=self._headers) as answer:
                for chunk in answer.iter_raw():
                    got += chunk
                    if len(got) > ANSWER_MAX or time.monotonic() > end:
                        raise NoAnswer
        except (httpx.HTTPError, httpx.InvalidURL, OSError):
            raise NoAnswer from None                   # not even as a cause: it can quote the request
        try:
            told = json.loads(got)
        except (ValueError, RecursionError):
            told = None
        if answer.status_code // 100 == 2:
            return told
        code = told.get("detail") if isinstance(told, dict) else None
        known = isinstance(code, str) and _CODE.fullmatch(code)
        raise Refusal(answer.status_code, code if known else f"HTTP_{answer.status_code}")


def _is_view(got: object) -> bool:
    return isinstance(got, dict) and all(isinstance(got.get(k), str) for k in ("upload_id", "crawl_id", "status")) \
        and re.fullmatch(r"seo-[a-z]{3}-[0-9a-f]{40}", got["upload_id"]) is not None \
        and type(got.get("next_seq")) is int
