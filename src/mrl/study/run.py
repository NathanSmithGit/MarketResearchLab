"""Run the study: `tone` (needs no prices), then `prices`, then `run`."""

from __future__ import annotations

import json
import re
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from mrl.config import Settings
from mrl.ingest.universe import ALL_COMPANIES, lookup
from mrl.study import events, prices
from mrl.study.releases import Candidate, Release, fetch, opening, select
from mrl.study.tone import Lexicon, prose, score

SINCE = date(2010, 1, 1)
OUT = Path("study")
# "Toronto, May 26, 2010" dates the release. "Current as of" and "dated" introduce the
# earlier day its disclosures were prepared, and "On" introduces other events.
_DATE = re.compile(
    r"(?<!as of )(?<!as at )(?<!dated )(?<!\bon )\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+"
    r"(\d{1,2}),?\s+(20\d\d)", re.IGNORECASE)


def reaction_day(release: Release, text: str) -> str:
    """The first date the market could react; see Timing in the study design."""
    filed = date.fromisoformat(release.date)
    if lookup(release.ticker).country == "CA":
        printed_dates = set()
        for month, day, year in _DATE.findall(text):
            try:
                printed = datetime.strptime(f"{month[:3]} {day} {year}", "%b %d %Y").date()
            except ValueError:
                continue
            if timedelta(0) <= filed - printed <= timedelta(3):
                printed_dates.add(printed)
        return max(printed_dates, default=filed).isoformat()
    late = datetime.fromisoformat(release.accepted).hour >= 16
    return (filed + timedelta(days=late)).isoformat()


def _score_bank(job: tuple[str, Path, Path]) -> list[dict]:
    ticker, root, lexicon_path = job
    lexicon = Lexicon.load(lexicon_path)
    listed = json.loads((root / ticker / "candidates.json").read_text(encoding="utf-8"))
    rows = []
    for r in select([Candidate(**c) for c in listed], root):
        raw = (root / r.path).read_bytes()
        text = prose(raw)
        masked, plain = score(text, lexicon), score(text, lexicon, mask=False)
        rows.append({
            "ticker": r.ticker, "country": lookup(r.ticker).country, "quarter": r.quarter, "date": r.date,
            "day": reaction_day(r, opening(raw, 20_000)), "accepted": r.accepted, "words": masked.words,
            "positive": masked.positive, "negative": masked.negative, "tone": masked.net,
            "tone_unmasked": plain.net, "url": r.url, "prose": text})
    return rows


def build_tone(settings: Settings, client=None, finbert_dir: Path | None = None) -> pd.DataFrame:
    root = settings.releases_dir
    tickers = list(ALL_COMPANIES)
    if client:
        for t in tickers:
            found = select(fetch(client, t, SINCE, root), root)
            wanted = {f"{y}Q{q}" for y in range(SINCE.year, date.today().year + 1) for q in range(1, 5)}
            if missing := sorted(wanted - {r.quarter for r in found}):
                fetch(client, t, SINCE, root, large=missing)
            print(f"{t}: {len(found)} releases", flush=True)
    with ProcessPoolExecutor(4) as pool:
        banks = pool.map(_score_bank, [(t, root, settings.lexicon_path) for t in tickers])
        frame = pd.DataFrame([row for bank in banks for row in bank])
    if finbert_dir and (finbert_dir / "model.onnx").exists():
        from mrl.study.finbert import FinBert

        model = FinBert(finbert_dir)
        frame["finbert"] = [model.tone(p) for p in frame["prose"]]
    frame = frame.drop(columns="prose").sort_values(["ticker", "date"]).reset_index(drop=True)
    OUT.mkdir(exist_ok=True)
    frame.to_csv(OUT / "tone.csv", index=False, float_format="%.8f", lineterminator="\n")
    return frame


def build_panel(tone: pd.DataFrame, returns: pd.DataFrame) -> pd.DataFrame:
    rows = [events.abnormal_returns(returns, e.ticker, prices.FACTORS[e.country], e.day)
            for e in tone.itertuples()]
    panel = pd.concat([tone, pd.DataFrame(rows, index=tone.index)], axis=1)
    for source, name in (("tone", "surprise"), ("tone_unmasked", "surprise_unmasked"),
                         ("finbert", "surprise_finbert")):
        if source in panel:
            panel[name] = events.tone_surprise(panel, source)
    return panel


