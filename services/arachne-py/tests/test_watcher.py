"""A change is judged source against source or rendered page against rendered page, never one against the other."""

import pytest

from arachne.extract import extract
from arachne.store import canonical
from arachne.urls import parse
from arachne.watcher import changes

URL = "http://shop.test/"
SHELL, OTHER_SHELL = b"<title>App</title><script>1</script>", b"<title>App 2</title><script>1</script>"
FULL, OTHER_FULL = b"<title>App</title><h1>Hats</h1>", b"<title>App</title><h1>Caps</h1>"


def crawled(store, source, render, rendered=None, previous=None):
    crawl = store.create_crawl(parse(URL), ["shop.test"], {}, previous)
    row = store.claim(crawl, "shop.test", 9)
    store.fetched(row, source, status=200, headers="{}")
    facts = {"extract_sha": store.put(canonical(extract(source, URL, {}))), "render": render}
    if rendered:
        facts |= {"rendered_sha": store.put(rendered), "rendered_extract_sha": store.put(
            canonical(extract(rendered, URL, {})))}
    store.done(row, **facts)
    store.set_state(crawl, "COMPLETE")
    return crawl


@pytest.mark.parametrize("before, after, change, fields", [
    ((SHELL, "NEEDED_OK", FULL), (SHELL, "NEEDED_OK", OTHER_FULL), "CHANGED", {"headings", "text"}),
    ((SHELL, "SAMPLED_SAME", FULL), (SHELL, "NOT_NEEDED"), "UNCHANGED", set()),
    ((SHELL, "NOT_RUN"), (SHELL, "SAMPLED_SAME", FULL), "UNCHANGED", set()),
    ((SHELL, "NEEDED_OK", FULL), (SHELL, "FAILED"), "UNSEEN", set()),
    ((SHELL, "NOT_RUN"), (SHELL, "NEEDED_OK", FULL), "UNSEEN", set()),
    ((SHELL, "NEEDED_OK", FULL), (OTHER_SHELL, "FAILED"), "CHANGED", {"title"})])
def test_source_and_rendered_page_are_never_compared_with_each_other(store, before, after, change, fields):
    first = crawled(store, *before)
    second = crawled(store, *after, previous=first)
    told, = changes(store, second)
    assert (told["change"], set(told["fields"])) == (change, fields)
