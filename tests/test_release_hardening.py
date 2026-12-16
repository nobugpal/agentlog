"""Design-review regression tests: CLI, tolerance, packaging metadata, web dashboard."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import tomllib
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_cli(*args: str, cwd: Path | None = None, timeout: int = 60) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "agentlog", *args],
        cwd=str(cwd or ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=timeout,
    )


def claude_line(
    session_id: str,
    cwd: str,
    text: str,
    ts: str = "2026-12-01T10:00:00.000Z",
    model: str = "claude-sonnet-4-5",
    usage: dict | None = None,
    mid: str | None = None,
) -> str:
    msg: dict = {"role": "assistant", "content": [{"type": "text", "text": text}]}
    if model is not None:
        msg["model"] = model
    if usage is not None:
        msg["usage"] = usage
    if mid:
        msg["id"] = mid
    return json.dumps(
        {"type": "assistant", "sessionId": session_id, "cwd": cwd, "timestamp": ts, "message": msg}
    )


class CliContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="agentlog-rh-")
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_version_flag_matches_pyproject(self) -> None:
        import agentlog

        version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        self.assertEqual(agentlog.__version__, version)
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        for flag in ("--version", "-V"):
            proc = run_cli(flag)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout, f"agentlog {version}\n")
            self.assertEqual(proc.stderr, "")

    def test_help_lists_commands_and_arguments(self) -> None:
        main_help = run_cli("--help")
        self.assertEqual(main_help.returncode, 0)
        for word in ("index", "search", "stats", "web", "--version", "-V"):
            self.assertIn(word, main_help.stdout)
        expected = {
            "index": ("--source", "--db", "--json"),
            "search": ("--tool", "--project", "--since", "--until", "--limit", "--db", "--json"),
            "stats": ("--db", "--pricing", "--json"),
            "web": ("--db", "--port", "--host"),
        }
        for cmd, flags in expected.items():
            proc = run_cli(cmd, "--help")
            self.assertEqual(proc.returncode, 0, f"{cmd} --help failed: {proc.stderr}")
            for flag in flags:
                self.assertIn(flag, proc.stdout, f"{cmd} help missing {flag}")

    def test_missing_source_exit_1_stderr_only(self) -> None:
        proc = run_cli("index", "--source", str(self.tmp / "nope"), "--db", str(self.tmp / "i.db"), "--json")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, "")
        self.assertIn("not found", proc.stderr.lower())

    def test_negative_limit_rejected_with_exit_2(self) -> None:
        db = str(self.tmp / "i.db")
        run_cli("index", "--source", str(self.tmp), "--db", db, "--json")
        proc = run_cli("search", "x", "--db", db, "--limit", "-1", "--json")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertIn("--limit", proc.stderr)

    def test_bad_pricing_file_exit_1(self) -> None:
        bad = self.tmp / "bad-pricing.json"
        bad.write_text("{not json", encoding="utf-8")
        proc = run_cli("stats", "--db", str(self.tmp / "i.db"), "--pricing", str(bad), "--json")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, "")
        self.assertIn("pricing", proc.stderr.lower())

    def test_corrupt_database_exit_1(self) -> None:
        garbage = self.tmp / "garbage.db"
        garbage.write_bytes(b"this is definitely not a sqlite database")
        for cmd in (["search", "x"], ["stats"]):
            proc = run_cli(*cmd, "--db", str(garbage), "--json")
            self.assertEqual(proc.returncode, 1, f"{cmd}: {proc.stderr}")
            self.assertEqual(proc.stdout, "")
            self.assertIn("error", proc.stderr.lower())

    def test_index_json_stdout_clean_with_warnings(self) -> None:
        src = self.tmp / "src" / "claude" / "projects" / "p"
        src.mkdir(parents=True)
        (src / "a.jsonl").write_text(
            claude_line("s1", "/proj", "clean output token", usage={"input_tokens": 7}) + "\nnot json\n",
            encoding="utf-8",
        )
        proc = run_cli("index", "--source", str(self.tmp / "src"), "--db", str(self.tmp / "i.db"), "--json")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stderr, "")
        data = json.loads(proc.stdout)
        self.assertEqual(data["warnings"], 1)
        self.assertEqual(data["messages"], 1)


class ToleranceTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="agentlog-rh-")
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _index(self, src: Path, db: Path) -> dict:
        proc = run_cli("index", "--source", str(src), "--db", str(db), "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_unknown_model_costs_zero_with_and_without_pricing(self) -> None:
        src = self.tmp / "src" / "claude" / "projects" / "p"
        src.mkdir(parents=True)
        line = claude_line(
            "u1", "/tmp/unk", "unknown model fallback beta",
            ts="2026-12-06T00:00:00.000Z", model="mystery-model-9",
            usage={"input_tokens": 1000, "output_tokens": 500},
        )
        (src / "u.jsonl").write_text(line + "\n", encoding="utf-8")
        db = self.tmp / "u.db"
        self.assertEqual(self._index(self.tmp / "src", db)["sessions"], 1)

        pricing = self.tmp / "pricing.json"
        pricing.write_text(json.dumps({"claude-sonnet-4-5": {"input": 3.0, "output": 15.0}}), encoding="utf-8")
        for args in (["--pricing", str(pricing)], []):
            proc = run_cli("stats", "--db", str(db), *args, "--json")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data["totals"]["input_tokens"], 1000)
            self.assertEqual(data["totals"]["output_tokens"], 500)
            self.assertEqual(data["totals"]["cost_usd"], 0.0)

    def test_corrupt_inputs_tolerated_and_valid_rows_searchable(self) -> None:
        src = self.tmp / "src"
        cdir = src / "claude" / "projects" / "p1"
        cdir.mkdir(parents=True)
        valid = claude_line("s1", "/tmp/proj", "corrupt tolerance marker alpha")
        malformed_usage = claude_line(
            "s2", "/tmp/proj", "malformed usage marker gamma",
            usage={"input_tokens": "not-a-number", "output_tokens": {"bad": 1}},
        )
        blob = (json.dumps(json.loads(valid)) + "\n" + '{"broken": \n' + "not json at all\n").encode("utf-8")
        blob += b'\xff\xfe{"type":"user"}\n'
        (cdir / "s.jsonl").write_bytes(blob)
        (cdir / "bad-usage.jsonl").write_text(malformed_usage + "\n", encoding="utf-8")
        gdir = src / "gemini" / "tmp" / "x" / "chats"
        gdir.mkdir(parents=True)
        (gdir / "session-bad.json").write_text("{bad json", encoding="utf-8")
        (gdir / "session-list.json").write_text('{"messages": 42}', encoding="utf-8")
        (src / "notes.txt").write_text("unknown format file", encoding="utf-8")

        db = self.tmp / "c.db"
        idx = self._index(src, db)
        self.assertGreaterEqual(idx["warnings"], 3)
        self.assertGreaterEqual(idx["messages"], 2)

        proc = run_cli("search", "alpha", "--db", str(db), "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertGreaterEqual(json.loads(proc.stdout)["count"], 1)
        proc = run_cli("search", "gamma", "--db", str(db), "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["count"], 1)

    def test_utf8_bom_jsonl_parses(self) -> None:
        src = self.tmp / "src"
        src.mkdir()
        data = b"\xef\xbb\xbf" + (claude_line("b1", "/proj/bom", "bom marker delta") + "\n").encode("utf-8")
        (src / "bom.jsonl").write_bytes(data)
        db = self.tmp / "b.db"
        idx = self._index(src, db)
        self.assertEqual((idx["sessions"], idx["messages"], idx["warnings"]), (1, 1, 0))

    def test_relative_and_unicode_paths(self) -> None:
        base = self.tmp / "agent log 测试 空间"
        src = base / "sources" / "claude" / "projects" / "p"
        src.mkdir(parents=True)
        (src / "s.jsonl").write_text(
            claude_line("r1", "/proj/rel", "relative unicode marker omega") + "\n", encoding="utf-8"
        )
        proc = run_cli("index", "--source", "sources", "--db", "db dir/rel.db", "--json", cwd=base)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["sessions"], 1)

        proc = run_cli("search", "omega", "--db", "db dir/rel.db", "--json", cwd=base)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        hits = json.loads(proc.stdout)["hits"]
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["tool"], "claude")

    def test_empty_directory(self) -> None:
        empty = self.tmp / "empty"
        empty.mkdir()
        db = self.tmp / "e.db"
        idx = self._index(empty, db)
        self.assertEqual(idx, {"sessions": 0, "messages": 0, "files": 0, "warnings": 0})
        proc = run_cli("search", "anything", "--db", str(db), "--json")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout)["count"], 0)


class WebDashboardTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="agentlog-rh-web-")
        self.tmp = Path(self._tmp.name)
        src = self.tmp / "src"
        cdir = src / "claude" / "projects" / "p1"
        cdir.mkdir(parents=True)
        (cdir / "a.jsonl").write_text(
            claude_line("w1", "<script>alert(1)</script>", "orders xss marker <img src=x onerror=alert(1)>",
                        ts="2026-12-01T10:00:00.000Z", usage={"input_tokens": 100, "output_tokens": 50})
            + "\n",
            encoding="utf-8",
        )
        cdir2 = src / "codex" / "sessions"
        cdir2.mkdir(parents=True)
        codex = {
            "type": "response_item",
            "timestamp": "2026-12-02T10:00:00.000Z",
            "payload": {"type": "message", "role": "user", "content": [{"text": "orders second hit"}]},
        }
        (cdir2 / "rollout-1.jsonl").write_text(json.dumps(codex) + "\n", encoding="utf-8")
        self.db = self.tmp / "web.db"
        proc = run_cli("index", "--source", str(src), "--db", str(self.db), "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.proc = None

    def tearDown(self) -> None:
        if self.proc is not None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=10)
            except Exception:  # noqa: BLE001
                try:
                    self.proc.kill()
                except Exception:  # noqa: BLE001
                    pass
            for stream in (self.proc.stdout, self.proc.stderr):
                if stream is not None:
                    stream.close()
        self._tmp.cleanup()

    def _start(self) -> str:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env["PYTHONIOENCODING"] = "utf-8"
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "agentlog", "web", "--db", str(self.db), "--port", "0"],
            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", env=env,
        )
        box: list[str] = []
        th = threading.Thread(target=lambda: box.append(self.proc.stdout.readline()), daemon=True)
        th.start()
        th.join(15)
        first = box[0].strip() if box else ""
        match = re.search(r"agentlog web:\s*http://127\.0\.0\.1:(\d+)", first)
        if not match:
            self.fail(f"no startup line: {first!r}")
        return f"http://127.0.0.1:{match.group(1)}"

    def _get(self, base: str, path: str) -> tuple[int, str, str]:
        with urllib.request.urlopen(base + path, timeout=10) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read().decode("utf-8", "replace")

    def test_dashboard_filters_404_self_contained_and_escaped(self) -> None:
        base = self._start()
        status, ctype, html = self._get(base, "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", ctype.lower())
        for needle in ("<title", "api/search", 'name="q"', 'name="tool"', 'name="project"',
                       'name="since"', 'name="until"', 'name="limit"', "esc("):
            self.assertIn(needle, html)
        # Self-contained: no external scripts/styles/links.
        self.assertNotRegex(html, r"https?://")
        self.assertNotIn("//cdn", html)
        # Dynamic fields must pass through esc() before innerHTML.
        for field in ("esc(h.tool)", "esc(h.timestamp)", "esc(h.project)", "esc(b)", "esc(t.tool)"):
            self.assertIn(field, html)
        self.assertIn(".replace(/</g, '&lt;')", html)

        _, _, body = self._get(base, "/api/search?q=orders&tool=claude&limit=1")
        data = json.loads(body)
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["hits"][0]["tool"], "claude")

        _, _, body = self._get(base, "/api/search?q=orders&project=script")
        self.assertEqual(json.loads(body)["count"], 1)

        _, _, body = self._get(base, "/api/search?q=orders&since=2026-12-02&until=2026-12-02")
        data = json.loads(body)
        self.assertGreaterEqual(data["count"], 1)
        self.assertTrue(all(h["tool"] == "codex" for h in data["hits"]))

        _, _, body = self._get(base, "/api/search?q=orders&limit=-1")
        self.assertEqual(json.loads(body)["count"], 0)

        status, _, body = self._get(base, "/api/search?q=orders&limit=9223372036854775808")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(json.loads(body)["count"], 1)

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get(base, "/api/search?q=orders&since=bad-date")
        self.assertEqual(ctx.exception.code, 400)
        err = json.loads(ctx.exception.read().decode("utf-8", "replace"))
        self.assertIn("invalid date", err["error"].lower())

        status, ctype, body = self._get(base, "/api/stats")
        self.assertEqual(status, 200)
        self.assertIn("application/json", ctype.lower())
        self.assertEqual(json.loads(body)["totals"]["input_tokens"], 100)

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get(base, "/definitely-not-a-route-xyz")
        self.assertEqual(ctx.exception.code, 404)

    def test_non_loopback_and_invalid_port_rejected(self) -> None:
        bad_host = run_cli("web", "--db", str(self.db), "--host", "0.0.0.0", "--port", "0")
        self.assertNotEqual(bad_host.returncode, 0)
        self.assertIn("loopback", bad_host.stderr.lower())
        bad_port = run_cli("web", "--db", str(self.db), "--port", "70000")
        self.assertEqual(bad_port.returncode, 2)
        self.assertIn("port", bad_port.stderr.lower())


if __name__ == "__main__":
    unittest.main()
