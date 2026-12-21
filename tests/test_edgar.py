import json
from datetime import date

import pytest
import responses

from mrl.config import Settings
from mrl.ingest.edgar import EdgarClient, EdgarError

CIK = 927971
TICKERS = {"0": {"cik_str": CIK, "ticker": "BMO", "title": "BANK OF MONTREAL /CAN/"}}
SUBMISSIONS = {
    "name": "BANK OF MONTREAL /CAN/",
    "filings": {
        "recent": {
            "accessionNumber": ["0001-24-000003", "0001-24-000002", "0001-21-000001"],
            "filingDate": ["2024-12-04", "2024-08-27", "2021-12-01"],
            "reportDate": ["2024-10-31", "", "2021-10-31"],
            "form": ["40-F", "6-K", "40-F"],
            "primaryDocument": ["d40f.htm", "d6k.htm", "old40f.htm"],
            "primaryDocDescription": ["40-F", "6-K", "40-F"],
        },
        "files": [{"name": "CIK0000927971-submissions-001.json", "filingTo": "2015-01-01"}],
    },
}
INDEX = {"directory": {"item": [
    {"name": "ex99-1.htm", "size": "1000"},
    {"name": "d40f.htm", "size": "500"},
    {"name": "R1.htm", "size": "10"},
    {"name": "0001-24-000003-index.htm", "size": "10"},
    {"name": "0001-24-000003.txt", "size": "10"},
    {"name": "logo.jpg", "size": "10"},
    {"name": "huge.pdf", "size": "999999999"},
    {"name": "Financial_Report.xlsx", "size": "10"},
]}}


@pytest.fixture
def client(tmp_path):
    s = Settings(SEC_USER_AGENT="Test Runner test@example.com", MRL_DATA_DIR=tmp_path,
                 sec_min_interval_s=0)
    return EdgarClient(s)


def _mock_lookup():
    responses.get("https://www.sec.gov/files/company_tickers.json", json=TICKERS)
    responses.get(f"https://data.sec.gov/submissions/CIK{CIK:010d}.json", json=SUBMISSIONS)


def test_requires_user_agent(tmp_path):
    with pytest.raises(EdgarError, match="SEC_USER_AGENT"):
        EdgarClient(Settings(SEC_USER_AGENT="  ", MRL_DATA_DIR=tmp_path))


@responses.activate
def test_filings_filters_by_form_and_date_and_skips_old_pages(client):
    _mock_lookup()  # the older page is not mocked: fetching it would fail the test
    out = client.filings("bmo", ["40-F"], since=date(2022, 1, 1))
    assert [f.accession for f in out] == ["0001-24-000003"]
    f = out[0]
    assert (f.ticker, f.cik, f.report_date) == ("BMO", CIK, "2024-10-31")
    assert f.url() == f"https://www.sec.gov/Archives/edgar/data/{CIK}/000124000003/d40f.htm"


@responses.activate
def test_unknown_ticker(client):
    responses.get("https://www.sec.gov/files/company_tickers.json", json=TICKERS)
    with pytest.raises(EdgarError, match="not found"):
        client.cik_for("NOPE")


@responses.activate
def test_403_gives_clear_error(client):
    responses.get("https://www.sec.gov/files/company_tickers.json", status=403)
    with pytest.raises(EdgarError, match="403"):
        client.cik_for("BMO")


@responses.activate
def test_download_keeps_readable_docs_and_writes_metadata(client, tmp_path):
    _mock_lookup()
    base = f"https://www.sec.gov/Archives/edgar/data/{CIK}/000124000003"
    responses.get(f"{base}/index.json", json=INDEX)
    responses.get(f"{base}/d40f.htm", body=b"<html>annual</html>")
    responses.get(f"{base}/ex99-1.htm", body=b"<html>results</html>")

    filing = client.filings("BMO", ["40-F"], since=date(2022, 1, 1))[0]
    folder = client.download(filing)

    assert filing.documents == ["d40f.htm", "ex99-1.htm"]  # primary first, junk dropped
    assert (folder / "ex99-1.htm").read_bytes() == b"<html>results</html>"
    meta = json.loads((folder / "metadata.json").read_text())
    assert meta["form"] == "40-F" and meta["source_url"].endswith("d40f.htm")
    assert meta["document_urls"]["ex99-1.htm"] == f"{base}/ex99-1.htm"

    # Second run does not re-download documents.
    calls = len(responses.calls)
    client.download(filing)
    assert len(responses.calls) == calls + 1  # only the index again


@responses.activate
def test_results_only_keeps_periodic_and_financial_6ks(client):
    subs = {"name": "BMO", "filings": {"recent": {
        "accessionNumber": ["A-40F", "A-6K-XBRL", "A-6K-CITED", "A-6K-NEWS"],
        "filingDate": ["2024-12-04", "2024-08-27", "2024-05-29", "2024-05-01"],
        "reportDate": ["", "", "", ""],
        "form": ["40-F", "6-K", "6-K", "6-K"],
        "primaryDocument": ["a.htm", "b.htm", "c.htm", "d.htm"],
        "primaryDocDescription": ["", "", "", ""],
        "isXBRL": [1, 1, 0, 0],
        "isInlineXBRL": [1, 1, 0, 0],
    }, "files": []}}
    facts = {"facts": {"ifrs-full": {"Assets": {"units": {"CAD": [
        {"end": "2024-04-30", "val": 1, "accn": "A-6K-CITED", "form": "6-K"}]}}}}}
    responses.get("https://www.sec.gov/files/company_tickers.json", json=TICKERS)
    responses.get(f"https://data.sec.gov/submissions/CIK{CIK:010d}.json", json=subs)
    responses.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{CIK:010d}.json", json=facts)

    kept = client.filings("BMO", ["40-F", "6-K"], results_only=True)
    assert [f.accession for f in kept] == ["A-40F", "A-6K-XBRL", "A-6K-CITED"]
    assert len(client.filings("BMO", ["40-F", "6-K"])) == 4