def analyse(panel: pd.DataFrame) -> dict:
    """Every result named in the design, in the design's order."""
    show = lambda r: asdict(r) | {"detectable": r.detectable}
    fit = lambda frame, outcome="drift", tone="surprise": show(events.regress(frame, outcome, tone))
    primary = fit(panel)
    second = [fit(panel, w) for w in ("reaction", "long_drift")]
    for r, p in zip(second, events.holm([r["p"] for r in second])):
        r["p_holm"] = p
    clipped = panel.assign(**{w: events.winsorise(panel[w]) for w in events.WINDOWS})
    year = panel["quarter"].str[:4].astype(int)
    checks = {
        "US banks": fit(panel[panel["country"] == "US"]),
        "Canadian banks": fit(panel[panel["country"] == "CA"]),
        "2010-2017": fit(panel[year <= 2017]),
        "2018 on": fit(panel[year >= 2018]),
        "Winsorised returns": fit(clipped),
        "Without masking": fit(panel, tone="surprise_unmasked"),
    }
    if "surprise_finbert" in panel:
        checks = {"FinBERT tone": fit(panel, tone="surprise_finbert")} | checks
    share, shifts = events.placebo(panel, "drift")
    rho, p, n = events.out_of_sample(panel)
    return {
        "releases": len(panel), "with_history": int(panel["surprise"].notna().sum()),
        "primary": primary, "secondary": second, "checks": checks,
        "placebo": {"p": share, "shifts": shifts},
        "out_of_sample": {"rank_correlation": rho, "p": p, "predictions": n},
    }


def table(results: dict) -> str:
    rows = [("Primary: drift, days 2-21", results["primary"])]
    rows += [({"reaction": "Reaction, days 0-1", "long_drift": "Long drift, days 2-60"}[r["outcome"]], r)
             for r in results["secondary"]]
    rows += [(f"Check: {k}", v) for k, v in results["checks"].items()]
    lines = [f"{'':<28}{'effect':>8}{'95% interval':>20}{'p':>7}{'n':>6}{'detectable':>12}"]
    for name, r in rows:
        lines.append(f"{name:<28}{r['coef']:>8.2%}{r['low']:>10.2%} to {r['high']:>6.2%}{r['p']:>7.3f}"
                     f"{r['n']:>6}{r['detectable']:>12.2%}")
    o = results["out_of_sample"]
    lines.append(f"Placebo: {results['placebo']['p']:.0%} of {results['placebo']['shifts']} shifts are as large")
    lines.append(f"Out of sample: rank correlation {o['rank_correlation']:+.3f} (p {o['p']:.2f}, "
                 f"{o['predictions']} predictions)")
    return "\n".join(lines)


def main(step: str, settings: Settings) -> int:
    if step == "tone":
        from mrl.ingest.edgar import EdgarClient

        frame = build_tone(settings, EdgarClient(settings), settings.data_dir / "raw" / "finbert")
        print(f"{len(frame)} releases scored -> {OUT / 'tone.csv'}")
    elif step == "prices":
        tickers = sorted({*ALL_COMPANIES, *(f for fs in prices.FACTORS.values() for f in fs)})
        # A year earlier than the first release, to estimate its expected returns.
        prices.download(settings, tickers, "2008-10-01", date.today().isoformat())
        print(f"Prices for {len(tickers)} tickers -> {settings.prices_dir}")
    else:
        if not list(settings.prices_dir.glob("*.csv")):
            raise prices.PriceError("No prices yet: run `mrl study prices` first.")
        returns = prices.returns(settings.prices_dir)
        panel = build_panel(pd.read_csv(OUT / "tone.csv"), returns)
        results = analyse(panel)
        (OUT / "results.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
        panel.to_csv(settings.data_dir / "processed" / "study_panel.csv", index=False)
        from mrl.study import charts

        charts.estimates(results, OUT / "estimates.png")
        charts.moves(panel, returns, OUT / "moves.png")
        print(table(results))
    return 0
