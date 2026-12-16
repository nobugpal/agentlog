"""Parsers for Claude Code, Codex CLI, Gemini CLI and Aider session logs."""
from __future__ import annotations

import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path

_FENCE_RE = re.compile(r"```[^\n]*\n(.*?)(?:```|\Z)", re.S)
_AIDER_START_RE = re.compile(r"^#\s*aider chat started at\s+(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})")
_CODEX_META_RE = re.compile(r'"type"\s*:\s*"session_meta"')


def _normalize_ts(value) -> tuple[str | None, int]:
    """Normalize an ISO8601-ish timestamp to UTC `YYYY-MM-DDTHH:MM:SS.mmmZ`.

    Returns (normalized_or_raw, warning_delta). Parse failures and UTC-conversion
    overflow (e.g. year 1 with a positive offset) fall back to the raw string and
    count one warning instead of aborting indexing.
    """
    if value is None:
        return None, 0
    s = str(value).strip()
    if not s:
        return None, 0
    try:
        if s.endswith(("Z", "z")):
            s = s[:-1] + "+00:00"
        if " " in s and "T" not in s:
            s = s.replace(" ", "T", 1)
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt = dt.astimezone(timezone.utc)
        normalized = dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"
        return normalized, 0
    except (ValueError, OverflowError):
        return str(value).strip(), 1


def normalize_ts(value) -> str | None:
    """Normalize an ISO8601-ish timestamp to UTC `YYYY-MM-DDTHH:MM:SS.mmmZ`."""
    return _normalize_ts(value)[0]


def extract_code_blocks(text: str | None) -> list[str]:
    """Extract fenced code block contents (without fences) in order of appearance."""
    blocks: list[str] = []
    for match in _FENCE_RE.finditer(text or ""):
        code = match.group(1)
        if code.endswith("\n"):
            code = code[:-1]
        blocks.append(code)
    return blocks


_MAX_SQLITE_INT = 2**63 - 1


def _as_int(value) -> int:
    """Coerce a token count defensively; malformed, negative or out-of-range values count as zero."""
    if isinstance(value, bool):
        return 0
    try:
        if isinstance(value, float):
            if not math.isfinite(value):
                return 0
            number = int(value)
        elif isinstance(value, str):
            number = int(value.strip() or 0)
        else:
            number = int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0
    if not 0 <= number <= _MAX_SQLITE_INT:
        return 0
    return number


def _clamp_add(current: int, value) -> int:
    """Accumulate a token count, clamping the session total at SQLite's INT64_MAX."""
    return min(current + _as_int(value), _MAX_SQLITE_INT)


def _empty_tokens() -> dict[str, int]:
    return {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}


def _make_message(role: str, ts: str | None, body: str) -> dict:
    return {
        "role": role,
        "ts": ts,
        "body": body,
        "code_blocks": extract_code_blocks(body),
    }


