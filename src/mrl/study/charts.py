"""The study's two charts."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.ticker import FuncFormatter, MultipleLocator

from mrl.study import events, prices

INK, SOFT, GRID = "#191919", "#666666", "#e4e4e4"
BLUE, GREY = "#257de0", "#9a9a9a"
PERCENT = FuncFormatter(lambda v, _: f"{v:+.1%}" if round(v, 6) else "0%")


def _axes(width: float, height: float, title: str, subtitle: str):
    fig, ax = plt.subplots(figsize=(width, height), dpi=160, layout="constrained")
    fig.get_layout_engine().set(rect=(0.01, 0.01, 0.98, 0.86))
    fig.text(0.02, 0.95, title, fontsize=12.5, weight="bold", color=INK, va="center")
    fig.text(0.02, 0.895, subtitle, fontsize=9, color=SOFT, va="center")
    ax.spines[:].set_visible(False)
    ax.tick_params(length=0, labelsize=9, colors=SOFT)
    return fig, ax


def estimates(results: dict, target: Path) -> None:
    rows = [("Main test: days 2 to 21", results["primary"])]
    names = {"reaction": "Reaction: days 0 to 1", "long_drift": "Longer: days 2 to 60"}
    rows += [(names[r["outcome"]], r) for r in results["secondary"]]
    rows += [(f"Main test, {k[0].lower() + k[1:] if k.startswith(('Win', 'Wit')) else k}", v)
             for k, v in results["checks"].items()]
    fig, ax = _axes(8, 4.9, "No sign that a release's tone predicts the bank's later returns",
                    "Abnormal return per standard deviation of tone surprise, with 95% intervals")
    for i, (_, r) in enumerate(rows):
        colour = BLUE if i == 0 else GREY
        ax.plot([r["low"], r["high"]], [i, i], color=colour, lw=2, solid_capstyle="round")
        ax.plot(r["coef"], i, "o", color=colour, ms=8, mec="white", mew=1.5)
        ax.text(1.01, i, f"{r['coef']:+.2%}", transform=ax.get_yaxis_transform(), va="center",
                fontsize=9, color=INK, weight="bold" if i == 0 else "normal")
    ax.axvline(0, color=SOFT, lw=1, zorder=0)
    ax.set_yticks(range(len(rows)), [n for n, _ in rows])
    for label in ax.get_yticklabels():
        label.set_color(INK)
    ax.get_yticklabels()[0].set_weight("bold")
    ax.invert_yaxis()
    ax.grid(axis="x", color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    ax.xaxis.set_major_locator(MultipleLocator(0.005))
    ax.xaxis.set_major_formatter(PERCENT)
    fig.savefig(target)
    plt.close(fig)


def moves(panel: pd.DataFrame, returns: pd.DataFrame, target: Path, before: int = 5, after: int = 10) -> None:
    """How far shares move, up or down, on each day around a release."""
    found = [events.path(returns, e.ticker, prices.FACTORS[e.country], e.day, before, after)
             for e in panel.itertuples()]
    size = np.mean([np.abs(p) for p in found if p is not None], axis=0)
    days = np.arange(-before, after + 1)
    fig, ax = _axes(8, 3.9, "Most of the reaction comes on the day of the release",
                    "Average size of a bank's daily abnormal return, up or down, by trading day")
    ax.bar(days, size, width=0.62, color=[BLUE if d in (0, 1) else GREY for d in days])
    for d in (-1, 0, 1, 2):
        ax.text(d, size[d + before] + 0.0004, f"{size[d + before]:.1%}", ha="center", fontsize=9, color=INK)
    ax.grid(axis="y", color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    ax.yaxis.set_major_locator(MultipleLocator(0.005))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.1%}" if v else "0%"))
    ax.set_xticks(days, ["Release" if d == 0 else f"{d:+d}" for d in days])
    fig.savefig(target)
    plt.close(fig)
