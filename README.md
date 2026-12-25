# Market Research Lab

An AI-powered financial research assistant for bank filings. It answers questions about
the Canadian Big Five banks (BMO, RBC, TD, Scotiabank, CIBC), with US banks as a
comparison group. Every answer cites the filing it came from, and every number it states
is checked against the figures the bank reported in XBRL.

![Asking for BMO's net income: the answer, its figure check and the cited table](docs/images/ask.jpg)

The web interface has three pages:

- **Ask:** type a question or build one from menus. Each answer shows its figure checks and
  the cited passages, with the figures highlighted and a link to the filing.
- **Compare banks:** charts and tables of eight yearly figures since 2017, taken straight from
  the banks' XBRL data with restatements marked.
- **Tone study:** the results of the [quant study](docs/earnings-tone-results.md).

![Net income of the five Canadian banks since 2017](docs/images/compare.jpg)

## Roadmap

| Stage | Status |
|---|---|
| Ingest SEC EDGAR filings (40-F, 6-K, 10-K, 10-Q) with source metadata | ✅ done |
| Ingest XBRL financial facts (IFRS and US GAAP) as ground truth | ✅ done |
| Parse filings into sections and chunk them, keeping tables whole | ✅ done |
| Read figures from filings' inline XBRL (fills the SEC API's lag) | ✅ done |
| Embeddings + Qdrant vector store | ✅ done |
| Retrieval-augmented answers with citations (Ollama, swappable provider) | ✅ done |
| Evaluation: retrieval, answer accuracy, figures checked against XBRL | ✅ done |
| FastAPI service, Docker Compose, GitHub Actions CI | ✅ done |
| Web interface: ask, compare banks, study results | ✅ done |
| Quant study: earnings-release tone vs later returns ([results](docs/earnings-tone-results.md)) | ✅ done |

## Results

