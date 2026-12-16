"""SQLite + FTS5 storage and indexing."""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

from . import adapters

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    tool TEXT NOT NULL,
    project TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    source_file TEXT NOT NULL,
    started_at TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read INTEGER NOT NULL DEFAULT 0,
    cache_write INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    project TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL,
    ts TEXT NOT NULL,
    body TEXT NOT NULL,
    code_blocks TEXT NOT NULL DEFAULT '[]',
    source_file TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    body, content='messages', content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, body) VALUES (new.id, new.body);
END;

CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, body) VALUES ('delete', old.id, old.body);
END;

CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, body) VALUES ('delete', old.id, old.body);
    INSERT INTO messages_fts(rowid, body) VALUES (new.id, new.body);
END;

CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    mtime REAL,
    size INTEGER
);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    """Open (and create if needed) the local index database."""
    path = Path(db_path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def _iter_files(source: Path):
    if source.is_file():
        return [source]
    return sorted(p for p in source.rglob("*") if p.is_file())


def _norm_path(path: str | Path) -> str:
    """Normalize a path for cross-platform comparison (Windows case-insensitive)."""
    return os.path.normcase(os.path.abspath(str(path)))


def _under_root(file_key: str, root: Path) -> bool:
    """Whether an indexed file path belongs to a scanned source root."""
    candidate = _norm_path(file_key)
    root_norm = _norm_path(root)
    if candidate == root_norm:
        return True
    return root.is_dir() and candidate.startswith(root_norm + os.sep)


def index_sources(db_path: str | Path, sources: list[str]) -> dict[str, int]:
    """Scan sources and (re)build the index. Raises FileNotFoundError for missing sources."""
    resolved = [Path(s).expanduser() for s in sources]
    for source in resolved:
        if not source.exists():
            raise FileNotFoundError(str(source))
    roots = [source.resolve() for source in resolved]

    conn = connect(db_path)
    total_sessions = 0
    total_messages = 0
    total_warnings = 0
    seen_files: set[str] = set()
    try:
        for source in resolved:
            for path in _iter_files(source):
                file_key = str(path.resolve())
                if file_key in seen_files:
                    continue
                seen_files.add(file_key)
                try:
                    tool, parsed = adapters.route_and_parse(path)
                except OSError:
                    # Unreadable/locked source file: count a warning and keep scanning.
                    total_warnings += 1
                    tool, parsed = None, None
                if tool is None or parsed is None:
                    # A file that no longer routes to an adapter must not leave stale rows.
                    with conn:
                        conn.execute("DELETE FROM messages WHERE source_file = ?", (file_key,))
                        conn.execute("DELETE FROM sessions WHERE source_file = ?", (file_key,))
                    continue
                sessions, warnings = parsed
                total_warnings += warnings
                with conn:
                    # Re-indexing a file replaces its old rows (idempotent + no stale data).
                    conn.execute("DELETE FROM messages WHERE source_file = ?", (file_key,))
                    conn.execute("DELETE FROM sessions WHERE source_file = ?", (file_key,))
                    for sess in sessions:
                        # Globally unique session ID: same native session id in two files
                        # must remain two independent sessions.
                        session_id = f"{sess['tool']}:{file_key}:{sess['native_id']}"
                        tok = sess["tokens"]
                        conn.execute(
                            """INSERT INTO sessions
                               (id, tool, project, model, source_file, started_at,
                                input_tokens, output_tokens, cache_read, cache_write)
                               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                            (
                                session_id,
                                sess["tool"],
                                sess["project"] or "",
                                sess["model"] or "",
                                file_key,
                                sess["started_at"],
                                tok["input"],
                                tok["output"],
                                tok["cache_read"],
                                tok["cache_write"],
                            ),
                        )
                        for msg in sess["messages"]:
                            conn.execute(
                                """INSERT INTO messages
                                   (session_id, tool, project, role, ts, body, code_blocks, source_file)
                                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                                (
                                    session_id,
                                    sess["tool"],
                                    sess["project"] or "",
                                    msg["role"],
                                    msg["ts"],
                                    msg["body"],
                                    json.dumps(msg["code_blocks"], ensure_ascii=False),
                                    file_key,
                                ),
                            )
                        total_sessions += 1
                        total_messages += len(sess["messages"])

        # Prune rows whose source files disappeared, but only under the roots scanned here.
        existing_files = {
            row[0]
            for row in conn.execute(
                "SELECT source_file FROM messages UNION SELECT source_file FROM sessions"
            ).fetchall()
        }
        present_norm = {_norm_path(f) for f in seen_files}
        with conn:
            for db_file in existing_files:
                if _norm_path(db_file) in present_norm:
                    continue
                if any(_under_root(db_file, root) for root in roots):
                    conn.execute("DELETE FROM messages WHERE source_file = ?", (db_file,))
                    conn.execute("DELETE FROM sessions WHERE source_file = ?", (db_file,))
    finally:
        conn.close()

    return {
        "sessions": total_sessions,
        "messages": total_messages,
        "files": len(seen_files),
        "warnings": total_warnings,
    }
