"""Command line: ``mrl filings``, ``mrl download``, ``mrl parse``, ``mrl facts``."""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from mrl.config import Settings, get_settings
from mrl.ingest import ixbrl, xbrl
from mrl.ingest.edgar import EdgarClient, EdgarError
from mrl.ingest.universe import CANADIAN_BANKS, lookup
from mrl.parse.chunk import chunk_filing, write_jsonl


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mrl", description="Market Research Lab")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--tickers", nargs="+", default=[c.ticker for c in CANADIAN_BANKS],
                        help="Tickers (default: Canadian Big Five)")

    for name, help_ in (("filings", "List filings"), ("download", "Download filings")):
        sp = sub.add_parser(name, help=help_)
        common(sp)
        sp.add_argument("--forms", nargs="+", help="Form types (default depends on country)")
        sp.add_argument("--since", type=date.fromisoformat, default=date(2022, 1, 1))
        sp.add_argument("--limit", type=int, default=None, help="Max filings per ticker")
        sp.add_argument("--all", action="store_true",
                        help="Keep every 6-K/8-K, not just quarterly results")

    sp = sub.add_parser("parse", help="Chunk downloaded filings and read their inline XBRL")
    common(sp)
    sp.add_argument("--force", action="store_true", help="Redo filings already parsed")

    sp = sub.add_parser("facts", help="Save XBRL financial facts to CSV")
    common(sp)
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = get_settings()
    try:
        if args.cmd == "parse":  # works offline: no SEC client needed
            for ticker in args.tickers:
                parse_ticker(ticker.upper(), settings, args.force)
            return 0
        client = EdgarClient(settings)
        for ticker in args.tickers:
            company = lookup(ticker)
            if args.cmd == "facts":
                save_facts(client, ticker.upper(), settings)
                continue
            forms = args.forms or company.default_forms
            filings = client.filings(ticker, forms, since=args.since, limit=args.limit,
                                     results_only=not args.all)
            print(f"{ticker}: {len(filings)} filings ({', '.join(forms)}) since {args.since}")
            for f in filings:
                line = f"  {f.filing_date}  {f.form:<5} {f.accession}  {f.description}"
                if args.cmd == "download":
                    folder = client.download(f)
                    line += f"  -> {len(f.documents)} docs in {folder}"
                print(line)
    except EdgarError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


def parse_ticker(ticker: str, settings: Settings, force: bool = False) -> None:
    folders = sorted(p.parent for p in (settings.raw_dir / ticker).glob("*/metadata.json"))
    if not folders:
        print(f"{ticker}: no downloaded filings (run `mrl download` first)")
        return
    for folder in folders:
        accession = folder.name
        chunks_path = settings.chunks_dir / ticker / f"{accession}.jsonl"
        facts_path = settings.inline_facts_dir / ticker / f"{accession}.csv"
        meta_time = (folder / "metadata.json").stat().st_mtime
        if not force and all(p.exists() and p.stat().st_mtime >= meta_time
                             for p in (chunks_path, facts_path)):
            print(f"  {accession}: already parsed")
            continue
        chunks = chunk_filing(folder)
        write_jsonl(chunks, chunks_path)
        facts = ixbrl.extract_filing(folder)
        xbrl.write_csv(facts, facts_path)
        print(f"  {accession}: {len(chunks)} chunks, {len(facts)} inline facts")


def save_facts(client: EdgarClient, ticker: str, settings: Settings) -> Path:
    """Company-facts API plus figures read from downloaded filings' inline XBRL."""
    api = xbrl.parse_company_facts(client.company_facts(ticker), ticker)
    inline = [f for p in sorted((settings.inline_facts_dir / ticker).glob("*.csv"))
              for f in xbrl.read_csv(p)]
    merged = xbrl.dedupe(api + inline)
    path = xbrl.write_csv(merged, settings.facts_dir / f"{ticker}.csv")
    latest_api = max((f.end for f in api), default="-")
    latest = max((f.end for f in merged), default="-")
    print(f"{ticker}: {len(merged)} facts ({len(api)} from the SEC API, latest period "
          f"{latest_api}; {len(merged) - len(api)} added from filings, latest {latest}) -> {path}")
    return path


if __name__ == "__main__":
    raise SystemExit(main())
