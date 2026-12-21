import json

from mrl.parse import chunk as ch
from mrl.parse.html import merge_cells, parse_html

BODY = "font-size:8pt"
FILING_HTML = f"""<?xml version='1.0' encoding='ASCII'?>
<html><body>
<ix:header><div>40-F false FY 0000927971</div></ix:header>
<div style="display:none">hidden text</div>
<div style="font-size:24pt">Management's Discussion</div>
<div style="font-size:14pt">Statement of Management's Responsibility</div>
<div style="font-size:14pt">for Financial Information</div>
<div style="{BODY}">Net income was $9.4 billion, up 8% from the prior year. Results reflect
higher revenue across segments and</div>
<div style="{BODY}">lower provisions for credit losses.</div>
<div style="{BODY}"><span style="font-weight:bold">Capital Position</span></div>
<div style="{BODY}">• <span style="font-weight:bold">A bold bullet point</span></div>
<div style="{BODY}">The CET1 ratio was 13.0%.</div>
<table>
  <tr><td>(Canadian $ in millions)</td><td>2026</td><td></td><td>2025</td></tr>
  <tr><td>Net income</td><td>$</td><td>9,389</td><td>$</td><td>8,725</td></tr>
  <tr><td>Provision</td><td>(</td><td>1,234</td><td>)</td><td>(1,100)</td></tr>
</table>
<table><tr><td>•</td><td>a bullet laid out with a table</td></tr>
       <tr><td>•</td><td>and another bullet</td></tr></table>
{"".join(f'<div style="{BODY}">MANAGEMENT’S DISCUSSION AND ANALYSIS</div><div style="{BODY}">{n}</div>' for n in range(1, 7))}
</body></html>"""


def blocks():
    return parse_html(FILING_HTML)


def test_hidden_and_header_text_removed():
    text = " ".join(b.text for b in blocks())
    assert "hidden text" not in text and "0000927971" not in text


def test_heading_levels_from_font_size_and_bold():
    heads = [(b.level, b.text) for b in blocks() if b.kind == "heading"]
    assert heads == [
        (1, "Management's Discussion"),
        (2, "Statement of Management's Responsibility for Financial Information"),  # rejoined
        (3, "Capital Position"),  # bold at body size: lowest level
    ]


def test_paragraph_split_across_page_rejoined_and_bullets_stay_text():
    texts = [b.text for b in blocks() if b.kind == "text"]
    assert any(t.endswith("across segments and lower provisions for credit losses.") for t in texts)
    assert "• A bold bullet point" in texts


def test_running_headers_and_page_numbers_dropped():
    texts = [b.text for b in blocks()]
    assert not any("MANAGEMENT’S DISCUSSION AND ANALYSIS" in t for t in texts)
    assert not any(t.strip().isdigit() for t in texts)


def test_financial_table_cells_merged_and_layout_table_becomes_text():
    tables = [b for b in blocks() if b.kind == "table"]
    assert len(tables) == 1
    assert tables[0].rows[1] == ["Net income", "$9,389", "$8,725"]
    assert tables[0].rows[2] == ["Provision", "(1,234)", "(1,100)"]
    texts = [b.text for b in blocks() if b.kind == "text"]
    assert "• a bullet laid out with a table" in texts


def test_merge_cells():
    assert merge_cells(["Ratio", "", "13.0", "%", "$", "(", "5", ")"]) == ["Ratio", "13.0%", "$(5)"]


META = {"ticker": "BMO", "company": "Bank of Montreal", "form": "40-F",
        "accession": "0001-26-000001", "filing_date": "2026-12-02", "report_date": "2026-10-31",
        "source_url": "https://sec/main.htm",
        "document_urls": {"ex99.htm": "https://sec/ex99.htm"}}


def test_chunks_carry_section_and_citation():
    chunks = ch.chunk_blocks(blocks(), META, "ex99.htm")
    first = chunks[0]
    assert first.section == ("Management's Discussion > "
                             "Statement of Management's Responsibility for Financial Information")
    assert first.url == "https://sec/ex99.htm" and first.kind == "text"
    table = next(c for c in chunks if c.kind == "table")
    assert table.section.endswith("> Capital Position")
    assert "| Net income | $9,389 | $8,725 |" in table.text
    assert "Bank of Montreal (BMO) fiscal 2026\n" in table.embedding_text()
    assert (table.fiscal_year, table.fiscal_period) == (2026, "FY")
    assert len({c.chunk_id for c in chunks}) == len(chunks)
    assert [c.chunk_id for c in ch.chunk_blocks(blocks(), META, "ex99.htm")] == \
        [c.chunk_id for c in chunks]  # stable across runs


