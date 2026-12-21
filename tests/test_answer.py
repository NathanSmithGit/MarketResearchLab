import json

import httpx
import pytest

from mrl.answer.assistant import NO_ANSWER, Assistant, build_prompt, split_by_citation
from mrl.answer.facts import FactIndex
from mrl.answer.llm import LLMError, OllamaLLM, OpenAICompatibleLLM
from mrl.answer.numbers import find_figures, in_passage, table_numbers
from mrl.ingest.xbrl import Fact, write_csv
from mrl.parse.chunk import Chunk
from mrl.search.retrieve import Hit


@pytest.mark.parametrize("text, expected", [
    ("Net income was $8,725 million", [(8.725e9, "money")]),
    ("rose to C$9.4 billion, up 8%", [(9.4e9, "money"), (8, "%")]),
    ("CET1 Ratio of 13.0% in fiscal 2026 [1]", [(13.0, "%")]),
    ("EPS of $12.74 as at October 31, 2026", [(12.74, "money")]),
    ("fell 25 basis points", [(25, "bps")]),
    ("three segments, Note 12, Table 4, Q3 2026, Tier 1 capital, 10-K", []),
    ("8,725 in 2025", [(8725, "")]),
])
def test_find_figures(text, expected):
    assert [(f.value, f.unit) for f in find_figures(text)] == [
        (pytest.approx(v), u) for v, u in expected]


def test_in_passage_allows_units_and_rounding_but_not_errors():
    passage = table_numbers("| Net income | $8,725 | $7,327 | (1,234) | 13.0% |")
    ok = lambda t: in_passage(find_figures(t)[0], passage)
    assert ok("$8,725 million") and ok("$8.7 billion") and ok("$8.73 billion")
    assert ok("$1,234 million") and ok("13.0%")
    assert not ok("$8,752 million")  # transposed digits
    assert not ok("$8.8 billion") and not ok("13.1%")


def _fact(value, concept="ProfitLoss", unit="CAD"):
    return Fact("BMO", "ifrs-full", concept, concept, unit, value, "2024-11-01", "2025-10-31",
                2025, "FY", "40-F", "2025-12-04", "acc", "")


@pytest.fixture
def facts(tmp_path):
    write_csv([_fact(8.725e9), _fact(0.133, "Ratio", "pure")], tmp_path / "BMO.csv")
    return FactIndex(tmp_path)


def test_fact_match(facts):
    find = lambda t: facts.match(find_figures(t)[0], ["BMO"])
    assert find("$8,725 million").concept == "ProfitLoss"
    assert find("$8.73 billion").concept == "ProfitLoss"
    assert find("13.3%").concept == "Ratio"
    assert find("$8,752 million") is None
    assert find("13%") is None  # too few digits to mean anything
    assert facts.match(find_figures("$8,725 million")[0], ["TD"]) is None


def _hit(text):
    return Hit(Chunk("id", "BMO", "Bank of Montreal", "40-F", "acc", "2025-12-04", "2025-10-31",
                     2025, "FY", "d.htm", "https://sec/d.htm", "Income", "table", 0, text), 1.0)


class FakeRetriever:
    def __init__(self, hits):
        self.hits = hits

    def search(self, question, k=8):
        return self.hits


class FakeLLM:
    name = "fake"

    def __init__(self, reply):
        self.reply = reply

    def chat(self, system, user):
        self.prompt = user
        return self.reply


HITS = [_hit("| Net income | $8,725 | $7,327 |"), _hit("Provisions were $3,617 million.")]


def ask(reply, facts, hits=HITS):
    return Assistant(FakeRetriever(hits), FakeLLM(reply), facts).ask("BMO net income 2025?")


def test_good_answer_has_no_warnings(facts):
    a = ask("BMO's net income was $8,725 million in fiscal 2025 [1].", facts)
    assert a.answered and a.warnings == []
    assert [s.cited for s in a.sources] == [True, False]
    assert a.checks[0].in_cited_passage
    assert a.checks[0].reported_as == "BMO ProfitLoss, 2024-11-01 to 2025-10-31"


@pytest.mark.parametrize("reply, warning", [
    ("Net income was $8,752 million [1].", "Not found in the cited passage: $8,752 million"),
    ("Net income was $8,725 million [2].", "Not found in the cited passage"),  # wrong citation
    ("Net income was $8,725 million.", "no valid citation"),
    ("Net income was $8,725 million [7].", "don't exist: [7]"),
])
def test_bad_answers_are_flagged(facts, reply, warning):
    assert any(warning in w for w in ask(reply, facts).warnings)


def test_refusal_and_empty_search(facts):
    assert not ask(NO_ANSWER, facts).answered
    empty = ask("should never be used", facts, hits=[])
    assert not empty.answered and "No filings match" in empty.warnings[0]


def test_prompt_and_citation_split():
    prompt = build_prompt("Q?", HITS)
    assert "[1] Bank of Montreal, fiscal 2025, period ended 2025-10-31" in prompt
    assert split_by_citation("A 5% [1]. B 6% [2][3]. C") == [("A 5%", [1]), (". B 6%", [2, 3]), (". C", [])]


def test_providers_send_requests_and_explain_failures():
    seen = []

    def handler(request):
        seen.append((request.url.path, json.loads(request.content)))
        if "chat/completions" in request.url.path:
            return httpx.Response(200, json={"choices": [{"message": {"content": "api"}}]})
        return httpx.Response(200, json={"message": {"content": "local"}})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://x/v1/")
    assert OllamaLLM("m", "", client=client).chat("s", "u") == "local"
    assert OpenAICompatibleLLM("m", "", "key", client=client).chat("s", "u") == "api"
    assert seen[0][1]["options"]["num_ctx"] >= 8192

    down = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404)), base_url="http://x")
    with pytest.raises(LLMError, match="Is Ollama running"):
        OllamaLLM("m", "", client=down).chat("s", "u")
