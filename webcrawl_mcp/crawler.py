import asyncio
import time
from collections import deque
from dataclasses import dataclass, field

from .urls import crawlable_links, normalize, origin

TIME_BUDGET = 120


@dataclass
class Crawl:
    pages: list = field(default_factory=list)
    unvisited: list[str] = field(default_factory=list)
    stopped: str = ""


async def crawl(session, start, max_pages, on_page=None, budget=TIME_BUDGET, clock=time.monotonic):
    start = normalize(start)
    site = origin(start)
    queue, queued, read = deque([start]), {start}, set()
    result = Crawl()
    began = clock()

    while queue:
        if len(result.pages) >= max_pages:
            result.stopped = f"reached the limit of {max_pages} pages"
            break
        delay = await session.crawl_delay(site) if result.pages else 0
        if clock() - began + delay >= budget:
            result.stopped = f"ran out of time ({budget} seconds)"
            break
        await asyncio.sleep(delay)

        page = await session.visit(queue.popleft())
        if page.status == "ok":
            if not result.pages:
                # example.com often redirects to www.example.com, so follow the start page there
                site = origin(page.final_url)
            if origin(page.final_url) != site:
                page.status, page.reason, page.text = "skipped", f"redirected to another site: {page.final_url}", ""
            elif page.final_url in read:
                page.status, page.reason, page.text = "skipped", f"same page as {page.final_url}", ""
            else:
                read.add(page.final_url)
                queued.add(page.final_url)
                page.links = crawlable_links(page.links, site)
                for link in page.links:
                    if link not in queued:
                        queued.add(link)
                        queue.append(link)
        result.pages.append(page)
        if on_page:
            await on_page(len(result.pages))

    result.unvisited = list(queue)
    return result
