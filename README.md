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
| Parse and chunk filings into sections | ⏳ next |
| Embeddings + Qdrant vector store | planned |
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

# Save reported financial figures to data/processed/facts/<TICKER>.csv
.venv\Scripts\mrl facts --tickers BMO RY TD BNS CM
```

Downloaded data goes under `data/`, which is not committed.

## Tests

```powershell
.venv\Scripts\python -m pytest
```

Tests mock the SEC, so they run offline.
