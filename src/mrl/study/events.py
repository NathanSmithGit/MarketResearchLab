"""Abnormal returns around each release, and the study's regressions."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy import stats

ESTIMATION = (-250, -21)
MIN_ESTIMATION_DAYS = 150
WINDOWS = {"reaction": (0, 1), "drift": (2, 21), "long_drift": (2, 60)}
HISTORY = 4


def _daily(returns: pd.DataFrame, ticker: str, factors: tuple[str, ...], day: str) -> tuple[pd.Series, int] | None:
    """Actual minus expected return on every day, and the position of day 0."""
    data = returns[[ticker, *factors]].dropna()
    zero = int(data.index.searchsorted(pd.Timestamp(day)))
    if zero >= len(data) or (data.index[zero] - pd.Timestamp(day)).days > 5:
        return None
    first, last = max(0, zero + ESTIMATION[0]), zero + ESTIMATION[1]
    if last - first + 1 < MIN_ESTIMATION_DAYS:
        return None
    x = np.column_stack([np.ones(len(data)), data[list(factors)]])
    fit = slice(first, last + 1)
    coef, *_ = np.linalg.lstsq(x[fit], data[ticker].to_numpy()[fit], rcond=None)
    return data[ticker] - x @ coef, zero


def abnormal_returns(returns: pd.DataFrame, ticker: str, factors: tuple[str, ...], day: str) -> dict:
    """Cumulative abnormal return in each window; NaN where the window is incomplete.

    `day` is the first date the market could react; a weekend or holiday moves to the
    next trading day.
    """
    out = {"day0": None} | {name: np.nan for name in WINDOWS}
    if (found := _daily(returns, ticker, factors, day)) is None:
        return out
    abnormal, zero = found
    out["day0"] = abnormal.index[zero].date().isoformat()
    for name, (a, b) in WINDOWS.items():
        if zero + b < len(abnormal):
            out[name] = float(abnormal.iloc[zero + a:zero + b + 1].sum())
    return out


def path(returns: pd.DataFrame, ticker: str, factors: tuple[str, ...], day: str,
         before: int = 5, after: int = 21) -> np.ndarray | None:
    """Abnormal return on each day from `before` days ahead of the release to `after` days on."""
    if (found := _daily(returns, ticker, factors, day)) is None:
        return None
    abnormal, zero = found
    return abnormal.iloc[zero - before:zero + after + 1].to_numpy() if zero + after < len(abnormal) else None


def tone_surprise(frame: pd.DataFrame, column: str) -> pd.Series:
    """Tone minus the mean of the same bank's previous four releases (not yet scaled)."""
    ordered = frame.sort_values(["ticker", "date"])
    past = ordered.groupby("ticker")[column].transform(
        lambda s: s.shift(1).rolling(HISTORY, min_periods=HISTORY).mean())
    return (ordered[column] - past).reindex(frame.index)


@dataclass(frozen=True)
class Result:
    outcome: str
    coef: float  # change in abnormal return per standard deviation of tone surprise
    se: float
    p: float
    low: float
    high: float
    n: int
    clusters: int
    r2: float

    @property
    def detectable(self) -> float:
        """Smallest true effect found 80% of the time at the 5% level."""
        df = self.clusters - 1
        return float((stats.t.ppf(0.975, df) + stats.t.ppf(0.8, df)) * self.se)


def _design(frame: pd.DataFrame, outcome: str, tone: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    controls = [] if outcome == "reaction" else ["reaction"]
    data = frame.dropna(subset=[outcome, tone, *controls]).copy()
    data["z"] = (data[tone] - data[tone].mean()) / data[tone].std()
    banks = pd.get_dummies(data["ticker"], dtype=float)
    return data, pd.concat([data[["z", *controls]], banks], axis=1)


def regress(frame: pd.DataFrame, outcome: str, tone: str = "surprise") -> Result:
    data, x = _design(frame, outcome, tone)
    clusters = data["quarter"].nunique()
    fit = sm.OLS(data[outcome], x).fit(
        cov_type="cluster", cov_kwds={"groups": pd.factorize(data["quarter"])[0]}, use_t=True)
    b, se = float(fit.params["z"]), float(fit.bse["z"])
    t = stats.t(clusters - 1)
    half = float(t.ppf(0.975)) * se
    return Result(outcome, b, se, float(2 * t.sf(abs(b / se))), b - half, b + half, len(data), clusters,
                  float(fit.rsquared))


def holm(ps: list[float]) -> list[float]:
    order = np.argsort(ps)
    out, running = [0.0] * len(ps), 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (len(ps) - rank) * ps[i]))
        out[i] = running
    return out


def winsorise(s: pd.Series, tail: float = 0.01) -> pd.Series:
    return s.clip(s.quantile(tail), s.quantile(1 - tail))


def placebo(frame: pd.DataFrame, outcome: str, tone: str = "surprise") -> tuple[float, int]:
    """Shift every bank's tone by the same number of quarters, which keeps banks' links to
    each other intact. Returns the share of shifts with a coefficient at least as large as
    the real one, and the number of shifts."""
    table = frame.pivot(index="quarter", columns="ticker", values=tone).sort_index()
    actual = abs(regress(frame, outcome, tone).coef)
    hits, count = 0, 0
    for k in range(2, len(table) - 1):
        moved = pd.DataFrame(np.roll(table.to_numpy(), k, axis=0), index=table.index, columns=table.columns)
        fake = frame.assign(fake=[moved.at[q, t] for q, t in zip(frame["quarter"], frame["ticker"])])
        hits += abs(regress(fake, outcome, "fake").coef) >= actual
        count += 1
    return (hits + 1) / (count + 1), count


def out_of_sample(frame: pd.DataFrame, outcome: str = "drift", tone: str = "surprise",
                  first_years: int = 5) -> tuple[float, float, int]:
    """Predict each quarter from earlier quarters only.

    Returns the rank correlation of predicted and actual returns, its p-value and the
    number of predictions. Earlier outcomes overlap the predicted quarter's start only if
    their window hasn't closed, so the most recent quarter is left out of the fit.
    """
    data = frame.dropna(subset=[outcome, tone, "reaction"]).sort_values("quarter")
    quarters = sorted(data["quarter"].unique())
    predicted, actual = [], []
    for i in range(first_years * 4, len(quarters)):
        train = data[data["quarter"].isin(quarters[:i - 1])]
        test = data[data["quarter"] == quarters[i]]
        x = np.column_stack([np.ones(len(train)), train[[tone, "reaction"]]])
        coef, *_ = np.linalg.lstsq(x, train[outcome].to_numpy(), rcond=None)
        predicted += list(np.column_stack([np.ones(len(test)), test[[tone, "reaction"]]]) @ coef)
        actual += list(test[outcome])
    rho = stats.spearmanr(predicted, actual)
    return float(rho.statistic), float(rho.pvalue), len(actual)
