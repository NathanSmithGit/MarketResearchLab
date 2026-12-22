"""Split parsed filings into retrieval chunks that carry their own citation.

Rules:
- A chunk never crosses a heading, so every chunk belongs to one section and
  carries its full heading path ("MD&A > Financial Highlights > ...").
- Text is packed paragraph by paragraph up to a word budget. A paragraph that
  is too long on its own is split at sentence boundaries. Consecutive text
  chunks overlap by a sentence or two so an answer split across them is not lost.
- Tables are their own chunks. A large table is split by rows and each part
  repeats the table's header rows, so a row of numbers is never cut off from its
  column labels.
- Each chunk gets a stable id from its filing, document and position, so
  re-running the parser produces the same ids.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path

from mrl.parse.html import Block, is_numeric, parse_file

TARGET_WORDS = 300
MAX_WORDS = 450
OVERLAP_WORDS = 40
# The embedding model reads at most 512 tokens and silently ignores the rest, so
# tables (token-heavy: every digit group counts) are sized by estimated tokens.
MAX_TABLE_TOKENS = 400
# US annual/quarterly reports attach charters and employment agreements as exhibits.
US_PERIODIC_FORMS = {"10-K", "10-Q"}
MIN_DOCUMENT_WORDS = 800  # drops certifications and auditor consents

_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z(“\"])")


@dataclass
class Chunk:
    chunk_id: str
    ticker: str
    company: str
    form: str
    accession: str
    filing_date: str
    report_date: str
    fiscal_year: int
    fiscal_period: str  # "Q1".."Q3" or "FY"
    document: str
    url: str
    section: str
    kind: str  # "text" | "table"
    position: int
    text: str

    @property
    def n_words(self) -> int:
        return len(self.text.split())

    def embedding_text(self) -> str:
        """What gets embedded: the section path gives the text its context."""
        when = f"fiscal {self.fiscal_year}" + ("" if self.fiscal_period == "FY" else f" {self.fiscal_period}")
        head = f"{self.company} ({self.ticker}) {when}"
        return f"{head}\n{self.section}\n\n{self.text}"


def chunk_blocks(blocks: Iterable[Block], meta: dict, document: str) -> list[Chunk]:
    year, period = fiscal_period(meta["form"], meta.get("report_date") or meta["filing_date"])
    path: list[tuple[int, str]] = []
    out: list[Chunk] = []
    buffer: list[str] = []

    def section() -> str:
        return " > ".join(t for _, t in path)

    def emit(kind: str, text: str) -> None:
        pos = len(out)
        raw = f"{meta['accession']}|{document}|{pos}"
        out.append(Chunk(
            chunk_id=hashlib.sha1(raw.encode()).hexdigest()[:16],
            ticker=meta["ticker"], company=meta["company"], form=meta["form"],
            accession=meta["accession"], filing_date=meta["filing_date"],
            report_date=meta.get("report_date", ""), fiscal_year=year, fiscal_period=period,
            document=document,
            url=meta.get("document_urls", {}).get(document, meta.get("source_url", "")),
            section=section(), kind=kind, position=pos, text=text,
        ))

    def flush_text() -> None:
        for piece in pack_paragraphs(buffer):
            emit("text", piece)
        buffer.clear()

    for b in blocks:
        if b.kind == "heading":
            flush_text()
            while path and path[-1][0] >= b.level:
                path.pop()
            path.append((b.level, b.text))
        elif b.kind == "text":
            buffer.append(b.text)
        else:
            flush_text()
            for piece in split_table(b.rows):
                emit("table", piece)
    flush_text()
    return out


def fiscal_period(form: str, period_end: str) -> tuple[int, str]:
    """Fiscal year and quarter of a report from its period end date.

    Canadian banks' fiscal year ends October 31; US banks' is the calendar year.
    """
    y, m = int(period_end[:4]), int(period_end[5:7])
    if form.upper() in US_PERIODIC_FORMS:
        return y, "FY" if form.upper() == "10-K" else f"Q{(m - 1) // 3 + 1}"
    if form.upper().startswith("40-F"):
        return y, "FY"
    if int(period_end[8:10] or 0) < 28:  # a filing date, not a period end: use the month before
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    # Last quarter end (Jan, Apr, Jul, Oct) at or before that month.
    while m not in (1, 4, 7, 10):
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return y, {1: "Q1", 4: "Q2", 7: "Q3", 10: "FY"}[m]


def estimate_tokens(text: str) -> int:
    """Close to the embedding model's own count, without needing its tokenizer."""
    return len(re.findall(r"[A-Za-z]{1,8}|\d{1,3}|[^\w\s]", text))


