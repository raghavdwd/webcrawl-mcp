import json
import re
from dataclasses import dataclass
from urllib.parse import urljoin

from lxml import html

SKIP = {
    "math",
    "script",
    "style",
    "noscript",
    "template",
    "svg",
    "nav",
    "footer",
    "form",
    "button",
    "iframe",
}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
KINDS = {"li": "list item", "td": "table cell", "th": "table cell", "pre": "code block"}
BLOCKS = {
    "p",
    "div",
    "section",
    "article",
    "main",
    "aside",
    "header",
    "blockquote",
    "figure",
    "figcaption",
    "ul",
    "ol",
    "dl",
    "dt",
    "dd",
    "table",
    "thead",
    "tbody",
    "tr",
    "body",
    "details",
    "summary",
    *HEADINGS,
    *KINDS,
}
SHORT = 20
ROOT_SHARE = 0.97


@dataclass(frozen=True)
class Missing:
    kind: str
    detail: str


def parse(page):
    tree = html.fromstring(page.encode(), parser=html.HTMLParser(encoding="utf-8"))
    for link in tree.find_class("mw-editsection"):
        link.drop_tree()
    join_custom_article(tree)
    expose_wiki_math(tree)
    show_hidden_math(tree)
    return tree


def join_custom_article(tree):
    # sites like Distill use tags such as <d-article>, with tables and notes in a separate <d-appendix>
    named = [el for el in tree.iter() if isinstance(el.tag, str) and "-" in el.tag]
    article = next((el for el in named if el.tag.endswith("-article")), None)
    if article is None:
        return
    article.tag = "article"
    for el in named:
        if el.tag.endswith("-appendix"):
            el.tag = "section"
            if article not in el.iterancestors():
                article.append(el)


def expose_wiki_math(tree):
    # Wikipedia keeps the LaTeX in data-mw, while trafilatura reads alttext
    for math in tree.iter("math"):
        if math.get("alttext") or not math.get("data-mw"):
            continue
        try:
            math.set(
                "alttext", json.loads(math.get("data-mw"))["body"]["extsrc"].strip()
            )
        except (ValueError, KeyError, TypeError, AttributeError):
            continue


def show_hidden_math(tree):
    # rendered Wikipedia pages hide the formula source and show a drawn copy instead
    for span in tree.find_class("mwe-math-mathml-a11y"):
        span.attrib.pop("style", None)
    for picture in tree.find_class("mwe-math-fallback-image-inline") + tree.find_class(
        "mwe-math-fallback-image-display"
    ):
        if picture.getparent() is not None:
            picture.drop_tree()


def squash(text):
    return "".join(c for c in text.lower() if c.isalnum())


def is_hidden(el):
    style = (el.get("style") or "").replace(" ", "").lower()
    return (
        el.get("hidden") is not None
        or el.get("aria-hidden") == "true"
        or "display:none" in style
    )


def text_blocks(root):
    found, buffer = [], []

    def flush(owner):
        text = " ".join("".join(buffer).split())
        buffer.clear()
        if squash(text):
            found.append((owner, text))

    def walk(el, owner):
        if isinstance(el.tag, str) and el.tag not in SKIP and not is_hidden(el):
            is_block = el.tag in BLOCKS
            if is_block:
                flush(owner)
            inner = el if is_block else owner
            buffer.append(el.text or "")
            for child in el:
                walk(child, inner)
            if is_block:
                flush(inner)
        buffer.append(el.tail or "")

    walk(root, root)
    flush(root)
    return found


def kind_of(el):
    for node in (el, *el.iterancestors()):
        if node.tag in KINDS:
            return KINDS[node.tag]
        if node.tag in HEADINGS:
            return "heading"
    return "text"


def markdown_texts(markdown):
    plain = re.sub(r"\]\((?:[^()\s]|\([^()\s]*\))*(?:\s\"[^\"]*\")?\)", "]", markdown)
    plain = re.sub(r"(?<!\\)</?(?:sup|sub|u|del|br|kbd|mark)\b[^>\n]*>", "", plain)
    plain = re.sub(r"^\s*\d+\.\s", "", plain, flags=re.M)
    # the untouched version covers code, which the cleanup above can damage
    lines = {squash(line) for line in plain.splitlines()}
    lines |= {
        squash(code)
        for code in re.findall(
            r"^[ ]*```\S*\n(.*?)^[ ]*```", markdown, flags=re.M | re.S
        )
    }
    no_math = re.sub(r"\$\$?[^$\n]+\$\$?", "", plain)
    return (squash(plain), squash(markdown), squash(no_math)), lines


def present_flags(blocks, markdown):
    texts, lines = markdown_texts(markdown)
    keys = [squash(text) for _, text in blocks]

    def has(key):
        return any(key in text for text in texts)

    flags = []
    for i, key in enumerate(keys):
        if len(key) >= SHORT:
            flags.append(has(key))
            continue
        # "HTTP" alone matches anywhere, so short text needs its own line or a matching neighbour
        pairs = [keys[i - 1] + key] if i else []
        pairs += [key + keys[i + 1]] if i + 1 < len(keys) else []
        flags.append(key in lines or any(has(pair) for pair in pairs))
    return flags