def test_long_text_packed_with_overlap_and_budget():
    sentences = [f"Sentence number {i} talks about bank capital and liquidity." for i in range(200)]
    paragraphs = [" ".join(sentences[i:i + 10]) for i in range(0, 200, 10)]
    pieces = ch.pack_paragraphs(paragraphs)
    assert len(pieces) > 3
    assert all(len(p.split()) <= ch.MAX_WORDS for p in pieces)
    # Each chunk opens with the last sentences of the one before (up to the overlap budget).
    first_of_next = pieces[1].split(". ")[0] + "."
    assert first_of_next in pieces[0]
    last_of_prev = "Sentence" + pieces[0].rsplit("Sentence", 1)[1]
    assert last_of_prev in pieces[1]
    overlap = pieces[1][: pieces[1].index(last_of_prev) + len(last_of_prev)]
    assert len(overlap.split()) <= ch.OVERLAP_WORDS
    # Nothing is lost.
    joined = " ".join(pieces)
    assert all(s in joined for s in sentences)


def test_big_table_split_repeats_header():
    rows = [["Item", "2026", "2025"]] + [[f"Line item {i}", f"{i},000", f"{i},500"]
                                          for i in range(300)]
    parts = ch.split_table(rows)
    assert len(parts) > 1
    assert all(p.startswith("| Item | 2026 | 2025 |") for p in parts)
    assert sum(p.count("Line item") for p in parts) == 300


def test_jsonl_round_trip(tmp_path):
    chunks = ch.chunk_blocks(blocks(), META, "ex99.htm")
    path = ch.write_jsonl(chunks, tmp_path / "c.jsonl")
    assert list(ch.read_jsonl(path)) == chunks
    assert json.loads(path.read_text(encoding="utf-8").splitlines()[0])["ticker"] == "BMO"


def test_fiscal_period_follows_each_banks_year_end():
    assert ch.fiscal_period("40-F", "2026-10-31") == (2026, "FY")
    assert ch.fiscal_period("6-K", "2026-01-31") == (2026, "Q1")
    assert ch.fiscal_period("6-K", "2026-07-31") == (2026, "Q3")
    assert ch.fiscal_period("6-K", "2025-02-27") == (2025, "Q1")  # dated by filing day
    assert ch.fiscal_period("10-Q", "2026-09-30") == (2026, "Q3")
    assert ch.fiscal_period("10-K", "2025-12-31") == (2025, "FY")


def test_table_parts_fit_the_embedding_model():
    rows = [["Item", "2026", "2025"]] + [[f"Line {i}", "1,234,567", "(7,654,321)"] for i in range(200)]
    assert all(ch.estimate_tokens(p) <= ch.MAX_TABLE_TOKENS + 5 for p in ch.split_table(rows))


def _positioned(cells):
    return "".join(f'<div style="position:absolute;left:{x}px;top:{y}px;font-size:10px;'
                   f'{"font-weight:bold" if b else ""}">{t}</div>' for x, y, t, b in cells)


def test_positioned_pdf_layout_rebuilt_into_table():
    cells = [(0, 0, "CONSOLIDATED BALANCE SHEET", True), (0, 20, "(millions)", False),
             (400, 20, "2026", False), (500, 20, "2025", False)]
    for i in range(80):  # columns written out of order, as in real filings
        y = 40 + i * 14
        cells += [(500, y, f"{i},500", False), (0, y, f"Asset line {i}", False), (400, y, f"{i},000", False)]
    html = f'<html><body><div style="position:relative;width:800px">{_positioned(cells)}</div></body></html>'
    out = parse_html(html)
    assert [b.text for b in out if b.kind == "heading"] == ["CONSOLIDATED BALANCE SHEET"]
    table = next(b for b in out if b.kind == "table")
    assert table.rows[0] == ["(millions)", "2026", "2025"]
    assert table.rows[8] == ["Asset line 7", "7,000", "7,500"]


def test_us_legal_exhibits_skipped(tmp_path):
    words = "<p>" + "word " * 900 + "</p>"
    (tmp_path / "main.htm").write_text(f"<html><body>{words}</body></html>")
    (tmp_path / "charter.htm").write_text(f"<html><body>{words}</body></html>")
    (tmp_path / "annual.htm").write_text(
        f"<html><body>{words}<ix:nonFraction>1</ix:nonFraction></body></html>")
    meta = {**META, "form": "10-K", "primary_document": "main.htm",
            "documents": ["main.htm", "charter.htm", "annual.htm"]}
    (tmp_path / "metadata.json").write_text(json.dumps(meta))
    assert {c.document for c in ch.chunk_filing(tmp_path)} == {"main.htm", "annual.htm"}


def test_decorative_positioned_divs_do_not_trigger_layout_reader():
    decoration = _positioned([(0, i, "", False) for i in range(300)])
    body = "".join(f"<p>{chr(65 + i) * 9} deposits and loans grew.</p>" for i in range(20))
    out = parse_html(f"<html><body>{decoration}{body}</body></html>")
    assert sum("deposits and loans" in b.text for b in out) == 20


def test_table_parts_keep_the_subheading_their_rows_belong_to():
    line = [["Net income", "1,234,567", "7,654,321"]]
    rows = [["Item", "2026", "2025"], ["Reported Results"], *line * 20, ["Adjusted Results"], *line * 60]
    parts = ch.split_table(rows)
    assert len(parts) > 2
    for part in parts[2:]:
        assert part.splitlines()[:2] == ["| Item | 2026 | 2025 |", "| Adjusted Results |"]
