"""Look up figures the banks reported in XBRL, to check answers against."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from pathlib import Path

from mrl.answer.numbers import Figure
from mrl.ingest.xbrl import Fact, read_csv


@dataclass
class FactIndex:
    """One bank's facts sorted by absolute value, for "was this figure ever reported?"."""

    folder: Path
    _cache: dict[str, tuple[list[float], list[Fact]]] = field(default_factory=dict)

    def facts(self, ticker: str) -> list[Fact]:
        return self._load(ticker)[1]

    def _load(self, ticker: str) -> tuple[list[float], list[Fact]]:
        if ticker not in self._cache:
            path = self.folder / f"{ticker}.csv"
            facts = sorted(read_csv(path), key=lambda f: abs(f.value)) if path.exists() else []
            self._cache[ticker] = ([abs(f.value) for f in facts], facts)
        return self._cache[ticker]

    def match(self, fig: Figure, tickers: list[str]) -> Fact | None:
        """A reported figure equal to this one at the precision it was written.

        Needs three significant digits: with thousands of facts per bank, "11%"
        would match something by chance.
        """
        digits = f"{fig.value / fig.scale:.{fig.decimals}f}".replace(".", "").lstrip("0")
        if len(digits) < 3 or fig.unit == "bps":
            return None
        # Ratios are stored as fractions: 13.0% is 0.130.
        k = 0.01 if fig.unit == "%" else 1.0
        low, high = (fig.value - fig.tolerance) * k, (fig.value + fig.tolerance) * k
        for t in tickers:
            values, facts = self._load(t)
            i, j = bisect_left(values, low), bisect_right(values, high)
            same_kind = [f for f in facts[i:j] if fig.unit not in ("%", "money")
                         or (f.unit == "pure") == (fig.unit == "%")]
            if same_kind:
                return min(same_kind, key=lambda f: (abs(abs(f.value) - fig.value * k), -int(f.end[:4])))
        return None