def article_root(body, blocks, flags):
    weight, total = {}, 0
    for (el, text), present in zip(blocks, flags):
        if present and len(text) >= 2 * SHORT:
            total += len(text)
            for node in (el, *el.iterancestors()):
                weight[node] = weight.get(node, 0) + len(text)

    root, child = body, body
    while child is not None:
        root = child
        child = next(
            (c for c in root if total and weight.get(c, 0) >= ROOT_SHARE * total), None
        )
    return root


def content_area(tree):
    main = tree.xpath("//main | //*[@role='main']")
    body = tree.find("body") if tree.tag == "html" else tree
    if len(main) == 1 and len(main[0].text_content()) > len(body.text_content()) / 2:
        return main[0]
    return body if body is not None else tree


def is_side_content(el):
    for node in (el, *el.iterancestors()):
        names = f"{node.get('id') or ''} {node.get('class') or ''}".lower()
        if node.tag in ("aside", "header") or "comment" in names:
            return True
    return False


def main_blocks(page):
    return [
        (el, text)
        for el, text in text_blocks(content_area(parse(page)))
        if not is_side_content(el)
    ]


def prose_coverage(page, markdown):
    """Share of the page's long text blocks that made it into the markdown."""
    blocks = [(el, text) for el, text in main_blocks(page) if len(text) >= 80]
    total = sum(len(text) for _, text in blocks)
    if not total:
        return 1.0
    flags = present_flags(blocks, markdown)
    return (
        sum(len(text) for (_, text), present in zip(blocks, flags) if present) / total
    )


def structure_coverage(page, markdown):
    """Share of the page's headings and code blocks that are still headings and code blocks."""
    wanted = {"heading": [], "code block": []}
    for el, text in main_blocks(page):
        if (kind := kind_of(el)) in wanted:
            wanted[kind].append(squash(text))
    if not any(wanted.values()):
        return 1.0

    fence = r"^[ ]*```[^\n]*\n(.*?)^[ ]*```"
    code = squash("".join(re.findall(fence, markdown, flags=re.M | re.S)))
    lines = re.sub(fence, "", markdown, flags=re.M | re.S).splitlines()
    titles = squash(
        "".join(
            re.sub(r"\]\([^)]*\)", "]", line) for line in lines if line.startswith("#")
        )
    )
    shares = [
        sum(text in found for text in texts) / len(texts)
        for texts, found in ((wanted["heading"], titles), (wanted["code block"], code))
        if texts
    ]
    return min(shares)


def missing_images(root, markdown, url):
    for img in root.iter("img"):
        if is_hidden(img) or any(
            a.tag in SKIP or is_hidden(a) for a in img.iterancestors()
        ):
            continue
        sizes = [img.get(k, "") for k in ("width", "height")]
        if any(s.isdigit() and int(s) <= 32 for s in sizes):
            continue
        sources = [
            v.strip()
            for k, v in img.items()
            if k in ("src", "data-src", "data-original") and v.strip()
        ]
        sources += [
            part.split()[0]
            for part in re.split(r",\s+", img.get("srcset") or "")
            if part.strip()
        ]
        links = [
            urljoin(url, s)
            for s in sources
            if not s.startswith("data:") and "placeholder" not in s
        ]
        if links and not any(link in markdown for link in links):
            yield Missing("image", f"{img.get('alt') or 'no description'}: {links[0]}")

    for svg in root.iter("svg"):
        labels = [" ".join(t.text_content().split()) for t in svg.iter("text")]
        if len(labels) >= 3:
            yield Missing("inline diagram", " / ".join(labels))


def missing_equations(root, markdown):
    # equations are skipped as text because their markup repeats each formula
    def pack(text):
        return "".join(text.replace("\\_", "_").split())

    packed = pack(markdown)
    for math in root.iter("math"):
        source = math.get("alttext") or math.findtext(".//annotation")
        if not source or pack(source) not in packed:
            yield Missing("equation", source or " ".join(math.text_content().split()))


def find_missing(page, markdown, url):
    tree = parse(page)
    body = tree.find("body") if tree.tag == "html" else tree
    if body is None:
        return []

    # metadata repeats the summary and lead image, which would hide their loss from the article
    if markdown.startswith("---\n"):
        markdown = markdown.partition("\n---\n")[2]

    blocks = text_blocks(body)
    flags = present_flags(blocks, markdown)
    root = article_root(body, blocks, flags)
    inside = set(root.iter())
    missing = [
        Missing(kind_of(el), text)
        for (el, text), present in zip(blocks, flags)
        if not present and el in inside
    ]
    return list(
        dict.fromkeys(
            [
                *missing,
                *missing_images(root, markdown, url),
                *missing_equations(root, markdown),
            ]
        )
    )
