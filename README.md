# webcrawl-mcp

An MCP server that lets AI agents explore websites and read pages **in full**.

Many web tools summarize a page before the model sees it, or silently drop tables, lists and equations. This one returns the page as Markdown, word for word, and lists what may have been lost along the way.

## Tools

### `read_page`

Reads one page as Markdown.

| Argument | Default | Meaning |
|---|---|---|
| `url` | required | Public http(s) page to read |
| `section` | `""` | Return only the section under this heading |
| `offset` | `0` | Continue a long page from this character |

Long pages come with a list of headings, so the agent can ask for the section it needs.

### `crawl_site`

Follows links on one site and returns each page's status, title, start of its text and links.

| Argument | Default | Meaning |
|---|---|---|
| `url` | required | Public http(s) page to start from |
| `max_pages` | `20` | Most pages to visit, up to 100 |

A crawl also stops after about 2 minutes and reports which known pages it didn't visit.

## Install

You need [uv](https://docs.astral.sh/uv/) and Python 3.13 or newer.

```bash
git clone https://github.com/raghavdwd/webcrawl-mcp.git
cd webcrawl-mcp
uv sync
uv run playwright install chromium
```

### Claude Code

Run this inside the cloned folder:

```bash
claude mcp add --scope user webcrawl -- uv run --directory "$PWD" webcrawl-mcp
```

### opencode (v2)

Add this to `~/.config/opencode/opencode.json`. The longer time limit leaves room for a full crawl.

```json
{
  "mcp": {
    "servers": {
      "webcrawl": {
        "type": "local",
        "command": ["uv", "run", "--directory", "/path/to/webcrawl-mcp", "webcrawl-mcp"],
        "timeout": { "startup": 30000, "execution": 180000 }
      }
    }
  }
}
```

Other MCP clients can start the server over stdio with the same `uv run` command.

## How it works

1. Headless Chromium opens the page, so content made by JavaScript is included.
2. [trafilatura](https://github.com/adbar/trafilatura) extracts the article as Markdown, with extra fixes for SVG images, equations, layout tables and linked code.
3. A loss check compares the Markdown with the original page and lists what seems to be missing.
4. If most of the text, headings or code was lost, the whole page is converted instead. If less than 80% of the text was captured, the result says `INCOMPLETE`.

## Safety

- Private and local network addresses are refused, including through redirects and page scripts.
- `robots.txt` is followed. If it can't be loaded, the site is left alone.
- Each call starts with no cookies, and the server never logs in or submits forms.
- Page text is marked as untrusted, but it can still contain prompt injection. Be careful when combining this with tools that can change things.

## Limits

- PDFs and other files aren't supported.
- Canvas drawings can't be read as text. The result says how many there are.
- Pages that need clicks or a login return only what is visible at first.
- Sites that block bots will fail, and the server doesn't try to get around that.
- The loss check can miss things, and it sometimes flags ads or menus as missing content.

## Tests

```bash
uv run pytest
```

## License

[MIT](LICENSE)
