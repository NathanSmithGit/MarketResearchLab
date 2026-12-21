"""Read reported figures straight out of a filing's inline XBRL.

The SEC company-facts API lags behind new filings, so the latest quarters can
be missing from it. The same figures are tagged inside the filing documents
(<ix:nonFraction>), so this reads them directly. Only whole-company figures are
kept (contexts without dimensions), matching what the company-facts API holds.

One filing can spread its inline XBRL over several documents: the contexts and
units may sit in the main document while the tagged numbers sit in exhibits, so
the whole filing is read together.
"""

from __future__ import annotations

import json
import re
import warnings
from pathlib import Path

from bs4 import BeautifulSoup, Tag, XMLParsedAsHTMLWarning

from mrl.ingest.xbrl import Fact, dedupe

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

_WORDS = {"no": 0, "none": 0, "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4,
          "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}


class _Context:
    def __init__(self, start: str, end: str, dimensional: bool):
        self.start, self.end, self.dimensional = start, end, dimensional


def extract_filing(folder: Path) -> list[Fact]:
    meta = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
    soups = []
    for name in meta.get("documents", []):
        path = folder / name
        if path.exists() and path.suffix.lower() in (".htm", ".html"):
            raw = path.read_bytes()
            low = raw.lower()
            # Figures and the contexts/units they refer to can be in different documents.
            if b"<ix:nonfraction" in low or b"<xbrli:context" in low:
                soups.append(BeautifulSoup(raw, "lxml"))
    if not soups:
        return []

    contexts: dict[str, _Context] = {}
    units: dict[str, str] = {}
    dei: dict[str, str] = {}
    for soup in soups:
        contexts.update(_contexts(soup))
        units.update(_units(soup))
        for tag in soup.find_all("ix:nonnumeric"):
            name = tag.get("name", "")
            if name.startswith("dei:"):
                dei.setdefault(name[4:], tag.get_text(" ", strip=True))

    fy = dei.get("DocumentFiscalYearFocus", "")
    out: list[Fact] = []
    for soup in soups:
        for tag in soup.find_all("ix:nonfraction"):
            ctx = contexts.get(tag.get("contextref", ""))
            if ctx is None or ctx.dimensional:
                continue
            value = parse_value(tag)
            if value is None:
                continue
            taxonomy, _, concept = tag.get("name", "").partition(":")
            if not concept:
                continue
            out.append(Fact(
                ticker=meta["ticker"], taxonomy=taxonomy, concept=concept, label=concept,
                unit=units.get(tag.get("unitref", ""), tag.get("unitref", "")),
                value=value, start=ctx.start, end=ctx.end,
                fiscal_year=int(fy) if fy.isdigit() else None,
                fiscal_period=dei.get("DocumentFiscalPeriodFocus", ""),
                form=meta["form"], filed=meta["filing_date"], accession=meta["accession"],
                frame="",
            ))
    return dedupe(out)


def parse_value(tag: Tag) -> float | None:
    """The tag's number with its scale and sign applied, or None if unreadable."""
    fmt = (tag.get("format") or "").lower()
    text = tag.get_text("", strip=True).lower()
    if fmt.endswith("fixed-zero"):
        number = 0.0
    elif fmt.endswith("numwordsen"):
        if text not in _WORDS:
            return None
        number = float(_WORDS[text])
    else:
        digits = re.sub(r"[^\d.]", "", text.replace(",", "") if "comma-decimal" not in fmt
                        else text.replace(".", "").replace(",", "."))
        if digits in ("", "."):
            if text.strip() in ("-", "–", "—"):
                number = 0.0
            else:
                return None
        else:
            number = float(digits)
    scale = tag.get("scale")
    if scale and scale.lstrip("-").isdigit():
        number *= 10 ** int(scale)
    if tag.get("sign") == "-":
        number = -number
    return number


def _contexts(soup: BeautifulSoup) -> dict[str, _Context]:
    out = {}
    for c in soup.find_all("xbrli:context"):
        instant = c.find("xbrli:instant")
        start = c.find("xbrli:startdate")
        end = c.find("xbrli:enddate")
        dimensional = c.find(["xbrldi:explicitmember", "xbrldi:typedmember"]) is not None
        out[c.get("id")] = _Context(
            start=start.get_text(strip=True) if start else "",
            end=(instant or end).get_text(strip=True) if (instant or end) else "",
            dimensional=dimensional,
        )
    return out


def _measure(text: str) -> str:
    text = text.strip()
    prefix, _, local = text.partition(":")
    return local if prefix in ("iso4217", "xbrli", "utr") and local else text


def _units(soup: BeautifulSoup) -> dict[str, str]:
    out = {}
    for u in soup.find_all("xbrli:unit"):
        num, den = u.find("xbrli:unitnumerator"), u.find("xbrli:unitdenominator")
        if num and den:
            out[u.get("id")] = (f"{_measure(num.find('xbrli:measure').get_text())}/"
                                f"{_measure(den.find('xbrli:measure').get_text())}")
        elif m := u.find("xbrli:measure"):
            out[u.get("id")] = _measure(m.get_text())
    return out
