"""Local single-page web dashboard (loopback only, no external resources)."""
from __future__ import annotations

import json
import socket
import sqlite3
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .pricing import DEFAULT_PRICING
from .search import search_messages
from .stats import compute_stats
from .style import Theme, emit

INDEX_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>agentlog — Local Session Search &amp; Cost Dashboard</title>
<style>
  :root { color-scheme: light dark; --border: #8884; --muted: #888; }
  * { box-sizing: border-box; }
  body { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; margin: 0; padding: 24px; max-width: 980px; margin-inline: auto; }
  h1 { font-size: 1.4rem; margin: 0 0 4px; }
  .sub { color: var(--muted); margin: 0 0 20px; font-size: .85rem; }
  form { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 16px; }
  input, select, button { font: inherit; padding: 8px 10px; border: 1px solid var(--border); border-radius: 6px; background: transparent; }
  input[name=q] { flex: 1 1 260px; }
  button { cursor: pointer; }
  .hit { border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; margin-bottom: 10px; }
  .meta { color: var(--muted); font-size: .8rem; margin-bottom: 4px; }
  .snippet { white-space: pre-wrap; word-break: break-word; }
  .empty { color: var(--muted); padding: 12px 0; }
  .error { color: #c0392b; padding: 12px 0; }
  mark { background: #ffd54f; color: #111; border-radius: 2px; }
  pre { border: 1px solid var(--border); border-radius: 6px; padding: 8px; overflow: auto; }
  table { border-collapse: collapse; width: 100%; font-size: .85rem; }
  th, td { border-bottom: 1px solid var(--border); padding: 6px 8px; text-align: right; }
  th:first-child, td:first-child { text-align: left; }
  h2 { font-size: 1rem; margin: 24px 0 8px; }
</style>
</head>
<body>
<h1>agentlog</h1>
<p class="sub">100% local &amp; offline — search your AI coding sessions and estimate token cost.</p>
<form id="search-form">
  <input name="q" id="q" placeholder="Search messages, code, commands..." autofocus>
  <select name="tool" id="tool">
    <option value="">all tools</option>
    <option>claude</option><option>codex</option><option>gemini</option><option>aider</option>
  </select>
  <input name="project" id="project" placeholder="project contains">
  <input name="since" id="since" placeholder="since YYYY-MM-DD">
  <input name="until" id="until" placeholder="until YYYY-MM-DD">
  <input name="limit" id="limit" type="number" min="0" placeholder="limit (default 20)">
  <button type="submit">Search</button>
</form>
<div id="status" class="sub"></div>
<div id="results"><p class="empty">No matches yet — type a query above to search your sessions.</p></div>
<h2>Stats</h2>
<div id="stats">Loading…</div>
<script>
const form = document.getElementById('search-form');
const results = document.getElementById('results');
const statusEl = document.getElementById('status');
function esc(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}
function snippetHtml(s) {
  return esc(s).replace(/&lt;mark&gt;/g, '<mark>').replace(/&lt;\\/mark&gt;/g, '</mark>');
}
async function getJson(url) {
  const resp = await fetch(url);
  if (!resp.ok) throw new Error('HTTP ' + resp.status);
  return resp.json();
}
async function runSearch() {
  const params = new URLSearchParams();
  for (const el of form.elements) {
    if (el.name && el.value.trim()) params.set(el.name, el.value.trim());
  }
  statusEl.textContent = 'Searching…';
  try {
    const data = await getJson('/api/search?' + params.toString());
    if (!data.hits || data.hits.length === 0) {
      statusEl.textContent = '0 hits for ' + JSON.stringify(data.query);
      results.innerHTML = '<p class="empty">No matches for ' + esc(JSON.stringify(data.query)) +
        '. Try different keywords or clear filters.</p>';
      return;
    }
    statusEl.textContent = data.count + ' hit(s) for ' + JSON.stringify(data.query);
    results.innerHTML = data.hits.map(h =>
      '<div class="hit"><div class="meta">[' + esc(h.tool) + '] ' + esc(h.timestamp) +
      ' · ' + esc(h.role) + ' · ' + esc(h.project) + '</div><div class="snippet">' +
      snippetHtml(h.snippet) + '</div>' +
      (h.code_blocks || []).map(b => '<pre>' + esc(b) + '</pre>').join('') +
      '</div>'
    ).join('');
  } catch (err) {
    statusEl.textContent = 'Search failed: ' + err.message;
    results.innerHTML = '<p class="error">Search failed: ' + esc(err.message) + '</p>';
  }
}
form.addEventListener('submit', ev => { ev.preventDefault(); runSearch(); });
async function loadStats() {
  const statsEl = document.getElementById('stats');
  try {
    const data = await getJson('/api/stats');
    const rows = data.by_tool.map(t =>
      '<tr><td>' + esc(t.tool) + '</td><td>' + esc(t.sessions) + '</td><td>' + esc(t.messages) +
      '</td><td>' + esc(t.input_tokens) + '</td><td>' + esc(t.output_tokens) +
      '</td><td>$' + Number(t.cost_usd).toFixed(6) + '</td></tr>'
    ).join('');
    statsEl.innerHTML =
      '<table><thead><tr><th>tool</th><th>sessions</th><th>messages</th><th>input</th>' +
      '<th>output</th><th>est. cost</th></tr></thead><tbody>' + rows + '</tbody></table>' +
      '<p class="sub">Total estimated cost: $' + Number(data.totals.cost_usd).toFixed(6) +
      ' · ' + esc(data.totals.sessions) + ' sessions · ' + esc(data.totals.messages) + ' messages</p>';
  } catch (err) {
    statsEl.textContent = 'Failed to load stats: ' + err.message;
  }
}
loadStats();
</script>
</body>
</html>
"""


def make_handler(db_path: str):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: str, content_type: str) -> None:
            data = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path == "/":
                self._send(200, INDEX_HTML, "text/html; charset=utf-8")
                return
            if parsed.path == "/api/search":
                qs = parse_qs(parsed.query)

                def one(name: str) -> str | None:
                    vals = qs.get(name)
                    return vals[0] if vals else None

                limit_raw = one("limit")
                try:
                    limit = int(limit_raw) if limit_raw else 20
                except ValueError:
                    limit = 20
                try:
                    payload = search_messages(
                        db_path,
                        one("q") or "",
                        tool=one("tool") or None,
                        project=one("project") or None,
                        since=one("since") or None,
                        until=one("until") or None,
                        limit=limit,
                    )
                except ValueError as exc:
                    self._send(400, json.dumps({"error": str(exc)}), "application/json; charset=utf-8")
                    return
                except (sqlite3.Error, OSError) as exc:
                    self._send(500, json.dumps({"error": str(exc)}), "application/json; charset=utf-8")
                    return
                self._send(
                    200,
                    json.dumps(payload, ensure_ascii=False, allow_nan=False),
                    "application/json; charset=utf-8",
                )
                return
            if parsed.path == "/api/stats":
                try:
                    payload = compute_stats(db_path, DEFAULT_PRICING)
                except ValueError as exc:
                    self._send(500, json.dumps({"error": str(exc)}), "application/json; charset=utf-8")
                    return
                except (sqlite3.Error, OSError) as exc:
                    self._send(500, json.dumps({"error": str(exc)}), "application/json; charset=utf-8")
                    return
                self._send(
                    200,
                    json.dumps(payload, ensure_ascii=False, allow_nan=False),
                    "application/json; charset=utf-8",
                )
                return
            self._send(
                404,
                json.dumps({"error": "not found", "path": parsed.path}),
                "application/json; charset=utf-8",
            )

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            pass

    return Handler


class _IPv6ThreadingHTTPServer(ThreadingHTTPServer):
    address_family = socket.AF_INET6


def _web_error(message: str, hint: str, color: str = "auto") -> int:
    theme = Theme(color)
    emit(sys.stderr, f"{theme.error()} {message}\n{hint}\n")
    return 2


def run_web(db_path: str, host: str = "127.0.0.1", port: int = 8765, color: str = "auto") -> int:
    """Serve the dashboard on a loopback address only."""
    if host not in ("127.0.0.1", "localhost", "::1"):
        return _web_error(
            f"host {host!r} is not a loopback address; agentlog web only binds loopback",
            "Try: agentlog web --host 127.0.0.1 (or --host ::1)",
            color,
        )
    if not isinstance(port, int) or not 0 <= port <= 65535:
        return _web_error(
            f"invalid port {port!r}; expected an integer in 0..65535",
            "Try: agentlog web --port 8000 (or --port 0 to let the OS pick a free port)",
            color,
        )
    bind_host = "::1" if host == "::1" else "127.0.0.1"
    server_cls = _IPv6ThreadingHTTPServer if bind_host == "::1" else ThreadingHTTPServer
    try:
        server = server_cls((bind_host, int(port)), make_handler(db_path))
    except OSError as exc:
        return _web_error(
            f"cannot bind {bind_host}:{port}: {exc}",
            "Try: agentlog web --port 0 to pick a free port, or stop the process using that port",
            color,
        )
    actual_port = server.server_address[1]
    display_host = f"[{bind_host}]" if ":" in bind_host else bind_host
    print(f"agentlog web: http://{display_host}:{actual_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
