"""Work out which bank and period a question is about.

Embeddings are poor at telling "fiscal 2024" from "fiscal 2025" or one bank from
another, and picking the wrong year is the most damaging mistake a financial
assistant can make. So banks and periods are read with explicit rules and applied
as filters, leaving the embeddings to match the topic.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

ALIASES = {
    "BMO": ("bmo", "bank of montreal"),
    "RY": ("rbc", "royal bank of canada", "royal bank"),
    "TD": ("td", "td bank", "toronto-dominion", "toronto dominion"),
    "BNS": ("bns", "scotiabank", "bank of nova scotia"),
    "CM": ("cibc", "canadian imperial bank of commerce", "canadian imperial"),
    "JPM": ("jpm", "jpmorgan", "jp morgan", "j.p. morgan", "jpmorgan chase"),
    "BAC": ("bac", "bank of america", "bofa"),
    "C": ("citi", "citigroup", "citibank"),
    "WFC": ("wfc", "wells fargo"),
}
_CANADIAN = ("BMO", "RY", "TD", "BNS", "CM")
_US = ("JPM", "BAC", "C", "WFC")
_GROUPS = (
    (r"\b(big five|big 5|canadian banks|canadian peers)\b", _CANADIAN),
    (r"\b(us banks|u\.s\. banks|american banks)\b", _US),
)
_YEAR = re.compile(r"(?<!\d)(20[1-4]\d)\b")
# "The 2020 consent orders" names a thing; "the 2025 annual report" names a period.
_YEAR_IN_NAME = re.compile(
    r"\bthe 20\d\d (?!annual|fiscal|financial|report|result|year|quarter|figure|filing)", re.IGNORECASE)
_SHORT_YEAR = re.compile(r"\bfy\s*'?(\d{2})\b", re.IGNORECASE)
_QUARTER = re.compile(r"\bq([1-4])\b|\b(first|second|third|fourth)[ -]quarter\b", re.IGNORECASE)
_WORDS = {"first": 1, "second": 2, "third": 3, "fourth": 4}


@dataclass(frozen=True)
class QueryScope:
    tickers: tuple[str, ...] = ()
    years: tuple[int, ...] = ()
    quarter: str = ""  # "Q1".."Q4", or empty for the full year / not stated


def read_scope(question: str) -> QueryScope:
    text = question.lower()
    tickers = [t for t, names in ALIASES.items()
               if any(re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", text) for n in names)]
    for pattern, group in _GROUPS:
        if re.search(pattern, text):
            tickers.extend(t for t in group if t not in tickers)
    dated = _YEAR_IN_NAME.sub(" ", question)
    years = {int(y) for y in _YEAR.findall(dated)}
    years |= {2000 + int(y) for y in _SHORT_YEAR.findall(question)}
    quarter = ""
    if m := _QUARTER.search(question):
        quarter = f"Q{m.group(1) or _WORDS[m.group(2).lower()]}"
    return QueryScope(tuple(tickers), tuple(sorted(years)), quarter)
