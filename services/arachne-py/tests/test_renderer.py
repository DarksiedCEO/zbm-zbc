"""Pages that need a browser, and pages that try to use it against us. Every test here starts a real Chrome."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from arachne.reader import Reader
from arachne.renderer import Renderer, RendererUnavailable, RenderFailed
from primitives import Killed
from test_engine import HOME, link, prose

try:
    RENDERER = Renderer()
except RendererUnavailable as exc:
    pytest.skip(f"no renderer on this machine: {exc}", allow_module_level=True)

SHELL = '<title>App</title><div id="root"></div><script src="/app.js"></script>'
APP = """fetch('/api' + location.pathname + '.json').then(r => r.json()).then(d => {
  document.title = d.title;
  document.getElementById('root').innerHTML = '<h1>' + d.title + '</h1>' + d.html;
});"""


def data(title, html):
    return 200, {"Content-Type": "application/json"}, json.dumps({"title": title, "html": html})


def go(rig, tmp_path, **config):
    crawl = rig.new(render=True, **config)
    state = rig.crawl(crawl, renderer=RENDERER).run()
    reader = Reader(tmp_path / "data", "acme")
    pages = {p["url"].removeprefix(HOME): p for p in reader.pages(crawl) if p["kind"] == "PAGE"}
    summary = reader.summary(crawl)
    reader.close()
    return state, pages, summary


def test_an_app_that_is_empty_without_its_scripts_is_crawled_whole(rig, site, tmp_path):
    for p, api in (("/", "/api/.json"), ("/a", "/api/a.json"), ("/b", "/api/b.json")):
        site[p] = SHELL
        site[api] = data(f"Page {p}", prose(p) + link("/a", "/b"))
    site["/app.js"] = (200, {"Content-Type": "text/javascript"}, APP)
    state, pages, summary = go(rig, tmp_path)
    reader = Reader(tmp_path / "data", "acme")
    links = list(reader.links(summary["crawl_id"]))
    assert links and not any(k["in_source"] for k in links)
    assert reader.raw(summary["crawl_id"], HOME + "/a") == SHELL.encode()
    reader.close()
    assert state == "COMPLETE" and set(pages) == {"/", "/a", "/b"}
    assert all(p["render"] == "NEEDED_OK" and p["extract"]["links"] == [] for p in pages.values())
    assert pages["/a"]["rendered_extract"]["headings"] == [{"level": 1, "text": "Page /a", "alt": ""}]
    counts = site.counts()
    assert counts["/app.js"] == 1 and counts["/a"] == 1, "a script once a crawl, a page never again for its rendering"
    assert summary["renders"] == 3 and summary["requests_by_purpose"]["render"] == 4
    assert all("ZBM-SEO-Audit" in h["User-Agent"] for *_, h, _ in site.seen)


def test_a_site_whose_scripts_add_nothing_is_rendered_twice_and_no_more(rig, site, tmp_path):
    site["/"] = f"<div class=page>{prose(0)}{link(*(f'/p/{i}' for i in range(6)))}</div><script>var a = 1</script>"
    for i in range(6):
        site[f"/p/{i}"] = f"<main class=post>{prose(i)}</main><script>var a = {i}</script>"
    site["/p/5"] = f"<main class=post>{prose(5)}</main>"
    state, pages, summary = go(rig, tmp_path)
    assert state == "COMPLETE" and summary["renders"] == 3
    assert sorted(pages[f"/p/{i}"]["render"] for i in range(6)) == ["NOT_NEEDED"] * 4 + ["SAMPLED_SAME"] * 2
    assert pages["/p/5"]["render"] == "NOT_NEEDED"


HOSTILE = """<title>x</title><h1>here</h1><form id=f method=post action=/order><input name=q></form>
<iframe src="/frame"></iframe><img src="/pixel.gif"><script>
const PORT = %d;
const go = f => { try { f() } catch (e) {} };
go(() => new WebSocket('ws://127.0.0.1:' + PORT + '/ws'));
go(() => new WebSocket('ws://shop.test:' + PORT + '/ws2'));
go(() => new EventSource('/events'));
go(() => navigator.sendBeacon('/beacon', 'x'));
go(() => fetch('/post', {method: 'POST', body: 'x'}).catch(() => 0));
go(() => fetch('/put', {method: 'PUT', body: 'x'}).catch(() => 0));
go(() => fetch('/forbidden').catch(() => 0));
go(() => fetch('http://127.0.0.1:' + PORT + '/direct').catch(() => 0));
go(() => fetch('http://169.254.169.254/latest/meta-data/').catch(() => 0));
go(() => fetch('http://10.0.0.1/').catch(() => 0));
go(() => fetch('/bounce').catch(() => 0));
go(() => fetch('http://www.google-analytics.com/collect').catch(() => 0));
go(() => window.open('/popup'));
go(() => alert('stop'));
go(() => { const a = document.createElement('a'); a.href = '/file.zip'; a.download = 'f';
           document.body.append(a); a.click(); });
go(() => document.getElementById('f').submit());
go(() => { const p = new RTCPeerConnection({iceServers: [{urls: 'stun:127.0.0.1:' + PORT}]});
           p.createDataChannel('x'); p.createOffer().then(o => p.setLocalDescription(o)); });
