"""Local single-page web dashboard (loopback only, no external resources)."""
from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .pricing import DEFAULT_PRICING
from .search import search_messages
from .stats import compute_stats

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
  <button type="submit">Search</button>
</form>
<div id="status" class="sub"></div>
<div id="results"></div>
<h2>Stats</h2>
<div id="stats">Loading…</div>
<script>
const form = document.getElementById('search-form');
const results = document.getElementById('results');
const statusEl = document.getElementById('status');
function esc(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}
function snippetHtml(s) {
  return esc(s).replace(/&lt;mark&gt;/g, '<mark>').replace(/&lt;\\/mark&gt;/g, '</mark>');
}
async function runSearch() {
  const params = new URLSearchParams();
  for (const el of form.elements) {
    if (el.name && el.value.trim()) params.set(el.name, el.value.trim());
  }
  statusEl.textContent = 'Searching…';
  const resp = await fetch('/api/search?' + params.toString());
  const data = await resp.json();
  statusEl.textContent = data.count + ' hit(s) for ' + JSON.stringify(data.query);
  results.innerHTML = data.hits.map(h =>
    '<div class="hit"><div class="meta">[' + esc(h.tool) + '] ' + esc(h.timestamp) +
    ' · ' + esc(h.role) + ' · ' + esc(h.project) + '</div><div class="snippet">' +
    snippetHtml(h.snippet) + '</div>' +
    (h.code_blocks || []).map(b => '<pre>' + esc(b) + '</pre>').join('') +
    '</div>'
  ).join('');
}
form.addEventListener('submit', ev => { ev.preventDefault(); runSearch(); });
async function loadStats() {
  const resp = await fetch('/api/stats');
  const data = await resp.json();
  const rows = data.by_tool.map(t =>
    '<tr><td>' + esc(t.tool) + '</td><td>' + t.sessions + '</td><td>' + t.messages +
    '</td><td>' + t.input_tokens + '</td><td>' + t.output_tokens +
    '</td><td>$' + Number(t.cost_usd).toFixed(6) + '</td></tr>'
  ).join('');
  document.getElementById('stats').innerHTML =
    '<table><thead><tr><th>tool</th><th>sessions</th><th>messages</th><th>input</th>' +
    '<th>output</th><th>est. cost</th></tr></thead><tbody>' + rows + '</tbody></table>' +
    '<p class="sub">Total estimated cost: $' + Number(data.totals.cost_usd).toFixed(6) +
    ' · ' + data.totals.sessions + ' sessions · ' + data.totals.messages + ' messages</p>';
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
                payload = search_messages(
                    db_path,
                    one("q") or "",
                    tool=one("tool") or None,
                    project=one("project") or None,
                    since=one("since") or None,
                    until=one("until") or None,
                    limit=limit,
                )
                self._send(200, json.dumps(payload, ensure_ascii=False), "application/json; charset=utf-8")
                return
            if parsed.path == "/api/stats":
                payload = compute_stats(db_path, DEFAULT_PRICING)
                self._send(200, json.dumps(payload, ensure_ascii=False), "application/json; charset=utf-8")
                return
            self._send(404, "not found", "text/plain; charset=utf-8")

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            pass

    return Handler


def run_web(db_path: str, host: str = "127.0.0.1", port: int = 8765) -> int:
    """Serve the dashboard on a loopback address only."""
    if host not in ("127.0.0.1", "localhost", "::1"):
        print(
            f"error: host {host!r} is not a loopback address; agentlog web only binds loopback",
            file=sys.stderr,
            flush=True,
        )
        return 2
    bind_host = "::1" if host == "::1" else "127.0.0.1"
    server = ThreadingHTTPServer((bind_host, int(port)), make_handler(db_path))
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
