import pytest
from fastapi.testclient import TestClient

from mrl.answer.assistant import NO_ANSWER, Assistant
from mrl.answer.facts import FactIndex
from mrl.answer.llm import LLMError
from mrl.api.app import app
from mrl.ingest.xbrl import Fact, write_csv
from mrl.parse.chunk import Chunk
from mrl.search.retrieve import Catalog, FilingKey, Hit

CHUNK = Chunk("id", "BMO", "Bank of Montreal", "40-F", "acc", "2025-12-04", "2025-10-31", 2025, "FY",
              "d.htm", "https://www.sec.gov/d.htm", "Income", "table", 0, "| Net income | $8,725 |")


class StubRetriever:
    catalog = Catalog([FilingKey("acc", "BMO", 2025, "FY")])

    def search(self, question, k=8, mode="hybrid"):
        return [Hit(CHUNK, 0.9)]


class StubLLM:
    name = "stub"
    reply = "Net income was $8,725 million [1]."

    def chat(self, system, user):
        if self.reply is None:
            raise LLMError("Is Ollama running?")
        return self.reply


@pytest.fixture
def api(tmp_path):
    write_csv([Fact("BMO", "ifrs-full", "ProfitLoss", "Profit (loss)", "CAD", 8.725e9, "2024-11-01",
                    "2025-10-31", 2025, "FY", "40-F", "2025-12-04", "acc", "")], tmp_path / "BMO.csv")
    llm = StubLLM()
    app.state.assistant = Assistant(StubRetriever(), llm, FactIndex(tmp_path))
    with TestClient(app) as client:
        client.llm = llm
        yield client
    del app.state.assistant


def test_ask_returns_checked_cited_answer(api):
    body = api.post("/ask", json={"question": "BMO net income in fiscal 2025?"}).json()
    assert body["answered"] and body["warnings"] == [] and body["model"] == "stub"
    assert body["checks"][0]["in_cited_passage"]
    assert "Profit (loss)" in body["checks"][0]["reported_as"]
    assert body["sources"][0]["cited"] and body["sources"][0]["url"].startswith("https://www.sec.gov/")


def test_ask_refusal_bad_input_and_model_down(api):
    api.llm.reply = NO_ANSWER
    assert api.post("/ask", json={"question": "Anything else?"}).json()["answered"] is False
    assert api.post("/ask", json={"question": ""}).status_code == 422
    assert api.post("/ask", json={"question": "x" * 501}).status_code == 422
    api.llm.reply = None
    down = api.post("/ask", json={"question": "BMO net income?"})
    assert down.status_code == 503 and "Ollama" in down.json()["detail"]


def test_other_endpoints(api):
    assert api.get("/health").json() == {"status": "ok", "model": "stub", "banks": ["BMO"], "filings": 1}
    assert api.get("/search", params={"q": "net income"}).json()[0]["accession"] == "acc"
    assert api.get("/search", params={"q": "net income", "mode": "nope"}).status_code == 422
    assert api.get("/facts/bmo", params={"concept": "profit"}).json()[0]["value"] == 8.725e9
    assert api.get("/facts/XYZ", params={"concept": "profit"}).status_code == 404
    assert "Market Research Lab" in api.get("/").text
