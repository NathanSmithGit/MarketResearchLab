"""Keyword search within the filings a question is about.

Word rarity (the "IDF" in BM25) is computed over just those filings. Across the
whole index "Scotiabank" or "CET1" looks rare and informative; inside
Scotiabank's own annual report it says nothing, and "goodwill" says a lot.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

import numpy as np

from mrl.parse.chunk import Chunk
from mrl.search.query import ALIASES

_STOP = frozenset(
    ["what", "was", "is", "are", "were", "the", "a", "an", "of", "in", "for", "to", "do", "does", "did", "how", "which", "its", "it", "their", "s", "and", "or", "on", "by", "with", "from", "about", "say", "said", "has", "have", "had", "this", "that", "as", "at", "be", "been", "can", "could", "would", "fiscal", "year", "years", "quarter", "first", "second", "third", "fourth", "much", "many"])
_NAMES = re.compile("|".join(
    rf"(?<![\w-]){re.escape(n)}(?![\w-])(?:['’]s)?"
    for n in sorted((n for names in ALIASES.values() for n in names), key=len, reverse=True)), re.IGNORECASE)
_PERIOD = re.compile(r"\b(?:20\d\d|fy\s*'?\d\d|q[1-4])\b", re.IGNORECASE)


def words(text: str) -> list[str]:
    return re.findall(r"[a-z]+|\d[\d,.]*\d|\d", text.lower())


def topic_runs(question: str) -> list[list[str]]:
    """The question's topic words in unbroken runs, without banks, dates and filler.

    "What was BMO's diluted earnings per share in 2025?" -> [[diluted, earnings, per, share]]
    """
    text = _PERIOD.sub(" | ", _NAMES.sub(" | ", question)).lower()
    runs: list[list[str]] = [[]]
    for token in re.findall(r"\||[a-z]+|\d[\d,.]*\d|\d", text):
        if token == "|" or token in _STOP:
            runs.append([])
        else:
            runs[-1].append(token)
    return [r for r in runs if r]


@dataclass
class Doc:
    id: str
    chunk: Chunk
    counts: Counter[str]
    length: int
    text: str  # normalised words, space-padded, for phrase matching

    @classmethod
    def make(cls, id: str, chunk: Chunk) -> Doc:
        tokens = words(f"{chunk.section} . {chunk.text}")
        return cls(id, chunk, Counter(tokens), len(tokens), f" {' '.join(tokens)} ")


def bm25(terms: set[str], docs: list[Doc], k1: float = 1.2, b: float = 0.75) -> np.ndarray:
    scores = np.zeros(len(docs))
    length = np.array([d.length for d in docs], dtype=float)
    norm = k1 * (1 - b + b * length / max(length.mean(), 1.0))
    for term in terms:
        tf = np.array([d.counts.get(term, 0) for d in docs], dtype=float)
        df = np.count_nonzero(tf)
        if df:
            scores += math.log(1 + (len(docs) - df + 0.5) / (df + 0.5)) * tf * (k1 + 1) / (tf + norm)
    return scores


def phrase_matches(runs: list[list[str]], docs: list[Doc]) -> np.ndarray:
    """How many of the question's phrases each passage contains word for word."""
    phrases = [f" {' '.join(r)} " for r in runs if len(r) > 1] or [f" {' '.join(r)} " for r in runs]
    return np.array([sum(p in d.text for p in phrases) for d in docs], dtype=float)
