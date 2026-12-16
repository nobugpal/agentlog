"""Command-line interface for agentlog."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from . import __version__
from . import db as dbmod
from .pricing import load_pricing
from .search import MAX_LIMIT, search_messages
from .stats import compute_stats
from .web import run_web

DEFAULT_DB = str(Path.home() / ".agentlog" / "index.db")


def _configure_stdio() -> None:
    """Never crash on console encodings that cannot represent session text (Windows)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass


def _print_json(payload) -> None:
    """Emit JSON as UTF-8 bytes so console code pages (e.g. cp1252) never replace text."""
    text = json.dumps(payload, ensure_ascii=False, allow_nan=False) + "\n"
    buf = getattr(sys.stdout, "buffer", None)
    if buf is None:
        sys.stdout.write(text)
        sys.stdout.flush()
        return
    try:
        sys.stdout.flush()
    except (AttributeError, ValueError):
        pass
    buf.write(text.encode("utf-8"))
    buf.flush()


def _limit_type(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"must be an integer (got {value!r})") from exc
    if not 0 <= number <= MAX_LIMIT:
        raise argparse.ArgumentTypeError(f"must be between 0 and {MAX_LIMIT} (got {number})")
    return number


def _default_sources() -> list[str]:
    home = Path.home()
    candidates = [
        home / ".claude" / "projects",
        home / ".codex" / "sessions",
        home / ".gemini" / "tmp",
    ]
    sources = [str(p) for p in candidates if p.exists()]
    aider = home / ".aider.chat.history.md"
    if aider.exists():
        sources.append(str(aider))
    return sources


def _print_index_human(result: dict, db_path: str) -> None:
    print(
        f"Indexed {result['sessions']} sessions, {result['messages']} messages "
        f"({result['warnings']} warnings) -> {db_path}"
    )


def _print_search_human(result: dict) -> None:
    hits = result.get("hits", [])
    if not hits:
        print(f"No matches for {result.get('query', '')!r}.")
        return
    for hit in hits:
        print(f"[{hit['tool']}] {hit['timestamp']} ({hit['role']}) {hit['project']}")
        print(f"  {hit['snippet']}")
        for block in hit.get("code_blocks", []):
            print("  ```")
            for line in block.splitlines():
                print(f"  {line}")
            print("  ```")
        print()
    print(f"{result['count']} hit(s) for {result['query']!r}")


