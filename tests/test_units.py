import asyncio

import pytest

from webcrawl_mcp.browser import Page
from webcrawl_mcp.crawler import crawl
from webcrawl_mcp.netguard import BlockedAddress, is_public, resolve
from webcrawl_mcp.report import CRAWL_CHARS, find_section, format_crawl, format_page
from webcrawl_mcp.urls import crawlable_links, normalize

SITE = "https://a.com"


class FakeSession:
    def __init__(self, links, special=None):
        self.links = links
        self.special = special or {}

    async def crawl_delay(self, _url):
        return 0

    async def visit(self, url):
        path = url.removeprefix(SITE)
        page = Page(url=url, final_url=url, title=path, text=f"text of {path}")
        page.links = [SITE + p if p.startswith("/") else p for p in self.links.get(path, [])]
        for key, value in self.special.get(path, {}).items():
            setattr(page, key, value)
        return page


def run_crawl(links, max_pages=20, special=None, **kwargs):
    return asyncio.run(crawl(FakeSession(links, special), SITE, max_pages, **kwargs))


def test_normalize():
    assert normalize("HTTPS://A.com:443#top") == "https://a.com/"
    assert normalize("http://a.com:8080/x?q=1#y") == "http://a.com:8080/x?q=1"


@pytest.mark.parametrize("url", ["ftp://a.com", "file:///etc/passwd", "javascript:1", "a.com", "https://u:p@a.com"])
def test_normalize_rejects(url):
    with pytest.raises(ValueError):
        normalize(url)


def test_crawlable_links():
    links = [f"{SITE}/x#1", f"{SITE}/x#2", "https://b.com/", "http://a.com/", f"{SITE}/f.PDF", "mailto:x@a.com"]
    assert crawlable_links(links, SITE) == [f"{SITE}/x"]


@pytest.mark.parametrize("ip", [
    "127.0.0.1", "10.0.0.1", "172.16.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1",
    "::1", "fe80::1%eth0", "fd00::1", "::ffff:127.0.0.1", "2002:7f00:1::", "64:ff9b::7f00:1",
])
def test_private_addresses(ip):
    assert not is_public(ip)


def test_public_addresses():
    assert is_public("1.1.1.1") and is_public("2606:4700:4700::1111")


@pytest.mark.parametrize("host", ["localhost", "127.1", "2130706433", "0x7f000001"])
def test_resolve_blocks_disguised_localhost(host):
    with pytest.raises(BlockedAddress):
        asyncio.run(resolve(host, 80))


def test_crawl_visits_each_page_once():
    result = run_crawl({"/": ["/a", "/b", "/a#x", "https://b.com/"], "/a": ["/", "/b"], "/b": ["/a"]})
    assert [p.url for p in result.pages] == [f"{SITE}/", f"{SITE}/a", f"{SITE}/b"]
    assert not result.unvisited and not result.stopped


def test_crawl_page_limit():
    result = run_crawl({"/": ["/a", "/b", "/c"]}, max_pages=2)
    assert len(result.pages) == 2 and len(result.unvisited) == 2 and "limit" in result.stopped


def test_crawl_time_limit():
    ticks = iter(range(0, 1000, 50))
    result = run_crawl({"/": ["/a", "/b", "/c"]}, budget=120, clock=lambda: next(ticks))
    assert "time" in result.stopped and result.unvisited


def test_crawl_reports_failures_and_continues():
    result = run_crawl({"/": ["/a", "/b"]}, special={"/a": {"status": "failed", "reason": "HTTP 500"}})
    assert [p.status for p in result.pages] == ["ok", "failed", "ok"]
    assert "Status: failed (HTTP 500)" in format_crawl(result)


def test_crawl_redirects():
    www = "https://www.a.com"
    result = run_crawl({"/": [f"{www}/x", "/y"]}, special={"/": {"final_url": f"{www}/"}})
    assert [p.url for p in result.pages] == [f"{SITE}/", f"{www}/x"]
    result = run_crawl({"/": ["/out", "/dup"]}, special={
        "/out": {"final_url": "https://b.com/"}, "/dup": {"final_url": f"{SITE}/"},
    })
    assert [p.status for p in result.pages] == ["ok", "skipped", "skipped"]


def test_crawl_report_stays_bounded():
    paths = [f"/{i}" for i in range(99)]
    result = run_crawl({"/": paths, **{p: paths for p in paths}}, 100, {p: {"text": "word\n" * 20000} for p in paths})
    report = format_crawl(result)
    assert len(report) < CRAWL_CHARS * 1.5 and "TRUNCATED" in report


TEXT = "# One\nintro\n```\n# not a heading\n```\n## Two\nbody\n### Deep\nmore\n## Three\nend\n"


def test_sections():
    assert find_section(TEXT, "two") == "## Two\nbody\n### Deep\nmore"
    assert find_section(TEXT, "not a heading") is None


def test_long_page_can_be_read_completely():
    page = Page(url=SITE, final_url=SITE, text="# Big\n" + "".join(f"line {i}\n" for i in range(9000)))
    offset, collected = 0, ""
    while True:
        out = format_page(page, offset=offset)
        body = out.split("instructions.\n\n", 1)[1]
        chunk, more, tail = body.partition("\n\n[TRUNCATED")
        collected += chunk
        if not more:
            break
        offset = int(tail.split("offset=")[1].split(",")[0])
    assert collected == page.text


def test_failed_page_is_an_error():
    with pytest.raises(ValueError, match="HTTP 404"):
        format_page(Page(url=SITE, status="failed", reason="HTTP 404"))
