import httpx
import numpy as np
import pandas as pd
import pytest

from mrl.config import Settings
from mrl.study import charts, events, prices, releases, run, tone

LEX = tone.Lexicon(frozenset({"strong", "record", "improved"}), frozenset({"loss", "losses", "decline", "nonperforming"}))


def test_tone_masks_accounting_terms_and_negated_praise():
    t = tone.score("Provision for credit losses fell. Record results despite a trading loss.", LEX)
    assert (t.positive, t.negative) == (1, 1)
    assert tone.score("Provision for credit losses fell.", LEX, mask=False).negative == 1
    assert tone.score("Results were not very strong.", LEX).positive == 0


def test_prose_drops_tables_and_boilerplate_and_is_capped():
    html = ("<p>The bank reported strong results for the quarter.</p>"
            "<table><tr><td>Net income</td><td>100</td><td>90</td></tr><tr><td>Loss</td><td>1</td><td>2</td></tr></table>"
            "<p>This release contains forward-looking statements about risk and loss.</p>"
            + "<p>" + "word " * 50 + "</p>").encode()
    text = tone.prose(html, max_words=20)
    assert "strong results" in text and "forward" not in text and "100" not in text
    assert len(text.split()) == 20


@pytest.mark.parametrize("html, kind", [
    ("Exhibit 99.1 Financial News CIBC A NNOUNCES T HIRD Q UARTER 2016 R ESULTS Toronto", "release"),
    ("Exhibit 99.1 JPMORGAN CHASE REPORTS FIRST-QUARTER 2010 NET INCOME OF $3.3 BILLION", "release"),
    ("Exhibit 99.1 Second Quarter 2010 Report to Shareholders BMO Financial Group Delivers Strong Second Quarter Results", "report"),
    ("Exhibit 99.1 BMO Financial Group Declares Dividend for the Third Quarter", ""),
    ("Exhibit 99.1 CONSOLIDATED CAPITALIZATION OF BANK OF MONTREAL", ""),
])
def test_classify(html, kind):
    assert releases.classify(f"<p>{html}</p>".encode())[0] == kind


def test_us_release_is_exhibit_99_1_only():
    head = "<TYPE>EX-{}\n<TEXT><p>January 14, 2015 WELLS FARGO REPORTS RECORD NET INCOME</p>"
    assert releases.classify(head.format("99.1").encode(), canadian=False)[0] == "release"
    assert releases.classify(head.format("99.2").encode(), canadian=False)[0] == ""
    assert releases.classify(head.format("12.1").encode(), canadian=False)[0] == ""


def _market(seed=0, days=700):
    rng = np.random.default_rng(seed)
    index = pd.bdate_range("2015-01-01", periods=days)
    f = pd.DataFrame({"SPY": rng.normal(0, .01, days), "KBE": rng.normal(0, .01, days)}, index=index)
    return f.assign(JPM=.0002 + 1.1 * f.SPY + .5 * f.KBE)


def test_abnormal_return_recovers_a_planted_jump():
    r = _market()
    day = r.index[400]
    r.loc[day, "JPM"] += .03          # reaction window
    r.loc[r.index[410], "JPM"] -= .02  # drift window
    got = events.abnormal_returns(r, "JPM", ("SPY", "KBE"), day.date().isoformat())
    assert got["day0"] == day.date().isoformat()
    assert got["reaction"] == pytest.approx(.03) and got["drift"] == pytest.approx(-.02)


def test_incomplete_windows_are_missing_and_weekends_roll_forward():
    r = _market()
    late = events.abnormal_returns(r, "JPM", ("SPY", "KBE"), r.index[-10].date().isoformat())
    assert np.isnan(late["drift"]) and not np.isnan(late["reaction"])
    assert np.isnan(events.abnormal_returns(r, "JPM", ("SPY", "KBE"), r.index[50].date().isoformat())["reaction"])
    friday = next(d for d in r.index[400:] if d.weekday() == 4)
    saturday = friday + pd.Timedelta(days=1)
    got = events.abnormal_returns(r, "JPM", ("SPY", "KBE"), saturday.date().isoformat())
    assert got["day0"] == (friday + pd.Timedelta(days=3)).date().isoformat()


