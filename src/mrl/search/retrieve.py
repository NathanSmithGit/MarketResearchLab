"""Hybrid retrieval: read the question's scope, then fuse meaning and keyword search."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from itertools import zip_longest

import numpy as np
from qdrant_client import QdrantClient

from mrl.parse.chunk import Chunk
from mrl.search.embed import Embedder
from mrl.search.lexical import Doc, bm25, phrase_matches, topic_runs
from mrl.search.query import QueryScope, read_scope
from mrl.search.store import COLLECTION, by_accession, to_chunk

MODES = ("hybrid", "dense", "lexical")
DENSE_DEPTH = 1000
_WHOLE_BANK = re.compile(
    r"consolidated (statements?|balance|results)|financial highlights|balance sheet|statistical review"
    r"|(selected|summary).{0,30}(financial|income|annual)|(three|five)-year|statements? of (income|financial)",
    re.IGNORECASE)
# Reciprocal rank fusion: smaller values trust each ranking's top places more.
# Chosen on the dev questions (10 beat the usual 60).
FUSION_K = 10
_ORDER = {"Q1": 1, "Q2": 2, "Q3": 3, "FY": 4}


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float


@dataclass(frozen=True)
class FilingKey:
    accession: str
    ticker: str
    year: int
    period: str


class Catalog:
    """Which filings are indexed, to turn "BMO, fiscal 2025" into filings to search."""

    def __init__(self, filings: Iterable[FilingKey]):
        self.filings = sorted(filings, key=lambda f: (f.ticker, f.year, _ORDER[f.period]))

    @classmethod
    def load(cls, client: QdrantClient) -> Catalog:
        found: dict[str, FilingKey] = {}
        offset = None
        while True:
            points, offset = client.scroll(
                COLLECTION, limit=5000, offset=offset,
                with_payload=["accession", "ticker", "fiscal_year", "fiscal_period"])
            for p in points:
                d = p.payload
                found.setdefault(d["accession"], FilingKey(
                    d["accession"], d["ticker"], d["fiscal_year"], d["fiscal_period"]))
            if offset is None:
                return cls(found.values())

    @property
    def tickers(self) -> list[str]:
        return sorted({f.ticker for f in self.filings})

    def resolve(self, ticker: str, scope: QueryScope) -> list[str]:
        """Accessions to search for one bank. Empty means that period isn't indexed."""
        own = [f for f in self.filings if f.ticker == ticker]
        if not own:
            return []
        if not scope.years and not scope.quarter:
            # "What is BMO's CET1 ratio?" means now: latest annual report and anything newer.
            annual = [i for i, f in enumerate(own) if f.period == "FY"]
            return [f.accession for f in own[annual[-1] if annual else 0:]]
        years = scope.years or (own[-1].year,)
        picked: list[FilingKey] = []
        for year in years:
            in_year = [f for f in own if f.year == year]
            # Fourth quarters are reported in the annual filing.
            want = {"": "FY", "Q4": "FY"}.get(scope.quarter, scope.quarter)
            match = [f for f in in_year if f.period == want]
            if not match and not scope.quarter:
                # No annual report for that year: use its quarters, else next year's
                # annual report, which repeats the year as a comparative.
                match = in_year or [f for f in own if f.year == year + 1 and f.period == "FY"]
            picked.extend(match)
        return list(dict.fromkeys(f.accession for f in picked))


class Retriever:
    """Finds the passages for a question.

    1. Read which banks and periods it is about, and search only those filings.
    2. Rank their passages three ways: by meaning (dense vectors), by the
       question's topic words (BM25), and by whether they contain its exact phrases,
       with a preference for consolidated statements over single-segment tables.
    3. Fuse the rankings, so a passage that does well in several comes first.
    """

    def __init__(self, client: QdrantClient, embedder: Embedder, catalog: Catalog | None = None,
                 cached_filings: int = 48):
        self.client, self.embedder = client, embedder
        self.catalog = catalog or Catalog.load(client)
        self._docs = lru_cache(maxsize=cached_filings)(self._load_docs)

    def search(self, question: str, k: int = 8, mode: str = "hybrid", scoped: bool = True) -> list[Hit]:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        vector = self.embedder.query(question) if mode != "lexical" else None
        if not scoped:
            if mode != "dense":
                raise ValueError("Searching every filing at once supports only dense mode.")
            points = self._dense(vector, None, k, payload=True)
            return [Hit(to_chunk(p.payload), p.score) for p in points]
        scope = read_scope(question)
        if scope.tickers:
            groups = [self.catalog.resolve(t, scope) for t in scope.tickers]
        else:  # no bank named: search every bank's matching period together
            groups = [[a for t in self.catalog.tickers for a in self.catalog.resolve(t, scope)]]
        results = [self._rank(question, vector, g, k, mode) for g in groups if g]
        # Several banks: take turns, so each one is represented.
        merged = [h for turn in zip_longest(*results) for h in turn if h is not None]
        return merged[:max(k, 3 * len(results))]

    def _rank(self, question: str, vector, accessions: list[str], k: int, mode: str) -> list[Hit]:
        docs = [d for a in accessions for d in self._docs(a)]
        if not docs:
            return []
        rankings: list[np.ndarray] = []  # each: rank per doc, inf where it doesn't apply
        if vector is not None:
            found = {p.id: r for r, p in enumerate(self._dense(vector, accessions, DENSE_DEPTH), 1)}
            dense = np.array([found.get(d.id, np.inf) for d in docs])
            rankings.append(dense)
        if mode != "dense" and (runs := topic_runs(question)):
            scores = bm25({w for r in runs for w in r}, docs)
            rankings.append(_ranks(scores))
            if vector is not None:
                phrases = phrase_matches(runs, docs)
                # Among passages with equally many phrases, the closest in meaning comes first.
                rankings.append(_ranks(np.where(phrases > 0, phrases + 1 / (1 + dense), 0)))
                # "Net income" is in every segment's table too. Unless the question says
                # otherwise it means the whole bank, which the consolidated statements give.
                whole_bank = np.array([bool(_WHOLE_BANK.search(d.chunk.section)) for d in docs])
                so_far = sum(1 / (FUSION_K + r) for r in rankings)
                rankings.append(_ranks(np.where(whole_bank & (phrases > 0), so_far, 0)))
        fused = sum(1 / (FUSION_K + r) for r in rankings) if rankings else np.zeros(len(docs))
        best = np.argsort(-fused, kind="stable")[:k]
        return [Hit(docs[i].chunk, float(fused[i])) for i in best if fused[i] > 0]

    def _dense(self, vector, accessions: list[str] | None, limit: int, payload: bool = False):
        return self.client.query_points(
            COLLECTION, query=vector, limit=limit, with_payload=payload,
            query_filter=by_accession(accessions) if accessions else None).points

    def _load_docs(self, accession: str) -> list[Doc]:
        docs, offset = [], None
        while True:
            points, offset = self.client.scroll(
                COLLECTION, scroll_filter=by_accession([accession]), limit=1000, offset=offset)
            docs += [Doc.make(p.id, to_chunk(p.payload)) for p in points]
            if offset is None:
                return sorted(docs, key=lambda d: (d.chunk.document, d.chunk.position))


def _ranks(scores: np.ndarray) -> np.ndarray:
    """1 for the best score, 2 for the next...; inf for passages that scored nothing."""
    out = np.full(len(scores), np.inf)
    order = np.argsort(-scores, kind="stable")
    order = order[scores[order] > 0]
    out[order] = np.arange(1, len(order) + 1)
    return out
