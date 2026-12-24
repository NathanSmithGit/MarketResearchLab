"""Find each bank's quarterly earnings release among its SEC filings.

Two steps, so the selection rules can be refined without asking the SEC again:
`fetch` saves every exhibit that could be a release, and `select` picks one per quarter.
"""

from __future__ import annotations

import json
import re
import warnings
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

from mrl.ingest.edgar import SUBMISSIONS_URL, EdgarClient, Filing
from mrl.ingest.universe import lookup
from mrl.study.tone import prose

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
NEW_YORK = ZoneInfo("America/New_York")
# Canadian documents over 3 MB are full shareholder reports; the release is filed separately.
MIN_BYTES, MAX_BYTES = 12_000, {"CA": 3_000_000, "US": 12_000_000}
# Exhibits that are never a release: certificates, legal opinions, ratios, agreements.
_NOT_RELEASE = re.compile(r"ex-?_?(1|2|3|4|5|8|10|12|23|31|32)[-_.\d]*\.htm|cert", re.IGNORECASE)

MIN_WORDS = 700

# (month, day) ranges in which Canadian banks report, wide enough for every year since 2010.
CANADIAN_SEASONS = (((2, 15), (3, 15)), ((5, 15), (6, 15)), ((8, 15), (9, 15)), ((11, 20), (12, 15)))
# US banks report in these months. Citigroup filed two releases without item 2.02.
US_SEASONS = tuple(((m, 8), (m, 25)) for m in (1, 4, 7, 10))


@dataclass
class Candidate:
    ticker: str
    accession: str
    filing_date: str
    accepted: str  # New York time
    document: str
    url: str
    path: str


@dataclass
class Release:
    ticker: str
    date: str  # filing date
    accepted: str
    quarter: str  # calendar quarter of the announcement, e.g. "2016Q3"
    headline: str
    full_report: bool  # only the report to shareholders was filed, not a separate release
    document: str
    url: str
    path: str


def _in_season(filed: str, seasons: tuple = CANADIAN_SEASONS) -> bool:
    d = date.fromisoformat(filed)
    return any(a <= (d.month, d.day) <= b for a, b in seasons)


def fetch(client: EdgarClient, ticker: str, since: date, root: Path,
          large: Iterable[str] = ()) -> list[Candidate]:
    """Save every exhibit that could be a release. `large` names quarters in which nothing
    was found under the usual size limit, so bigger documents are fetched too."""
    large = set(large)
    cik, _ = client.cik_for(ticker)
    canadian = lookup(ticker).country == "CA"
    data = client._json(SUBMISSIONS_URL.format(cik=cik))
    folder = root / ticker
    folder.mkdir(parents=True, exist_ok=True)
    out: list[Candidate] = []
    for rec in client._iter_submission_records(data, since):
        filed = rec["filingDate"]
        wanted = (rec["form"] == "6-K" and _in_season(filed)) if canadian else (
            rec["form"] == "8-K" and ("2.02" in rec.get("items", "") or _in_season(filed, US_SEASONS)))
        if not wanted or filed < since.isoformat():
            continue
        accepted = datetime.fromisoformat(rec["acceptanceDateTime"])
        filing = Filing(cik, ticker, "", rec["form"], rec["accessionNumber"], filed, "",
                        rec["primaryDocument"])
        listing = folder / f"{filing.accession}.json"
        if listing.exists():
            items = json.loads(listing.read_text(encoding="utf-8"))
        else:
            index = client._json(
                f"https://www.sec.gov/Archives/edgar/data/{cik}/{filing.accession_nodash}/index.json")
            items = [[i["name"], int(i.get("size") or 0)] for i in index["directory"]["item"]]
            listing.write_text(json.dumps(items), encoding="utf-8")
        limit = 2 * MAX_BYTES["CA"] if canadian and quarter_of(filed) in large else \
            MAX_BYTES["CA" if canadian else "US"]
        for name, size in items:
            if not name.lower().endswith((".htm", ".html", ".txt")) or name == filing.primary_document \
                    or "-index" in name or name.startswith(filing.accession) or re.match(r"R\d+\.htm", name) \
                    or _NOT_RELEASE.search(name) or not MIN_BYTES <= size <= limit:
                continue
            path = folder / f"{filing.accession}_{name}"
            if not path.exists():
                path.write_bytes(client._get(filing.url(name)).content)
            out.append(Candidate(ticker, filing.accession, filed,
                                 accepted.astimezone(NEW_YORK).isoformat(), name, filing.url(name),
                                 path.relative_to(root).as_posix()))
    (folder / "candidates.json").write_text(json.dumps([asdict(c) for c in out], indent=1), encoding="utf-8")
    return out


