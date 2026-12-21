"""Command line: ``mrl filings``, ``mrl download``, ``mrl facts``."""

from __future__ import annotations

import argparse
import sys
from datetime import date

from mrl.config import get_settings
from mrl.ingest import xbrl
from mrl.ingest.edgar import EdgarClient, EdgarError
from mrl.ingest.universe import CANADIAN_BANKS, lookup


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

    sp = sub.add_parser("facts", help="Save XBRL financial facts to CSV")
    common(sp)
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = get_settings()
    try:
        client = EdgarClient(settings)
        for ticker in args.tickers:
            company = lookup(ticker)
            if args.cmd == "facts":
                facts = xbrl.parse_company_facts(client.company_facts(ticker), ticker)
                path = xbrl.write_csv(facts, settings.facts_dir / f"{ticker.upper()}.csv")
                print(f"{ticker}: {len(facts)} facts -> {path}")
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


if __name__ == "__main__":
    raise SystemExit(main())
