"""The web service: ask questions, search passages, look up reported figures."""

from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from mrl.answer.assistant import Assistant
from mrl.answer.facts import FactIndex
from mrl.answer.llm import LLMError, make_llm
from mrl.config import get_settings
from mrl.search import store
from mrl.search.embed import Embedder
from mrl.search.retrieve import Retriever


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
    return FileResponse(Path(__file__).parent / "index.html")


@app.get("/health")
def health(assistant: AssistantDep) -> dict:
    catalog = assistant.retriever.catalog
    return {"status": "ok", "model": assistant.llm.name, "banks": catalog.tickers,
            "filings": len(catalog.filings)}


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
