"""Look up figures the banks reported in XBRL, to check answers against."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path

from mrl.answer.numbers import Figure
from mrl.ingest.xbrl import Fact, read_csv
from mrl.search.lexical import topic_runs
from mrl.search.query import read_scope

CANADIAN = ("BMO", "RY", "TD", "BNS", "CM")  # fiscal years end October 31, not December 31

# metric -> (XBRL line items for IFRS and US GAAP, words a passage about it contains)
METRICS = {
    "net income": (("ProfitLoss", "NetIncomeLoss"), "net income"),
    "total revenue": (("Revenue", "Revenues", "RevenuesNetOfInterestExpense"), "revenue"),
    "total assets": (("Assets",), "total assets"),
    "diluted earnings per share": (("DilutedEarningsLossPerShare", "EarningsPerShareDiluted"), "diluted"),
    "net interest income": (("InterestRevenueExpense", "InterestIncomeExpenseNet"), "net interest income"),
    "total equity": (("Equity", "StockholdersEquity"), "equity"),
    "income tax expense": (("IncomeTaxExpenseContinuingOperations", "IncomeTaxExpenseBenefit"), "income tax"),
    "goodwill": (("Goodwill",), "goodwill"),
}
SYNONYMS = {"revenue": "total revenue", "profit": "net income", "assets": "total assets",
            "diluted eps": "diluted earnings per share", "equity": "total equity",
            "income taxes": "income tax expense"}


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

    def match(self, fig: Figure, tickers: list[str], periods: Collection[str] = ()) -> Fact | None:
        """A reported figure equal to this one at the precision it was written.

        `periods` are the period end dates of the filings the figure came from. Only
        facts those filings could show (up to two comparative years back) count, since
        an equal figure from a decade earlier is a coincidence.

        Needs three significant digits: with thousands of facts per bank, "11%"
        would match something by chance.
        """
        digits = f"{fig.value / fig.scale:.{fig.decimals}f}".replace(".", "").lstrip("0")
        if len(digits) < 3 or fig.unit == "bps":
            return None
        # Ratios are stored as fractions: 13.0% is 0.130.
        k = 0.01 if fig.unit == "%" else 1.0
        low, high = (fig.value - fig.tolerance) * k, (fig.value + fig.tolerance) * k
        window = [(f"{int(p[:4]) - 2}{p[4:]}", p) for p in periods]
        for t in tickers:
            values, facts = self._load(t)
            i, j = bisect_left(values, low), bisect_right(values, high)
            same_kind = [f for f in facts[i:j] if fig.unit not in ("%", "money")
                         or (f.unit == "pure") == (fig.unit == "%")]
            if window:
                same_kind = [f for f in same_kind if any(a <= f.end <= b for a, b in window)]
            if same_kind:
                return min(same_kind, key=lambda f: (
                    f.end not in periods, abs(abs(f.value) - fig.value * k), -int(f.end[:4])))
        return None

    def metric(self, ticker: str, metric: str, year: int) -> list[float]:
        """The full-year figure(s) a bank reported; more than one if it was restated."""
        start, end = (f"{year - 1}-11-01", f"{year}-10-31") if ticker in CANADIAN else \
            (f"{year}-01-01", f"{year}-12-31")
        concepts = METRICS[metric][0]
        return sorted({f.value for f in self.facts(ticker) if f.concept in concepts and f.end == end
                       and f.start in ("", start) and f.unit.split("/")[0] in ("CAD", "USD")})

    def expected(self, question: str) -> tuple[str, list[float]] | None:
        """For a plain question about one whole-bank yearly metric, what was reported.

        Returns None for anything more specific ("U.S. Banking net income", "adjusted
        net income", quarters, comparisons), where this lookup would be the wrong answer.
        """
        scope = read_scope(question)
        topic = " | ".join(" ".join(r) for r in topic_runs(question))
        metric = SYNONYMS.get(topic, topic)
        if metric not in METRICS or len(scope.tickers) != 1 or len(scope.years) != 1 or scope.quarter:
            return None
        values = self.metric(scope.tickers[0], metric, scope.years[0])
        return (metric, values) if values else None
