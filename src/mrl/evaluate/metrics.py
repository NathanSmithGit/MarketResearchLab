"""Score retrieval and answers against the evaluation questions."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from mrl.answer.assistant import Answer
from mrl.answer.numbers import find_figures, table_numbers
from mrl.evaluate.dataset import Question
from mrl.parse.chunk import Chunk
from mrl.search.retrieve import Hit


def is_relevant(q: Question, chunk: Chunk) -> bool:
    """A passage is relevant if it is from the right bank and holds the answer."""
    if chunk.ticker != q.ticker or not re.search(
            q.expect, f"{chunk.section}\n{chunk.text}", re.IGNORECASE | re.DOTALL):
        return False
    if q.kind != "number":
        return True
    numbers = table_numbers(chunk.text)
    return any(_as_printed(v) in numbers for v in q.values)


def _as_printed(value: float) -> float:
    """Filings print amounts in millions and per-share figures in full."""
    return round(abs(value) / 1e6, 0) if abs(value) >= 1e5 else abs(value)


def score_retrieval(questions: list[Question], search: Callable[[str], list[Hit]],
                    ks: tuple[int, ...] = (1, 3, 5, 8)) -> dict[str, float]:
    asked = [q for q in questions if q.kind != "unanswerable"]
    ranks = []
    for q in asked:
        hits = search(q.question)
        ranks.append(next((i for i, h in enumerate(hits, 1) if is_relevant(q, h.chunk)), None))
    n = len(asked) or 1
    out = {f"hit@{k}": sum(r is not None and r <= k for r in ranks) / n for k in ks}
    out["mrr"] = sum(1 / r for r in ranks if r) / n
    out["questions"] = len(asked)
    return out


@dataclass
class Graded:
    question: Question
    answer: Answer
    verdict: str  # "correct" | "wrong" | "refused"
    retrieved: bool  # did the passages contain the answer?


def grade(q: Question, a: Answer) -> Graded:
    retrieved = q.kind != "unanswerable" and any(
        re.search(q.expect, f"{s.section}\n{s.text}", re.IGNORECASE | re.DOTALL) and (
            q.kind != "number" or any(_as_printed(v) in table_numbers(s.text) for v in q.values))
        for s in a.sources)
    if q.kind == "unanswerable":
        verdict = "correct" if not a.answered else "wrong"
    elif not a.answered:
        verdict = "refused"
    elif q.kind == "number":
        # The amount must be right including its scale: "$8,725" without "million" is wrong.
        verdict = "correct" if any(abs(f.value - abs(v)) <= f.tolerance
                                   for f in find_figures(a.text) for v in q.values) else "wrong"
    else:  # topic: grounded in a passage that covers the topic
        cited = [s for s in a.sources if s.cited]
        verdict = "correct" if any(re.search(q.expect, s.text, re.IGNORECASE | re.DOTALL) for s in cited) else "wrong"
    return Graded(q, a, verdict, retrieved)


def summarise(graded: list[Graded]) -> dict[str, float]:
    def share(items: list, test) -> float:
        return sum(map(test, items)) / len(items) if items else float("nan")

    number = [g for g in graded if g.question.kind == "number"]
    topic = [g for g in graded if g.question.kind == "topic"]
    unanswerable = [g for g in graded if g.question.kind == "unanswerable"]
    checks = [c for g in graded if g.answer.answered for c in g.answer.checks]
    wrong = [g for g in number if g.verdict == "wrong"]
    return {
        "questions": len(graded),
        "number_accuracy": share(number, lambda g: g.verdict == "correct"),
        "number_wrong": share(number, lambda g: g.verdict == "wrong"),
        "number_refused": share(number, lambda g: g.verdict == "refused"),
        "topic_grounded": share(topic, lambda g: g.verdict == "correct"),
        "unanswerable_refused": share(unanswerable, lambda g: g.verdict == "correct"),
        "figures_checked": len(checks),
        "figures_not_in_cited_passage": share(checks, lambda c: not c.in_cited_passage),
        "wrong_answers_flagged": share(wrong, lambda g: bool(g.answer.warnings)),
    }
