"""Read filings that were converted from PDF to absolutely positioned HTML.

Some filers (TD, for example) publish pages where every line of text is a <div>
placed by pixel coordinates, with no <table> or <p> at all. Reading those in
document order would run table columns together. Here each page region is rebuilt
from its coordinates: pieces at the same height form a row, and gaps in a row
separate cells. A region whose rows mostly hold several cells including numbers
is a table; anything else is running text.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from bs4 import BeautifulSoup, Tag

_ABSOLUTE = re.compile(r"position\s*:\s*absolute", re.IGNORECASE)
_PX = {k: re.compile(rf"(?:^|;)\s*{k}\s*:\s*(-?[\d.]+)px", re.IGNORECASE) for k in ("left", "top", "font-size")}
_BOLD = re.compile(r"font-weight\s*:\s*(bold|[6-9]00)", re.IGNORECASE)
POOL_PIECES = 3  # a cell can hold its text plus a footnote mark or two
MIN_POSITIONED = 200  # fewer positioned divs than this is ordinary HTML
ROW_TOLERANCE_PX = 3.5
CELL_GAP_PX = 7.0
CHAR_WIDTH = 0.5  # average glyph width as a share of the font size


@dataclass
class Line:
    text: str
    size_pt: float
    bold: bool
    x: float
    y: float

    @property
    def right(self) -> float:
        return self.x + len(self.text) * self.size_pt / 0.75 * CHAR_WIDTH


def _px(tag: Tag, key: str) -> float | None:
    m = _PX[key].search(tag.get("style") or "")
    return float(m.group(1)) if m else None


def _is_absolute(tag: Tag) -> bool:
    return bool(_ABSOLUTE.search(tag.get("style") or ""))


def is_positioned(soup: BeautifulSoup) -> bool:
    """True if most of the text is placed by coordinates.

    Counting positioned divs isn't enough: ordinary filings use hundreds of them
    for decoration while their text is in normal paragraphs and tables.
    """
    divs = soup.find_all("div", style=_ABSOLUTE)
    if len(divs) < MIN_POSITIONED:
        return False
    inside = sum(len(d.get_text(strip=True)) for d in divs
                 if not any(_is_absolute(p) for p in d.parents if isinstance(p, Tag)))
    return inside >= 0.5 * len(soup.get_text(strip=True))


def regions(soup: BeautifulSoup) -> list[list[Line]]:
    """Text pieces grouped by top-level positioned region, in document order.

    Some tables position every cell directly in a shared container instead of
    wrapping the table in a region, so neighbouring small regions with the same
    parent are pooled into one.
    """
    out: list[list[Line]] = []
    pool_parent: Tag | None = None  # container of the pool being filled, if any
    for region in soup.find_all("div", style=_ABSOLUTE):
        if any(_is_absolute(p) for p in region.parents if isinstance(p, Tag)):
            continue  # not top level
        pieces: list[Line] = []
        _collect(region, _px(region, "left") or 0.0, _px(region, "top") or 0.0, 10.0, False, pieces)
        if not pieces:
            continue
        if len(pieces) <= POOL_PIECES and pool_parent is region.parent:
            out[-1].extend(pieces)
        else:
            out.append(pieces)
        pool_parent = region.parent if len(pieces) <= POOL_PIECES else None
    return out


def _collect(tag: Tag, x: float, y: float, size_px: float, bold: bool, out: list[Line]) -> None:
    """Add this positioned div's own text, then recurse into positioned children."""
    size_px = _px(tag, "font-size") or size_px
    bold = bold or bool(_BOLD.search(tag.get("style") or ""))
    children: list[Tag] = []
    text = _own_text(tag, children)
    if text.strip():
        out.append(Line(re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip(),
                        size_px * 0.75, bold, x, y))
    for c in children:
        _collect(c, x + (_px(c, "left") or 0.0), y + (_px(c, "top") or 0.0), size_px, bold, out)


def _own_text(tag: Tag, positioned: list[Tag]) -> str:
    parts = []
    for child in tag.children:
        if isinstance(child, Tag):
            if _is_absolute(child):
                positioned.append(child)
            else:
                parts.append(_own_text(child, positioned))
        else:
            parts.append(str(child))
    return "".join(parts)


def to_rows(pieces: list[Line]) -> list[list[str]]:
    lines: list[list[Line]] = []
    for p in sorted(pieces, key=lambda p: (p.y, p.x)):
        if lines and abs(p.y - lines[-1][0].y) <= ROW_TOLERANCE_PX:
            lines[-1].append(p)
        else:
            lines.append([p])
    rows = []
    for line in lines:
        line.sort(key=lambda p: p.x)
        cells, right = [line[0].text], line[0].right
        for p in line[1:]:
            if p.x - right < CELL_GAP_PX and not _starts_number(p.text):
                cells[-1] += " " + p.text
            else:
                cells.append(p.text)
            right = max(right, p.right)
        rows.append(cells)
    return rows


def _starts_number(text: str) -> bool:
    return bool(re.match(r"^[($–—-]*\s*\d|^[$–—(-]$", text))


def is_table(rows: list[list[str]], is_numeric: Callable[[str], bool]) -> bool:
    if len(rows) < 2:
        return False
    tabular = sum(len(r) >= 2 and any(is_numeric(c) for c in r[1:]) for r in rows)
    return tabular >= 2 and tabular / len(rows) >= 0.3


def to_paragraphs(pieces: list[Line]) -> list[Line]:
    """Join consecutive lines with the same style; break on style, gap or bullet."""
    out: list[Line] = []
    last_y = 0.0
    for p in pieces:
        prev = out[-1] if out else None
        same = (prev and prev.bold == p.bold and abs(prev.size_pt - p.size_pt) < 0.3
                and p.y - last_y <= p.size_pt / 0.75 * 1.6 and not p.text.startswith(("•", "●", "–")))
        if same:
            prev.text += " " + p.text
        else:
            out.append(Line(p.text, p.size_pt, p.bold, p.x, p.y))
        last_y = p.y
    return out
