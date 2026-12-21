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
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Iterator

from mrl.parse.html import Block, is_numeric, parse_file

TARGET_WORDS = 300
MAX_WORDS = 450
OVERLAP_WORDS = 40
MAX_TABLE_WORDS = 500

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
        head = f"{self.company} {self.form} ({self.report_date or self.filing_date})"
        return f"{head}\n{self.section}\n\n{self.text}"


def chunk_blocks(blocks: Iterable[Block], meta: dict, document: str) -> list[Chunk]:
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
            report_date=meta.get("report_date", ""), document=document,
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
    if len(render_table(rows).split()) <= MAX_TABLE_WORDS:
        return [render_table(rows)]
    h = header_rows(rows)
    head, body = rows[:h], rows[h:]
    head_words = len(render_table(head).split())
    parts, current, words = [], [], head_words
    for r in body:
        n = len(render_table([r]).split())
        if current and words + n > MAX_TABLE_WORDS:
            parts.append(render_table(head + current))
            current, words = [], head_words
        current.append(r)
        words += n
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
        chunks.extend(chunk_blocks(parse_file(path), meta, name))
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
