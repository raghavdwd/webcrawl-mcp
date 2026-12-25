from urllib.parse import urldefrag, urlsplit, urlunsplit

DEFAULT_PORTS = {"http": 80, "https": 443}
FILE_ENDINGS = (
    ".pdf", ".zip", ".gz", ".tar", ".rar", ".7z", ".exe", ".dmg", ".iso", ".apk", ".deb", ".rpm",
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".avif", ".svg", ".ico", ".mp3", ".mp4", ".webm", ".mov",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".epub", ".css", ".js", ".json", ".xml", ".rss",
)


def normalize(url):
    parts = urlsplit(urldefrag(url.strip()).url)
    if parts.scheme not in DEFAULT_PORTS or not parts.hostname:
        raise ValueError(f"Not an http(s) URL: {url}")
    if parts.username or parts.password:
        raise ValueError("URLs containing a username or password are not supported")

    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    if parts.port and parts.port != DEFAULT_PORTS[parts.scheme]:
        host += f":{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path or "/", parts.query, ""))


def origin(url):
    parts = urlsplit(normalize(url))
    return f"{parts.scheme}://{parts.netloc}"


def crawlable_links(links, site):
    found = {}
    for link in links:
        try:
            url = normalize(link)
        except ValueError:
            continue
        if origin(url) == site and not urlsplit(url).path.lower().endswith(FILE_ENDINGS):
            found[url] = None
    return list(found)