def test_surprise_uses_only_earlier_releases():
    f = pd.DataFrame({"ticker": "JPM", "date": [f"201{i}-01-01" for i in range(6)], "net": [1., 2, 3, 4, 10, 0]})
    s = events.tone_surprise(f, "net")
    assert s[:4].isna().all() and s[4] == 10 - 2.5 and s[5] == 0 - 4.75


def _panel(effect, seed):
    rng = np.random.default_rng(seed)
    rows = []
    for q in range(66):
        shared = rng.normal(0, .02)  # hits every bank in the quarter
        for b in range(9):
            z, reaction = rng.normal(), rng.normal(0, .03)
            rows.append((f"B{b}", f"{2010 + q // 4}Q{q % 4 + 1}", z, reaction,
                         effect * z - .1 * reaction + shared + rng.normal(0, .04)))
    return pd.DataFrame(rows, columns=["ticker", "quarter", "surprise", "reaction", "drift"])


def test_regression_finds_a_real_effect_and_its_size():
    r = events.regress(_panel(.01, 1), "drift")
    assert r.p < .01 and r.low < .01 < r.high and r.clusters == 66 and r.n == 594


def test_regression_false_alarm_rate_is_near_five_percent():
    ps = [events.regress(_panel(0, s), "drift").p for s in range(300)]
    assert .02 <= np.mean(np.array(ps) < .05) <= .09


def test_placebo_and_out_of_sample():
    strong, none = _panel(.02, 2), _panel(0, 3)
    assert events.placebo(strong, "drift")[0] < .05
    assert events.out_of_sample(strong)[0] > .2
    assert abs(events.out_of_sample(none)[0]) < .15


def test_holm():
    assert events.holm([.01, .04]) == [.02, .04]
    assert events.holm([.04, .03]) == [.06, .06]


def test_prices_need_a_key_and_never_store_errors(tmp_path):
    with pytest.raises(prices.PriceError, match="TIINGO_API_KEY"):
        prices.download(Settings(_env_file=None, TIINGO_API_KEY="", MRL_DATA_DIR=tmp_path), ["SPY"], "", "")
    s = Settings(_env_file=None, TIINGO_API_KEY="k", MRL_DATA_DIR=tmp_path)
    bad = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="Error: limit")))
    with pytest.raises(prices.PriceError):
        prices.download(s, ["SPY"], "", "", bad)
    assert not list(s.prices_dir.glob("*.csv"))
    csv = "date,close,adjClose\n2020-01-02,1,100\n2020-01-03,1,110\n"
    ok = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=csv)))
    prices.download(s, ["SPY"], "", "", ok)
    assert prices.returns(s.prices_dir)["SPY"].tolist() == [pytest.approx(.1)]


def test_loss_making_quarters_are_kept():
    """Dropping them would remove exactly the worst news."""
    head = "<TYPE>EX-99.1\n<TEXT><p>Bank of America Reports First-Quarter 2014 Net Loss of $276 Million</p>"
    assert releases.classify(head.encode(), canadian=False)[0] == "release"
    assert releases.classify(b"<p>CIBC announces net loss for the second quarter</p>")[0] == "release"


def test_select_takes_the_first_us_filing_of_the_day(tmp_path):
    doc = "<TYPE>EX-99.1\n<TEXT><p>JPMORGAN CHASE REPORTS THIRD QUARTER NET INCOME</p>" + "<p>" + "word " * 800 + "</p>"
    (tmp_path / "a.htm").write_text(doc + "x" * 900)
    (tmp_path / "b.htm").write_text(doc)
    made = [releases.Candidate("JPM", "", "2020-10-13", f"2020-10-13T{t}:00-04:00", n, "", n)
            for t, n in (("10:30", "b.htm"), ("06:45", "a.htm"))]
    assert [r.document for r in releases.select(made, tmp_path)] == ["a.htm"]