_QUARTER = r"(first|second|third|fourth|1st|2nd|3rd|4th|[1-4]q|q[1-4])"
# Matched with all spaces removed: small capitals split words ("A NNOUNCES T HIRD Q UARTER").
_HEADLINE = re.compile(
    rf"(reports?|announces?|delivers?|releases?|posts?|earns|achieves?).{{0,80}}{_QUARTER}"
    rf"|{_QUARTER}-?(quarter)?.{{0,40}}(results|earnings|netincome|netloss|profit)"
    rf"|(fiscal|full-?year|year-?end|annual)(20\d\d)?.{{0,30}}(results|earnings|netincome|netloss)", re.IGNORECASE)
_REPORT = re.compile(r"reporttoshareholders|shareholders?['’]?report", re.IGNORECASE)
_OTHER = re.compile(
    r"declares?.{0,30}dividend|consolidatedcapitalization|supplement|earningscoverage|certificat"
    r"|investorpresentation|presentationslides|conferencecall(on|to)|redemption|webcast", re.IGNORECASE)


def opening(html: bytes, chars: int = 1500) -> str:
    text = BeautifulSoup(html, "lxml").get_text(" ")
    text = re.sub(r"\s+", " ", text)
    # EDGAR's own header: "EX-99.1 2 d233419dex991.htm EX-99.1"
    text = re.sub(r"^.{0,200}?Exhibit\s+99\S*", "", text, count=1, flags=re.IGNORECASE) if "xhibit 99" in text[:260] else text
    return text[:chars].strip()


_EXHIBIT = re.compile(r"\bEX-(\d+)(?:\.0*(\d+))?", re.IGNORECASE)
_US_HEADLINE = re.compile(
    r"reports?.{0,80}(netincome|netloss|results|earnings|revenues)"
    r"|(quarter|[1-4]q-?\d\d|q[1-4]-?\d\d).{0,60}(results|earnings|netincome|netloss|highlights)", re.IGNORECASE)


def exhibit(html: bytes) -> tuple[int, int] | None:
    """The exhibit number in EDGAR's document header: EX-99.1 is (99, 1)."""
    m = _EXHIBIT.search(html[:600].decode("latin-1"))
    return (int(m[1]), int(m[2] or 1)) if m else None


def classify(html: bytes, canadian: bool = True) -> tuple[str, str]:
    """("release" | "report" | "", headline).

    A US bank's exhibit 99.1 is its release, with slides and data tables in later
    exhibits. Canadian banks vary, so the headline alone decides.
    """
    number = exhibit(html)
    if number and not canadian and number != (99, 1):
        return "", ""
    head = opening(html)
    squeezed = re.sub(r"\s+", "", head)
    m = (_HEADLINE if canadian else _US_HEADLINE).search(squeezed[:900])
    if not m:
        return "", ""
    other = _OTHER.search(squeezed[:200])
    if other and other.start() < m.start() + 40:
        return "", ""
    title = squeezed[:220]
    is_report = _REPORT.search(title) and not re.search(r"(earnings|news|press)release", title, re.IGNORECASE)
    return ("report" if is_report else "release"), head[:200]


def quarter_of(filed: str) -> str:
    d = date.fromisoformat(filed)
    return f"{d.year}Q{(d.month - 1) // 3 + 1}"


def select(candidates: Iterable[Candidate], root: Path) -> list[Release]:
    """One release per quarter: a separate release over a shareholder report, then the
    earliest filing date, then the smallest document (the release without attachments)."""
    found: dict[str, list[tuple[tuple, Release]]] = {}
    for c in candidates:
        if lookup(c.ticker).country == "US" and not _in_season(c.filing_date, US_SEASONS):
            continue  # a restatement or guidance update, not the quarter's results
        raw = (root / c.path).read_bytes()
        canadian = lookup(c.ticker).country == "CA"
        kind, headline = classify(raw, canadian)
        if not kind:
            continue
        q = quarter_of(c.filing_date)
        # JPMorgan files its slides later the same day, also as exhibit 99.1.
        when = c.filing_date if canadian else c.accepted
        key = (kind == "report", when, len(raw))
        found.setdefault(q, []).append((key, Release(
            c.ticker, c.filing_date, c.accepted, q, headline, kind == "report", c.document, c.url, c.path)))
    out = []
    for _, options in sorted(found.items()):
        for _, release in sorted(options, key=lambda o: o[0]):
            # Pre-announcements and ratio tables can mention quarterly results too, but
            # only the real release has this much text.
            if len(prose((root / release.path).read_bytes()).split()) >= MIN_WORDS:
                out.append(release)
                break
    return out