def pack_paragraphs(paragraphs: list[str]) -> list[str]:
    units: list[str] = []
    for p in paragraphs:
        units.extend(_split_long(p) if len(p.split()) > MAX_WORDS else [p])

    chunks: list[str] = []
    current: list[str] = []
    words = 0
    fresh = False  # does `current` hold anything beyond the overlap?
    for u in units:
        n = len(u.split())
        if fresh and words + n > TARGET_WORDS:
            chunks.append(" ".join(current))
            current = _tail(current, OVERLAP_WORDS)
            words = sum(len(c.split()) for c in current)
        current.append(u)
        words += n
        fresh = True
    if fresh:
        chunks.append(" ".join(current))
    return chunks


def _split_long(paragraph: str) -> list[str]:
    """Break an over-long paragraph into sentence groups under the budget."""
    out: list[str] = []
    group: list[str] = []
    words = 0
    for s in _SENTENCE.split(paragraph):
        n = len(s.split())
        if group and words + n > TARGET_WORDS:
            out.append(" ".join(group))
            group, words = [], 0
        if n > MAX_WORDS:  # one enormous "sentence": hard split by words
            w = s.split()
            out.extend(" ".join(w[i:i + TARGET_WORDS]) for i in range(0, len(w), TARGET_WORDS))
            continue
        group.append(s)
        words += n
    if group:
        out.append(" ".join(group))
    return out


def _tail(units: list[str], budget: int) -> list[str]:
    """The last sentences of the previous chunk, up to `budget` words, for overlap."""
    sentences = _SENTENCE.split(" ".join(units))
    tail: list[str] = []
    words = 0
    for s in reversed(sentences):
        n = len(s.split())
        if words + n > budget:
            break
        tail.insert(0, s)
        words += n
    return tail


def render_table(rows: list[list[str]]) -> str:
    return "\n".join("| " + " | ".join(r) + " |" for r in rows)


def header_rows(rows: list[list[str]]) -> int:
    """Rows before the first row that is mostly numbers (at most 3)."""
    for i, r in enumerate(rows[:4]):
        values = r[1:] or r
        if values and sum(is_numeric(c) for c in values) / len(values) >= 0.5:
            return min(max(i, 1), 3)
    return 1


def split_table(rows: list[list[str]]) -> list[str]:
    if estimate_tokens(render_table(rows)) <= MAX_TABLE_TOKENS:
        return [render_table(rows)]
    h = header_rows(rows)
    head, body = rows[:h], rows[h:]
    head_tokens = estimate_tokens(render_table(head))
    if head_tokens > MAX_TABLE_TOKENS // 2:  # unusually long header: keep it once
        head, body, head_tokens = [], rows, 0
    parts, current, tokens = [], [], head_tokens
    subheading: list[str] | None = None
    for r in body:
        n = estimate_tokens(render_table([r]))
        if current and tokens + n > MAX_TABLE_TOKENS:
            parts.append(render_table(head + current))
            current, tokens = [], head_tokens
            # "Adjusted Results" above a block of rows changes what every number in
            # it means, so it has to follow them into the next part.
            if subheading and len(r) > 1:
                current = [subheading]
                tokens += estimate_tokens(render_table(current))
        if len(r) == 1:
            subheading = r
        current.append(r)
        tokens += n
    if current:
        parts.append(render_table(head + current))
    return parts


# -- Filing level -----------------------------------------------------------

def chunk_filing(folder: Path) -> list[Chunk]:
    meta = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
    chunks: list[Chunk] = []
    for name in meta.get("documents", []):
        path = folder / name
        if not path.exists() or path.suffix.lower() not in (".htm", ".html"):
            continue
        if meta["form"].upper() in US_PERIODIC_FORMS and name != meta["primary_document"] \
                and b"<ix:nonfraction" not in path.read_bytes().lower():
            continue  # legal exhibit: no reported figures in it
        blocks = parse_file(path)
        words = sum(len(b.text.split()) + sum(len(c.split()) for r in b.rows for c in r)
                    for b in blocks)
        if words >= MIN_DOCUMENT_WORDS or name == meta["primary_document"]:
            chunks.extend(chunk_blocks(blocks, meta, name))
    return chunks


def write_jsonl(chunks: list[Chunk], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for c in chunks:
            fh.write(json.dumps(asdict(c), ensure_ascii=False) + "\n")
    return path


def read_jsonl(path: Path) -> Iterator[Chunk]:
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            yield Chunk(**json.loads(line))
