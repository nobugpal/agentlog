# agentlog

**100% local & offline** session search and token/cost dashboard for AI coding assistants.

`agentlog` scans the session logs that AI coding tools already keep on your machine, builds a
local SQLite FTS5 index, and gives you fast full-text/code search with highlighted snippets and
code-block extraction, plus token and estimated-cost statistics by tool, project and day.

- **No uploads, no telemetry, no network calls** — everything stays on your machine.
- **Standard library only** — zero third-party runtime dependencies (Python 3.11+).
- **Source logs are read-only** — `agentlog` never modifies your session files.
- **Expenses are estimates** — costs are computed from a built-in price table (USD per 1M tokens)
  or your own `--pricing` JSON file; they are not official billing figures.

## Supported tools

| Tool | Log format | Tokens & cost |
|---|---|---|
| Claude Code | JSONL transcripts (`~/.claude/projects/**/*.jsonl`) | `input_tokens`, `output_tokens`, cache read/creation; duplicate streaming rows with the same `message.id` are counted once |
| Codex CLI | rollout JSONL (`~/.codex/sessions/**/rollout-*.jsonl`) | last cumulative `total_token_usage` snapshot per session |
| Gemini CLI | session JSON (`~/.gemini/tmp/**/*.json`) | summed per-message `tokens.input/output/cached`; project is `projectHash` |
| Aider | `.aider.chat.history.md` | **not counted** — Aider history files carry no reliable usage data, so tokens and cost are recorded as 0 |

Unknown files are ignored; malformed JSON lines are skipped and counted as warnings.

## Quick start (10 seconds)

```bash
# 1. Index your local session logs (default locations are auto-discovered)
agentlog index
# or point at specific directories / files
agentlog index --source ~/.claude/projects --source ~/.codex/sessions --db ~/.agentlog/index.db

# 2. Search sessions (FTS5 full-text, highlighted snippets, code blocks)
agentlog search "orders query"
agentlog search "orders" --tool claude --project shop-api --since 2026-12-01 --until 2026-12-02 --limit 5

# 3. Token & estimated cost stats
agentlog stats
agentlog stats --pricing ./pricing.json

# 4. Local web dashboard (loopback only)
agentlog web --port 0
```

Every command supports `--json` for scripts:

```bash
agentlog index --source ./logs --db ./index.db --json
agentlog search "webpack" --db ./index.db --json
agentlog stats --db ./index.db --json
```

## Search syntax

- Query terms are whitespace-separated and ANDed together; each term is safely quoted, so
  symbols like `)`, `"` or `OR` never cause FTS5 syntax errors.
- `--tool claude|codex|gemini|aider` filters by exact tool.
- `--project TEXT` filters by case-sensitive project substring.
- `--since` / `--until` accept `YYYY-MM-DD` or ISO8601; date-only `--until` includes the whole
  day. All timestamps are stored and compared in UTC (`Z`).
- Results are sorted by timestamp descending; `--limit` defaults to 20.

## Privacy

agentlog is 100% local and offline: it reads only the log paths you point it at, writes only the
SQLite index file (`--db`, default `~/.agentlog/index.db`), performs no outbound network requests,
and the built-in web dashboard refuses to bind anything other than loopback (`127.0.0.1`,
`localhost`, `::1`).

## Pricing

Pricing values are USD per 1,000,000 tokens:

```json
{
  "claude-sonnet-4-5": {"input": 3.0, "output": 15.0, "cache_read": 0.3, "cache_write": 3.75},
  "gpt-5-codex": {"input": 1.25, "output": 10.0, "cache_read": 0.125, "cache_write": 0.0},
  "gemini-2.5-pro": {"input": 1.25, "output": 10.0, "cache_read": 0.31, "cache_write": 0.0}
}
```

Models missing from a `--pricing` file cost 0. These tables are built-in estimates and may drift
from official provider pricing; override them with `--pricing`.

## Development

```bash
python -m agentlog --help
python acceptance/run_ac.py
```
