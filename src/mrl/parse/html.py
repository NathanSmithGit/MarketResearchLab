"""Turn filing HTML into an ordered list of headings, paragraphs and tables.

Filings rarely use <h1>-<h6>: headings are just larger or bolder text. So the
parser computes each piece of text's font size and weight the way a browser
would (inherited through the tree) and decides what is a heading afterwards,
relative to the document's body text size. Larger sizes become higher levels.

Also handled: hidden inline-XBRL headers, running page headers repeated on
every page, financial tables whose "$", "(" and "%" sit in their own cells, and
tables used only for layout (bullet lists), which are turned back into text.
"""

from __future__ import annotations

import re
import warnings
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from bs4 import BeautifulSoup, NavigableString, Tag, XMLParsedAsHTMLWarning

from mrl.parse import layout

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

BLOCK_TAGS = {
    "address", "article", "aside", "blockquote", "body", "center", "dd", "div", "dl", "dt",
    "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "html",
    "li", "main", "nav", "ol", "p", "pre", "section", "table", "ul", "br",
}
HEADING_TAGS = {f"h{i}": i for i in range(1, 7)}
DROP_TAGS = {"script", "style", "head", "title", "ix:header", "noscript"}
# The SEC's SGML wrapper around exhibits. These tags are never closed, so the
# parser nests the whole document inside them: drop only their own label text.
SGML_TAGS = {"type", "sequence", "filename", "description"}
BULLETS = ("•", "●", "▪", "■", "◦", "‣", "–", "—", "-", "\u25cf", "\uf0b7", "\uf0a7")
DEFAULT_SIZE_PT = 10.0

_SPACE = re.compile(r"\s+")
_NUMERIC = re.compile(r"^[\(\-–—]?\$?\s*[\d,]*\.?\d+\s*%?\)?$|^[–—-]$|^n\.?[am]\.?$", re.IGNORECASE)
_FONT_SIZE = re.compile(r"font-size\s*:\s*([\d.]+)\s*(pt|px|%|em)?", re.IGNORECASE)
_FONT_WEIGHT = re.compile(r"font-weight\s*:\s*([\w]+)", re.IGNORECASE)
_HIDDEN = re.compile(r"display\s*:\s*none", re.IGNORECASE)


@dataclass
class Block:
    kind: str  # "heading" | "text" | "table"
    text: str = ""
    level: int = 0  # headings only: 1 is the top level
    rows: list[list[str]] = field(default_factory=list)  # tables only


@dataclass
class _Para:
    pieces: list[tuple[str, float, bool]] = field(default_factory=list)  # text, size, bold
    tag_level: int = 0  # set for real <h1>-<h6>

    @property
    def text(self) -> str:
        return clean("".join(p[0] for p in self.pieces))

    def size(self) -> float:
        weights: Counter[float] = Counter()
        for t, size, _ in self.pieces:
            weights[size] += len(t.strip())
        return weights.most_common(1)[0][0] if weights else DEFAULT_SIZE_PT

    def all_bold(self) -> bool:
        chars = [(len(t.strip()), b) for t, _, b in self.pieces if t.strip()]
        return bool(chars) and all(b for _, b in chars)


def clean(text: str) -> str:
    return _SPACE.sub(" ", text.replace("\xa0", " ")).strip()


def parse_file(path: Path) -> list[Block]:
    return parse_html(path.read_bytes())


def parse_html(html: bytes | str) -> list[Block]:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup.find_all(DROP_TAGS):
        tag.decompose()
    for tag in soup.find_all(style=_HIDDEN):
        tag.decompose()
    for tag in soup.find_all(SGML_TAGS):
        if tag.contents and isinstance(tag.contents[0], NavigableString):
            tag.contents[0].extract()
        tag.unwrap()

    items: list[_Para | list[list[str]]] = []
    if layout.is_positioned(soup):
        _read_positioned(soup, items)
    else:
        walker = _Walker(items)
        walker.walk(soup, DEFAULT_SIZE_PT, False)
        walker.flush()
    return _finalise(items)


def _read_positioned(soup: BeautifulSoup, items: list) -> None:
    for pieces in layout.regions(soup):
        rows = [r for r in map(merge_cells, layout.to_rows(pieces)) if r]
        if layout.is_table(rows, is_numeric):
            # Leading one-cell rows are the table's title: make them headings.
            while len(rows) > 2 and len(rows[0]) == 1 and not is_numeric(rows[0][0]):
                items.append(_Para([(rows.pop(0)[0], pieces[0].size_pt, True)]))
            items.append(rows)
        else:
            items.extend(_Para([(line.text, line.size_pt, line.bold)])
                         for line in layout.to_paragraphs(pieces))


