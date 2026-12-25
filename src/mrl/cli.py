"""Command line: ``mrl filings``, ``mrl download``, ``mrl parse``, ``mrl facts``,
``mrl index``, ``mrl search``, ``mrl ask``, ``mrl serve``, ``mrl eval``."""

from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ProcessPoolExecutor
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
    sp.add_argument("--workers", type=int, default=4, help="Filings parsed at once (default 4)")

    sp = sub.add_parser("facts", help="Save XBRL financial facts to CSV")
    common(sp)

    sp = sub.add_parser("index", help="Embed parsed filings and store them in Qdrant")
    sp.add_argument("--tickers", nargs="+", help="Tickers (default: every parsed bank)")
    sp.add_argument("--if-empty", action="store_true", help="Do nothing if filings are already indexed")

    sp = sub.add_parser("search", help="Show the passages that best match a question")
    sp.add_argument("question")
    sp.add_argument("-k", type=int, default=5)
    sp.add_argument("--mode", choices=("hybrid", "dense", "lexical"), default="hybrid")

    sp = sub.add_parser("ask", help="Answer a question from the filings, with citations")
    sp.add_argument("question")

    sp = sub.add_parser("serve", help="Run the web service on this computer")
    sp.add_argument("--port", type=int, default=8000)

    sp = sub.add_parser("eval", help="Build the evaluation questions, or score the system on them")
    sp.add_argument("what", choices=("build", "retrieval", "answers"))
    sp.add_argument("--split", choices=("dev", "test"), default="dev")
    sp.add_argument("--limit", type=int, help="Ask only this many questions (evenly spread)")
    sp.add_argument("--out", type=Path, help="Save the scores and every graded answer as JSON")

    sp = sub.add_parser("study", help="Earnings-tone study: score releases, get prices, run the tests")
    sp.add_argument("step", choices=("tone", "prices", "run"))
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):  # Windows consoles default to a legacy encoding
        sys.stdout.reconfigure(encoding="utf-8")
    settings = get_settings()
    try:
        if args.cmd == "parse":  # works offline: no SEC client needed
            for ticker in args.tickers:
                parse_ticker(ticker.upper(), settings, args.force, args.workers)
            return 0
        if args.cmd == "index":
            return build_index(args.tickers, settings, args.if_empty)
        if args.cmd == "search":
            show_search(args.question, args.k, args.mode, settings)
            return 0
        if args.cmd == "ask":
            return ask(args.question, settings)
        if args.cmd == "eval":
            from mrl.evaluate import run

            return run.main(args.what, args.split, args.limit, args.out, settings)
        if args.cmd == "study":
            from mrl.study import prices, run

            try:
                return run.main(args.step, settings)
            except prices.PriceError as e:
                print(f"error: {e}", file=sys.stderr)
                return 1
        if args.cmd == "serve":
            import uvicorn

            uvicorn.run("mrl.api.app:app", host="127.0.0.1", port=args.port)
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


def parse_ticker(ticker: str, settings: Settings, force: bool = False, workers: int = 4) -> None:
    folders = sorted(p.parent for p in (settings.raw_dir / ticker).glob("*/metadata.json"))
    if not folders:
        print(f"{ticker}: no downloaded filings (run `mrl download` first)")
        return
    jobs = []
    for folder in folders:
        outputs = (settings.chunks_dir / ticker / f"{folder.name}.jsonl",
                   settings.inline_facts_dir / ticker / f"{folder.name}.csv")
        meta_time = (folder / "metadata.json").stat().st_mtime
        if force or not all(p.exists() and p.stat().st_mtime >= meta_time for p in outputs):
            jobs.append((folder, *outputs))
    print(f"{ticker}: {len(jobs)} filings to parse, {len(folders) - len(jobs)} already parsed")
    if len(jobs) <= 1 or workers <= 1:
        results = map(_parse_filing, jobs)
        for line in results:
            print(line)
        return
    with ProcessPoolExecutor(max_workers=min(workers, len(jobs))) as pool:
        for line in pool.map(_parse_filing, jobs):
            print(line, flush=True)


def _parse_filing(job: tuple[Path, Path, Path]) -> str:
    folder, chunks_path, facts_path = job
    chunks = chunk_filing(folder)
    facts = ixbrl.extract_filing(folder)
    write_jsonl(chunks, chunks_path)
    xbrl.write_csv(facts, facts_path)
    warning = "" if chunks else "  WARNING: no text found in this filing"
    return f"  {folder.name}: {len(chunks)} chunks, {len(facts)} inline facts{warning}"


def build_index(tickers: list[str] | None, settings: Settings, if_empty: bool = False) -> int:
    from mrl.search import store  # imported here: loading the models is slow
    from mrl.search.embed import Embedder

    tickers = [t.upper() for t in tickers] if tickers else \
        sorted(p.name for p in settings.chunks_dir.glob("*") if p.is_dir())
    if not tickers:
        print(f"error: no parsed filings in {settings.chunks_dir}. Run `mrl download` and `mrl parse` first.",
              file=sys.stderr)
        return 1
    client = store.connect(settings)
    store.create_collection(client)
    if if_empty and (count := client.count(store.COLLECTION).count):
        print(f"Already indexed: {count} chunks.")
        client.close()
        return 0
    embedder = Embedder(settings.vectors_dir)
    for ticker in tickers:
        start, total = time.perf_counter(), 0
        for path in sorted((settings.chunks_dir / ticker).glob("*.jsonl")):
            total += store.index_filing(client, embedder, path)
        print(f"{ticker}: {total} chunks indexed in {time.perf_counter() - start:.0f}s", flush=True)
    client.close()
    return 0


def show_search(question: str, k: int, mode: str, settings: Settings) -> None:
    from mrl.search import store
    from mrl.search.embed import Embedder
    from mrl.search.retrieve import Retriever

    client = store.connect(settings)
    for i, hit in enumerate(Retriever(client, Embedder()).search(question, k, mode), 1):
        c = hit.chunk
        print(f"[{i}] {c.company} FY{c.fiscal_year} {c.fiscal_period} | {c.section}\n    {c.url}")
        print("    " + c.text[:300].replace("\n", "\n    ") + "\n")
    client.close()


def ask(question: str, settings: Settings) -> int:
    from mrl.answer.assistant import Assistant
    from mrl.answer.facts import FactIndex
    from mrl.answer.llm import LLMError, make_llm
    from mrl.search import store
    from mrl.search.embed import Embedder
    from mrl.search.retrieve import Retriever

    client = store.connect(settings)
    try:
        answer = Assistant(Retriever(client, Embedder()), make_llm(settings),
                           FactIndex(settings.facts_dir)).ask(question)
    except LLMError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    finally:
        client.close()
    print(answer.text + "\n")
    for w in answer.warnings:
        print(f"WARNING: {w}")
    for c in answer.checks:
        reported = f"; matches reported {c.reported_as}" if c.reported_as else ""
        print(f"  {c.text}: {'in' if c.in_cited_passage else 'NOT in'} the cited passage{reported}")
    for s in answer.sources:
        if s.cited:
            print(f"  [{s.number}] {s.company} FY{s.fiscal_year} {s.fiscal_period} | {s.section}\n      {s.url}")
    return 0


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
