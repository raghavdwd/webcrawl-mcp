import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright
from protego import Protego

from .convert import convert
from .netguard import BlockedAddress, GuardProxy, is_public, resolve
from .report import without_metadata
from .urls import normalize, origin

AGENT = "webcrawl-mcp"
LOAD_TIMEOUT_MS = 20_000
SETTLE_TIMEOUT_MS = 5_000
ROBOTS_TIMEOUT_MS = 10_000
MIN_WORDS = 50
GOOD_COVERAGE = 0.8
SKIPPED_RESOURCES = {"image", "media", "font"}

READ_PAGE = """() => {
  const seen = {
    title: document.title,
    text: document.body ? document.body.innerText : "",
    links: [...document.querySelectorAll("a[href]")].map(a => a.href).filter(h => typeof h === "string"),
    canvases: [...document.querySelectorAll("canvas")].filter(c => c.clientWidth >= 100 && c.clientHeight >= 50).length,
  };
  // web components keep content in shadow roots, which normal HTML export leaves out
  const flatten = root => {
    for (const host of [...root.querySelectorAll("*")].reverse()) {
      if (!host.shadowRoot) continue;
      flatten(host.shadowRoot);
      const copy = document.createElement("div");
      copy.append(...[...host.shadowRoot.childNodes].map(n => n.cloneNode(true)));
      const slots = [...host.shadowRoot.querySelectorAll("slot")];
      [...copy.querySelectorAll("slot")].forEach((slot, i) =>
        slot.replaceWith(...slots[i].assignedNodes({flatten: true}).map(n => n.cloneNode(true))));
      host.replaceChildren(copy);
    }
  };
  flatten(document);
  seen.html = document.documentElement.outerHTML;
  return seen;
}"""


@dataclass
class Page:
    url: str
    status: str = "ok"
    final_url: str = ""
    http_status: int | None = None
    reason: str = ""
    title: str = ""
    text: str = ""
    links: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def is_thin(text):
    return len(without_metadata(text).split()) < MIN_WORDS


def short_error(error):
    return str(error).splitlines()[0][:200]


class Session:
    """One cookie-free browser context, used for a single tool call."""

    def __init__(self, context, allow):
        self.context = context
        self.allow = allow
        self.robots = {}
        self.load_media = False

    async def filter_request(self, route):
        if route.request.resource_type in SKIPPED_RESOURCES and not self.load_media:
            await route.abort()
        else:
            await route.continue_()

    async def robots_for(self, url):
        site = origin(url)
        if site not in self.robots:
            self.robots[site] = await self.load_robots(site)
        return self.robots[site]

    async def load_robots(self, site):
        try:
            response = await self.context.request.get(f"{site}/robots.txt", timeout=ROBOTS_TIMEOUT_MS)
        except PlaywrightError:
            return None
        if response.status >= 500:
            return None
        return Protego.parse(await response.text() if response.ok else "")

    async def refusal(self, url):
        rules = await self.robots_for(url)
        if rules is None:
            return "robots.txt could not be loaded, so the site was left alone"
        return "" if rules.can_fetch(url, AGENT) else "disallowed by robots.txt"

    async def crawl_delay(self, url):
        rules = await self.robots_for(url)
        return float(rules.crawl_delay(AGENT) or 0) if rules else 0.0

    async def visit(self, url):
        result = Page(url=url, final_url=url)
        try:
            parts = urlsplit(url)
            await resolve(parts.hostname, parts.port or 443, self.allow)
            if reason := await self.refusal(url):
                result.status, result.reason = "skipped", reason
                return result
            await self.load(result)
            if result.status == "ok" and is_thin(result.text):
                # some pages show nothing until their images and sounds have loaded
                self.load_media = True
                try:
                    result = Page(url=url, final_url=url)
                    await self.load(result)
                finally:
                    self.load_media = False
            if result.status == "ok" and is_thin(result.text):
                result.notes.append("Very little text found. This may be an error page, or need clicks or a login.")
        except (BlockedAddress, OSError, ValueError, PlaywrightError) as e:
            result.status, result.reason = "failed", short_error(e)
        return result

    async def load(self, result):
        tab = await self.context.new_page()
        try:
            response = await tab.goto(result.url, wait_until="domcontentloaded", timeout=LOAD_TIMEOUT_MS)
            result.http_status = response.status if response else None
            result.final_url = normalize(tab.url)
            if result.final_url != result.url and (reason := await self.refusal(result.final_url)):
                result.status, result.reason = "skipped", f"redirected to {result.final_url}: {reason}"
                return
            if response and response.status >= 400:
                result.status, result.reason = "failed", f"HTTP {response.status}"
                return
            kind = (response.headers.get("content-type") or "text/html") if response else "text/html"
            if not kind.startswith(("text/", "application/xhtml")):
                result.status, result.reason = "failed", f"not a web page ({kind.split(';')[0]})"
                return

            try:
                await tab.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)
            except PlaywrightError:
                pass
            seen = await tab.evaluate(READ_PAGE)
        finally:
            await tab.close()

        result.title = seen["title"].strip()
        result.links = seen["links"]
        await self.fill_text(result, seen)

    async def fill_text(self, result, seen):
        try:
            markdown, missing, kept = await asyncio.to_thread(convert, seen["html"], result.final_url)
        except Exception as e:
            markdown, missing, kept = None, [], 1.0
            result.notes.append(f"Markdown conversion failed: {short_error(e)}")

        visible = seen["text"].strip()
        if len(without_metadata(markdown or "").split()) < min(MIN_WORDS, len(visible.split())):
            result.text = visible
            result.notes.append("No clear article found, so this is the page's plain visible text.")
        else:
            result.text = markdown
            if kept < GOOD_COVERAGE:
                result.notes.append(f"INCOMPLETE: only about {kept:.0%} of this page's text was captured.")
            result.missing = [f"[{item.kind}] {item.detail}" for item in missing]
        if seen["canvases"]:
            result.notes.append(f"{seen['canvases']} canvas drawing(s) on this page can't be read as text.")


class Browser:
    def __init__(self, allow=is_public):
        self.allow = allow
        self.lock = asyncio.Lock()
        self.proxy = self.playwright = self.chromium = None

    async def ensure_started(self):
        async with self.lock:
            if self.chromium and self.chromium.is_connected():
                return
            await self.stop()
            self.proxy = GuardProxy(self.allow)
            address = await self.proxy.start()
            self.playwright = await async_playwright().start()
            self.chromium = await self.playwright.chromium.launch(
                # without this bypass rule Chromium would reach localhost directly
                proxy={"server": address, "bypass": "<-loopback>"},
                args=["--force-webrtc-ip-handling-policy=disable_non_proxied_udp"],
            )

    async def stop(self):
        if self.chromium:
            await self.chromium.close()
        if self.playwright:
            await self.playwright.stop()
        if self.proxy:
            self.proxy.stop()
        self.proxy = self.playwright = self.chromium = None

    @asynccontextmanager
    async def session(self):
        await self.ensure_started()
        context = await self.chromium.new_context(accept_downloads=False, service_workers="block")
        try:
            session = Session(context, self.allow)
            await context.route("**/*", session.filter_request)
            yield session
        finally:
            await context.close()
