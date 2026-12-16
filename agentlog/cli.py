"""Command-line interface for agentlog."""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

from . import __version__
from . import db as dbmod
from .pricing import load_pricing
from .search import MAX_LIMIT, search_messages
from .stats import compute_stats
from .style import Theme, emit, sanitize
from .web import run_web

DEFAULT_DB = str(Path.home() / ".agentlog" / "index.db")
PRICING_EXAMPLE = (
    'Example: {"claude-sonnet-4-5": {"input": 3.0, "output": 15.0, '
    '"cache_read": 0.3, "cache_write": 3.75}}'
)
_MARK_RE = re.compile(r"<mark>(.*?)</mark>", re.S)


class _ArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that always adds a next-step hint to usage errors."""

    def error(self, message: str) -> None:  # type: ignore[override]
        emit(sys.stderr, self.format_usage())
        emit(sys.stderr, f"{self.prog}: error: {message}\nTry: agentlog --help\n")
        raise SystemExit(2)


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


def _fail(message: str, hint: str | None = None, code: int = 1, theme: Theme | None = None) -> int:
    t = theme or Theme("auto")
    emit(sys.stderr, f"{t.error()} {sanitize(message)}\n")
    if hint:
        emit(sys.stderr, f"{sanitize(hint)}\n")
    return code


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


def _format_elapsed(seconds: float) -> str:
    ms = seconds * 1000.0
    if ms < 1000.0:
        return f"{ms:.1f} ms"
    return f"{seconds:.2f} s"


def _print_index_human(result: dict, db_path: str, elapsed: float, theme: Theme) -> None:
    warnings = int(result.get("warnings", 0))
    if warnings:
        marker = theme.warn()
        title = theme.yellow("agentlog index complete (with warnings)")
    else:
        marker = theme.ok()
        title = theme.green("agentlog index complete")
    lines = [
        f"{marker} {title}",
        f"  {theme.cyan('sessions')}  {result['sessions']}",
        f"  {theme.cyan('messages')}  {result['messages']}",
        f"  {theme.cyan('files')}     {result.get('files', 0)}",
        f"  {theme.cyan('warnings')}  {warnings}",
        f"  {theme.cyan('elapsed')}   {_format_elapsed(elapsed)}",
        f"  {theme.cyan('database')}  {sanitize(db_path)}",
    ]
    emit(sys.stdout, "\n".join(lines) + "\n")


def _render_snippet(snippet: str, theme: Theme) -> str:
    clean = sanitize(snippet or "")
    if theme.color:
        return _MARK_RE.sub(lambda m: theme.highlight(m.group(1)), clean)
    return _MARK_RE.sub(lambda m: m.group(1), clean)


def _print_search_human(result: dict, theme: Theme) -> None:
    hits = result.get("hits", [])
    query = sanitize(result.get("query", ""))
    if not hits:
        emit(sys.stdout, f"{theme.warn()} No matches for {query!r}.\n")
        emit(
            sys.stdout,
            "Try: broaden the query, drop --tool/--project/--since/--until filters, "
            "or check the spelling.\n",
        )
        return
    lines: list[str] = []
    for hit in hits:
        tool = theme.cyan(f"[{sanitize(hit['tool'])}]")
        meta = theme.dim(f"{sanitize(hit['timestamp'])} ({sanitize(hit['role'])})")
        lines.append(f"{tool} {meta} {sanitize(hit['project'])}")
        lines.append(f"  {_render_snippet(hit.get('snippet', ''), theme)}")
        for block in hit.get("code_blocks", []):
            lines.append(f"  {theme.dim('```')}")
            for line in sanitize(block).splitlines():
                lines.append(f"  {line}")
            lines.append(f"  {theme.dim('```')}")
        lines.append("")
    lines.append(f"{theme.bold(str(result['count']))} hit(s) for {query!r}")
    emit(sys.stdout, "\n".join(lines) + "\n")


def _print_stats_human(stats: dict, theme: Theme) -> None:
    header = (
        f"{'tool':<12}{'sessions':>9}{'messages':>9}{'input':>10}{'output':>10}"
        f"{'cache_r':>10}{'cache_w':>10}{'cost':>13}"
    )
    lines = [theme.bold(header), theme.dim("-" * len(header))]
    for row in stats.get("by_tool", []):
        tool = theme.cyan(f"{sanitize(row['tool']):<12}")
        cost = theme.green(f"{'$' + format(row['cost_usd'], '.6f'):>13}")
        lines.append(
            f"{tool}{row['sessions']:>9}{row['messages']:>9}"
            f"{row['input_tokens']:>10}{row['output_tokens']:>10}"
            f"{row['cache_read_tokens']:>10}{row['cache_write_tokens']:>10}"
            f"{cost}"
        )
    totals = stats["totals"]
    lines.append(theme.dim("-" * len(header)))
    total_cost = theme.green(f"{'$' + format(totals['cost_usd'], '.6f'):>13}")
    lines.append(
        theme.bold(
            f"{'total':<12}{totals['sessions']:>9}{totals['messages']:>9}"
            f"{totals['input_tokens']:>10}{totals['output_tokens']:>10}"
            f"{totals['cache_read_tokens']:>10}{totals['cache_write_tokens']:>10}"
        )
        + total_cost
    )
    lines.append("")
    lines.append(theme.bold("By project:"))
    for row in stats.get("by_project", []):
        project = theme.magenta(f"{sanitize(row['project']):<32}")
        tokens = row["input_tokens"] + row["output_tokens"] + row["cache_read_tokens"] + row["cache_write_tokens"]
        lines.append(
            f"  {project} sessions={row['sessions']} messages={row['messages']} "
            f"tokens={tokens} cost=${row['cost_usd']:.6f}"
        )
    lines.append("")
    lines.append(theme.bold("By day:"))
    for row in stats.get("by_day", []):
        day = theme.magenta(f"{sanitize(row['day'])}")
        lines.append(
            f"  {day}  sessions={row['sessions']} messages={row['messages']} "
            f"cost=${row['cost_usd']:.6f}"
        )
    emit(sys.stdout, "\n".join(lines) + "\n")


def build_parser() -> argparse.ArgumentParser:
    parser = _ArgumentParser(
        prog="agentlog",
        description=(
            "100% local, offline search and token/cost statistics for AI coding assistant "
            "session logs (Claude Code, Codex CLI, Gemini CLI, Aider)."
        ),
        epilog=(
            "Examples:\n"
            "  agentlog index --source ~/.claude/projects --db ~/.agentlog/index.db\n"
            "  agentlog search \"orders\" --tool claude --limit 10\n"
            "  agentlog stats --pricing acceptance/pricing.json\n"
            "  agentlog web --port 8765\n"
            "  agentlog --color always index --source ./sources\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--version", "-V",
        action="version",
        version=f"agentlog {__version__}",
        help="Show version and exit",
    )
    parser.add_argument(
        "--color",
        choices=["auto", "always", "never"],
        default="auto",
        help="Colorize human output: auto (TTY, honors NO_COLOR), always, or never",
    )
    sub = parser.add_subparsers(dest="command", metavar="{index,search,stats,web}")

    p_index = sub.add_parser(
        "index",
        help="Scan session logs and build the local SQLite FTS5 index",
        epilog=(
            "Examples:\n"
            "  agentlog index --source ~/.claude/projects --db ~/.agentlog/index.db\n"
            "  agentlog --color always index --source ./sources --json\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_index.add_argument("--source", action="append", default=None, help="Directory to scan (repeatable)")
    p_index.add_argument("--db", default=DEFAULT_DB, help="Path to the SQLite index (default: ~/.agentlog/index.db)")
    p_index.add_argument("--json", action="store_true", help="Print machine-readable JSON")

    p_search = sub.add_parser(
        "search",
        help="Full-text search indexed sessions",
        epilog=(
            "Examples:\n"
            "  agentlog search \"orders\" --tool claude --limit 10\n"
            "  agentlog search \"refunds\" --since 2026-12-01 --until 2026-12-31 --json\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_search.add_argument("query", help="Search query (whitespace-separated terms are ANDed)")
    p_search.add_argument("--db", default=DEFAULT_DB, help="Path to the SQLite index (default: ~/.agentlog/index.db)")
    p_search.add_argument("--tool", choices=["claude", "codex", "gemini", "aider"], help="Exact tool filter")
    p_search.add_argument("--project", help="Case-sensitive project substring filter")
    p_search.add_argument("--since", help="Start bound (YYYY-MM-DD or ISO8601, UTC)")
    p_search.add_argument("--until", help="End bound (YYYY-MM-DD includes the whole day, or ISO8601)")
    p_search.add_argument("--limit", type=_limit_type, default=20, help=f"Maximum hits, 0..{MAX_LIMIT} (default: 20)")
    p_search.add_argument("--json", action="store_true", help="Print machine-readable JSON")

    p_stats = sub.add_parser(
        "stats",
        help="Show token usage and estimated cost statistics",
        epilog=(
            "Examples:\n"
            "  agentlog stats --db ~/.agentlog/index.db\n"
            "  agentlog stats --pricing acceptance/pricing.json --json\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_stats.add_argument("--db", default=DEFAULT_DB, help="Path to the SQLite index (default: ~/.agentlog/index.db)")
    p_stats.add_argument("--pricing", help="Custom pricing JSON file (USD per 1M tokens)")
    p_stats.add_argument("--json", action="store_true", help="Print machine-readable JSON")

    p_web = sub.add_parser(
        "web",
        help="Serve the local single-page dashboard (loopback only)",
        epilog=(
            "Examples:\n"
            "  agentlog web --db ~/.agentlog/index.db --port 8765\n"
            "  agentlog web --host 127.0.0.1 --port 0\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_web.add_argument("--db", default=DEFAULT_DB, help="Path to the SQLite index (default: ~/.agentlog/index.db)")
    p_web.add_argument("--port", type=int, default=8765, help="Port (0 lets the OS pick a free port)")
    p_web.add_argument("--host", default="127.0.0.1", help="Loopback host to bind (default: 127.0.0.1)")

    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    theme = Theme(getattr(args, "color", "auto"))

    if args.command is None:
        emit(sys.stderr, parser.format_help())
        emit(sys.stderr, "\nTry: agentlog index --source ~/.claude/projects\n")
        return 2

    try:
        if args.command == "index":
            sources = args.source if args.source else _default_sources()
            started = time.perf_counter()
            try:
                result = dbmod.index_sources(args.db, sources)
            except FileNotFoundError as exc:
                return _fail(
                    f"source not found: {exc}",
                    "Try: agentlog index --source <existing-dir>",
                    1,
                    theme,
                )
            elapsed = time.perf_counter() - started
            if args.json:
                _print_json(
                    {
                        "sessions": result["sessions"],
                        "messages": result["messages"],
                        "warnings": result["warnings"],
                    }
                )
            else:
                _print_index_human(result, args.db, elapsed, theme)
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
                return _fail(
                    str(exc),
                    "Try: --since 2026-12-02 (YYYY-MM-DD) or ISO8601 like 2026-12-02T10:00:00Z",
                    2,
                    theme,
                )
            if args.json:
                _print_json(result)
            else:
                _print_search_human(result, theme)
            return 0

        if args.command == "stats":
            try:
                pricing = load_pricing(args.pricing)
            except (OSError, ValueError) as exc:
                return _fail(
                    f"pricing file error: {exc}",
                    f"{PRICING_EXAMPLE}\nTry: pass --pricing with USD-per-1M-token rates, or omit it for built-in pricing",
                    1,
                    theme,
                )
            try:
                stats = compute_stats(args.db, pricing)
            except ValueError as exc:
                return _fail(f"pricing error: {exc}", PRICING_EXAMPLE, 1, theme)
            if args.json:
                _print_json(stats)
            else:
                _print_stats_human(stats, theme)
            return 0

        if args.command == "web":
            return run_web(args.db, host=args.host, port=args.port, color=args.color)
    except (sqlite3.Error, OSError) as exc:
        return _fail(
            f"{exc}",
            "Try: check that --db points to a readable/writable SQLite file",
            1,
            theme,
        )

    parser.print_help()
    return 0
