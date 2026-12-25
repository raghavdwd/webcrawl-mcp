import time
from contextlib import asynccontextmanager
from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from playwright.async_api import Error as PlaywrightError
from pydantic import Field

from .browser import Browser, short_error
from .crawler import crawl
from .report import format_crawl, format_page
from .urls import normalize

CACHE_SECONDS = 600
CACHE_PAGES = 20

browser = Browser()
cache = {}


@asynccontextmanager
async def readable_errors():
    # the SDK hides the message of any other exception from the agent
    try:
        yield
    except ValueError as e:
        raise ToolError(str(e)) from e
    except PlaywrightError as e:
        raise ToolError(f"Browser error: {short_error(e)}") from e


@asynccontextmanager
async def lifespan(_server):
    try:
        yield
    finally:
        await browser.stop()


mcp = MCPServer("webcrawl-mcp", lifespan=lifespan)


@mcp.tool(structured_output=False)
async def crawl_site(
    url: Annotated[str, Field(description="Public http(s) URL to start from")],
    ctx: Context,
    max_pages: Annotated[int, Field(ge=1, le=100, description="Most pages to visit")] = 20,
) -> str:
    """Explore a website: open pages in a headless browser, follow links on the same site, and
    return each page's status, title, start of its text and links. Long pages are cut short;
    use read_page for the full text of one page. Follows robots.txt and never logs in."""

    async def on_page(done):
        await ctx.report_progress(done, max_pages)

    async with readable_errors(), browser.session() as session:
        return format_crawl(await crawl(session, url, max_pages, on_page))


@mcp.tool(structured_output=False)
async def read_page(
    url: Annotated[str, Field(description="Public http(s) URL to read")],
    section: Annotated[str, Field(description="Return only the section under this heading")] = "",
    offset: Annotated[int, Field(ge=0, description="Continue a long page from this character")] = 0,
) -> str:
    """Read one web page as Markdown, word for word and not summarized, including JavaScript-rendered
    content. Content that may have been lost in conversion is listed at the end. Long pages
    come with a list of headings; use section or offset to get the rest."""
    async with readable_errors():
        url = normalize(url)
        saved = cache.get(url)
        if not saved or time.monotonic() - saved[0] > CACHE_SECONDS:
            async with browser.session() as session:
                page = await session.visit(url)
            saved = (time.monotonic(), page)
            if page.status == "ok":
                cache.pop(url, None)
                cache[url] = saved
                if len(cache) > CACHE_PAGES:
                    del cache[next(iter(cache))]
        return format_page(saved[1], section, offset)


def main():
    mcp.run()


if __name__ == "__main__":
    main()