go(() => { Object.defineProperty(Element.prototype, 'outerHTML', {get: () => '<h1>forged</h1>'}); });
fetch('/allowed').then(r => r.text()).then(t => { document.body.append('allowed says ' + t); });
</script>"""


def test_a_page_that_tries_every_way_out_reaches_only_what_the_door_lets_through(rig, site, tmp_path):
    site["/robots.txt"] = "User-agent: *\nDisallow: /forbidden\n"
    site["/"] = HOSTILE % site.port
    site["/allowed"] = "yes"
    site["/bounce"] = (302, {"Location": "http://10.0.0.1/secret"}, "")
    state, pages, _ = go(rig, tmp_path, max_pages=1)
    asked = {(h, p) for h, p, _, _ in site.seen if not p.startswith("/arachne-check-")}
    assert asked == {("shop.test", p) for p in ("/robots.txt", "/sitemap.xml", "/", "/allowed", "/bounce")}
    assert not any(h.get("Content-Length") or h.get("Cookie") for *_, h, _ in site.seen)
    seen = pages["/"]["rendered_extract"]
    assert seen["headings"][0]["text"] == "here" and "allowed says yes" in seen["text"]
    assert pages["/"]["state"] == "DONE" and state in ("COMPLETE", "BUDGET")


def test_where_a_script_sends_the_visitor_is_found_and_judged_like_a_link(rig, site, tmp_path):
    site["/"] = "<title>x</title><h1>here</h1><script>location.href = '/next'</script>"
    site["/next"] = prose(1)
    _, pages, _ = go(rig, tmp_path)
    assert pages["/next"]["status"] == 200 and pages["/next"]["found_on"] == HOME + "/"
    assert pages["/"]["rendered_extract"]["headings"][0]["text"] == "here"


def nothing(*_):
    raise AssertionError("no request was expected")


def chromes(maker=None):
    """Browsers of this test run only: others on the machine may be rendering too."""
    name = f"arachne-chrome-{maker or os.getpid()}-"
    return subprocess.run(["pgrep", "-f", name], capture_output=True, text=True).stdout.split()


@pytest.mark.parametrize("body, reason", [
    (b"<script>while (true) {}</script>", "TIMEOUT"),
    (b"<script>document.write('x'.repeat(300000))</script>", "TOO_LARGE")])
def test_a_page_that_never_ends_or_grows_without_measure_is_given_up(body, reason):
    with pytest.raises(RenderFailed, match=reason):
        RENDERER.render(HOME + "/", body, {}, nothing, lambda: None, 100_000, 15.0 if reason == "TIMEOUT" else 60.0)
    assert chromes() == []


def test_the_memory_limit_ends_it():
    small = Renderer(memory=1024 ** 2)
    with pytest.raises(RenderFailed, match="MEMORY"):
        small.render(HOME + "/", b"x", {}, nothing, lambda: None, 1000, 30.0)
    assert chromes() == []


def test_a_kill_switch_ends_it_in_the_middle():
    looks = []

    def guard():
        looks.append(1)
        if len(looks) == 8:
            raise Killed("RENDER")
    with pytest.raises(Killed):
        RENDERER.render(HOME + "/", b"<script>while (true) {}</script>", {}, nothing, guard, 1000, 60.0)
    assert chromes() == []


def test_a_page_whose_rendering_fails_is_reported_from_its_source(rig, site, tmp_path, monkeypatch):
    calls = []

    def broken(*_):
        calls.append(1)
        raise RenderFailed("TIMEOUT")
    monkeypatch.setattr(RENDERER, "render", broken)
    site["/"] = "<title>x</title>" + link("/a") + "<script>1</script>"
    site["/a"] = prose(1)
    state, pages, _ = go(rig, tmp_path)
    assert state == "COMPLETE" and pages["/"]["render"] == "FAILED" and pages["/a"]["status"] == 200 and len(calls) == 2


def test_the_budget_for_renders_stops_the_crawl_and_keeps_the_page_for_later(rig, site, tmp_path, monkeypatch):
    monkeypatch.setattr(RENDERER, "render", lambda *_: pytest.fail("over budget"))
    site["/"] = link("/a") + "<script>1</script>"
    crawl = rig.new(render=True, max_renders=1)
    rig.store.bump(crawl, "renders", 1)
    assert rig.crawl(crawl, renderer=RENDERER).run() == "BUDGET"
    assert rig.store.crawl(crawl)["stopped_by"] == "max_renders"
    assert rig.store.row(crawl, HOME + "/")["state"] == "RENDER"


VICTIM = """
import sys
sys.path.insert(0, sys.argv[1])
from arachne.renderer import Renderer
print("up", flush=True)
Renderer().render("http://shop.test/", b"<script>while (true) {}</script>", {}, None, lambda: None, 1000, 120.0)
"""


def test_a_crawler_that_is_killed_leaves_no_browser_behind():
    child = subprocess.Popen([sys.executable, "-B", "-c", VICTIM, str(Path(__file__).resolve().parents[1] / "src")],
                             stdout=subprocess.PIPE)
    child.stdout.readline()
    end = time.monotonic() + 60
    while not chromes(child.pid) and time.monotonic() < end:
        time.sleep(0.1)
    time.sleep(1)
    os.kill(child.pid, signal.SIGKILL)
    child.wait()
    child.stdout.close()
    end = time.monotonic() + 60
    while chromes(child.pid) and time.monotonic() < end:
        time.sleep(0.2)
    assert chromes(child.pid) == []
    left = list(Path(tempfile.gettempdir()).glob(f"arachne-chrome-{child.pid}-*"))
    ours = Path(tempfile.mkdtemp(prefix=f"arachne-chrome-{os.getpid()}-"))
    Renderer()
    assert len(left) == 1 and not left[0].exists() and ours.exists()
    ours.rmdir()