def parse_claude(text: str, source_file: str) -> tuple[list[dict], int]:
    """Parse a Claude Code JSONL transcript. Returns (sessions, warnings)."""
    warnings = 0
    sessions: dict[str, dict] = {}
    seen_assistant_ids: set[str] = set()

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            warnings += 1
            continue
        if not isinstance(obj, dict):
            warnings += 1
            continue
        typ = obj.get("type")
        if typ not in ("user", "assistant"):
            continue
        msg = obj.get("message")
        if not isinstance(msg, dict):
            continue
        role = msg.get("role") or typ

        mid = msg.get("id")
        if typ == "assistant" and mid:
            if mid in seen_assistant_ids:
                continue
            seen_assistant_ids.add(mid)

        content = msg.get("content")
        parts: list[str] = []
        if isinstance(content, str):
            if content.strip():
                parts.append(content)
        elif isinstance(content, list):
            for block in content:
                if isinstance(block, str):
                    if block.strip():
                        parts.append(block)
                elif isinstance(block, dict):
                    btype = block.get("type")
                    if btype == "text":
                        t = block.get("text")
                        if t:
                            parts.append(t)
                    elif btype == "tool_use":
                        name = block.get("name") or ""
                        inp = block.get("input")
                        try:
                            inp_s = json.dumps(inp, ensure_ascii=False, sort_keys=True)
                        except (TypeError, ValueError):
                            inp_s = str(inp)
                        parts.append(f"{name} {inp_s}".strip())
                    # tool_result-only user lines produce no body and are skipped below.
        body = "\n".join(parts).strip()
        if not body:
            continue

        native_id = str(obj.get("sessionId") or "unknown")
        cwd = obj.get("cwd") or ""
        ts, bad_ts = _normalize_ts(obj.get("timestamp"))
        warnings += bad_ts
        sess = sessions.get(native_id)
        if sess is None:
            sess = {
                "tool": "claude",
                "native_id": native_id,
                "project": cwd,
                "model": "",
                "started_at": ts,
                "tokens": _empty_tokens(),
                "source_file": source_file,
                "messages": [],
            }
            sessions[native_id] = sess
        if cwd and not sess["project"]:
            sess["project"] = cwd
        if ts and (sess["started_at"] is None or ts < sess["started_at"]):
            sess["started_at"] = ts
        model = msg.get("model")
        if model and not sess["model"]:
            sess["model"] = model
        usage = msg.get("usage")
        if isinstance(usage, dict):
            tok = sess["tokens"]
            tok["input"] = _clamp_add(tok["input"], usage.get("input_tokens"))
            tok["output"] = _clamp_add(tok["output"], usage.get("output_tokens"))
            tok["cache_read"] = _clamp_add(tok["cache_read"], usage.get("cache_read_input_tokens"))
            tok["cache_write"] = _clamp_add(tok["cache_write"], usage.get("cache_creation_input_tokens"))
        sess["messages"].append(_make_message(role, ts or sess["started_at"], body))

    result = list(sessions.values())
    for sess in result:
        if sess["started_at"] is None:
            sess["started_at"] = "1970-01-01T00:00:00.000Z"
        sess["model"] = sess["model"] or "unknown"
        for m in sess["messages"]:
            if m["ts"] is None:
                m["ts"] = sess["started_at"]
    return result, warnings


def parse_codex(text: str, source_file: str) -> tuple[list[dict], int]:
    """Parse a Codex CLI rollout JSONL file. Returns (sessions, warnings)."""
    warnings = 0
    native_id: str | None = None
    project = ""
    model = ""
    started_at: str | None = None
    tokens: dict[str, int] | None = None
    messages: list[dict] = []

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            warnings += 1
            continue
        if not isinstance(obj, dict):
            warnings += 1
            continue
        typ = obj.get("type")
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            payload = {}
        ts, bad_ts = _normalize_ts(obj.get("timestamp"))
        warnings += bad_ts

        if typ == "session_meta":
            native_id = str(payload.get("id") or native_id) if (payload.get("id") or native_id) else None
            project = payload.get("cwd") or project
            payload_ts, bad_payload_ts = _normalize_ts(payload.get("timestamp"))
            warnings += bad_payload_ts
            started_at = payload_ts or started_at or ts
        elif typ == "turn_context":
            model = payload.get("model") or model
            project = payload.get("cwd") or project
        elif typ == "response_item":
            if payload.get("type") == "message":
                role = payload.get("role") or "user"
                content = payload.get("content")
                parts: list[str] = []
                if isinstance(content, str):
                    parts.append(content)
                elif isinstance(content, list):
                    for item in content:
                        if isinstance(item, dict):
                            t = item.get("text")
                            if t:
                                parts.append(t)
                        elif isinstance(item, str):
                            parts.append(item)
                body = "\n".join(parts).strip()
                if body:
                    messages.append(_make_message(role, ts, body))
        elif typ == "event_msg":
            if payload.get("type") == "token_count":
                info = payload.get("info")
                if isinstance(info, dict):
                    ttu = info.get("total_token_usage")
                    if isinstance(ttu, dict):
                        # Cumulative snapshot: keep the last one, never sum snapshots.
                        tokens = {
                            "input": _as_int(ttu.get("input_tokens")),
                            "output": _as_int(ttu.get("output_tokens")),
                            "cache_read": _as_int(ttu.get("cached_input_tokens")),
                            "cache_write": 0,
                        }

    if started_at is None:
        started_at = messages[0]["ts"] if messages and messages[0]["ts"] else "1970-01-01T00:00:00.000Z"
    for m in messages:
        if m["ts"] is None:
            m["ts"] = started_at

    session = {
        "tool": "codex",
        "native_id": native_id or source_file,
        "project": project,
        "model": model or "unknown",
        "started_at": started_at,
        "tokens": tokens or _empty_tokens(),
        "source_file": source_file,
        "messages": messages,
    }
    return [session], warnings


def _gemini_content_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                t = block.get("text")
                if t:
                    parts.append(t)
        return "\n".join(parts)
    return ""


