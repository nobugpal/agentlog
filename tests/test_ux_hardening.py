"""R2 round 3 regression tests (H1-H4)."""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "acceptance" / "fixtures" / "sources"


def run_cli(*args: str, env_extra: dict | None = None, timeout: int = 60):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONIOENCODING"] = "utf-8"
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "agentlog", *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=timeout,
    )


def run_cli_bytes(*args: str, env_extra: dict | None = None, timeout: int = 60) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONIOENCODING"] = "utf-8"
    if extra := env_extra:
        env.update(extra)
    return subprocess.run(
        [sys.executable, "-m", "agentlog", *args],
        cwd=str(ROOT),
        capture_output=True,
        env=env,
        timeout=timeout,
    )


class Round3Test(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="agentlog-h-")
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # H1: source-log ANSI/control bytes never reach human output as raw ESC.
    def test_h1_control_chars_sanitized_in_human_output(self) -> None:
        src = self.tmp / "src"
        src.mkdir()
        line = {
            "type": "assistant",
            "sessionId": "esc1",
            "cwd": "/proj/\x1b[31mred\x1b[0m",
            "timestamp": "2026-12-01T00:00:00Z",
            "message": {
                "id": "esc1-m",
                "role": "assistant",
                "model": "claude-sonnet-4-5",
                "content": [{"type": "text", "text": "safe \x1b[32mgreen\x1b[0m \x07bell end"}],
                "usage": {"input_tokens": 10, "output_tokens": 5},
            },
        }
        (src / "esc.jsonl").write_text(json.dumps(line) + "\n", encoding="utf-8")
        db = str(self.tmp / "h1.db")
        self.assertEqual(run_cli("index", "--source", str(src), "--db", db, "--json").returncode, 0)

        never = run_cli("--color", "never", "search", "safe", "--db", db)
        self.assertEqual(never.returncode, 0, never.stderr)
        self.assertIn("green", never.stdout)
        self.assertNotIn("\x1b", never.stdout)
        self.assertNotIn("\x07", never.stdout)

        pipe = run_cli("search", "safe", "--db", db)
        self.assertEqual(pipe.returncode, 0, pipe.stderr)
        self.assertNotIn("\x1b", pipe.stdout)
        self.assertNotIn("\x07", pipe.stdout)
        self.assertIn("green", pipe.stdout)

        stats_human = run_cli("--color", "never", "stats", "--db", db)
        self.assertEqual(stats_human.returncode, 0, stats_human.stderr)
        self.assertNotIn("\x1b", stats_human.stdout)

        always = run_cli("--color", "always", "search", "safe", "--db", db)
        self.assertEqual(always.returncode, 0, always.stderr)
        self.assertIn("\x1b[1;33m", always.stdout)  # our own highlight style
        self.assertNotIn("\x1b[32m", always.stdout)  # source payload stripped
        self.assertNotIn("\x1b[31m", always.stdout)  # source project stripped
        self.assertNotIn("\x07", always.stdout)
        # Every ESC in styled output belongs to our own SGR codes.
        stripped = always.stdout.replace("\x1b[0m", "").replace("\x1b[1;33m", "")
        stripped = stripped.replace("\x1b[1m", "").replace("\x1b[2m", "").replace("\x1b[36m", "")
        self.assertNotIn("\x1b", stripped)

        raw = run_cli_bytes("search", "safe", "--db", db, "--json")
        self.assertEqual(raw.returncode, 0, raw.stderr.decode("utf-8", "replace"))
        self.assertNotIn(b"\x1b", raw.stdout)
        data = json.loads(raw.stdout.decode("utf-8"))
        self.assertEqual(data["count"], 1)
        self.assertIn("\x1b[32m", data["hits"][0]["snippet"])
        self.assertIn("green", data["hits"][0]["snippet"])
        self.assertIn("\x1b[31mred\x1b[0m", data["hits"][0]["project"])

    # H2: timestamp UTC conversion overflow must not abort indexing.
    def test_h2_timestamp_overflow_tolerated(self) -> None:
        src = self.tmp / "src"
        src.mkdir()
        bad = {
            "type": "assistant",
            "sessionId": "ovf",
            "cwd": "/proj",
            "timestamp": "0001-01-01T00:00:00+01:00",
            "message": {
                "id": "ovf-m",
                "role": "assistant",
                "model": "claude-sonnet-4-5",
                "content": [{"type": "text", "text": "overflow date marker"}],
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        }
        (src / "bad-ts.jsonl").write_text(json.dumps(bad) + "\n", encoding="utf-8")
        good = {
            "type": "user",
            "sessionId": "ok",
            "cwd": "/proj",
            "timestamp": "2026-12-02T00:00:00Z",
            "message": {"role": "user", "content": "after overflow marker"},
        }
        (src / "good.jsonl").write_text(json.dumps(good) + "\n", encoding="utf-8")

        db = str(self.tmp / "h2.db")
        proc = run_cli("index", "--source", str(src), "--db", db, "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        idx = json.loads(proc.stdout)
        self.assertGreaterEqual(idx["warnings"], 1)
        self.assertEqual(idx["sessions"], 2)

        for token in ("overflow", "after"):
            hit = run_cli("search", token, "--db", db, "--json")
            self.assertEqual(hit.returncode, 0, hit.stderr)
            self.assertGreaterEqual(json.loads(hit.stdout)["count"], 1)
        self.assertEqual(run_cli("stats", "--db", db, "--json").returncode, 0)

    # H3: index --json is exactly the frozen three-field contract.
    def test_h3_index_json_exact_three_fields(self) -> None:
        db = str(self.tmp / "h3.db")
        proc = run_cli("index", "--source", str(FIXTURES), "--db", db, "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), '{"sessions": 4, "messages": 10, "warnings": 1}')
        data = json.loads(proc.stdout)
        self.assertEqual(set(data), {"sessions", "messages", "warnings"})

        human = run_cli("index", "--source", str(FIXTURES), "--db", db)
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertIn("files", human.stdout.lower())

    # H4: web port/bind errors include next-step guidance; exit 2.
    def test_h4_web_error_guidance(self) -> None:
        db = str(self.tmp / "h4.db")
        always = run_cli("--color", "always", "web", "--db", db, "--port", "70000")
        self.assertEqual(always.returncode, 2)
        self.assertIn("✖", always.stderr)
        self.assertIn("invalid port", always.stderr.lower())
        self.assertIn("Try:", always.stderr)

        plain = run_cli("web", "--db", db, "--port", "70000")
        self.assertEqual(plain.returncode, 2)
        self.assertIn("[error]", plain.stderr)
        self.assertIn("Try:", plain.stderr)

        bad_host = run_cli("--color", "always", "web", "--db", db, "--host", "0.0.0.0", "--port", "0")
        self.assertEqual(bad_host.returncode, 2)
        self.assertIn("✖", bad_host.stderr)
        self.assertIn("loopback", bad_host.stderr.lower())
        self.assertIn("Try:", bad_host.stderr)

        from agentlog import web as webmod

        err = io.StringIO()
        with mock.patch.object(webmod, "_IPv6ThreadingHTTPServer", side_effect=OSError("address in use")):
            with contextlib.redirect_stderr(err):
                rc = webmod.run_web(db, host="::1", port=0, color="always")
        self.assertEqual(rc, 2)
        self.assertIn("cannot bind", err.getvalue().lower())
        self.assertIn("Try:", err.getvalue())


if __name__ == "__main__":
    unittest.main()
