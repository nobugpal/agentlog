"""FTS5 search over indexed messages."""
from __future__ import annotations

import json
import sqlite3

from . import db as dbmod
from .adapters import normalize_ts


def _parse_bound(value: str, is_until: bool = False) -> str | None:
    s = str(value).strip()
    if not s:
        return None
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        # Date-only bound: whole day for --until, midnight for --since.
        return f"{s}T23:59:59.999Z" if is_until else f"{s}T00:00:00.000Z"
    return normalize_ts(s) or s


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
    """Run an FTS5 search and return the CLI/JSON contract payload."""
    result = {"query": query or "", "count": 0, "hits": []}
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
    since_ts = _parse_bound(since) if since else None
    until_ts = _parse_bound(until, is_until=True) if until else None
    if since_ts:
        clauses.append("m.ts >= ?")
        params.append(since_ts)
    if until_ts:
        clauses.append("m.ts <= ?")
        params.append(until_ts)

    limit_value = 20 if limit is None else max(0, int(limit))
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