class _Walker:
    def __init__(self, items: list):
        self.items = items
        self.para = _Para()

    def flush(self) -> None:
        if self.para.text:
            self.items.append(self.para)
        self.para = _Para()

    def walk(self, node: Tag, size: float, bold: bool) -> None:
        for child in node.children:
            if isinstance(child, NavigableString):
                if type(child) is NavigableString:  # skip comments, CDATA, doctype
                    self.para.pieces.append((str(child), size, bold))
                continue
            if not isinstance(child, Tag):
                continue
            name = child.name.lower()
            c_size, c_bold = _style(child, size, bold)
            if name == "table":
                self.flush()
                self._table(child)
            elif name == "br":
                self.para.pieces.append((" ", size, bold))
            elif name in BLOCK_TAGS:
                self.flush()
                if name in HEADING_TAGS:
                    self.para.tag_level = HEADING_TAGS[name]
                self.walk(child, c_size, c_bold)
                self.flush()
            else:
                self.walk(child, c_size, c_bold)

    def _table(self, table: Tag) -> None:
        rows = []
        for tr in table.find_all("tr"):
            if tr.find_parent("table") is not table:
                continue  # nested tables: their rows belong to the inner table's cell text
            cells = [clean(td.get_text(" ")) for td in tr.find_all(["td", "th"], recursive=False)]
            cells = merge_cells(cells)
            if any(cells):
                rows.append(cells)
        if not rows:
            return
        if is_data_table(rows):
            self.items.append(rows)
        else:  # layout table: each row is a line of text
            for row in rows:
                text = " ".join(c for c in row if c)
                self.items.append(_Para([(text, DEFAULT_SIZE_PT, False)]))


def _style(tag: Tag, size: float, bold: bool) -> tuple[float, bool]:
    name = tag.name.lower()
    if name in ("b", "strong"):
        bold = True
    if name in HEADING_TAGS:
        bold = True
    style = tag.get("style") or ""
    if m := _FONT_SIZE.search(style):
        val, unit = float(m.group(1)), (m.group(2) or "pt").lower()
        size = {"pt": val, "px": val * 0.75, "%": size * val / 100, "em": size * val}[unit]
    if m := _FONT_WEIGHT.search(style):
        w = m.group(1).lower()
        bold = w in ("bold", "bolder") or (w.isdigit() and int(w) >= 600)
    return size, bold


def merge_cells(cells: list[str]) -> list[str]:
    """Join "$" / "(" / ")" / "%" fragments to their numbers and drop empty cells."""
    out: list[str] = []
    pending_prefix = ""
    for c in cells:
        if not c:
            continue
        if c in ("$", "(", "$(", "($", "C$", "US$"):
            pending_prefix += c
            continue
        if c in (")", "%", ")%", "%)") and out:
            out[-1] += c
            continue
        out.append(pending_prefix + c)
        pending_prefix = ""
    return out


def is_numeric(cell: str) -> bool:
    return bool(_NUMERIC.match(cell.replace(" ", "")))


def is_data_table(rows: list[list[str]]) -> bool:
    """A table is data if it has numbers in it and more than one column."""
    cells = [c for r in rows for c in r]
    if not cells or len(rows) < 2 or max(len(r) for r in rows) < 2:
        return False
    return sum(is_numeric(c) for c in cells) / len(cells) >= 0.2


def _finalise(items: list) -> list[Block]:
    paras = [i for i in items if isinstance(i, _Para)]
    if not paras:
        return [Block("table", rows=i) for i in items]

    # Body size: the size carrying the most characters.
    weights: Counter[float] = Counter()
    for p in paras:
        weights[round(p.size(), 1)] += len(p.text)
    body = weights.most_common(1)[0][0]

    # Running headers/footers: short lines repeated many times, ignoring page numbers.
    counts = Counter(_shape(p.text) for p in paras if len(p.text) <= 80)
    boilerplate = {t for t, n in counts.items() if n >= 5}

    def heading_size(p: _Para) -> float | None:
        text = p.text
        if p.tag_level:
            return 100.0 - p.tag_level
        if (len(text) > 120 or not re.search(r"[A-Za-z]", text)
                or text.endswith((".", ",", ";", " and", " or")) or text.startswith(BULLETS)):
            return None
        size = round(p.size(), 1)
        if size >= body * 1.15:
            return size
        if p.all_bold() and size >= body * 0.95:
            return body  # bold at body size: the lowest heading level
        return None

    sizes = sorted({s for p in paras if (s := heading_size(p)) is not None}, reverse=True)
    level_of = {s: i + 1 for i, s in enumerate(sizes)}

    blocks: list[Block] = []
    for item in items:
        if isinstance(item, list):
            blocks.append(Block("table", rows=item))
            continue
        text = item.text
        if _shape(text) in boilerplate or _is_page_marker(text):
            continue
        hs = heading_size(item)
        if hs is not None:
            level = level_of[hs]
            prev = blocks[-1] if blocks else None
            if prev and prev.kind == "heading" and prev.level == level and text[:1].islower():
                prev.text += " " + text  # heading wrapped onto a second line
            else:
                blocks.append(Block("heading", text=text, level=level))
        elif blocks and blocks[-1].kind == "text" and _continues(blocks[-1].text, text):
            blocks[-1].text += " " + text  # paragraph split across a page break
        else:
            blocks.append(Block("text", text=text))
    return blocks


def _shape(text: str) -> str:
    return re.sub(r"\d+", "#", text)


def _is_page_marker(text: str) -> bool:
    return bool(re.fullmatch(r"(page\s*)?\d{1,3}|x{0,3}(ix|iv|v?i{0,3})|table of contents", text, re.IGNORECASE))


def _continues(prev: str, nxt: str) -> bool:
    return not prev.endswith((".", ":", "?", "!", ")", '"', "”")) and nxt[:1].islower()
