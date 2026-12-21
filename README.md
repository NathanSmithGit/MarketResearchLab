# Market Research Lab

An AI-powered financial research assistant for bank filings. It answers questions about
the Canadian Big Five banks (BMO, RBC, TD, Scotiabank, CIBC), with US banks as a
comparison group. Every answer cites the filing it came from, and every number it states
is checked against the figures the bank reported in XBRL.

## Roadmap

| Stage | Status |
|---|---|
| Ingest SEC EDGAR filings (40-F, 6-K, 10-K, 10-Q) with source metadata | ✅ done |
| Ingest XBRL financial facts (IFRS and US GAAP) as ground truth | ✅ done |
| Parse filings into sections and chunk them, keeping tables whole | ✅ done |
| Read figures from filings' inline XBRL (fills the SEC API's lag) | ✅ done |
| Embeddings + Qdrant vector store | ⏳ next |
| Retrieval-augmented answers with citations (Ollama, swappable provider) | planned |
| Evaluation: retrieval recall/MRR, numeric hallucination rate vs XBRL | planned |
| Quant study: earnings-report tone vs post-earnings returns (event study) | planned |
| FastAPI service, Docker Compose, GitHub Actions CI | planned |

## Setup

Requires Python 3.11+.

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
copy .env.example .env   # then put your name and email in SEC_USER_AGENT
```

The SEC requires automated requests to include a contact name and email, and refuses
requests without them (HTTP 403). The client also keeps under the SEC's limit of
10 requests per second.

## Usage

```powershell
# List results filings for the Big Five since 2022
# (annual reports plus the quarterly-results 6-Ks; add --all for every 6-K)
.venv\Scripts\mrl filings

# Download BMO's last 2 annual reports (documents + metadata.json for citations)
.venv\Scripts\mrl download --tickers BMO --forms 40-F --limit 2

# Parse downloaded filings (offline): section-aware chunks with citations go to
# data/processed/chunks/<TICKER>/<accession>.jsonl, and figures tagged in the
# filings go to data/processed/facts/inline/<TICKER>/<accession>.csv
.venv\Scripts\mrl parse --tickers BMO

# Save reported financial figures to data/processed/facts/<TICKER>.csv
# (the SEC's company-facts API plus the figures read by `mrl parse`)
.venv\Scripts\mrl facts --tickers BMO RY TD BNS CM
```

Downloaded data goes under `data/`, which is not committed.

## How parsing works

Filings rarely mark headings in their HTML; headings are just bigger or bolder
text. The parser works out each piece of text's font size and weight, finds the
body text size, and treats larger or bold short lines as headings, with larger
sizes as higher levels. It also drops hidden XBRL headers, running page headers
and page numbers, rejoins paragraphs and headings split across page breaks, and
merges the `$`, `(` and `%` cells of financial tables back onto their numbers.

Chunks never cross a heading, so each one carries its section path
(e.g. `Management's Discussion and Analysis > Financial Highlights`) and the URL
of the exact document it came from. Text is packed to about 300 words with a
short overlap; tables are separate chunks, and large ones are split by rows with
their header rows repeated.

The SEC's company-facts API lags new filings by months. `mrl parse` reads the
same figures straight from each filing's inline XBRL. On BMO's fiscal 2026
annual report, 194 of the 197 figures available from both sources matched
exactly. Of the other 3, two are prior-year figures BMO restated and one is a
line item the SEC data holds under two different values; all versions are kept.

## Tests

```powershell
.venv\Scripts\python -m pytest
```

Tests mock the SEC, so they run offline.
