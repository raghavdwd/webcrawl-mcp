import re

import trafilatura

from .losscheck import find_missing, parse

LAYOUT_CELL_CHARS = 3000
SVG_MARK = "#keep.png"


def mark_svgs(tree):
    # trafilatura drops images without a known extension, and .svg isn't on its list
    for img in tree.iter("img"):
        src = img.get("src", "").strip()
        if re.search(r"\.svg(?=$|[?#])", src, re.I):
            img.set("src", src + SVG_MARK)


def unwrap_layout_tables(tree):
    for table in list(tree.iter("table")):
        cells = table.xpath("./tr/td | ./tbody/tr/td")
        if not any(len(cell.text_content()) > LAYOUT_CELL_CHARS for cell in cells):
            continue
        # old sites use tables for page layout; as divs their text keeps its paragraphs
        for el in [table, *table.xpath("./tbody | ./tr | ./tbody/tr"), *cells]:
            el.tag = "div"


def collapse_blank_lines(markdown):
    # odd-numbered parts are fenced code, where blank lines must survive
    parts = re.split(r"(^[ ]*```.*?^[ ]*```[ ]*$)", markdown, flags=re.M | re.S)
    parts[::2] = [re.sub(r"\n{3,}", "\n\n", part) for part in parts[::2]]
    return "".join(parts)


def drop_empty_anchors(tree):
    # icon-only permalinks in headings make short sections look like menus
    for a in tree.xpath("//*[self::h1 or self::h2 or self::h3 or self::h4 or self::h5 or self::h6]//a"):
        if not a.text_content().strip() and a.find(".//img") is None:
            a.drop_tree()


def unwrap_linked_code(tree):
    # trafilatura moves links found inside inline code to the wrong place in the sentence
    for code in tree.xpath("//code[.//a][not(ancestor::pre)]"):
        code.drop_tag()


def unwrap_objects(tree):
    # an <img> inside <object> is a fallback copy of the same picture
    for obj in tree.xpath("//object[.//img]"):
        obj.drop_tag()


def extract(page, url, favor_recall):
    tree = parse(page)
    drop_empty_anchors(tree)
    unwrap_linked_code(tree)
    unwrap_objects(tree)
    unwrap_layout_tables(tree)
    mark_svgs(tree)
    markdown = trafilatura.extract(
        tree,
        url=url,
        output_format="markdown",
        include_formatting=True,
        include_links=True,
        include_images=True,
        include_tables=True,
        include_comments=False,
        with_metadata=True,
        favor_recall=favor_recall,
    )
    return collapse_blank_lines(markdown.replace(SVG_MARK, "")) if markdown else None



def lost_chars(missing):
    return sum(len(item.detail) for item in missing)


def to_markdown(page, url):
    """Return the markdown and what it seems to be missing."""
    best = extract(page, url, favor_recall=False)
    if not best:
        best = extract(page, url, favor_recall=True)
        return best, find_missing(page, best, url) if best else []

    missing = find_missing(page, best, url)
    if missing:
        fuller = extract(page, url, favor_recall=True)
        if fuller and len(fuller.split()) >= len(best.split()):
            fuller_missing = find_missing(page, fuller, url)
            if lost_chars(fuller_missing) < lost_chars(missing):
                return fuller, fuller_missing
    return best, missing
