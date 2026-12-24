"""Score how positive or negative an earnings release sounds."""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path

from mrl.parse.html import parse_html

MAX_WORDS = 1500

# Ordinary accounting terms at a bank, though they contain "negative" words.
MASKED = re.compile(
    r"\b(?:(?:provisions?|allowances?|reserves?)\s+for\s+(?:\w+\s+){0,3}loss(?:es)?"
    r"|(?:expected\s+)?(?:credit|loan|lending|lease)(?:\s+and\s+(?:credit|loan|lease))?\s+loss(?:es)?"
    r"|(?:total\s+)?loss[\s-]+absorbing(?:\s+capacity)?|non[\s-]?performing"
    r"|net\s+(?:loan\s+)?charge[\s-]?offs?|charge[\s-]?offs?)\b", re.IGNORECASE)
_BOILERPLATE = re.compile(
    r"forward[\s-]+looking|safe\s+harbou?r|non-?gaap|conference\s+call|webcast|media\s+(?:relations|contact)"
    r"|investor\s+relations|for\s+(?:further|more)\s+information|https?:|www\.", re.IGNORECASE)
_NEGATION = {"no", "not", "never", "none", "neither", "nor", "without", "cannot", "less", "lack"}
_WORD = re.compile(r"[a-z]+(?:['’][a-z]+)?", re.IGNORECASE)


@dataclass(frozen=True)
class Lexicon:
    positive: frozenset[str]
    negative: frozenset[str]

    @classmethod
    def load(cls, path: Path) -> Lexicon:
        """The Loughran-McDonald master dictionary. The columns hold the year a word was
        added; a minus sign marks one later removed."""
        with path.open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        pick = lambda col: frozenset(r["Word"].lower() for r in rows if int(r[col] or 0) > 0)
        return cls(pick("Positive"), pick("Negative"))


def _paragraphs(text: str) -> list[str]:
    """Old newswire copies are one endless paragraph with tables run into the text: judge
    those sentence by sentence and drop the ones that are mostly figures."""
    if len(text.split()) <= 400:
        return [text]
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z\"“(])", text)
    return [s for s in sentences
            if sum(bool(re.search(r"\d", w)) for w in s.split()) <= 0.3 * len(s.split()) and "----" not in s]


def prose(html: bytes, max_words: int = MAX_WORDS) -> str:
    """The release's headlines and paragraphs, up to `max_words`, without tables or boilerplate."""
    out: list[str] = []
    count = 0
    skipping = False
    for block in parse_html(html):
        if block.kind == "table":
            continue
        text = re.sub(r"\s+", " ", block.text).strip()
        if block.kind == "heading":
            skipping = bool(_BOILERPLATE.search(text))
        if skipping:
            continue
        for part in _paragraphs(text):
            words = part.split()
            if len(words) < 4 or _BOILERPLATE.search(part) or count >= max_words:
                continue
            words = words[:max_words - count]
            out.append(" ".join(words))
            count += len(words)
        if count >= max_words:
            break
    return "\n".join(out)


@dataclass(frozen=True)
class Tone:
    words: int
    positive: int
    negative: int

    @property
    def net(self) -> float:
        return (self.positive - self.negative) / self.words if self.words else float("nan")


def score(text: str, lexicon: Lexicon, mask: bool = True) -> Tone:
    if mask:
        text = MASKED.sub(" maskedterm ", text)
    words = [w.lower() for w in _WORD.findall(text)]
    positive = sum(w in lexicon.positive and not any(
        p in _NEGATION or p.endswith(("n't", "n’t")) for p in words[max(0, i - 3):i])
        for i, w in enumerate(words))
    return Tone(len(words), positive, sum(w in lexicon.negative for w in words))
