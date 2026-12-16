"""Regression tests for review findings F1 (session id collision) and F2 (stale index prune)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_cli(*args: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "agentlog", *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=60,
    )


def claude_line(session_id: str, cwd: str, text: str, ts: str = "2026-12-01T10:00:00.000Z") -> str:
    return json.dumps(
        {
            "type": "user",
            "sessionId": session_id,
            "cwd": cwd,
            "timestamp": ts,
            "message": {"role": "user", "content": text},
        }
    )


class RegressionTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="agentlog-test-")
        self.tmp = Path(self._tmp.name)
        self.db = str(self.tmp / "index.db")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _index(self, *sources: str) -> dict:
        args = ["index", "--db", self.db, "--json"]
        for source in sources:
            args.extend(["--source", source])
        proc = run_cli(*args)
        self.assertEqual(proc.returncode, 0, f"index failed: {proc.stderr}")
        return json.loads(proc.stdout)

    def _search(self, query: str) -> dict:
        proc = run_cli("search", query, "--db", self.db, "--json")
        self.assertEqual(proc.returncode, 0, f"search failed: {proc.stderr}")
        return json.loads(proc.stdout)

    def _stats(self) -> dict:
        proc = run_cli("stats", "--db", self.db, "--json")
        self.assertEqual(proc.returncode, 0, f"stats failed: {proc.stderr}")
        return json.loads(proc.stdout)

    # F1: two files with the same native session id must stay independent sessions.
    def test_same_native_session_id_across_files(self) -> None:
        src = self.tmp / "s"
        src.mkdir()
        (src / "one.jsonl").write_text(claude_line("same", "/proj/one", "alpha_uniq_token"), encoding="utf-8")
        (src / "two.jsonl").write_text(claude_line("same", "/proj/two", "beta_uniq_token"), encoding="utf-8")

        idx = self._index(str(src))
        self.assertEqual((idx["sessions"], idx["messages"]), (2, 2))

        stats = self._stats()
        self.assertEqual(stats["totals"]["sessions"], 2)
        self.assertEqual(stats["totals"]["messages"], 2)
        projects = {row["project"]: row for row in stats["by_project"]}
        self.assertEqual(set(projects), {"/proj/one", "/proj/two"})
        self.assertEqual(projects["/proj/one"]["sessions"], 1)
        self.assertEqual(projects["/proj/two"]["sessions"], 1)

        alpha = self._search("alpha_uniq_token")
        beta = self._search("beta_uniq_token")
        self.assertEqual(alpha["count"], 1)
        self.assertEqual(beta["count"], 1)
        self.assertEqual(alpha["hits"][0]["project"], "/proj/one")
        self.assertEqual(beta["hits"][0]["project"], "/proj/two")
        self.assertNotEqual(alpha["hits"][0]["session_id"], beta["hits"][0]["session_id"])

    # F2: deleting a source file and re-indexing removes its rows, but keeps other roots.
    def test_deleted_source_file_is_pruned(self) -> None:
        root_a = self.tmp / "rootA"
        root_b = self.tmp / "rootB"
        root_a.mkdir()
        root_b.mkdir()
        file_a = root_a / "a.jsonl"
        file_a.write_text(claude_line("sess-a", "/proj/a", "zebra_uniq_token_xyz"), encoding="utf-8")
        (root_b / "b.jsonl").write_text(claude_line("sess-b", "/proj/b", "keep_me_token_abc"), encoding="utf-8")

        idx = self._index(str(root_a), str(root_b))
        self.assertEqual((idx["sessions"], idx["messages"]), (2, 2))
        self.assertEqual(self._search("zebra_uniq_token_xyz")["count"], 1)

        file_a.unlink()
        idx2 = self._index(str(root_a))
        self.assertEqual((idx2["sessions"], idx2["messages"]), (0, 0))
        self.assertEqual(self._search("zebra_uniq_token_xyz")["count"], 0)

        stats = self._stats()
        self.assertEqual(stats["totals"]["sessions"], 1)
        self.assertEqual(stats["totals"]["messages"], 1)
        self.assertEqual([row["project"] for row in stats["by_project"]], ["/proj/b"])
        self.assertEqual(self._search("keep_me_token_abc")["count"], 1)

    @unittest.skipUnless(os.name == "nt", "Windows case-insensitive path normalization")
    def test_prune_with_different_source_path_casing(self) -> None:
        root = self.tmp / "CaseRoot"
        root.mkdir()
        file_a = root / "a.jsonl"
        file_a.write_text(claude_line("sess-c", "/proj/c", "case_token_qq"), encoding="utf-8")
        self.assertEqual(self._index(str(root))["sessions"], 1)

        file_a.unlink()
        self.assertEqual(self._index(str(root).swapcase())["sessions"], 0)
        self.assertEqual(self._search("case_token_qq")["count"], 0)


if __name__ == "__main__":
    unittest.main()
