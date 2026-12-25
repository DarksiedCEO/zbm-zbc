"""Local web sites on 127.0.0.1, one server for many host names (the Host header picks the site)."""

from __future__ import annotations

import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_GET(self):  # noqa: N802
        site = self.server.site
        host = self.headers["Host"].split(":")[0]
        with site.lock:
            site.seen.append((host, self.path, dict(self.headers.items()), time.monotonic()))
            site.open += 1
            site.most_open = max(site.most_open, site.open)
        try:
            keys = [(host, p) for p in (self.path, self.path.split("?")[0], "*")]
            page = next((site.pages[k] for k in keys if k in site.pages), None)
            if callable(page):
                page = page(self)
            if page is not None:
                self.send(*(page if isinstance(page, tuple) else (200, {}, page)))
            elif not any(k in site.pages for k in keys):
                self.send(404, {}, "<title>Not found</title>")
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            with site.lock:
                site.open -= 1

    do_HEAD = do_POST = do_GET

    def send(self, status, headers, body):
        body = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        for k, v in {"Content-Type": "text/html; charset=utf-8", "Content-Length": str(len(body)), **headers}.items():
            if v is not None:
                self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)


class Site:
    """``site["/a"] = html`` or ``(status, headers, body)`` or a function of the request handler."""

    def __init__(self, name="shop.test"):
        self.name, self.pages, self.seen = name, {}, []
        self.lock, self.open, self.most_open = threading.Lock(), 0, 0
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.httpd.daemon_threads = True
        self.httpd.site = self
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, args=(0.05,), daemon=True).start()

    def __setitem__(self, path, page):
        host, path = path if isinstance(path, tuple) else (self.name, path)
        self.pages[(host, path)] = page

    def paths(self, host=None):
        """What was asked for, in order, without the crawler's own housekeeping."""
        return [p for h, p, _, _ in self.seen if h == (host or self.name)
                and p not in ("/robots.txt", "/sitemap.xml") and not p.startswith("/arachne-check-")]

    def counts(self):
        return Counter(self.paths())

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
