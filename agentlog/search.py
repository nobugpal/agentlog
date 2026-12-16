"""FTS5 search over indexed messages."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from . import db as dbmod

MAX_LIMIT = 1_000_000


def _parse_bound(value: str, is_until: bool = False) -> str | None:
    """Normalize a --since/--until bound, raising ValueError on unparseable input."""
    s = str(value).strip()
    if not s:
        return None
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        try:
            datetime.strptime(s, "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError(f"invalid date {value!r}: expected YYYY-MM-DD") from exc
        # Date-only bound: whole day for --until, midnight for --since.
        return f"{s}T23:59:59.999Z" if is_until else f"{s}T00:00:00.000Z"
    candidate = s
    if candidate.endswith(("Z", "z")):
        candidate = candidate[:-1] + "+00:00"
    if " " in candidate and "T" not in candidate:
        candidate = candidate.replace(" ", "T", 1)
    try:
        dt = datetime.fromisoformat(candidate)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt = dt.astimezone(timezone.utc)
    except OverflowError as exc:
        raise ValueError(f"invalid date {value!r}: out of range") from exc
    except ValueError as exc:
        raise ValueError(f"invalid date {value!r}: expected YYYY-MM-DD or ISO8601") from exc
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def build_fts_query(query: str) -> str | None:
    """Quote each whitespace-separated term (escaping internal quotes) and AND them."""
    tokens = (query or "").split()
    if not tokens:
        return None
    return " ".join('"' + tok.replace('"', '""') + '"' for tok in tokens)


def search_messages(
    db_path: str,
    query: str,
    tool: str | None = None,
    project: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int | None = 20,
) -> dict:
    """Run an FTS5 search and return the CLI/JSON contract payload.

    Raises ValueError for unparseable --since/--until bounds (validated even when query is empty).
    """
    result = {"query": query or "", "count": 0, "hits": []}
    since_ts = _parse_bound(since) if since else None
    until_ts = _parse_bound(until, is_until=True) if until else None
    fts_query = build_fts_query(query or "")
    if fts_query is None:
        return result

    clauses = ["messages_fts MATCH ?"]
    params: list = [fts_query]
    if tool:
        clauses.append("m.tool = ?")
        params.append(tool)
    if project:
        clauses.append("instr(m.project, ?) > 0")
        params.append(project)
    if since_ts:
        clauses.append("m.ts >= ?")
        params.append(since_ts)
    if until_ts:
        clauses.append("m.ts <= ?")
        params.append(until_ts)

    limit_value = 20 if limit is None else min(max(0, int(limit)), MAX_LIMIT)
    sql = f"""
        SELECT m.tool, m.project, m.session_id, m.ts AS timestamp, m.role,
               snippet(messages_fts, 0, '<mark>', '</mark>', '…', 12) AS snippet,
               m.code_blocks, m.source_file
        FROM messages_fts
        JOIN messages m ON m.id = messages_fts.rowid
        WHERE {' AND '.join(clauses)}
        ORDER BY m.ts DESC, m.id DESC
        LIMIT ?
    """
    params.append(limit_value)

    conn = dbmod.connect(db_path)
    try:
        try:
            rows = conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            # Defensive: hostile query syntax must never crash search.
            rows = []
    finally:
        conn.close()

    hits = []
    for row in rows:
        try:
            blocks = json.loads(row["code_blocks"] or "[]")
        except (TypeError, ValueError):
            blocks = []
        hits.append(
            {
                "tool": row["tool"],
                "project": row["project"],
                "session_id": row["session_id"],
                "timestamp": row["timestamp"],
                "role": row["role"],
                "snippet": row["snippet"],
                "code_blocks": blocks,
                "file": row["source_file"],
            }
        )
    result["count"] = len(hits)
    result["hits"] = hits
    return result
