"""``mrl eval``: build the question set, or score retrieval and answers on it."""

from __future__ import annotations

import json
import sys
import time
from dataclasses import asdict
from functools import partial
from pathlib import Path

from mrl.answer.assistant import Assistant
from mrl.answer.facts import FactIndex
from mrl.answer.llm import LLMError, make_llm
from mrl.config import Settings
from mrl.evaluate import dataset, metrics
from mrl.search import store
from mrl.search.embed import Embedder
from mrl.search.retrieve import Retriever

FOLDER = Path("eval")


def main(what: str, split: str, limit: int | None, out: Path | None, settings: Settings) -> int:
    path = FOLDER / "questions.jsonl"
    if what == "build":
        questions = dataset.build(FactIndex(settings.facts_dir), FOLDER / "handwritten.json")
        dataset.save(questions, path)
        print(f"{len(questions)} questions -> {path}")
        return 0
    questions = dataset.load(path, split)
    client = store.connect(settings)
    try:
        retriever = Retriever(client, Embedder())
        result = _retrieval(questions, retriever) if what == "retrieval" else \
            _answers(spread(questions, limit), retriever, settings)
    except LLMError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    finally:
        client.close()
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"split": split, **result}, indent=1), encoding="utf-8")
    return 0


def spread(questions: list[dataset.Question], limit: int | None) -> list[dataset.Question]:
    """A sample in a fixed order that doesn't favour any bank; always keeps the hard kinds."""
    if not limit or limit >= len(questions):
        return questions
    other = [q for q in questions if q.kind != "number"]
    number = sorted((q for q in questions if q.kind == "number"), key=lambda q: q.id)
    return other + number[:max(limit - len(other), 0)]


def _retrieval(questions: list[dataset.Question], retriever: Retriever) -> dict:
    rows = {}
    print(f"{'search':<26}{'hit@1':>8}{'hit@3':>8}{'hit@5':>8}{'hit@8':>8}{'MRR':>8}")
    variants = (("meaning, all filings", "dense", False), ("meaning", "dense", True),
                ("keywords", "lexical", True), ("combined", "hybrid", True))
    for name, mode, scoped in variants:
        r = metrics.score_retrieval(questions, partial(retriever.search, k=8, mode=mode, scoped=scoped))
        rows[name] = r
        print(f"{name:<26}" + "".join(f"{r[m]:>8.1%}" for m in ("hit@1", "hit@3", "hit@5", "hit@8"))
              + f"{r['mrr']:>8.3f}", flush=True)
    return {"retrieval": rows}


def _answers(questions: list[dataset.Question], retriever: Retriever, settings: Settings) -> dict:
    llm = make_llm(settings)
    assistant = Assistant(retriever, llm, FactIndex(settings.facts_dir))
    graded, start = [], time.perf_counter()
    for q in questions:
        g = metrics.grade(q, assistant.ask(q.question))
        graded.append(g)
        if g.verdict != "correct":
            print(f"  {g.verdict:<8} (answer {'was' if g.retrieved else 'NOT'} in passages) {q.question}\n"
                  f"           {g.answer.text[:160]!r} expected {q.values or q.expect or 'a refusal'}", flush=True)
    summary = metrics.summarise(graded)
    summary["seconds_per_question"] = (time.perf_counter() - start) / max(len(questions), 1)
    for name, value in summary.items():
        print(f"{name:<32}{value:.1%}" if isinstance(value, float) and "seconds" not in name
              else f"{name:<32}{value:.1f}" if isinstance(value, float) else f"{name:<32}{value}")
    return {"model": llm.name, "summary": summary, "answers": [
        {"question": asdict(g.question), "verdict": g.verdict, "retrieved": g.retrieved,
         "text": g.answer.text, "warnings": g.answer.warnings} for g in graded]}
