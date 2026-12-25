# Working on webcrawl-mcp

Python MCP server with two tools, `crawl_site` and `read_page`.

## Commands

```bash
uv sync
uv run playwright install chromium
uv run pytest
uv run webcrawl-mcp
```

The last command starts the server on stdio, so it waits silently for a client.

## Layout

| File in `webcrawl_mcp/` | Job |
|---|---|
| `server.py` | MCP tools, page cache, error messages |
| `crawler.py` | Crawl order, page and time limits |
| `browser.py` | Playwright, `robots.txt`, loading one page |
| `netguard.py` | Proxy that blocks private addresses |
| `convert.py` | HTML to Markdown |
| `losscheck.py` | Finds content missing from the Markdown |
| `report.py` | Text returned to the agent, sections, truncation |
| `urls.py` | URL cleanup and same-site links |

## Rules

- Never print to stdout. It carries the MCP protocol, so a stray `print` breaks the connection.
- All network traffic must go through the browser context, which uses `GuardProxy`. Don't add a separate HTTP client.
- Keep Chromium's `<-loopback>` proxy bypass rule. Without it, pages can reach localhost directly.
- Raise `ValueError` or `ToolError` for problems the agent should see. The MCP SDK hides the message of other exceptions.
- Report failures and cut text clearly. Never return partial content as if it were complete.
- Any limit you add needs a way to get the rest, such as `section` or `offset`.
- When extraction changes, check real pages too. Most bugs here only appeared on live sites.
- Tests must not depend on public websites. Use the local test server in `tests/test_browser.py`.
- Write comments only for things that aren't obvious from the code.