def parse_gemini(data: dict, source_file: str) -> tuple[list[dict], int]:
    """Parse a Gemini CLI single-JSON session file. Returns (sessions, warnings)."""
    native_id = str(data.get("sessionId") or source_file)
    project = str(data.get("projectHash") or data.get("cwd") or "")
    warnings = 0
    started_at, bad_start = _normalize_ts(data.get("startTime"))
    warnings += bad_start
    started_at = started_at or "1970-01-01T00:00:00.000Z"
    session_model = str(data.get("model") or "")
    tokens = _empty_tokens()
    messages: list[dict] = []

    raw_messages = data.get("messages")
    if not isinstance(raw_messages, list):
        raw_messages = []
    for msg in raw_messages:
        if not isinstance(msg, dict):
            continue
        raw_type = msg.get("type")
        role = "assistant" if raw_type in ("gemini", "assistant", "model") else (raw_type or "user")
        body = _gemini_content_text(msg.get("content")).strip()
        if not body:
            continue
        msg_ts, bad_msg_ts = _normalize_ts(msg.get("timestamp"))
        warnings += bad_msg_ts
        ts = msg_ts or started_at
        msg_model = msg.get("model")
        if msg_model and not session_model:
            session_model = str(msg_model)
        tk = msg.get("tokens")
        if isinstance(tk, dict):
            tokens["input"] = _clamp_add(tokens["input"], tk.get("input"))
            tokens["output"] = _clamp_add(tokens["output"], tk.get("output"))
            tokens["cache_read"] = _clamp_add(tokens["cache_read"], tk.get("cached"))
        messages.append(_make_message(role, ts, body))

    session = {
        "tool": "gemini",
        "native_id": native_id,
        "project": project,
        "model": session_model or "unknown",
        "started_at": started_at,
        "tokens": tokens,
        "source_file": source_file,
        "messages": messages,
    }
    return [session], warnings


def parse_aider(text: str, source_file: str) -> tuple[list[dict], int]:
    """Parse an Aider `.aider.chat.history.md` file. Returns (sessions, warnings)."""
    lines = text.splitlines()
    start_idx = 0
    started_at: str | None = None
    for i, line in enumerate(lines):
        match = _AIDER_START_RE.match(line.strip())
        if match:
            started_at = normalize_ts(f"{match.group(1)}T{match.group(2)}Z")
            start_idx = i + 1
            break
    started_at = started_at or normalize_ts("1970-01-01T00:00:00Z") or "1970-01-01T00:00:00.000Z"

    sections: list[dict] = []
    current: dict | None = None
    for line in lines[start_idx:]:
        if line.startswith("#### "):
            if current is not None:
                sections.append(current)
            current = {"user": line[5:].strip(), "context": [], "assistant": []}
        elif current is not None:
            if line.startswith("> "):
                current["context"].append(line[2:].strip())
            elif line.strip() == ">":
                current["context"].append("")
            else:
                current["assistant"].append(line)
    if current is not None:
        sections.append(current)

    messages: list[dict] = []
    for sec in sections:
        user_body = "\n".join([sec["user"], *sec["context"]]).strip()
        if user_body:
            messages.append(_make_message("user", started_at, user_body))
        assistant_body = "\n".join(sec["assistant"]).strip()
        if assistant_body:
            messages.append(_make_message("assistant", started_at, assistant_body))

    session = {
        "tool": "aider",
        "native_id": source_file,
        "project": Path(source_file).parent.name,
        "model": "aider",
        # Aider history files carry no reliable token usage; record zero tokens / cost.
        "started_at": started_at,
        "tokens": _empty_tokens(),
        "source_file": source_file,
        "messages": messages,
    }
    return [session], 0


def route_and_parse(path: Path) -> tuple[str | None, tuple[list[dict], int] | None]:
    """Route a file to an adapter by filename/content features. Returns (tool, (sessions, warnings))."""
    name = path.name.lower()
    source_file = str(path.resolve())

    if name.endswith(".chat.history.md"):
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        return "aider", parse_aider(text, source_file)

    if name.endswith(".jsonl"):
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        if name.startswith("rollout-") or _CODEX_META_RE.search(text):
            return "codex", parse_codex(text, source_file)
        return "claude", parse_claude(text, source_file)

    if name.endswith(".json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
        except (json.JSONDecodeError, ValueError):
            return "gemini", ([], 1)
        if isinstance(data, dict) and isinstance(data.get("messages"), list):
            return "gemini", parse_gemini(data, source_file)

    return None, None
