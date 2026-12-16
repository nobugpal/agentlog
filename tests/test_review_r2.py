"""R2 review fix regression tests: F1..F6."""
from __future__ import annotations

import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_cli(*args: str, cwd: Path | None = None, env_extra: dict | None = None, timeout: int = 60):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONIOENCODING"] = "utf-8"
    if env_extra:
        env.update(env_extra)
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


def run_cli_bytes(*args: str, env_extra: dict | None = None, timeout: int = 60) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "agentlog", *args],
        cwd=str(ROOT),
        capture_output=True,
        env=env,
        timeout=timeout,
    )


def usage_line(session_id: str, text: str, usage_raw: str, ts: str = "2026-12-01T00:00:00Z") -> str:
    return (
        '{"type":"assistant","sessionId":"' + session_id + '","cwd":"/proj",'
        '"timestamp":"' + ts + '","message":{"id":"' + session_id + '-m","role":"assistant",'
        '"model":"claude-sonnet-4-5","content":[{"type":"text","text":"' + text + '"}],'
        '"usage":' + usage_raw + "}}"
    )


class ReviewR2Test(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="agentlog-r2-")
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # F1: malformed / out-of-range usage values must not abort indexing.
    def test_f1_malformed_usage_values_tolerated(self) -> None:
        src = self.tmp / "src"
        src.mkdir()
        bad_usages = {
            "inf.jsonl": '{"input_tokens": 1e400, "output_tokens": 0}',
            "bigint.jsonl": '{"input_tokens": 9223372036854775808, "output_tokens": 0}',
            "nan.jsonl": '{"input_tokens": NaN, "output_tokens": 0}',
            "infinity.jsonl": '{"input_tokens": Infinity, "output_tokens": 0}',
        }
        for name, usage_raw in bad_usages.items():
            (src / name).write_text(usage_line(name, f"bad usage marker {name}", usage_raw) + "\n", encoding="utf-8")
        (src / "good.jsonl").write_text(
            usage_line("good", "goodfile marker zeta", '{"input_tokens": 10, "output_tokens": 5}') + "\n",
            encoding="utf-8",
        )
        db = self.tmp / "f1.db"
        proc = run_cli("index", "--source", str(src), "--db", str(db), "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        idx = json.loads(proc.stdout)
        self.assertEqual(idx["sessions"], 5)
        self.assertEqual(idx["messages"], 5)

        hit = run_cli("search", "goodfile", "--db", str(db), "--json")
        self.assertEqual(hit.returncode, 0, hit.stderr)
        self.assertEqual(json.loads(hit.stdout)["count"], 1)

        stats = run_cli("stats", "--db", str(db), "--json")
        self.assertEqual(stats.returncode, 0, stats.stderr)
        totals = json.loads(stats.stdout)["totals"]
        self.assertEqual((totals["input_tokens"], totals["output_tokens"]), (10, 5))

    # F2: JSON output must always be UTF-8 bytes even under a non-UTF-8 stdout encoding.
    def test_f2_json_output_utf8_under_cp1252(self) -> None:
        src = self.tmp / "src"
        src.mkdir()
        line = (
            '{"type":"user","sessionId":"zh","cwd":"/项目/中文路径","timestamp":"2026-12-01T00:00:00Z",'
            '"message":{"role":"user","content":"中文检索标记 订单查询"}}'
        )
        (src / "zh.jsonl").write_text(line + "\n", encoding="utf-8")
        db = self.tmp / "f2.db"
        idx = run_cli("index", "--source", str(src), "--db", str(db), "--json")
        self.assertEqual(idx.returncode, 0, idx.stderr)

        proc = run_cli_bytes("search", "中文检索标记", "--db", str(db), "--json", env_extra={"PYTHONIOENCODING": "cp1252"})
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        self.assertIn("中文检索标记".encode("utf-8"), proc.stdout)
        self.assertIn("/项目/中文路径".encode("utf-8"), proc.stdout)
        data = json.loads(proc.stdout.decode("utf-8"))
        self.assertEqual(data["count"], 1)
        self.assertIn("中文检索标记", data["hits"][0]["snippet"])
        self.assertEqual(data["hits"][0]["project"], "/项目/中文路径")

        stats = run_cli_bytes("stats", "--db", str(db), "--json", env_extra={"PYTHONIOENCODING": "cp1252"})
        self.assertEqual(stats.returncode, 0, stats.stderr.decode("utf-8", "replace"))
        self.assertIn("/项目/中文路径".encode("utf-8"), stats.stdout)
        self.assertEqual(json.loads(stats.stdout.decode("utf-8"))["totals"]["sessions"], 1)

    # F3: --host ::1 must serve over IPv6 loopback.
    def test_f3_ipv6_loopback_host(self) -> None:
        db = self.tmp / "f3.db"
        run_cli("index", "--source", str(self.tmp), "--db", str(db), "--json")
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.Popen(
            [sys.executable, "-m", "agentlog", "web", "--db", str(db), "--host", "::1", "--port", "0"],
            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", env=env,
        )
        box: list[str] = []
        try:
            th = threading.Thread(target=lambda: box.append(proc.stdout.readline()), daemon=True)
            th.start()
            th.join(15)
            first = box[0].strip() if box else ""
            match = re.search(r"agentlog web:\s*http://\[::1\]:(\d+)", first)
            if not match:
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass
                stderr = proc.stderr.read() if proc.stderr else ""
                self.skipTest(f"IPv6 loopback unavailable on this host: first={first!r} stderr={stderr.strip()!r}")
            port = int(match.group(1))
            conn = http.client.HTTPConnection("::1", port, timeout=10)
            try:
                conn.request("GET", "/")
                resp = conn.getresponse()
                body = resp.read().decode("utf-8", "replace")
                self.assertEqual(resp.status, 200)
                self.assertIn("<title", body.lower())
            finally:
                conn.close()
        finally:
            try:
                proc.terminate()
                proc.wait(timeout=10)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    stream.close()

        bad = run_cli("web", "--db", str(db), "--host", "0.0.0.0", "--port", "0")
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("loopback", bad.stderr.lower())

    # F4: --limit range validation (CLI exit 2, web clamps safely).
    def test_f4_limit_overflow_rejected(self) -> None:
        db = self.tmp / "f4.db"
        run_cli("index", "--source", str(self.tmp), "--db", str(db), "--json")
        for bad_limit in ("9223372036854775808", "0", "-5", "1000001"):
            proc = run_cli("search", "x", "--db", str(db), "--limit", bad_limit, "--json")
            self.assertEqual(proc.returncode, 2, f"limit={bad_limit} rc={proc.returncode} err={proc.stderr}")
            self.assertEqual(proc.stdout, "")
            self.assertIn("--limit", proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)

        from agentlog.search import search_messages

        result = search_messages(str(db), "x", limit=9223372036854775808)
        self.assertEqual(result["hits"], [])
        self.assertEqual(search_messages(str(db), "x", limit=-1)["hits"], [])

    # F5: bad pricing field types produce a readable error, not a traceback.
    def test_f5_bad_pricing_field_type(self) -> None:
        db = self.tmp / "f5.db"
        run_cli("index", "--source", str(self.tmp), "--db", str(db), "--json")
        bad = self.tmp / "bad-pricing.json"
        bad.write_text(json.dumps({"claude-sonnet-4-5": {"input": "abc", "output": 1}}), encoding="utf-8")
        proc = run_cli("stats", "--db", str(db), "--pricing", str(bad), "--json")
        self.assertIn(proc.returncode, (1, 2))
        self.assertEqual(proc.stdout, "")
        self.assertNotIn("Traceback", proc.stderr)
        self.assertIn("bad-pricing.json", proc.stderr)
        self.assertIn("claude-sonnet-4-5", proc.stderr)
        self.assertIn("input", proc.stderr)

        huge = self.tmp / "huge-pricing.json"
        huge.write_text('{"m": {"input": 1' + "0" * 400 + '}}', encoding="utf-8")
        proc = run_cli("stats", "--db", str(db), "--pricing", str(huge), "--json")
        self.assertIn(proc.returncode, (1, 2))
        self.assertEqual(proc.stdout, "")
        self.assertNotIn("Traceback", proc.stderr)
        self.assertIn("huge-pricing.json", proc.stderr)

        not_obj = self.tmp / "list-pricing.json"
        not_obj.write_text("[1, 2, 3]", encoding="utf-8")
        proc = run_cli("stats", "--db", str(db), "--pricing", str(not_obj), "--json")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, "")
        self.assertNotIn("Traceback", proc.stderr)

    # F6: invalid --since/--until must be rejected with exit 2.
    def test_f6_invalid_date_bounds_rejected(self) -> None:
        src = self.tmp / "src"
        src.mkdir()
        (src / "a.jsonl").write_text(
            usage_line("d1", "date bound marker", '{"input_tokens": 1}', ts="2026-12-02T10:00:00Z") + "\n",
            encoding="utf-8",
        )
        db = self.tmp / "f6.db"
        self.assertEqual(run_cli("index", "--source", str(src), "--db", str(db), "--json").returncode, 0)

        for flag, value in (("--since", "bad-date"), ("--until", "2026-13-40"), ("--since", "2026-12-02T99:00:00Z")):
            proc = run_cli("search", "date", "--db", str(db), flag, value, "--json")
            self.assertEqual(proc.returncode, 2, f"{flag} {value}: rc={proc.returncode} err={proc.stderr}")
            self.assertEqual(proc.stdout, "")
            self.assertIn("invalid date", proc.stderr.lower())
            self.assertNotIn("Traceback", proc.stderr)

        ok = run_cli("search", "date", "--db", str(db), "--since", "2026-12-02", "--until", "2026-12-02", "--json")
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(json.loads(ok.stdout)["count"], 1)
        ok_iso = run_cli("search", "date", "--db", str(db), "--since", "2026-12-02T00:00:00Z", "--json")
        self.assertEqual(ok_iso.returncode, 0, ok_iso.stderr)
        self.assertEqual(json.loads(ok_iso.stdout)["count"], 1)


if __name__ == "__main__":
    unittest.main()