Scored on 128 held-out questions about nine banks: 113 on yearly figures (generated from
the banks' XBRL data), 8 on topics and 7 that the filings can't answer. The search settings
and the prompt were tuned on a separate set of 76. The model is Qwen3 4B, running locally
on a 6 GB GPU at about 3 seconds per question.

**Retrieval**: how often a passage holding the answer is among the top results
(121 answerable questions).

| Search | Top 1 | Top 3 | Top 5 | Top 8 | MRR |
|---|---|---|---|---|---|
| Meaning only, all filings | 30.6% | 47.1% | 63.6% | 69.4% | 0.417 |
| Meaning only, scoped to the bank and period | 38.8% | 63.6% | 75.2% | 79.3% | 0.528 |
| Keywords only, scoped | 37.2% | 66.1% | 76.0% | 86.8% | 0.528 |
| **Combined (default)** | **66.1%** | **86.8%** | **95.0%** | **97.5%** | **0.774** |

**Answers**

| Measure | Result |
|---|---|
| Yearly figures: correct / wrong / declined | 86.7% / 11.5% / 1.8% |
| Topic answers citing a passage on the topic | 7 of 8 |
| Unanswerable questions declined | 7 of 7 |
| Stated figures missing from the passage they cite | 0.7% (1 of 145) |
| Wrong yearly figures that carried a warning | 13 of 13 |
| Correct yearly figures that carried a warning | 0 of 98 |

What these numbers do and don't show:

- Invented figures are rare. The usual mistake is a real figure from the right filing that
  answers a different question, such as one segment's revenue.
- Seven of the 13 wrong figures are definition mix-ups. Five (Citigroup and Wells Fargo) are
  the bank's own total including minority interests, where the scoring expects the total
  without them. Two (TD) are net income available to common shareholders. They are still
  counted as wrong.
- The warnings look strong partly because they use the same XBRL data as the scoring. They
  catch wrong whole-bank yearly metrics. For segment, quarterly or adjusted figures, only
  the check against the cited passage applies.
- The topic and unanswerable sets are small, and "on the topic" doesn't mean every
  sentence was verified.

Every graded answer is in [eval/results](eval/results).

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

Answers come from a language model running locally in [Ollama](https://ollama.com):

```powershell
ollama pull qwen3:4b-instruct
```

To use an OpenAI-compatible API instead, set `MRL_LLM_PROVIDER`, `MRL_LLM_URL`,
`MRL_LLM_MODEL` and `MRL_LLM_API_KEY` (see `.env.example`).

Optional, on Windows with a GPU: embedding is several times faster through DirectML.

```powershell
.venv\Scripts\python -m pip uninstall -y onnxruntime
.venv\Scripts\python -m pip install onnxruntime-directml
```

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

# Embed the parsed filings and store them in Qdrant
.venv\Scripts\mrl index

# Show matching passages, or get a cited answer
.venv\Scripts\mrl search "How does BMO manage cyber risk?"
.venv\Scripts\mrl ask "What was BMO's net income in fiscal 2025?"

# Web interface at http://localhost:8000, API docs at http://localhost:8000/docs
.venv\Scripts\mrl serve

# Score the system on the held-out questions
.venv\Scripts\mrl eval retrieval --split test
.venv\Scripts\mrl eval answers --split test
```

The built-in Qdrant database allows one `mrl` process at a time, so stop
`mrl serve` before running `mrl ask`, or run a Qdrant server and set `QDRANT_URL`.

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
their header rows and current sub-heading repeated.

The SEC's company-facts API lags new filings by months. `mrl parse` reads the
same figures straight from each filing's inline XBRL. On BMO's fiscal 2026
annual report, 194 of the 197 figures available from both sources matched
exactly. Of the other 3, two are prior-year figures BMO restated and one is a
line item the SEC data holds under two different values; all versions are kept.

## How answers work

1. **Scope.** The question is read for banks and periods ("BMO", "Q3 2026"), and only
   those filings are searched.
2. **Retrieve.** Passages are ranked by meaning (`bge-small-en-v1.5` vectors in Qdrant),
   by topic words (BM25 computed within those filings) and by exact phrases, with a
   preference for consolidated statements over single-segment tables. Reciprocal rank
   fusion combines the rankings.
3. **Answer.** The model sees only the top passages and must cite one for every
   statement, or say it can't answer.
4. **Check.** Each figure in the answer is looked up in the passage it cites and in the
   bank's XBRL figures. The answer carries a warning if a figure isn't in its passage, a
   unit is missing, or a plain question about a whole-bank yearly metric (such as net
   income or total assets) got a figure that differs from the one the bank reported.

## Earnings-tone study

Do a bank's shares keep outperforming after a release that sounds more positive than
usual? **No sign of it.** One standard deviation of extra positivity goes with a -0.04% abnormal
return over the next month (95% interval -0.38% to +0.30%, 570 releases). The study
could reliably detect effects of about 0.5%, so smaller ones remain possible.
[Full results](docs/earnings-tone-results.md).

![Estimates for the main test, secondary windows and checks](study/estimates.png)

The [design](docs/earnings-tone-study.md) was committed before any price data was
collected, and so were the tone scores of 611 releases since 2010
([study/tone.csv](study/tone.csv)).

```powershell
.venv\Scripts\python -m pip install -e ".[study]"
.venv\Scripts\mrl study tone     # find and score the releases
.venv\Scripts\mrl study prices   # needs a free Tiingo key in .env
.venv\Scripts\mrl study run
```

`study tone` needs the [Loughran-McDonald dictionary](https://sraf.nd.edu/loughranmcdonald-master-dictionary/)
saved as `data/raw/lexicon/lm.csv`. The FinBERT check also needs `model.onnx` and
`tokenizer.json` from [Xenova/finbert](https://huggingface.co/Xenova/finbert) in
`data/raw/finbert/`. Both allow non-commercial use only and aren't included here, nor are prices.

## Docker

The quickest way to try it. This needs only [Docker](https://www.docker.com/products/docker-desktop/),
not Python or an SEC contact name:

```powershell
$env:MRL_DATA = "./sample"
docker compose up -d --build
```

Then open http://localhost:8000. The first start takes a while: it downloads Ollama and a
2.5 GB language model. Later starts reuse both.

The [sample](sample) holds 45 passages from four BMO, TD and JPMorgan annual reports, enough
for questions such as "What was BMO's net income in fiscal 2025?", plus the yearly figures of
all nine banks for the comparison charts. To use your own filings, run `mrl download`,
`parse` and `facts` first and leave `MRL_DATA` unset.

```powershell
docker compose run --rm index mrl index   # after adding filings, then:
docker compose restart api
docker compose down                       # stop (add -v to delete the index and model too)
```

Without a GPU, answers can take a minute or more. For an NVIDIA GPU, uncomment the line in
`docker-compose.yml`. The service has no login and listens only on this computer.

## Tests

```powershell
.venv\Scripts\python -m pytest
```

Tests replace the SEC, the embedding model and the language model with stand-ins, so they
run offline. CI runs them with `ruff`,
then starts the full Docker setup on the sample and checks a real answer from the model.
