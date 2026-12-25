"""Made-up web sites on 127.0.0.1 for the walk of the whole chain, with what is wrong with them written beside them."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from crawl_records import prose

BUSINESS = {"name": "Owned Example", "street_address": "100 Example Street", "locality": "Example City", "region": "CA",
            "telephone": "202-555-0100", "postal_code": "90001"}
PATHS = ("/", "/about", "/contact", *(f"/service-{n}" for n in range(1, 7)))


class Web:
    """All sites on one port; the Host header picks one. ``web[host, path]`` is HTML or (status, headers, body)."""

    def __init__(self) -> None:
        web = self
        self.pages: dict[tuple[str, str], object] = {}
        self.asked: list[tuple[str, str]] = []
        self.hold: threading.Event | None = None               # a page waits for it, so that a crawl can be cut off

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_a) -> None:
                pass

            def do_GET(self) -> None:  # noqa: N802
                key = (self.headers["Host"].split(":")[0], self.path)
                web.asked.append(key)
                if web.hold is not None and len(web.asked) > 8:
                    web.hold.wait(60)
                page = web.pages.get(key) or web.pages.get((key[0], "*")) or (404, {}, "<title>Not found</title>")
                status, headers, body = page if isinstance(page, tuple) else (200, {}, page)
                raw = body.encode()
                try:
                    self.send_response(status)
                    for k, v in ({"Content-Type": "text/html; charset=utf-8", "Content-Length": str(len(raw))}
                                 | headers).items():
                        self.send_header(k, v)
                    self.end_headers()
                    if self.command != "HEAD":
                        self.wfile.write(raw)
                except (BrokenPipeError, ConnectionResetError):
                    pass                                                                    # the crawler was killed

            do_HEAD = do_GET

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()

    def __setitem__(self, key: tuple[str, str], page: object) -> None:
        self.pages[key] = page

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def html(path: str, n: int, *, title: str | None = "", h1: str | None = "", about: str | None = "", head: str = "",
         body: str | None = None, name: str = BUSINESS["name"]) -> str:
    """A sound page unless told otherwise; None leaves the part out."""
    word = path.strip("/").replace("-", " ") or "home"
    menu = "".join(f'<a href="{p}">{p.strip("/").replace("-", " ") or "home"}</a> ' for p in PATHS)
    b = BUSINESS
    parts = ["<!doctype html><html lang=en><head><meta charset=utf-8>",
             "" if title is None else f"<title>{title or f'{word.title()} at {name}'}</title>",
             "" if about is None else f'<meta name=description content="{about or f"All about {word}, page {n}."}">',
             head, "</head><body><header><nav>", menu, "</nav></header><main>",
             "" if h1 is None else f"<h1>{h1 or word.title()}</h1>",
             f"<p>{prose(n)}</p>" if body is None else body,
             f"</main><footer><p>{name}</p><p>{b['street_address']}, {b['locality']}, {b['region']} "
             f"{b['postal_code']}</p>"
             '<p><a href="tel:+12025550100">(202) 555-0100</a></p></footer></body></html>']
    return "".join(parts)


def sitemap(host: str, paths) -> tuple:
    urls = "".join(f"<url><loc>http://{host}{p}</loc></url>" for p in paths)
    return 200, {"Content-Type": "application/xml"}, \
        f'<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'


def healthy(web: Web, host: str, more: tuple[str, ...] = (), name: str = BUSINESS["name"]) -> None:
    for n, path in enumerate(PATHS):
        web[host, path] = html(path, n, name=name)
    web[host, "/robots.txt"] = 200, {"Content-Type": "text/plain"}, \
        f"User-agent: *\nDisallow: /admin/\nSitemap: http://{host}/sitemap.xml\n"
    web[host, "/sitemap.xml"] = sitemap(host, (*PATHS, *more))


def lamp(price: str, shown: str) -> tuple[str, str]:
    """Markup and body of a page that sells one thing."""
    data = json.dumps({"@context": "https://schema.org", "@type": "Product", "name": "Desk lamp", "offers": {
        "@type": "Offer", "price": price, "priceCurrency": "USD"}})
    return f'<script type="application/ld+json">{data}</script>', f"<p>Price: ${shown}</p>"


def faulty(web: Web, host: str) -> tuple[set[tuple[str, str]], set[str]]:
    """The healthy site and more: (what is wrong: rule and address; addresses that only look wrong)."""
    at = f"http://{host}"
    other = "partner.test"
    web[other, "/robots.txt"] = 404, {}, ""
    web[other, "/fine"] = html("/fine", 900)
    in_map = ("/orphan", "/hidden", "/left-the-shop")
    healthy(web, host, in_map)
    wrong_markup, wrong_body = lamp("49.00", "59.00")
    right_markup, right_body = lamp("49.00", "49.00")
    text = f"<p>{prose(700)}</p>"
    pages = {
        # what is wrong
        "/no-title": html("/no-title", 101, title=None),
        "/no-heading": html("/no-heading", 102, h1=None),
        "/no-description": html("/no-description", 103, about=None),
        "/same-title-a": html("/same-title-a", 104, title="One title for two"),
        "/same-title-b": html("/same-title-b", 105, title="One title for two"),
        "/copy-a": html("/copy-a", 106, body=text),
        "/copy-b": html("/copy-b", 107, body=text),
        "/thin": html("/thin", 108, body="<p>Coming soon.</p>"),
        "/error": (500, {}, "<title>Error</title>"),
        "/step-1": (301, {"Location": "/step-2"}, ""),
        "/step-2": (301, {"Location": "/service-2"}, ""),
        "/circle-a": (302, {"Location": "/circle-b"}, ""),
        "/circle-b": (302, {"Location": "/circle-a"}, ""),
        "/lost-canonical": html("/lost-canonical", 109, head=f'<link rel=canonical href="{at}/nowhere">'),
        "/orphan": html("/orphan", 110),
        "/hidden": html("/hidden", 111, head="<meta name=robots content=noindex>"),
        "/call-us": html("/call-us", 112, body=f"<p>{prose(112)}</p>"
                         '<p><a href="tel:+13035550111">(202) 555-0100</a></p>'),
        "/form": html("/form", 113, body=f"<p>{prose(113)}</p><form action=http://forms.invalid/send "
                                         "method=post><input name=q>"
                                         "<button>Send</button></form>"),
        "/picture": html("/picture", 114, body=f'<p>{prose(114)}</p><img src="/img/gone.png" alt="A lamp">'),
        "/lamp-wrong": html("/lamp-wrong", 115, h1="Desk lamp", head=wrong_markup,
                            body=wrong_body + f"<p>{prose(115)}</p>"),
        "/broken-markup": html("/broken-markup", 116, head='<script type="application/ld+json">{"@type": </script>'),
        "/british": html("/british", 117, head=f'<link rel=alternate hreflang=en-UK href="{at}/british">'),
        "/partners": html("/partners", 118, body=f'<p>{prose(118)}</p>'
                                                 f'<p><a href="http://{other}/gone">A partner</a> and '
                                                 f'<a href="http://{other}/fine">another</a></p>'),
        # what only looks wrong
        "/login": html("/login", 201, body="<form action=/login method=post><input type=password name=p></form>"),
        "/ask": html("/ask", 206, body=f"<p>{prose(206)}</p><form action=/ask-gone method=post>"
                                       "<input name=q><button>Ask</button></form>"),  # only sending it would tell
        "/moved": (301, {"Location": "/service-4"}, ""),
        "/members": (403, {}, "<title>Members only</title>"),
        "/private-note": html("/private-note", 202, about=None, head="<meta name=robots content=noindex>"),
        "/print-me": html("/print-me", 3, head=f'<link rel=canonical href="{at}/service-1">'),
        "/lamp-right": html("/lamp-right", 204, h1="Desk lamp", head=right_markup,
                            body=right_body + f"<p>{prose(204)}</p>"),
        "/supplier": html("/supplier", 205, body=f"<p>{prose(205)}</p><p>Riverside Plumbing answers its own "
                                                 "customers at 303-555-0188 on every day of the week.</p>"),
    }
    for path, page in pages.items():
        web[host, path] = page
    linked = [p for p in pages if p not in ("/orphan", "/step-2", "/circle-b")]
    links = "".join(f'<li><a href="{p}">{p.strip("/").replace("-", " ")}</a></li>' for p in (*linked, "/gone"))
    web[host, "/about"] = html("/about", 1, body=f"<p>{prose(1)}</p><ul>{links}</ul>")
    wrong = {("title_missing", "/no-title"), ("h1_missing", "/no-heading"), ("description_missing", "/no-description"),
             ("title_duplicate", "/same-title-a"), ("duplicate_page", "/copy-a"), ("thin_page", "/thin"),
             ("server_error", "/error"), ("redirect_chain", "/step-1"), ("redirect_loop", "/circle-a"),
             ("canonical_target_bad", "/lost-canonical"), ("orphan_page", "/orphan"), ("sitemap_noindex", "/hidden"),
             ("sitemap_bad_url", "/left-the-shop"), ("tel_dead", "/call-us"), ("form_dead", "/form"),
             ("broken_asset", "/img/gone.png"), ("schema_mismatch", "/lamp-wrong"),
             ("schema_unparsable", "/broken-markup"), ("hreflang_bad_code", "/british"), ("broken_link", "/gone")}
    looks = {"/login", "/ask", "/moved", "/members", "/private-note", "/print-me", "/lamp-right", "/supplier"}
    return {(rule, at + path) for rule, path in wrong} | {("broken_external_link", f"http://{other}/gone")}, \
        {at + p for p in looks}
