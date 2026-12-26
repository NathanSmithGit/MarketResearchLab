import json
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pytest
from qdrant_client import QdrantClient

from mrl.parse.chunk import Chunk
from mrl.search import store
from mrl.search.embed import DENSE_DIM, Embedder
from mrl.search.lexical import Doc, bm25, phrase_matches, topic_runs
from mrl.search.query import QueryScope, read_scope
from mrl.search.retrieve import Catalog, FilingKey, Retriever


@pytest.mark.parametrize("question, tickers, years, quarter", [
    ("What was BMO's net income in fiscal 2025?", ("BMO",), (2025,), ""),
    ("Compare RBC and TD Bank CET1 ratios for 2026", ("RY", "TD"), (2026,), ""),
    ("How did Royal Bank of Canada do in the third quarter of 2026?", ("RY",), (2026,), "Q3"),
    ("Scotiabank FY25 provisions vs FY24", ("BNS",), (2024, 2025), ""),
    ("Bank of America Q2 2026 revenue", ("BAC",), (2026,), "Q2"),
    ("Which Canadian banks raised dividends?", ("BMO", "RY", "TD", "BNS", "CM"), (), ""),
    ("What do the 2020 consent orders require of Citigroup?", ("C",), (), ""),
    ("What did the 2025 annual report of RBC say?", ("RY",), (2025,), ""),
    ("What was BMO's net income in fiscal 2035?", ("BMO",), (2035,), ""),
    ("What drives city-level mortgage demand?", (), (), ""),  # "city" is not Citi
])
def test_read_scope(question, tickers, years, quarter):
    assert read_scope(question) == QueryScope(tickers, years, quarter)


CATALOG = Catalog([
    FilingKey("fy24", "BMO", 2024, "FY"), FilingKey("q1-25", "BMO", 2025, "Q1"),
    FilingKey("fy25", "BMO", 2025, "FY"), FilingKey("q1-26", "BMO", 2026, "Q1"),
    FilingKey("q2-26", "BMO", 2026, "Q2"),
])


@pytest.mark.parametrize("scope, expected", [
    (QueryScope(), ["fy25", "q1-26", "q2-26"]),  # no period: latest annual and newer
    (QueryScope(years=(2025,)), ["fy25"]),
    (QueryScope(years=(2025,), quarter="Q1"), ["q1-25"]),
    (QueryScope(years=(2025,), quarter="Q4"), ["fy25"]),  # Q4 is in the annual report
    (QueryScope(years=(2026,)), ["q1-26", "q2-26"]),  # year not finished yet
    (QueryScope(years=(2023,)), ["fy24"]),  # only as next year's comparative
    (QueryScope(years=(2019,)), []),
])
def test_catalog_resolve(scope, expected):
    assert CATALOG.resolve("BMO", scope) == expected
    assert CATALOG.resolve("TD", scope) == []


class FakeEmbedder(Embedder):
    """Word-hash vectors: enough to rank by shared words, no model download."""

    def _vec(self, text):
        words = [w.strip("?.,()").lower() for w in text.split()]
        return [sum(map(ord, w)) * 31 % DENSE_DIM for w in words if len(w) > 3]

    def dense(self, texts):
        out = np.full((len(texts), DENSE_DIM), 1e-3, dtype=np.float32)
        for i, t in enumerate(texts):
            for j in self._vec(t):
                out[i, j] += 1
        return out

    def query(self, text):
        return self.dense([text])[0].tolist()


def _chunk(ticker, year, n, text, period="FY"):
    acc = f"{ticker}-{year}-{period}"
    return Chunk(chunk_id=f"{acc}-{n}", ticker=ticker, company=ticker, form="40-F", accession=acc,
                 filing_date="", report_date="", fiscal_year=year, fiscal_period=period,
                 document="d.htm", url="u", section="s", kind="text", position=n, text=text)


