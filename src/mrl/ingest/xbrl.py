"""Turn the SEC company-facts JSON into a flat table of reported figures.

These figures are the ground truth used later to check numbers the language
model states. Canadian banks report under IFRS (taxonomy ``ifrs-full``), US
banks under US GAAP (``us-gaap``); both are handled the same way.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable
from dataclasses import asdict, dataclass, fields
from pathlib import Path

REPORT_FORMS = {"10-K", "10-Q", "40-F", "20-F", "6-K", "10-K/A", "10-Q/A", "40-F/A", "20-F/A"}
SKIP_TAXONOMIES = {"dei"}  # document/entity info, not financials


@dataclass(frozen=True)
class Fact:
    ticker: str
    taxonomy: str
    concept: str
    label: str
    unit: str
    value: float
    start: str  # empty for point-in-time (balance sheet) facts
    end: str
    fiscal_year: int | None
    fiscal_period: str
    form: str
    filed: str
    accession: str
    frame: str

    @property
    def is_duration(self) -> bool:
        return bool(self.start)


def parse_company_facts(data: dict, ticker: str) -> list[Fact]:
    out: list[Fact] = []
    for taxonomy, concepts in data.get("facts", {}).items():
        if taxonomy in SKIP_TAXONOMIES:
            continue
        for concept, body in concepts.items():
            label = body.get("label") or concept
            for unit, rows in body.get("units", {}).items():
                for r in rows:
                    if r.get("form") not in REPORT_FORMS:
                        continue
                    out.append(
                        Fact(
                            ticker=ticker.upper(), taxonomy=taxonomy, concept=concept,
                            label=label, unit=unit, value=float(r["val"]),
                            start=r.get("start", ""), end=r["end"],
                            fiscal_year=r.get("fy"), fiscal_period=r.get("fp") or "",
                            form=r["form"], filed=r.get("filed", ""),
                            accession=r.get("accn", ""), frame=r.get("frame", ""),
                        )
                    )
    return dedupe(out)


def dedupe(facts: Iterable[Fact]) -> list[Fact]:
    """The same figure is repeated in later filings as a comparative.

    Keep one row per (concept, unit, period), preferring the earliest filing,
    i.e. the figure as originally reported. Restatements show up as a later
    filing with a different value and are kept as separate rows.
    """
    best: dict[tuple, Fact] = {}
    for f in facts:
        key = (f.taxonomy, f.concept, f.unit, f.start, f.end, f.value)
        if key not in best or f.filed < best[key].filed:
            best[key] = f
    return sorted(best.values(), key=lambda f: (f.concept, f.unit, f.end, f.start, f.filed))


def write_csv(facts: list[Fact], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    names = [f.name for f in fields(Fact)]
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=names)
        w.writeheader()
        for f in facts:
            w.writerow(asdict(f))
    return path


def read_csv(path: Path) -> list[Fact]:
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    return [
        Fact(**{**r, "value": float(r["value"]),
                "fiscal_year": int(r["fiscal_year"]) if r["fiscal_year"] else None})
        for r in rows
    ]