def test_select_skips_a_pre_announcement(tmp_path):
    head = "<p>TD Bank Group Reports Third Quarter Results</p>"
    (tmp_path / "early.htm").write_text(head + "<p>A short update on a provision.</p>")
    (tmp_path / "real.htm").write_text(head + "<p>" + "word " * 800 + "</p>")
    made = [releases.Candidate("TD", "", d, f"{d}T07:00-04:00", n, "", n)
            for d, n in (("2024-08-21", "early.htm"), ("2024-08-22", "real.htm"))]
    assert [r.document for r in releases.select(made, tmp_path)] == ["real.htm"]


def test_newswire_text_is_judged_by_sentence():
    text = "The results were strong. " * 150 + "Revenue 1 2 3 4 5 6 7. This has forward-looking views. "
    out = tone.prose(f"<p>{text}</p>".encode(), 2000)
    assert out.count("strong") == 150 and "forward" not in out and "Revenue" not in out


def test_reaction_day():
    def day(ticker, filed, hour, text=""):
        r = releases.Release(ticker, filed, f"{filed}T{hour}:30:00-05:00", "", "", False, "", "", "")
        return run.reaction_day(r, text)

    assert day("JPM", "2024-01-12", "06") == "2024-01-12"
    assert day("JPM", "2024-01-12", "17") == "2024-01-13"  # rolled to a trading day later
    assert day("BMO", "2010-05-27", "16", "Toronto, May 26, 2010 - quarter ended April 30, 2010") == "2010-05-26"
    text = "This MD&A is current as of December 5, 2012. On December 4, 2012, the Board met."
    assert day("CM", "2012-12-06", "07", text) == "2012-12-06"
    assert day("BMO", "2010-05-26", "16", "no date") == "2010-05-26"


def test_whole_analysis_recovers_a_planted_effect(tmp_path):
    """From daily returns to the primary result, with tone moving drift by 1% per s.d."""
    rng = np.random.default_rng(5)
    index = pd.bdate_range("2008-10-01", "2026-12-20")
    market = pd.DataFrame({f: rng.normal(0, .01, len(index)) for f in ("SPY", "KBE", "EWC")}, index=index)
    banks = {"JPM": "US", "BAC": "US", "WFC": "US", "BMO": "CA", "RY": "CA", "TD": "CA"}
    daily = market.assign(**{b: market.SPY + rng.normal(0, .008, len(index)) for b in banks})
    rows = []
    for b, country in banks.items():
        for q in range(66):
            day = pd.Timestamp(2010 + q // 4, 3 * (q % 4) + 1, 15)
            t = rng.normal()
            rows.append({"ticker": b, "country": country, "quarter": f"{day.year}Q{q % 4 + 1}",
                         "date": str(day.date()), "day": str(day.date()), "tone": t, "tone_unmasked": t})
    panel_tone = pd.DataFrame(rows)
    surprise = events.tone_surprise(panel_tone, "tone")
    for e, s in zip(panel_tone.itertuples(), surprise / surprise.std()):
        zero = index.searchsorted(pd.Timestamp(e.day))
        if not np.isnan(s):
            daily.iloc[zero + 2:zero + 22, daily.columns.get_loc(e.ticker)] += .02 * s / 20
    panel = run.build_panel(panel_tone, daily)
    results = run.analyse(panel)
    r = results["primary"]
    assert r["low"] < .02 < r["high"] and r["p"] < .001
    assert results["checks"].keys() >= {"US banks", "Canadian banks", "2010-2017", "2018 on"}
    assert "Primary" in run.table(results)
    charts.estimates(results, tmp_path / "a.png")
    charts.moves(panel, daily, tmp_path / "b.png")
    assert (tmp_path / "a.png").stat().st_size > 5000 and (tmp_path / "b.png").stat().st_size > 5000
