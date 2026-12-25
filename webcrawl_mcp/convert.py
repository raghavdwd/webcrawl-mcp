import re

import trafilatura
from lxml import html
from markdownify import markdownify

from .losscheck import BLOCKS, SKIP, content_area, find_missing, parse, prose_coverage, structure_coverage

LAYOUT_CELL_CHARS = 3000
SVG_MARK = "#keep.png"
LOW_COVERAGE = 0.5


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


def rebuild_code_blocks(tree):
    # highlighters often make each line an element, with no newline characters in between
    for pre in tree.iter("pre"):
        text = pre.text_content()
        lines = pre.find_class("line")
        if "\n" not in text.strip() and len(lines) > 1:
            text = "\n".join(line.text_content() for line in lines)
        for child in list(pre):
            pre.remove(child)
        pre.text = None
        code = html.Element("code")
        code.text = text
        pre.append(code)


def simplify_links(tree):
    for link in tree.xpath("//*[self::h1 or self::h2 or self::h3 or self::h4 or self::h5 or self::h6]//a[starts-with(@href, '#')]"):
        link.drop_tag()
    # trafilatura loses the address when a link's text is wrapped in another element
    for link in tree.xpath("//a[@href]"):
        inner = list(link.iterdescendants())
        if inner and all(el.tag in ("span", "svg") or any(a.tag == "svg" for a in el.iterancestors()) for el in inner):
            text = " ".join("".join(link.xpath(".//text()[not(ancestor::svg)]")).split())
            if text:
                for child in list(link):
                    link.remove(child)
                link.text = text


def restore_paragraphs(tree):
    for span in tree.xpath("//span[@data-as='p']"):
        span.tag = "p"


def keep_formulas_together(tree):
    # a formula written straight into a <div> gets cut apart at its superscripts
    for div in tree.xpath("//div[.//sup or .//sub]"):
        if any(el.tag in BLOCKS for el in div.iterdescendants()):
            continue
        div.tag = "p"
        for span in list(div.iterdescendants("span")):
            span.drop_tag()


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
    rebuild_code_blocks(tree)
    simplify_links(tree)
    restore_paragraphs(tree)
    keep_formulas_together(tree)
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



def convert_whole_page(page, url):
    tree = parse(page)
    rebuild_code_blocks(tree)
    simplify_links(tree)
    tree.make_links_absolute(url, handle_failures="ignore")
    area = content_area(tree)
    for math in list(area.iter("math")):
        if math.get("alttext"):
            math.tag = "span"
            for child in list(math):
                math.remove(child)
            math.text = f"${math.get('alttext')}$"
    for el in [el for el in area.iter() if el.tag in SKIP]:
        if el.getparent() is not None:
            el.drop_tree()
    markdown = markdownify(html.tostring(area, encoding="unicode"), heading_style="ATX", bullets="-")
    return collapse_blank_lines(markdown).strip()


def convert(page, url):
    """Return the markdown, what seems to be missing, and the share of the page's prose kept."""
    markdown, missing = to_markdown(page, url)
    kept = prose_coverage(page, markdown or "")
    structure = structure_coverage(page, markdown or "")
    if min(kept, structure) < LOW_COVERAGE:
        whole = convert_whole_page(page, url)
        whole_kept = prose_coverage(page, whole)
        if whole_kept + structure_coverage(page, whole) > kept + structure:
            front = markdown.partition("\n---\n")[0] + "\n---\n" if (markdown or "").startswith("---\n") else ""
            return front + whole, find_missing(page, whole, url), whole_kept
    return markdown, missing, kept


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
