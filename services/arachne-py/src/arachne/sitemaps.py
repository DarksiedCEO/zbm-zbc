"""Sitemap files: XML (urlset, index), their gzip form, and plain lists of addresses. A file that is not well-formed is
reported as such, and what could be read before the fault is still used."""

from __future__ import annotations

import re
import zlib
from dataclasses import dataclass, field
from xml.parsers import expat

URLS_MAX = 50_000                  # the protocol's limit for one file
LOC_MAX = 2_048


@dataclass
class Sitemap:
    type: str = "none"
    well_formed: bool = True
    error: str | None = None
    pages: list[tuple[str, str | None]] = field(default_factory=list)
    children: list[str] = field(default_factory=list)
    truncated: bool = False

    def facts(self) -> dict:
        return {"well_formed": self.well_formed, "error": self.error, "type": self.type, "urls": len(self.pages),
                "children": len(self.children), "truncated": self.truncated}


class _Refused(Exception):
    pass


def _unpack(body: bytes, limit: int) -> bytes:
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = d.decompress(body, limit + 1)
    if len(out) > limit:
        raise _Refused("larger than the limit when unpacked")
    if not d.eof:
        raise _Refused("the gzip file ends early")
    return out


class _Reader:
    def __init__(self, out: Sitemap):
        self.out, self.path, self.text = out, [], []
        self.loc: str | None = None
        self.lastmod: str | None = None

    def start(self, name: str, _: dict) -> None:
        name = name.rpartition(" ")[2].lower()
        self.path.append(name)
        self.text = []
        if len(self.path) == 1:
            self.out.type = {"urlset": "urlset", "sitemapindex": "index"}.get(name, "none")
            if self.out.type == "none":
                raise _Refused("not a sitemap")
        elif len(self.path) == 2:
            self.loc = self.lastmod = None

    def data(self, text: str) -> None:
        if len(self.path) == 3 and sum(map(len, self.text)) <= LOC_MAX:
            self.text.append(text)

    def end(self, _: str) -> None:
        name = self.path.pop()
        value = "".join(self.text).strip()
        if len(self.path) == 2 and name in ("loc", "lastmod") and 0 < len(value) <= LOC_MAX:
            setattr(self, name, value)
        elif len(self.path) == 1 and self.loc:
            if len(self.out.pages) + len(self.out.children) >= URLS_MAX:
                self.out.truncated = True
            elif self.out.type == "index":
                self.out.children.append(self.loc)
            else:
                self.out.pages.append((self.loc, self.lastmod))

    @staticmethod
    def entity(*_: object) -> None:
        raise _Refused("entity declarations are not read")


def read_sitemap(body: bytes, limit: int) -> Sitemap:
    out = Sitemap()
    try:
        if body[:2] == b"\x1f\x8b":
            body = _unpack(body, limit)
        start = body.lstrip(b"\xef\xbb\xbf \t\r\n")
        if start and not start.startswith(b"<") and re.match(rb"https?://", start):
            out.type = "text"
            lines = [x.strip() for x in start.decode("utf-8", errors="replace").splitlines() if x.strip()]
            out.truncated = len(lines) > URLS_MAX
            out.pages = [(x, None) for x in lines[:URLS_MAX] if len(x) <= LOC_MAX]
            return out
        reader, parser = _Reader(out), expat.ParserCreate(namespace_separator=" ")
        parser.StartElementHandler, parser.EndElementHandler = reader.start, reader.end
        parser.CharacterDataHandler, parser.EntityDeclHandler = reader.data, reader.entity
        parser.Parse(start, True)
    except expat.ExpatError as exc:
        out.well_formed, out.error = False, f"{expat.errors.messages[exc.code]} (line {exc.lineno})"
    except (_Refused, zlib.error, ValueError) as exc:
        out.well_formed, out.error = False, str(exc)[:200]
    return out