@pytest.fixture
def retriever(tmp_path):
    client = QdrantClient(":memory:")
    store.create_collection(client)
    for ticker in ("BMO", "TD"):
        for year in (2024, 2025):
            chunks = [_chunk(ticker, year, 0, f"Dividends declared per common share {year}"),
                      _chunk(ticker, year, 1, f"Provision for credit losses increased {year}"),
                      _chunk(ticker, year, 2, f"Provision for credit losses increased {year}")]
            path = tmp_path / f"{ticker}-{year}-FY.jsonl"
            path.write_text("\n".join(json.dumps(asdict(c)) for c in chunks), encoding="utf-8")
            assert store.index_filing(client, FakeEmbedder(), path) == 2  # repeat dropped
            store.index_filing(client, FakeEmbedder(), path)  # re-indexing doesn't duplicate
    assert client.count(store.COLLECTION).count == 8
    return Retriever(client, FakeEmbedder())


@pytest.mark.parametrize("mode", ["hybrid", "dense", "lexical"])
def test_search_stays_in_bank_and_year(retriever, mode):
    hits = retriever.search("BMO provision for credit losses in fiscal 2024", k=5, mode=mode)
    assert hits[0].chunk.accession == "BMO-2024-FY" and "Provision" in hits[0].chunk.text
    assert {h.chunk.accession for h in hits} == {"BMO-2024-FY"}


def test_comparison_covers_every_bank(retriever):
    hits = retriever.search("Compare BMO and TD dividends declared in 2025", k=2)
    assert {h.chunk.ticker for h in hits[:2]} == {"BMO", "TD"}


def test_period_not_indexed_returns_nothing(retriever):
    assert retriever.search("BMO dividends in fiscal 2019") == []


def test_dense_cache_only_embeds_new_text(tmp_path):
    calls = []

    class Counting(FakeEmbedder):
        def dense(self, texts):
            calls.append(len(texts))
            return super().dense(texts)

    e = Counting(tmp_path)
    first = e.dense_cached(["alpha text", "beta text"], "BMO/a")
    again = e.dense_cached(["beta text", "alpha text", "gamma text"], "BMO/a")
    assert calls == [2, 1]
    assert np.array_equal(again[1], first[0]) and np.array_equal(again[0], first[1])


def test_topic_runs_drop_banks_dates_and_filler():
    assert topic_runs("What was BMO's diluted earnings per share in fiscal 2025?") == [
        ["diluted", "earnings", "per", "share"]]
    assert topic_runs("How did Bank of America's total assets change in Q3 2026?") == [
        ["total", "assets", "change"]]


def test_word_rarity_is_judged_within_the_filing():
    docs = [Doc.make(str(i), _chunk("BMO", 2025, i, t)) for i, t in enumerate(
        ["bank revenue", "bank revenue growth", "bank goodwill", "bank revenue"])]
    scores = bm25({"bank", "goodwill"}, docs)
    assert scores.argmax() == 2 and scores[2] > 3 * scores[0]
    assert phrase_matches([["revenue", "growth"]], docs).tolist() == [0, 1, 0, 0]


def test_index_command_skips_a_filled_index_and_needs_filings(tmp_path, monkeypatch, capsys):
    from mrl import cli
    from mrl.config import Settings

    monkeypatch.setattr("mrl.search.embed.Embedder", lambda cache: FakeEmbedder())
    empty = Settings(_env_file=None, MRL_DATA_DIR=tmp_path / "none")
    assert cli.build_index(None, empty) == 1 and "mrl download" in capsys.readouterr().err
    settings = Settings(_env_file=None, MRL_DATA_DIR=tmp_path)
    (settings.chunks_dir / "BMO").mkdir(parents=True)
    sample = next((Path(__file__).parents[1] / "sample/processed/chunks/BMO").glob("*.jsonl"))
    (settings.chunks_dir / "BMO" / sample.name).write_bytes(sample.read_bytes())
    assert cli.build_index(None, settings, if_empty=True) == 0 and "13 chunks" in capsys.readouterr().out
    assert cli.build_index(None, settings, if_empty=True) == 0 and "Already indexed" in capsys.readouterr().out
