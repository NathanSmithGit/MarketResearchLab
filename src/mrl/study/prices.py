"""Daily adjusted prices from Tiingo, kept on this computer (its free licence bars sharing)."""

from __future__ import annotations

import io
from pathlib import Path

import httpx
import pandas as pd

from mrl.config import Settings

URL = "https://api.tiingo.com/tiingo/daily/{ticker}/prices"
FACTORS = {"US": ("SPY", "KBE"), "CA": ("SPY", "EWC")}


class PriceError(RuntimeError):
    pass


def download(settings: Settings, tickers: list[str], start: str, end: str,
             client: httpx.Client | None = None) -> None:
    if not settings.tiingo_api_key:
        raise PriceError("TIINGO_API_KEY is not set. Create a free account at tiingo.com and add the "
                         "key to .env.")
    client = client or httpx.Client(timeout=60)
    settings.prices_dir.mkdir(parents=True, exist_ok=True)
    for ticker in tickers:
        r = client.get(URL.format(ticker=ticker), params={"startDate": start, "endDate": end, "format": "csv"},
                       headers={"Authorization": f"Token {settings.tiingo_api_key}"})
        if r.status_code != 200:
            raise PriceError(f"Tiingo returned {r.status_code} for {ticker}.")
        frame = pd.read_csv(io.StringIO(r.text))
        if not {"date", "adjClose"} <= set(frame.columns) or frame.empty:
            raise PriceError(f"Tiingo returned no prices for {ticker}: {r.text[:120]!r}")
        (settings.prices_dir / f"{ticker}.csv").write_text(r.text, encoding="utf-8")


def returns(folder: Path) -> pd.DataFrame:
    """Daily total returns: one row per trading day, one column per ticker."""
    prices = {}
    for path in sorted(folder.glob("*.csv")):
        frame = pd.read_csv(path)
        prices[path.stem] = pd.Series(frame["adjClose"].to_numpy(),
                                      index=pd.to_datetime(frame["date"].str[:10]))
    table = pd.DataFrame(prices).sort_index()
    return table.pct_change(fill_method=None).iloc[1:]
