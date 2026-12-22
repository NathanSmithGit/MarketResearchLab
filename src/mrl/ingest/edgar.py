"""A small, polite client for SEC EDGAR.

Covers what the lab needs: ticker -> CIK lookup, listing a company's filings,
downloading the readable documents in a filing, and the XBRL company-facts API.
Every downloaded filing gets a ``metadata.json`` so later stages can cite the
exact filing, date and URL an answer came from.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from mrl.config import Settings, get_settings

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
SUBMISSIONS_PAGE_URL = "https://data.sec.gov/submissions/{name}"
FILING_INDEX_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/index.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{name}"
COMPANY_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"

# Annual and quarterly report forms always carry financial statements. Current
# reports (6-K for foreign issuers, 8-K for US ones) mostly do not: only the
# quarterly results among them are kept when filtering to results.
PERIODIC_FORMS = {"10-K", "10-Q", "40-F", "20-F"}

READABLE_EXTENSIONS = (".htm", ".html", ".txt", ".pdf")
# XBRL viewer pages, index pages and the full-submission bundle are not documents.
SKIP_NAME = re.compile(r"(^R\d+\.htm$)|(-index(-headers)?\.html?$)|(^FilingSummary)", re.IGNORECASE)


class EdgarError(RuntimeError):
    pass


@dataclass
class Filing:
    cik: int
    ticker: str
    company: str
    form: str
    accession: str
    filing_date: str
    report_date: str
    primary_document: str
    description: str = ""
    is_xbrl: bool = False
    documents: list[str] = field(default_factory=list)

    @property
    def accession_nodash(self) -> str:
        return self.accession.replace("-", "")

    def url(self, name: str | None = None) -> str:
        return ARCHIVE_URL.format(
            cik=self.cik, acc=self.accession_nodash, name=name or self.primary_document
        )


class EdgarClient:
    def __init__(self, settings: Settings | None = None, session: requests.Session | None = None):
        self.settings = settings or get_settings()
        if not self.settings.sec_user_agent.strip():
            raise EdgarError(
                "SEC_USER_AGENT is not set. The SEC rejects requests without a contact "
                "(\"Name email\"). Copy .env.example to .env and fill it in."
            )
        self.session = session or requests.Session()
        self.session.headers.update(
            {"User-Agent": self.settings.sec_user_agent, "Accept-Encoding": "gzip, deflate"}
        )
        retry = Retry(
            total=5, backoff_factor=1.0, status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=("GET",),
        )
        self.session.mount("https://", HTTPAdapter(max_retries=retry))
        self._last_request = 0.0
        self._tickers: dict[str, dict] | None = None

    # -- HTTP -------------------------------------------------------------

    def _get(self, url: str) -> requests.Response:
        wait = self.settings.sec_min_interval_s - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()
        resp = self.session.get(url, timeout=60)
        if resp.status_code == 403:
            raise EdgarError(f"SEC refused {url} (403). Check SEC_USER_AGENT.")
        resp.raise_for_status()
        return resp

    def _json(self, url: str) -> dict:
        return self._get(url).json()

    # -- Lookups ----------------------------------------------------------

    def cik_for(self, ticker: str) -> tuple[int, str]:
        """Return (CIK, company title) for a ticker."""
        if self._tickers is None:
            data = self._json(TICKERS_URL)
            self._tickers = {row["ticker"].upper(): row for row in data.values()}
        row = self._tickers.get(ticker.upper())
        if row is None:
            raise EdgarError(f"Ticker {ticker!r} not found in SEC company list.")
        return int(row["cik_str"]), row["title"]

    def filings(
        self,
        ticker: str,
        forms: Iterable[str],
        since: date | None = None,
        limit: int | None = None,
        results_only: bool = False,
    ) -> list[Filing]:
        """List filings of the given forms, newest first.

        With ``results_only``, current reports (6-K, 8-K) are kept only if they
        carry financial statements: EDGAR flags them as XBRL, or the company-facts
        API cites them. Either signal alone misses some quarters.
        """
        cik, title = self.cik_for(ticker)
        wanted = {f.upper() for f in forms}
        data = self._json(SUBMISSIONS_URL.format(cik=cik))
        out: list[Filing] = []
        for rec in self._iter_submission_records(data, since):
            if rec["form"].upper() not in wanted:
                continue
            if since and rec["filingDate"] < since.isoformat():
                continue
            out.append(
                Filing(
                    cik=cik, ticker=ticker.upper(), company=data.get("name", title),
                    form=rec["form"], accession=rec["accessionNumber"],
                    filing_date=rec["filingDate"], report_date=rec.get("reportDate", ""),
                    primary_document=rec.get("primaryDocument", ""),
                    description=rec.get("primaryDocDescription", ""),
                    is_xbrl=bool(rec.get("isXBRL") or rec.get("isInlineXBRL")),
                )
            )
        if results_only:
            out = self._keep_results(ticker, out)
        out.sort(key=lambda f: f.filing_date, reverse=True)
        return out[:limit] if limit else out

    def _keep_results(self, ticker: str, filings: list[Filing]) -> list[Filing]:
        cited: set[str] = set()
        if any(f.form.upper() not in PERIODIC_FORMS and not f.is_xbrl for f in filings):
            cited = _cited_accessions(self.company_facts(ticker))
        return [
            f for f in filings
            if f.form.upper() in PERIODIC_FORMS or f.is_xbrl or f.accession in cited
        ]

    def _iter_submission_records(self, data: dict, since: date | None) -> Iterator[dict]:
        yield from _columns_to_rows(data["filings"]["recent"])
        # Older filings live in extra pages; skip pages that end before `since`.
        for page in data["filings"].get("files", []):
            if since and page.get("filingTo", "9999") < since.isoformat():
                continue
            yield from _columns_to_rows(self._json(SUBMISSIONS_PAGE_URL.format(name=page["name"])))

    def filing_documents(self, filing: Filing) -> list[str]:
        """Names of readable documents in a filing (primary doc first)."""
        idx = self._json(FILING_INDEX_URL.format(cik=filing.cik, acc=filing.accession_nodash))
        names = []
        for item in idx["directory"]["item"]:
            name = item["name"]
            size = int(item.get("size") or 0)
            if not name.lower().endswith(READABLE_EXTENSIONS) or SKIP_NAME.search(name):
                continue
            if name == f"{filing.accession}.txt" or size > self.settings.max_document_bytes:
                continue
            names.append(name)
        names.sort(key=lambda n: (n != filing.primary_document, n))
        return names

    def company_facts(self, ticker: str) -> dict:
        cik, _ = self.cik_for(ticker)
        return self._json(COMPANY_FACTS_URL.format(cik=cik))

    # -- Download ---------------------------------------------------------

    def download(self, filing: Filing, root: Path | None = None) -> Path:
        """Save a filing's readable documents plus metadata.json. Skips files already saved."""
        folder = (root or self.settings.raw_dir) / filing.ticker / filing.accession
        folder.mkdir(parents=True, exist_ok=True)
        filing.documents = self.filing_documents(filing)
        for name in filing.documents:
            target = folder / name
            if target.exists() and target.stat().st_size > 0:
                continue
            target.write_bytes(self._get(filing.url(name)).content)
        meta = asdict(filing) | {"source_url": filing.url(), "document_urls": {
            n: filing.url(n) for n in filing.documents}}
        (folder / "metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return folder


def _cited_accessions(facts: dict) -> set[str]:
    return {
        row["accn"]
        for concepts in facts.get("facts", {}).values()
        for body in concepts.values()
        for rows in body.get("units", {}).values()
        for row in rows
        if "accn" in row
    }


def _columns_to_rows(cols: dict) -> Iterator[dict]:
    """EDGAR returns filings as parallel arrays; turn them into dicts."""
    keys = list(cols.keys())
    for values in zip(*(cols[k] for k in keys)):
        yield dict(zip(keys, values))
