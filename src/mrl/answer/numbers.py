"""Find the figures in a piece of text and compare them with a source.

Language models misquote numbers in ways that look right, so every figure in an
answer is checked in two independent ways: does it appear in the passage the
sentence cites, and does it match a figure the bank reported in XBRL?
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_SCALES = {"trillion": 1e12, "tn": 1e12, "billion": 1e9, "bn": 1e9, "b": 1e9,
           "million": 1e6, "mm": 1e6, "m": 1e6, "thousand": 1e3}
_NUMBER = re.compile(
    r"(?P<open>\()?(?P<sign>[-−–])?\s?(?P<cur>(?:C|US|CA|CAD|USD)?\s?\$)?\s?(?P<open2>\()?"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"\s?(?P<unit>%|per\s?cent\b|percent\b|basis points\b|bps\b|trillion\b|billion\b|million\b|thousand\b"
    r"|tn\b|bn\b|mm\b|[BM]\b)?", re.IGNORECASE)
_CITATION = re.compile(r"\[\d+(?:\s*,\s*\d+)*\]")
_NOT_FIGURES = re.compile(
    r"\b(?:fiscal|fy|note|table|page|section|tier|basel|stage|ifrs|ias|form|item|level|q[1-4])\s*'?\d+\w*"
    r"|\b(?:january|february|march|april|may|june|july|august|september|october|november|december)"
    r"\s+\d{1,2}(?:,?\s+\d{4})?|\b(?:10-[kq]|40-f|6-k)\b|\bq[1-4]\b|\bcet ?1\b", re.IGNORECASE)


@dataclass(frozen=True)
class Figure:
    text: str
    value: float  # with million/billion applied; percentages as written
    unit: str  # "%", "bps", "money" or "" (a bare number)
    decimals: int
    scale: float

    @property
    def tolerance(self) -> float:
        """Half a unit in the last digit written: $9.4 billion covers 9.35-9.45."""
        return 0.5 * 10 ** -self.decimals * self.scale * 1.0001


def find_figures(text: str) -> list[Figure]:
    """Figures worth checking. Skips citations, years, dates and labels like "Tier 1"."""
    text = _NOT_FIGURES.sub(" ", _CITATION.sub(" ", text))
    out = []
    for m in _NUMBER.finditer(text):
        raw, unit = m["num"], (m["unit"] or "").lower().replace(" ", "")
        plain = raw.replace(",", "")
        decimals = len(plain.partition(".")[2])
        money = bool((m["cur"] or "").strip())
        if not unit and not money and re.fullmatch(r"(19|20)\d\d", raw):
            continue  # a year
        if not unit and not money and "," not in raw and "." not in raw and float(plain) < 100:
            continue  # small counts ("three segments, 12 months")
        scale = _SCALES.get(unit, 1.0)
        kind = {"%": "%", "percent": "%", "bps": "bps", "basispoints": "bps"}.get(
            unit, "money" if money or scale > 1 else "")
        out.append(Figure(m[0].strip(), float(plain) * scale, kind, decimals, scale))
    return out


def table_numbers(text: str) -> set[float]:
    """Every number written in a passage, ignoring sign."""
    return {float(n.replace(",", "")) for n in re.findall(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?", text)}


def in_passage(fig: Figure, numbers: set[float]) -> bool:
    """Is the figure in the passage, allowing rounding and tables in millions?"""
    scales = (1.0,) if fig.unit in ("%", "bps") else (1.0, 1e3, 1e6, 1e9, 1e12)
    return any(abs(n * s - fig.value) <= fig.tolerance for n in numbers for s in scales)


def table_scale(text: str) -> str:
    """The unit a table's heading gives for its amounts: "millions", "billions" or ""."""
    top = " ".join(text.splitlines()[:4])
    m = re.search(r"\b(thousands|millions|billions)\b", top, re.IGNORECASE) if text.startswith("|") else None
    return m[1].lower() if m else ""


def lacks_scale(fig: Figure, numbers_in_scaled_tables: set[float]) -> bool:
    """"$67,777" copied from a table in millions, without saying "million"."""
    return fig.scale == 1 and fig.unit in ("money", "") and fig.value >= 1000 \
        and fig.value in numbers_in_scaled_tables
