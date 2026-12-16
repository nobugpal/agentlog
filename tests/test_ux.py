"""UX spec v1 regression tests (U-01..U-12 behavior)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "acceptance" / "fixtures" / "sources"
PRICING = ROOT / "acceptance" / "pricing.json"
ANSI = "\x1b["


def run_cli(*args: str, env_extra: dict | None = None, encoding: str = "utf-8", timeout: int = 60):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env.pop("PYTHONIOENCODING", None)
    env.pop("NO_COLOR", None)
    env.pop("FORCE_COLOR", None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "agentlog", *args],
        cwd=str(ROOT), capture_output=True, text=True, encoding=encoding,
        errors="replace", env=env, timeout=timeout,
    )


class UxTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="agentlog-ux-")
        cls.tmp = Path(cls._tmp.name)
        cls.db = str(cls.tmp / "index.db")
        cls.empty_db = str(cls.tmp / "empty.db")
        empty = cls.tmp / "empty-src"
        empty.mkdir()
        cls.empty = empty
        run_cli("index", "--source", str(FIXTURES), "--db", cls.db, "--json")
        run_cli("index", "--source", str(empty), "--db", cls.empty_db, "--json")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    # U-01
    def test_u01_no_args_and_unknown_command_guidance(self) -> None:
        noarg = run_cli()
        self.assertEqual(noarg.returncode, 2)
        self.assertIn("usage", (noarg.stderr + noarg.stdout).lower())
        self.assertIn("agentlog index", noarg.stderr)
        self.assertIn("try:", noarg.stderr.lower())

        unknown = run_cli("frobnicate")
        self.assertEqual(unknown.returncode, 2)
        text = (unknown.stderr + unknown.stdout).lower()
        self.assertNotIn("traceback", text)
        self.assertTrue("try:" in text or "usage" in text)

    # U-02
    def test_u02_missing_source_guidance(self) -> None:
        proc = run_cli("index", "--source", str(self.tmp / "nope-dir"), "--db", self.db)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, "")
        low = proc.stderr.lower()
        self.assertIn("source not found", low)
        self.assertIn("try:", low)
        self.assertNotIn("traceback", low)

    # U-03
    def test_u03_invalid_date_guidance(self) -> None:
        proc = run_cli("search", "orders", "--db", self.db, "--since", "bad-date")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        low = proc.stderr.lower()
        self.assertIn("invalid date", low)
        self.assertIn("yyyy-mm-dd", low)
        self.assertIn("try:", low)
        self.assertNotIn("traceback", low)

    # U-04
    def test_u04_bad_pricing_guidance(self) -> None:
        bad = self.tmp / "bad-pricing.json"
        bad.write_text('{"claude-sonnet-4-5":{"input":"abc"}}', encoding="utf-8")
        proc = run_cli("stats", "--db", self.db, "--pricing", str(bad))
        self.assertIn(proc.returncode, (1, 2))
        self.assertEqual(proc.stdout, "")
        low = proc.stderr.lower()
        self.assertIn("input", low)
        self.assertIn("example:", low)
        self.assertNotIn("traceback", low)

    # U-05
    def test_u05_json_purity_under_forced_color(self) -> None:
        for args in (
            ("--color", "always", "index", "--source", str(FIXTURES), "--db", self.db, "--json"),
            ("--color", "always", "search", "orders", "--db", self.db, "--json"),
            ("--color", "always", "stats", "--db", self.db, "--pricing", str(PRICING), "--json"),
        ):
            proc = run_cli(*args, env_extra={"FORCE_COLOR": "1"})
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            self.assertIsInstance(data, dict)
            self.assertNotIn(ANSI, proc.stdout)
            for icon in ("✔", "⚠", "✖"):
                self.assertNotIn(icon, proc.stdout)
            self.assertNotIn("Infinity", proc.stdout)
            self.assertNotIn("NaN", proc.stdout)

    # U-06
    def test_u06_plain_non_tty_output(self) -> None:
        idx = run_cli("index", "--source", str(FIXTURES), "--db", self.db)
        self.assertEqual(idx.returncode, 0, idx.stderr)
        self.assertNotIn(ANSI, idx.stdout)
        low = idx.stdout.lower()
        for word in ("sessions", "files", "warnings", "elapsed", "messages"):
            self.assertIn(word, low)
        self.assertRegex(idx.stdout, r"\d+(\.\d+)?\s*(ms|s)\b")

        search = run_cli("search", "orders", "--db", self.db)
        self.assertEqual(search.returncode, 0, search.stderr)
        self.assertNotIn(ANSI, search.stdout)
        self.assertIn("orders", search.stdout.lower())
        self.assertNotIn("<mark>", search.stdout)

        stats = run_cli("stats", "--db", self.db, "--pricing", str(PRICING))
        self.assertEqual(stats.returncode, 0, stats.stderr)
        self.assertNotIn(ANSI, stats.stdout)
        self.assertIn("$", stats.stdout)
        self.assertIn("claude", stats.stdout.lower())

    # U-07
    def test_u07_no_color_and_color_never_disable_ansi(self) -> None:
        for extra in ({"NO_COLOR": "1"}, None):
            prefix = ("--color", "never") if extra is None else ()
            for args in (
                (*prefix, "index", "--source", str(FIXTURES), "--db", self.db),
                (*prefix, "search", "orders", "--db", self.db),
                (*prefix, "stats", "--db", self.db, "--pricing", str(PRICING)),
            ):
                proc = run_cli(*args, env_extra=extra)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertNotIn(ANSI, proc.stdout, f"args={args} extra={extra}")

    # U-08
    def test_u08_styled_color_output(self) -> None:
        idx = run_cli("--color", "always", "index", "--source", str(FIXTURES), "--db", self.db)
        self.assertEqual(idx.returncode, 0, idx.stderr)
        self.assertIn(ANSI, idx.stdout)
        self.assertIn("⚠", idx.stdout)
        self.assertIn("elapsed", idx.stdout.lower())

        empty = run_cli("--color", "always", "index", "--source", str(self.empty), "--db", self.empty_db)
        self.assertEqual(empty.returncode, 0, empty.stderr)
        self.assertIn("✔", empty.stdout)

        search = run_cli("--color", "always", "search", "orders", "--db", self.db, "--limit", "1")
        self.assertEqual(search.returncode, 0, search.stderr)
        self.assertIn(ANSI, search.stdout)
        self.assertIn("orders", search.stdout.lower())
        self.assertNotIn("<mark>", search.stdout)

        stats = run_cli("--color", "always", "stats", "--db", self.db, "--pricing", str(PRICING))
        self.assertEqual(stats.returncode, 0, stats.stderr)
        self.assertIn(ANSI, stats.stdout)
        self.assertIn("$", stats.stdout)
        self.assertIn("claude", stats.stdout.lower())

    # U-09
    def test_u09_legacy_windows_encodings(self) -> None:
        cp_idx = run_cli("index", "--source", str(FIXTURES), "--db", self.db,
                         env_extra={"PYTHONIOENCODING": "cp1252"}, encoding="cp1252")
        self.assertEqual(cp_idx.returncode, 0, cp_idx.stderr)
        self.assertNotIn("traceback", cp_idx.stderr.lower())
        self.assertIn("sessions", cp_idx.stdout.lower())
        self.assertIn("[warn]", cp_idx.stdout)
        self.assertNotIn("�", cp_idx.stdout)

        cp_search = run_cli("search", "orders", "--db", self.db,
                            env_extra={"PYTHONIOENCODING": "cp1252"}, encoding="cp1252")
        self.assertEqual(cp_search.returncode, 0, cp_search.stderr)
        self.assertIn("orders", cp_search.stdout.lower())

        asc_idx = run_cli("index", "--source", str(FIXTURES), "--db", self.db,
                          env_extra={"PYTHONIOENCODING": "ascii"}, encoding="ascii")
        self.assertEqual(asc_idx.returncode, 0, asc_idx.stderr)
        self.assertIn("sessions", asc_idx.stdout.lower())
        self.assertIn("[warn]", asc_idx.stdout)

    # U-10
    def test_u10_empty_search_tip(self) -> None:
        proc = run_cli("search", "zzz_no_such_token_qq", "--db", self.db)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        low = proc.stdout.lower()
        self.assertIn("no matches", low)
        self.assertIn("try:", low)

    # U-11
    def test_u11_help_examples(self) -> None:
        main_help = run_cli("--help")
        self.assertEqual(main_help.returncode, 0)
        low = main_help.stdout.lower()
        self.assertIn("examples:", low)
        for cmd in ("agentlog index", "agentlog search", "agentlog stats"):
            self.assertIn(cmd, main_help.stdout)
        for sub in ("index", "search", "stats", "web"):
            proc = run_cli(sub, "--help")
            self.assertEqual(proc.returncode, 0, f"{sub} --help failed")
            self.assertIn("examples:", proc.stdout.lower())
            self.assertIn(f"agentlog {sub}", proc.stdout)

    # U-12
    def test_u12_web_polish_and_contract(self) -> None:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.Popen(
            [sys.executable, "-m", "agentlog", "web", "--db", self.db, "--port", "0"],
            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", env=env,
        )
        try:
            box: list[str] = []
            th = threading.Thread(target=lambda: box.append(proc.stdout.readline()), daemon=True)
            th.start()
            th.join(15)
            first = box[0].strip() if box else ""
            match = re.search(r"agentlog web:\s*http://127\.0\.0\.1:(\d+)", first)
            self.assertIsNotNone(match, f"no startup line: {first!r}")
            base = f"http://127.0.0.1:{match.group(1)}"

            with urllib.request.urlopen(base + "/", timeout=10) as resp:
                status, ctype, html = resp.status, resp.headers.get("Content-Type", ""), resp.read().decode("utf-8", "replace")
            self.assertEqual(status, 200)
            self.assertIn("text/html", ctype.lower())
            low = html.lower()
            for needle in ("viewport", "<style", "mark", "no matches", "<input", "api/search", "<title"):
                self.assertIn(needle, low)
            self.assertNotRegex(html, r"https?://")

            with urllib.request.urlopen(base + "/api/search?q=zzz_no_such_token_qq", timeout=10) as resp:
                empty = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(empty["count"], 0)
            self.assertEqual(empty["hits"], [])

            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(base + "/no-such-route-xyz", timeout=10)
            self.assertEqual(ctx.exception.code, 404)
            self.assertIn("application/json", ctx.exception.headers.get("Content-Type", "").lower())
            err = json.loads(ctx.exception.read().decode("utf-8"))
            self.assertEqual(err.get("error"), "not found")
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

        bad = run_cli("web", "--db", self.db, "--host", "0.0.0.0", "--port", "0")
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("loopback", bad.stderr.lower())


if __name__ == "__main__":
    unittest.main()
