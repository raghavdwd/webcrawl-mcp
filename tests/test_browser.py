import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from webcrawl_mcp.browser import Browser
from webcrawl_mcp.crawler import crawl

PROSE = "<p>" + "This paragraph is ordinary article text about crawling. " * 12 + "</p>"
hits = []


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        hits.append(self.path)
        pages = {
            "/robots.txt": (200, "text/plain", "User-agent: *\nDisallow: /secret"),
            "/": (200, "text/html", f"""<title>Home</title><article><h1>Home</h1>{PROSE}</article>
                <a href="/js">js</a><a href="/secret">s</a><a href="/gone">g</a><a href="/data">d</a>
                <a href="/to-secret">r</a>"""),
            "/js": (200, "text/html", f"""<title>JS</title><article id=x></article><script>
                document.getElementById("x").innerHTML = "<h1>Made by script</h1>{PROSE}"</script>"""),
            "/data": (200, "application/json", "{}"),
            "/shadow": (200, "text/html", f"""<title>S</title><article><h1>Shadow</h1>{PROSE}<x-code>slotted</x-code>
                </article><script>document.querySelector("x-code").attachShadow({{mode: "open"}}).innerHTML =
                "<pre><code>hidden = 1\\nprint(hidden)</code></pre><p><slot></slot></p>"</script>"""),
            "/leak": (200, "text/html", f"""<title>Leak</title><p id=r>waiting</p><script>
                fetch("http://" + location.search.slice(1) + "/internal", {{mode: "no-cors"}})
                  .finally(() => document.getElementById("r").textContent = "done")</script>"""),
        }
        if self.path == "/to-secret":
            self.send_response(302)
            self.send_header("Location", "/secret")
            self.end_headers()
            return
        status, kind, body = pages.get(self.path.partition("?")[0], (404, "text/html", "nope"))
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *_args):
        pass


@pytest.fixture
def site():
    hits.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture
def internal():
    server = ThreadingHTTPServer(("127.0.0.2", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"127.0.0.2:{server.server_port}"
    server.shutdown()


async def with_session(allow, action):
    browser = Browser(allow)
    try:
        async with browser.session() as session:
            return await action(session)
    finally:
        await browser.stop()


def test_crawl_local_site(site):
    result = asyncio.run(with_session(lambda _ip: True, lambda s: crawl(s, site, 20)))
    pages = {p.url.removeprefix(site): p for p in result.pages}
    assert pages["/"].title == "Home" and "ordinary article text" in pages["/"].text
    assert "Made by script" in pages["/js"].text
    assert pages["/secret"].status == "skipped" and "robots.txt" in pages["/secret"].reason
    assert pages["/to-secret"].status == "skipped" and not pages["/to-secret"].text
    assert pages["/gone"].reason == "HTTP 404"
    assert pages["/data"].status == "failed" and "not a web page" in pages["/data"].reason


def test_private_site_is_never_contacted(site):
    page = asyncio.run(with_session(lambda _ip: False, lambda s: s.visit(site + "/")))
    assert page.status == "failed" and "private" in page.reason
    assert hits == []


def test_browser_itself_cannot_reach_blocked_addresses(site):
    async def go(session):
        tab = await session.context.new_page()
        response = await tab.goto(site + "/")
        robots = await session.context.request.get(site + "/robots.txt")
        return response.status, robots.status

    assert asyncio.run(with_session(lambda _ip: False, go)) == (403, 403)
    assert hits == []


def test_page_script_cannot_reach_blocked_addresses(site, internal):
    leak = f"{site}/leak?{internal}"
    page = asyncio.run(with_session(lambda ip: ip != "127.0.0.2", lambda s: s.visit(leak)))
    assert "done" in page.text and "/internal" not in hits

    # without the block the same script does get through, so the check above means something
    asyncio.run(with_session(lambda _ip: True, lambda s: s.visit(leak)))
    assert "/internal" in hits


def test_server_explains_errors():
    from mcp import Client
    from webcrawl_mcp.server import mcp

    async def go():
        async with Client(mcp) as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            local = await client.call_tool("read_page", {"url": "http://localhost:1/"})
            bad = await client.call_tool("crawl_site", {"url": "ftp://a.com"})
            return tools, local, bad

    tools, local, bad = asyncio.run(go())
    assert tools == {"crawl_site", "read_page"}
    assert local.is_error and "private" in local.content[0].text
    assert bad.is_error and "http(s)" in bad.content[0].text


def test_near_empty_page_gets_a_warning(site):
    page = asyncio.run(with_session(lambda _ip: True, lambda s: s.visit(site + "/leak")))
    assert any("Very little text" in note for note in page.notes)


def test_shadow_dom_content_is_read(site):
    page = asyncio.run(with_session(lambda _ip: True, lambda s: s.visit(site + "/shadow")))
    assert "hidden = 1\nprint(hidden)" in page.text and "slotted" in page.text