def _print_stats_human(stats: dict) -> None:
    header = (
        f"{'tool':<12}{'sessions':>9}{'messages':>9}{'input':>10}{'output':>10}"
        f"{'cache_r':>10}{'cache_w':>10}{'cost':>13}"
    )
    print(header)
    print("-" * len(header))
    for row in stats.get("by_tool", []):
        print(
            f"{row['tool']:<12}{row['sessions']:>9}{row['messages']:>9}"
            f"{row['input_tokens']:>10}{row['output_tokens']:>10}"
            f"{row['cache_read_tokens']:>10}{row['cache_write_tokens']:>10}"
            f"{'$' + format(row['cost_usd'], '.6f'):>13}"
        )
    totals = stats["totals"]
    print("-" * len(header))
    print(
        f"{'total':<12}{totals['sessions']:>9}{totals['messages']:>9}"
        f"{totals['input_tokens']:>10}{totals['output_tokens']:>10}"
        f"{totals['cache_read_tokens']:>10}{totals['cache_write_tokens']:>10}"
        f"{'$' + format(totals['cost_usd'], '.6f'):>13}"
    )
    print("\nBy project:")
    for row in stats.get("by_project", []):
        print(
            f"  {row['project']:<32} sessions={row['sessions']} messages={row['messages']} "
            f"tokens={row['input_tokens'] + row['output_tokens'] + row['cache_read_tokens'] + row['cache_write_tokens']} "
            f"cost=${row['cost_usd']:.6f}"
        )
    print("\nBy day:")
    for row in stats.get("by_day", []):
        print(
            f"  {row['day']}  sessions={row['sessions']} messages={row['messages']} "
            f"cost=${row['cost_usd']:.6f}"
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agentlog",
        description=(
            "100% local, offline search and token/cost statistics for AI coding assistant "
            "session logs (Claude Code, Codex CLI, Gemini CLI, Aider)."
        ),
    )
    parser.add_argument(
        "--version", "-V",
        action="version",
        version=f"agentlog {__version__}",
        help="Show version and exit",
    )
    sub = parser.add_subparsers(dest="command", metavar="{index,search,stats,web}")

    p_index = sub.add_parser("index", help="Scan session logs and build the local SQLite FTS5 index")
    p_index.add_argument("--source", action="append", default=None, help="Directory to scan (repeatable)")
    p_index.add_argument("--db", default=DEFAULT_DB, help="Path to the SQLite index (default: ~/.agentlog/index.db)")
    p_index.add_argument("--json", action="store_true", help="Print machine-readable JSON")

    p_search = sub.add_parser("search", help="Full-text search indexed sessions")
    p_search.add_argument("query", help="Search query (whitespace-separated terms are ANDed)")
    p_search.add_argument("--db", default=DEFAULT_DB, help="Path to the SQLite index (default: ~/.agentlog/index.db)")
    p_search.add_argument("--tool", choices=["claude", "codex", "gemini", "aider"], help="Exact tool filter")
    p_search.add_argument("--project", help="Case-sensitive project substring filter")
    p_search.add_argument("--since", help="Start bound (YYYY-MM-DD or ISO8601, UTC)")
    p_search.add_argument("--until", help="End bound (YYYY-MM-DD includes the whole day, or ISO8601)")
    p_search.add_argument("--limit", type=_limit_type, default=20, help=f"Maximum hits, 0..{MAX_LIMIT} (default: 20)")
    p_search.add_argument("--json", action="store_true", help="Print machine-readable JSON")

    p_stats = sub.add_parser("stats", help="Show token usage and estimated cost statistics")
    p_stats.add_argument("--db", default=DEFAULT_DB, help="Path to the SQLite index (default: ~/.agentlog/index.db)")
    p_stats.add_argument("--pricing", help="Custom pricing JSON file (USD per 1M tokens)")
    p_stats.add_argument("--json", action="store_true", help="Print machine-readable JSON")

    p_web = sub.add_parser("web", help="Serve the local single-page dashboard (loopback only)")
    p_web.add_argument("--db", default=DEFAULT_DB, help="Path to the SQLite index (default: ~/.agentlog/index.db)")
    p_web.add_argument("--port", type=int, default=8765, help="Port (0 lets the OS pick a free port)")
    p_web.add_argument("--host", default="127.0.0.1", help="Loopback host to bind (default: 127.0.0.1)")

    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "index":
            sources = args.source if args.source else _default_sources()
            try:
                result = dbmod.index_sources(args.db, sources)
            except FileNotFoundError as exc:
                print(f"error: source not found: {exc}", file=sys.stderr)
                return 1
            if args.json:
                _print_json(result)
            else:
                _print_index_human(result, args.db)
            return 0

        if args.command == "search":
            try:
                result = search_messages(
                    args.db,
                    args.query,
                    tool=args.tool,
                    project=args.project,
                    since=args.since,
                    until=args.until,
                    limit=args.limit,
                )
            except ValueError as exc:
                parser.error(str(exc))
            if args.json:
                _print_json(result)
            else:
                _print_search_human(result)
            return 0

        if args.command == "stats":
            try:
                pricing = load_pricing(args.pricing)
            except (OSError, ValueError) as exc:
                print(f"error: cannot read pricing file: {exc}", file=sys.stderr)
                return 1
            try:
                stats = compute_stats(args.db, pricing)
            except ValueError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
            if args.json:
                _print_json(stats)
            else:
                _print_stats_human(stats)
            return 0

        if args.command == "web":
            return run_web(args.db, host=args.host, port=args.port)
    except (sqlite3.Error, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    parser.print_help()
    return 0
