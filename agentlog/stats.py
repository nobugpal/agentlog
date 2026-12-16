"""Token and estimated cost aggregation."""
from __future__ import annotations

import math

from . import db as dbmod
from .pricing import cost_usd


def _new_bucket() -> dict:
    return {
        "sessions": 0,
        "messages": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "cost": 0.0,
    }


def _add(bucket: dict, session, msg_count: int, pricing: dict) -> None:
    tokens = {
        "input": int(session["input_tokens"] or 0),
        "output": int(session["output_tokens"] or 0),
        "cache_read": int(session["cache_read"] or 0),
        "cache_write": int(session["cache_write"] or 0),
    }
    bucket["sessions"] += 1
    bucket["messages"] += msg_count
    bucket["input_tokens"] += tokens["input"]
    bucket["output_tokens"] += tokens["output"]
    bucket["cache_read_tokens"] += tokens["cache_read"]
    bucket["cache_write_tokens"] += tokens["cache_write"]
    bucket["cost"] += cost_usd(tokens, session["model"], pricing)


def _finish(bucket: dict) -> dict:
    cost = bucket.pop("cost")
    if not math.isfinite(cost):
        raise ValueError("cost out of range while aggregating statistics")
    bucket["cost_usd"] = round(cost, 6)
    return bucket


def compute_stats(db_path: str, pricing: dict) -> dict:
    """Aggregate sessions/messages/tokens/cost by totals, tool, project and day."""
    conn = dbmod.connect(db_path)
    try:
        sessions = conn.execute("SELECT * FROM sessions").fetchall()
        msg_counts = {
            row["session_id"]: row["n"]
            for row in conn.execute(
                "SELECT session_id, COUNT(*) AS n FROM messages GROUP BY session_id"
            ).fetchall()
        }
    finally:
        conn.close()

    totals = _new_bucket()
    by_tool: dict[str, dict] = {}
    by_project: dict[str, dict] = {}
    by_day: dict[str, dict] = {}

    for session in sessions:
        msgs = int(msg_counts.get(session["id"], 0))
        _add(totals, session, msgs, pricing)
        tool = session["tool"] or ""
        project = session["project"] or ""
        day = (session["started_at"] or "")[:10]
        _add(by_tool.setdefault(tool, _new_bucket()), session, msgs, pricing)
        _add(by_project.setdefault(project, _new_bucket()), session, msgs, pricing)
        _add(by_day.setdefault(day, _new_bucket()), session, msgs, pricing)

    # Sort by cost_usd desc, then name asc.
    tool_rows = []
    for name, bucket in by_tool.items():
        row = {"tool": name, **_finish(bucket)}
        tool_rows.append(row)
    tool_rows.sort(key=lambda r: (-r["cost_usd"], r["tool"]))

    project_rows = []
    for name, bucket in by_project.items():
        row = {"project": name, **_finish(bucket)}
        project_rows.append(row)
    project_rows.sort(key=lambda r: (-r["cost_usd"], r["project"]))

    day_rows = []
    for name, bucket in by_day.items():
        row = {"day": name, **_finish(bucket)}
        day_rows.append(row)
    day_rows.sort(key=lambda r: r["day"])

    return {
        "totals": _finish(totals),
        "by_tool": tool_rows,
        "by_project": project_rows,
        "by_day": day_rows,
    }
