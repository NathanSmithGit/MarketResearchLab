"""Build the evaluation questions.

Number questions are generated from the figures banks reported in XBRL, so the
right answers come from the filings and not from whoever wrote the test. Topic
questions and questions the filings can't answer are written by hand in
eval/handwritten.json.

Each question is assigned to "dev" (used while tuning) or "test" (only used for
reported results) by a hash of its text, so the split never shifts.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from mrl.answer.facts import CANADIAN, METRICS, FactIndex

NAMES = {"BMO": "BMO", "RY": "RBC", "TD": "TD", "BNS": "Scotiabank", "CM": "CIBC",
         "JPM": "JPMorgan", "BAC": "Bank of America", "C": "Citigroup", "WFC": "Wells Fargo"}

@dataclass
class Question:
    id: str
    question: str
    kind: str  # "number" | "topic" | "unanswerable"
    split: str
    ticker: str = ""
    values: list[float] = field(default_factory=list)  # any of these is right
    expect: str = ""  # regex a relevant passage must contain


def _question(text: str, kind: str, **kw) -> Question:
    digest = hashlib.sha1(text.encode()).hexdigest()
    return Question(digest[:10], text, kind, "dev" if int(digest, 16) % 3 == 0 else "test", **kw)


def number_questions(facts: FactIndex) -> list[Question]:
    out = []
    for ticker, name in NAMES.items():
        for year in ((2024, 2025, 2026) if ticker in CANADIAN else (2024, 2025)):
            for metric, (_, words) in METRICS.items():
                if values := facts.metric(ticker, metric, year):
                    out.append(_question(f"What was {name}'s {metric} in fiscal {year}?", "number",
                                         ticker=ticker, values=values, expect=words))
    return out


def build(facts: FactIndex, handwritten: Path) -> list[Question]:
    data = json.loads(handwritten.read_text(encoding="utf-8"))
    return number_questions(facts) + [
        _question(q["question"], "topic", ticker=q["ticker"], expect=q["expect"]) for q in data["narrative"]
    ] + [_question(q, "unanswerable") for q in data["unanswerable"]]


def save(questions: list[Question], path: Path) -> None:
    path.write_text("".join(json.dumps(asdict(q)) + "\n" for q in questions), encoding="utf-8")


def load(path: Path, split: str | None = None) -> list[Question]:
    rows = [Question(**json.loads(line)) for line in path.read_text(encoding="utf-8").splitlines()]
    return [q for q in rows if split in (None, q.split)]
