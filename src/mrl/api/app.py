"""The web service: ask questions, search passages, look up reported figures."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from mrl.answer.assistant import Assistant
from mrl.answer.facts import CANADIAN, METRICS, FactIndex
from mrl.answer.llm import LLMError, make_llm
from mrl.config import get_settings
from mrl.search import store
from mrl.search.embed import Embedder
from mrl.search.retrieve import Retriever

STATIC = Path(__file__).parent / "static"
STUDY_RESULTS = Path("study/results.json")
NAMES = {"BMO": "BMO", "RY": "RBC", "TD": "TD", "BNS": "Scotiabank", "CM": "CIBC", "JPM": "JPMorgan Chase",
         "BAC": "Bank of America", "C": "Citigroup", "WFC": "Wells Fargo"}
GROUPS = {"canada": ("CAD", CANADIAN), "us": ("USD", ("JPM", "BAC", "C", "WFC"))}
# The reported data is patchy before this.
FIRST_YEAR = 2017
# CIBC split its shares 2-for-1 in 2022 and restated earnings per share back to 2021 only.
FIRST_COMPARABLE = {("CM", "diluted earnings per share"): 2021}


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500)


class SourceOut(BaseModel):
    number: int
    company: str
    form: str
    fiscal_year: int
    fiscal_period: str
    section: str
    url: str
    text: str
    cited: bool


class CheckOut(BaseModel):
    text: str
    in_cited_passage: bool
    reported_as: str


class AskResponse(BaseModel):
    question: str
    text: str
    answered: bool
    sources: list[SourceOut]
    checks: list[CheckOut]
    warnings: list[str]
    model: str


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not hasattr(app.state, "assistant"):  # tests supply their own
        settings = get_settings()
        client = store.connect(settings)
        store.create_collection(client)  # so an empty index starts up instead of failing
        app.state.assistant = Assistant(
            Retriever(client, Embedder()), make_llm(settings), FactIndex(settings.facts_dir))
    yield


app = FastAPI(title="Market Research Lab", version="0.1.0", lifespan=lifespan,
              description="Cited answers about bank filings, with every figure checked.")


def get_assistant(request: Request) -> Assistant:
    return request.app.state.assistant


AssistantDep = Annotated[Assistant, Depends(get_assistant)]


@app.get("/", include_in_schema=False)
def home() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/health")
def health(assistant: AssistantDep) -> dict:
    catalog = assistant.retriever.catalog
    return {"status": "ok", "model": assistant.llm.name, "banks": catalog.tickers,
            "filings": len(catalog.filings)}


@app.get("/banks")
def banks(assistant: AssistantDep) -> dict:
    """What can be asked about: each bank's fiscal years with filings, and the yearly metrics."""
    years: dict[str, dict[int, list[str]]] = {}
    for f in assistant.retriever.catalog.filings:
        periods = years.setdefault(f.ticker, {}).setdefault(f.year, [])
        if f.period not in periods:
            periods.append(f.period)
    return {"metrics": list(METRICS), "banks": [
        {"ticker": t, "name": NAMES.get(t, t), "group": "canada" if t in CANADIAN else "us",
         "years": [{"year": y, "periods": p} for y, p in sorted(years[t].items(), reverse=True)]}
        for t in sorted(years, key=lambda t: list(NAMES).index(t) if t in NAMES else len(NAMES))]}


@app.get("/compare")
def compare(assistant: AssistantDep, metric: str = "net income",
            group: Literal["canada", "us"] = "canada") -> dict:
    """A yearly metric for each bank in one country, as reported in XBRL."""
    if metric not in METRICS:
        raise HTTPException(422, f"Unknown metric. Choose from: {', '.join(METRICS)}.")
    currency, tickers = GROUPS[group]
    return {"metric": metric, "group": group, "currency": currency, "banks": [
        {"ticker": t, "name": NAMES[t],
         "points": [asdict(p) for p in assistant.facts.yearly(
             t, metric, max(FIRST_YEAR, FIRST_COMPARABLE.get((t, metric), 0)))]}
        for t in tickers]}


@app.get("/study")
def study() -> dict:
    """Results of the earnings-tone study."""
    if not STUDY_RESULTS.exists():
        raise HTTPException(404, "The study results aren't available here.")
    return json.loads(STUDY_RESULTS.read_text(encoding="utf-8"))


# Plain functions (not async): FastAPI runs them in threads, so a slow model
# doesn't block other requests.
@app.post("/ask")
def ask(body: AskRequest, assistant: AssistantDep) -> AskResponse:
    try:
        answer = assistant.ask(body.question)
    except LLMError as e:
        raise HTTPException(503, str(e)) from e
    return AskResponse(**asdict(answer), answered=answer.answered)


@app.get("/search")
def search(assistant: AssistantDep, q: Annotated[str, Query(min_length=3, max_length=500)],
           k: Annotated[int, Query(ge=1, le=20)] = 5,
           mode: Literal["hybrid", "dense", "lexical"] = "hybrid") -> list[dict]:
    return [{"score": h.score, **asdict(h.chunk)} for h in assistant.retriever.search(q, k=k, mode=mode)]


@app.get("/facts/{ticker}")
def facts(ticker: str, assistant: AssistantDep, concept: Annotated[str, Query(min_length=2)],
          limit: Annotated[int, Query(ge=1, le=200)] = 20) -> list[dict]:
    """Reported XBRL figures for a line item, newest first."""
    if ticker.upper() not in assistant.retriever.catalog.tickers:
        raise HTTPException(404, f"No filings for {ticker.upper()}.")
    found = [f for f in assistant.facts.facts(ticker.upper()) if concept.lower() in f.concept.lower()]
    found.sort(key=lambda f: (f.end, f.start), reverse=True)
    return [asdict(f) for f in found[:limit]]


app.mount("/static", StaticFiles(directory=STATIC), name="static")
