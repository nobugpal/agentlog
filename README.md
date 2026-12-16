# agentlog

**100% local & offline** session search and token/cost dashboard for AI coding assistants.

[![Zero Dependencies](https://img.shields.io/badge/dependencies-zero%20(stdlib%20only)-brightgreen)](pyproject.toml)
[![SQLite FTS5](https://img.shields.io/badge/search-SQLite%20FTS5-blue)](https://www.sqlite.org/fts5.html)
[![Python 3.11+](https://img.shields.io/badge/python-%3E%3D3.11-blue)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

`agentlog` indexes the session transcripts that AI coding tools already store on your machine into a local SQLite FTS5 database. Search across all your past conversations and extracted code blocks in milliseconds, track token usage and estimated USD cost by tool, project, and day, or browse everything in a self-contained local web dashboard — with zero third-party runtime dependencies and zero network calls.

---

## Quickstart (3 Steps)

### 1. Install

```bash
pip install .
agentlog --version
```

> Requires Python 3.11+ (uses only the Python standard library — no external packages installed).

### 2. Index your local session logs

```bash
# Auto-discover default log directories (~/.claude/projects, ~/.codex/sessions, ~/.gemini/tmp, ~/.aider.chat.history.md)
agentlog index

# Or specify custom source directories and database path
agentlog index --source ~/.claude/projects --source ~/.codex/sessions --db ~/.agentlog/index.db
```

### 3. Search, inspect costs, or open the web dashboard

```bash
# Full-text search across all indexed sessions
agentlog search "orders" --tool claude --limit 5

# Token usage & estimated cost breakdown
agentlog stats

# Launch the loopback-only web UI
agentlog web --port 8765
```

---

## Supported Tools

| Tool | Default Log Location | Format | Token & Cost Tracking | Notes |
|---|---|---|---|---|
| **Claude Code** | `~/.claude/projects/**/*.jsonl` | JSONL transcripts | `input_tokens`, `output_tokens`, `cache_read`, `cache_write` | Duplicate streaming rows sharing the same `message.id` are deduplicated and counted once. |
| **Codex CLI** | `~/.codex/sessions/**/rollout-*.jsonl` | Rollout JSONL | Last cumulative `total_token_usage` snapshot per session | Extracts session `cwd` and timestamped user/assistant turns. |
| **Gemini CLI** | `~/.gemini/tmp/**/*.json` | Session JSON | Summed per-message `tokens.input/output/cached` | Project identifier is derived from `projectHash`. |
| **Aider** | `~/.aider.chat.history.md` | Markdown chat history | **Not counted** (`0` tokens, `$0.00`) | Aider history files do not include reliable token/usage metadata; sessions and messages are still fully searchable. |

Unknown files are ignored, and malformed JSON lines or corrupt files are skipped and reported as warnings without crashing.

---

## Comparison with `ccusage`

[`ccusage`](https://github.com/ryoppippi/ccusage) is a popular CLI for analyzing Claude Code token usage and costs. `agentlog` solves a broader workflow:

| Capability | `agentlog` | `ccusage` |
|---|---|---|
| **Supported tools** | Claude Code, Codex CLI, Gemini CLI, Aider | Claude Code (and Codex via separate package) |
| **Full-text & code search** | Built-in **SQLite FTS5** with `<mark>` snippets & code-block extraction | Not a search engine |
| **Token & cost reporting** | Cross-tool, per-project, and daily breakdown (`--pricing` override) | Detailed Claude Code usage & cost tables |
| **Web dashboard** | Built-in self-contained loopback UI (`agentlog web`) | CLI / MCP output |
| **Runtime & dependencies** | Python 3.11+ standard library only (zero dependencies) | Node.js / npm ecosystem |
| **Network & privacy** | **100% local & offline** (no pricing fetches, no telemetry) | Fetches/caches LiteLLM pricing unless offline mode is used |

Use `ccusage` if you want deep Claude-specific billing analytics; use `agentlog` when you work across multiple AI coding assistants and want unified, offline full-text search alongside cross-tool cost tracking.

---

## Architecture

The data flow forms a simple, zero-dependency pipeline — an architecture graph from read-only local logs to SQLite FTS5 and your terminal or browser:

```mermaid
flowchart LR
    subgraph LocalLogs ["Local Session Logs (Read-Only)"]
        C["Claude Code<br/>~/.claude/projects/*.jsonl"]
        X["Codex CLI<br/>~/.codex/sessions/*.jsonl"]
        G["Gemini CLI<br/>~/.gemini/tmp/*.json"]
        A["Aider<br/>.aider.chat.history.md"]
    end

    subgraph Core ["agentlog Core (Python stdlib)"]
        AD["Format Adapters<br/>& Code-Block Extractor"]
        DB[("SQLite + FTS5<br/>~/.agentlog/index.db")]
        PR["Cost Estimator<br/>(Built-in or --pricing JSON)"]
    end

    subgraph Interfaces ["Local Interfaces"]
        CLI["CLI & --json<br/>index / search / stats"]
        WEB["Web Dashboard<br/>127.0.0.1 loopback only"]
    end

    C --> AD
    X --> AD
    G --> AD
    A --> AD
    AD --> DB
    DB --> PR
    DB --> CLI
    PR --> CLI
    DB --> WEB
    PR --> WEB
```

---

## Terminal Experience: Colors & Accessibility

- **Global `--color {auto,always,never}`** (placed before the subcommand, e.g. `agentlog --color always stats`):
  - `auto` *(default)*: enables ANSI colors and Unicode status icons (`✔`, `⚠`, `✖`) when `stdout` is an interactive TTY and `NO_COLOR` is unset; automatically degrades to plain text (no ANSI escapes) when piped or redirected.
  - `always`: forces ANSI colors and icons even in non-TTY pipes.
  - `never`: disables ANSI colors and emits plain text.
- **`NO_COLOR` support:** Setting `NO_COLOR=1` disables ANSI styling in `auto` mode.
- **Strict `--json` purity:** Regardless of `--color`, `FORCE_COLOR`, or `NO_COLOR`, `--json` always writes a single strict JSON document (`allow_nan=False`) to `stdout` with no ANSI escape codes, no icons, and no extra lines.
- **Control-character sanitization:** ANSI escape sequences and control characters inside source logs are stripped from human-readable terminal output, while `--json` preserves the JSON-escaped raw data.
- **Legacy Windows encoding fallback (`cp1252` / `ascii`):** When `stdout` cannot encode Unicode icons, human-readable output automatically falls back to ASCII markers (`[ok]`, `[warn]`, `[error]`) without crashing or emitting `?` replacement characters.

---

## Real Terminal Examples

All outputs below were captured directly in plain-text mode (`--color never` / non-TTY pipe) against `acceptance/fixtures/sources` and `acceptance/pricing.json`. When run interactively in a TTY (or with `--color always`), `agentlog index` displays a styled summary (`✔` / `⚠` instead of `[ok]` / `[warn]`, plus `sessions`, `messages`, `files`, `warnings`, `elapsed`, and `database`), `agentlog search` highlights matched terms in ANSI color (without raw `<mark>` tags), and `agentlog stats` renders a colorized breakdown table:

````console
$ agentlog --color never index --source acceptance/fixtures/sources --db /tmp/agentlog.db
[warn] agentlog index complete (with warnings)
  sessions  4
  messages  10
  files     4
  warnings  1
  elapsed   61.8 ms
  database  /tmp/agentlog.db

$ agentlog --color never search "orders" --db /tmp/agentlog.db --limit 3
[codex] 2026-12-02T09:15:10.000Z (assistant) /home/dev/shop-api
  Here is the refunds migration for the orders service.

[claude] 2026-12-01T10:00:05.000Z (assistant) /home/dev/shop-api
  Use this query on the orders table:
Bash {"command": "psql -c \"SELECT…

[claude] 2026-12-01T10:00:00.000Z (user) /home/dev/shop-api
  Fix the orders query in shop-api: list recent orders.
```sql
SELECT…
  ```
  SELECT id, email FROM orders WHERE created_at >= ?
  ```

3 hit(s) for 'orders'

$ agentlog --color never stats --db /tmp/agentlog.db --pricing acceptance/pricing.json
tool         sessions messages     input    output   cache_r   cache_w         cost
-----------------------------------------------------------------------------------
claude              1        2      1000       500       200       100    $0.010935
codex               1        2      3000       600       500         0    $0.009813
gemini              1        2       800       250       100         0    $0.003531
aider               1        4         0         0         0         0    $0.000000
-----------------------------------------------------------------------------------
total               4       10      4800      1350       800       100    $0.024279

By project:
  /home/dev/shop-api               sessions=2 messages=4 tokens=5900 cost=$0.020748
  abc123                           sessions=1 messages=2 tokens=1150 cost=$0.003531
  my-scripts                       sessions=1 messages=4 tokens=0 cost=$0.000000

By day:
  2026-12-01  sessions=1 messages=2 cost=$0.010935
  2026-12-02  sessions=1 messages=2 cost=$0.009813
  2026-12-03  sessions=2 messages=6 cost=$0.003531
````

---

## For AI Agents

`agentlog` is designed as a structured memory and cost-telemetry tool for coding agents. Every data command supports `--json` on `stdout`.

### Error & Warning Contract

Errors in human or `--json` mode never print raw Python tracebacks; `stderr` includes actionable `Try:` or `Example:` next-step guidance:

- **No arguments / unknown subcommand:** Running `agentlog` with no subcommand prints `usage:` and `Examples:` to `stderr` and exits `2`; an unknown subcommand prints `usage:`, the invalid choice error, and `Try: agentlog --help` to `stderr` and exits `2`.
- **Missing `--source` path:** `agentlog index` exits `1` with `source not found` and a `Try:` suggestion on `stderr`.
- **Pricing errors:** If `--pricing` cannot be read or contains invalid JSON/field types/overflowing rates, `agentlog stats` prints `[error] pricing file error: ...` with an `Example:` JSON snippet and `Try:` hint on `stderr`, keeps `stdout` empty, and exits `1` (or `2`).
- **Invalid `--since` / `--until`:** Unparseable dates or timezone conversion overflows (including with an empty query) exit `2` with `invalid date` and a `YYYY-MM-DD` format example on `stderr`; the `agentlog web` `/api/search` endpoint returns HTTP `400`.
- **`--limit` bounds:** Allowed range is `0..1000000` (`0` returns zero hits; negative values or values above `1000000` exit `2` on `stderr`).
- **Empty search results (human mode):** Exits `0` with a friendly `No matches` message and a `Try:` suggestion (e.g. broadening filters).
- **Non-loopback `--host`:** `agentlog web` rejects non-loopback hosts and exits `2` on `stderr`.
- **Corrupt, unreadable, or locked source files:** Malformed JSON lines and unreadable/locked files inside a valid `--source` directory are skipped, counted in `warnings`, and indexing continues (exit `0`).

### CLI Flags Reference

| Command | Flags |
|---|---|
| `agentlog index` | `--source <path>` (repeatable), `--db <path>`, `--json` |
| `agentlog search <query>` | `--tool {claude,codex,gemini,aider}`, `--project <substring>`, `--since <YYYY-MM-DD\|ISO8601>`, `--until <YYYY-MM-DD\|ISO8601>`, `--limit <int>`, `--db <path>`, `--json` |
| `agentlog stats` | `--pricing <path>`, `--db <path>`, `--json` |
| `agentlog web` | `--host <127.0.0.1\|localhost\|::1>`, `--port <int>`, `--db <path>` |

> **Query behavior:** Terms in `<query>` are whitespace-separated, safely quoted, and ANDed together in FTS5 (characters like `)`, `"`, or `OR` never cause syntax errors). `--project` is a case-sensitive substring match. Date-only `--until YYYY-MM-DD` includes the entire UTC day.

### `--json` Output Schemas

**`agentlog index --source acceptance/fixtures/sources --db /tmp/agentlog.db --json`** *(strictly 3 keys; `files` and `elapsed` appear only in the human summary panel)*

```json
{
  "sessions": 4,
  "messages": 10,
  "warnings": 1
}
```

**`agentlog search "orders" --tool claude --limit 1 --json`**

```json
{
  "query": "orders",
  "count": 1,
  "hits": [
    {
      "tool": "claude",
      "project": "/home/dev/shop-api",
      "session_id": "claude:.../11111111-1111-1111-1111-111111111111.jsonl:11111111-1111-1111-1111-111111111111",
      "timestamp": "2026-12-01T10:00:05.000Z",
      "role": "assistant",
      "snippet": "Use this query on the <mark>orders</mark> table:\nBash {\"command\": \"psql -c \\\"SELECT…",
      "code_blocks": [],
      "file": ".../11111111-1111-1111-1111-111111111111.jsonl"
    }
  ]
}
```

**`agentlog stats --db /tmp/agentlog.db --pricing acceptance/pricing.json --json`**

```json
{
  "totals": {
    "sessions": 4,
    "messages": 10,
    "input_tokens": 4800,
    "output_tokens": 1350,
    "cache_read_tokens": 800,
    "cache_write_tokens": 100,
    "cost_usd": 0.024279
  },
  "by_tool": [
    {
      "tool": "claude",
      "sessions": 1,
      "messages": 2,
      "input_tokens": 1000,
      "output_tokens": 500,
      "cache_read_tokens": 200,
      "cache_write_tokens": 100,
      "cost_usd": 0.010935
    },
    {
      "tool": "codex",
      "sessions": 1,
      "messages": 2,
      "input_tokens": 3000,
      "output_tokens": 600,
      "cache_read_tokens": 500,
      "cache_write_tokens": 0,
      "cost_usd": 0.009813
    },
    {
      "tool": "gemini",
      "sessions": 1,
      "messages": 2,
      "input_tokens": 800,
      "output_tokens": 250,
      "cache_read_tokens": 100,
      "cache_write_tokens": 0,
      "cost_usd": 0.003531
    },
    {
      "tool": "aider",
      "sessions": 1,
      "messages": 4,
      "input_tokens": 0,
      "output_tokens": 0,
      "cache_read_tokens": 0,
      "cache_write_tokens": 0,
      "cost_usd": 0.0
    }
  ],
  "by_project": [
    {
      "project": "/home/dev/shop-api",
      "sessions": 2,
      "messages": 4,
      "input_tokens": 4000,
      "output_tokens": 1100,
      "cache_read_tokens": 700,
      "cache_write_tokens": 100,
      "cost_usd": 0.020748
    },
    {
      "project": "abc123",
      "sessions": 1,
      "messages": 2,
      "input_tokens": 800,
      "output_tokens": 250,
      "cache_read_tokens": 100,
      "cache_write_tokens": 0,
      "cost_usd": 0.003531
    },
    {
      "project": "my-scripts",
      "sessions": 1,
      "messages": 4,
      "input_tokens": 0,
      "output_tokens": 0,
      "cache_read_tokens": 0,
      "cache_write_tokens": 0,
      "cost_usd": 0.0
    }
  ],
  "by_day": [
    {
      "day": "2026-12-01",
      "sessions": 1,
      "messages": 2,
      "input_tokens": 1000,
      "output_tokens": 500,
      "cache_read_tokens": 200,
      "cache_write_tokens": 100,
      "cost_usd": 0.010935
    },
    {
      "day": "2026-12-02",
      "sessions": 1,
      "messages": 2,
      "input_tokens": 3000,
      "output_tokens": 600,
      "cache_read_tokens": 500,
      "cache_write_tokens": 0,
      "cost_usd": 0.009813
    },
    {
      "day": "2026-12-03",
      "sessions": 2,
      "messages": 6,
      "input_tokens": 800,
      "output_tokens": 250,
      "cache_read_tokens": 100,
      "cache_write_tokens": 0,
      "cost_usd": 0.003531
    }
  ]
}
```

### Copy-Paste Agent Prompt

```text
When looking up prior decisions, fixes, or SQL/code snippets across past AI coding sessions:
1. Run `agentlog index --json` (if the index may be stale).
2. Run `agentlog search "<keywords>" --limit 10 --json` (optionally add `--tool`, `--project`, `--since`, `--until`).
3. Parse `hits[*].snippet` and `hits[*].code_blocks` for exact context, and `hits[*].file` if you need the source transcript path.
```

---

## Custom Pricing

Pricing values are expressed in **USD per 1,000,000 tokens**. Built-in estimates are included for common models (`claude-sonnet-4-5`, `gpt-5-codex`, `gemini-2.5-pro`); models not present in the active pricing table fall back to `$0.00` without failing. Override with `--pricing`:

```json
{
  "claude-sonnet-4-5": {"input": 3.0, "output": 15.0, "cache_read": 0.3, "cache_write": 3.75},
  "gpt-5-codex": {"input": 1.25, "output": 10.0, "cache_read": 0.125, "cache_write": 0.0},
  "gemini-2.5-pro": {"input": 1.25, "output": 10.0, "cache_read": 0.31, "cache_write": 0.0}
}
```

> Costs are estimates for personal tracking and may differ from official provider invoices.

---

## Privacy & Security

- **100% local & offline:** No uploads, no telemetry, no outbound network requests of any kind.
- **Read-only source logs:** `agentlog` opens your session transcripts read-only and never modifies or deletes them.
- **Loopback-only web UI:** `agentlog web` refuses to bind non-loopback addresses (only `127.0.0.1`, `localhost`, and `::1` are permitted) and serves a self-contained HTML page (`<meta name="viewport">`, inline `<style>`, `<mark>` match highlighting, friendly empty states such as `No matches` / `No results`, visible `fetch` error feedback, and JSON `404` responses on unknown routes) with no external CDN assets.
- **Zero third-party dependencies:** Easy to audit; runs purely on Python 3.11+ standard library modules.

---

## Development

```bash
python -m agentlog --help
python acceptance/run_ac.py
python acceptance/run_release_ac.py
python acceptance/run_ux_ac.py
python -m unittest discover -s tests
```

## License

MIT License — see [LICENSE](LICENSE).
