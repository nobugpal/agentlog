#!/usr/bin/env python3
"""Frozen release acceptance suite for agentlog (release spec v1).

Run from the repository root:  python acceptance/run_release_ac.py
Exit code 0 and final line "RELEASE AC SUMMARY: 12 passed, 0 failed" means all release ACs pass.
Do not modify this file or the fixtures; they are the frozen acceptance baseline.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ACCEPT = ROOT / "acceptance"
FIXTURES = ACCEPT / "fixtures" / "sources"
PRICING = ACCEPT / "pricing.json"
PY = sys.executable
TIMEOUT = 120

results: list[tuple[str, bool, str]] = []


def check(ac: str, ok: bool, detail: str = "") -> bool:
    results.append((ac, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'} {ac}" + (f": {detail}" if detail and not ok else ""), flush=True)
    return bool(ok)


def run(*args: str, timeout: int = TIMEOUT, cwd: Path | None = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [PY, "-m", "agentlog", *args],
        cwd=str(cwd or ROOT), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=timeout, env=env,
    )


def jload(proc: subprocess.CompletedProcess):
    return json.loads(proc.stdout.strip())


def pyproject() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="agentlog-relac-"))
    try:
        pp = pyproject()
        proj = pp.get("project", {})
        version = str(proj.get("version", ""))

        # R-01 --version
        proc = run("--version")
        mod = subprocess.run(
            [PY, "-c", "import agentlog; print(agentlog.__version__)"],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
            env={**os.environ, "PYTHONPATH": str(ROOT)},
        )
        ok01 = (proc.returncode == 0 and proc.stdout.strip() == f"agentlog {version}"
                and bool(re.fullmatch(r"\d+\.\d+\.\d+", version))
                and mod.returncode == 0 and mod.stdout.strip() == version)
        check("R-01", ok01, f"rc={proc.returncode} out={proc.stdout.strip()!r} mod={mod.stdout.strip()!r} version={version!r}")

        # R-02 --help everywhere
        p_help = run("--help")
        h = (p_help.stdout + p_help.stderr).lower()
        sub_ok = all(run(sub, "--help").returncode == 0 for sub in ("index", "search", "stats", "web"))
        ok02 = (p_help.returncode == 0 and all(w in h for w in ("index", "search", "stats", "web", "--version"))
                and sub_ok)
        check("R-02", ok02, f"main_rc={p_help.returncode} sub_ok={sub_ok}")

        # R-03 LICENSE + pyproject license
        lic_path = ROOT / "LICENSE"
        lic = lic_path.read_text(encoding="utf-8", errors="replace") if lic_path.exists() else ""
        raw_lic = proj.get("license")
        lic_meta = raw_lic == "MIT" or (isinstance(raw_lic, dict) and raw_lic.get("text") == "MIT")
        ok03 = (lic.lstrip().startswith("MIT License")
                and "Permission is hereby granted, free of charge" in lic
                and 'THE SOFTWARE IS PROVIDED "AS IS"' in lic
                and "Copyright (c) 2026 agentlog contributors" in lic
                and lic_meta)
        check("R-03", ok03, f"exists={lic_path.exists()} meta={raw_lic!r} head={lic[:30]!r}")

        # R-04 .gitignore
        gi = (ROOT / ".gitignore").read_text(encoding="utf-8", errors="replace") if (ROOT / ".gitignore").exists() else ""
        ignored = ["__pycache__/x.pyc", ".venv/bin/python", "index.db", "dist/x", "build/x", "agentlog.egg-info/PKG-INFO"]
        keep = ["acceptance/run_ac.py", "acceptance/fixtures/sources/aider/projects/my-scripts/.aider.chat.history.md"]

        def is_ignored(rel: str) -> bool:
            r = subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", rel], capture_output=True)
            return r.returncode == 0

        miss = [p for p in ignored if not is_ignored(p)]
        bad_keep = [p for p in keep if is_ignored(p)]
        ok04 = not miss and not bad_keep and bool(gi.strip())
        check("R-04", ok04, f"not_ignored={miss} wrongly_ignored={bad_keep}")

        # R-05 empty directory
        empty = tmp / "empty-src"
        empty.mkdir()
        db_empty = str(tmp / "empty.db")
        p5a = run("index", "--source", str(empty), "--db", db_empty, "--json")
        p5b = run("search", "anything", "--db", db_empty, "--json")
        p5c = run("stats", "--db", db_empty, "--json")
        try:
            i5, s5, t5 = jload(p5a), jload(p5b), jload(p5c)
        except Exception:
            i5, s5, t5 = {}, {}, {}
        tot5 = t5.get("totals", {})
        ok05 = (p5a.returncode == 0 and i5.get("sessions") == 0 and i5.get("messages") == 0 and i5.get("warnings") == 0
                and p5b.returncode == 0 and s5.get("count") == 0 and s5.get("hits") == []
                and p5c.returncode == 0 and all(tot5.get(k) == 0 for k in
                                                ("sessions", "messages", "input_tokens", "output_tokens",
                                                 "cache_read_tokens", "cache_write_tokens", "cost_usd")))
        check("R-05", ok05, f"idx={i5} search={s5} totals={tot5}")

        # R-06 corrupt inputs tolerance
        corrupt = tmp / "corrupt-src"
        cdir = corrupt / "claude" / "projects" / "p1"
        cdir.mkdir(parents=True)
        valid = {"type": "assistant", "sessionId": "s1", "cwd": "/tmp/proj", "timestamp": "2026-12-05T00:00:00Z",
                 "message": {"id": "m1", "role": "assistant", "model": "claude-sonnet-4-5",
                             "content": [{"type": "text", "text": "corrupt tolerance marker alpha"}],
                             "usage": {"input_tokens": 10, "output_tokens": 5}}}
        blob = (json.dumps(valid) + "\n"
                + '{"broken": \n'
                + "not json at all\n").encode("utf-8") + b'\xff\xfe{"type":"user"}\n'
        (cdir / "s.jsonl").write_bytes(blob)
        gdir = corrupt / "gemini" / "tmp" / "x" / "chats"
        gdir.mkdir(parents=True)
        (gdir / "session-bad.json").write_text("{bad json", encoding="utf-8")
        (corrupt / "notes.txt").write_text("unknown format file", encoding="utf-8")
        db_corrupt = str(tmp / "corrupt.db")
        p6a = run("index", "--source", str(corrupt), "--db", db_corrupt, "--json")
        p6b = run("search", "alpha", "--db", db_corrupt, "--json")
        try:
            i6, s6 = jload(p6a), jload(p6b)
        except Exception:
            i6, s6 = {}, {}
        ok06 = (p6a.returncode == 0 and i6.get("warnings", 0) >= 3 and i6.get("messages", 0) >= 1
                and p6b.returncode == 0 and s6.get("count", 0) >= 1)
        check("R-06", ok06, f"rc={p6a.returncode} idx={i6} search_count={s6.get('count')} stderr={p6a.stderr[:200]!r}")

        # R-07 unknown model fallback
        unk = tmp / "unknown-src" / "claude" / "projects" / "p2"
        unk.mkdir(parents=True)
        u_line = {"type": "assistant", "sessionId": "u1", "cwd": "/tmp/unk", "timestamp": "2026-12-06T00:00:00Z",
                  "message": {"id": "m2", "role": "assistant", "model": "mystery-model-9",
                              "content": [{"type": "text", "text": "unknown model fallback beta"}],
                              "usage": {"input_tokens": 1000, "output_tokens": 500}}}
        (unk / "u.jsonl").write_text(json.dumps(u_line) + "\n", encoding="utf-8")
        db_unk = str(tmp / "unknown.db")
        p7i = run("index", "--source", str(tmp / "unknown-src"), "--db", db_unk, "--json")
        p7a = run("stats", "--db", db_unk, "--pricing", str(PRICING), "--json")
        p7b = run("stats", "--db", db_unk, "--json")
        try:
            r7a, r7b = jload(p7a), jload(p7b)
        except Exception:
            r7a, r7b = {}, {}
        t7a = r7a.get("by_tool", [{}])[0] if r7a.get("by_tool") else {}
        ok07 = (p7i.returncode == 0 and p7a.returncode == 0 and p7b.returncode == 0
                and t7a.get("input_tokens") == 1000 and t7a.get("output_tokens") == 500
                and float(t7a.get("cost_usd", -1)) == 0.0 and float(r7a.get("totals", {}).get("cost_usd", -1)) == 0.0
                and float(r7b.get("totals", {}).get("cost_usd", -1)) == 0.0)
        check("R-07", ok07, f"idx={p7i.returncode} with={t7a} no_pricing_cost={r7b.get('totals', {}).get('cost_usd')}")

        # R-08 Windows paths with spaces / unicode / relative
        weird = tmp / "agent log 测试 空间"
        shutil.copytree(FIXTURES / "claude", weird / "sources" / "claude")
        db_weird = str(weird / "db dir" / "index.db")
        p8a = run("index", "--source", str(weird / "sources"), "--db", db_weird, "--json")
        p8b = run("search", "orders", "--db", db_weird, "--json")
        p8c = run("index", "--source", str(weird / "sources"), "--db", db_weird, "--json")
        db_rel = str(weird / "db dir" / "rel.db")
        p8d = run("index", "--source", "sources", "--db", "db dir/rel.db", "--json", cwd=weird)
        try:
            i8a, s8b, i8c, i8d = jload(p8a), jload(p8b), jload(p8c), jload(p8d)
        except Exception:
            i8a, s8b, i8c, i8d = {}, {}, {}, {}
        ok08 = (p8a.returncode == 0 and i8a.get("sessions") == 1 and i8a.get("messages") == 2
                and p8b.returncode == 0 and any(x.get("tool") == "claude" for x in s8b.get("hits", []))
                and p8c.returncode == 0 and i8c == i8a
                and p8d.returncode == 0 and i8d.get("sessions") == 1)
        check("R-08", ok08, f"a={p8a.returncode}/{i8a} b={s8b.get('count')} c={i8c} d={p8d.returncode}/{i8d} err={p8d.stderr[:150]!r}")

        # R-09 web interactions
        db_full = str(tmp / "full.db")
        run("index", "--source", str(FIXTURES), "--db", db_full, "--json")
        ok09 = False
        detail09 = ""
        proc_w = None
        try:
            env = os.environ.copy()
            env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
            env["PYTHONIOENCODING"] = "utf-8"
            proc_w = subprocess.Popen(
                [PY, "-m", "agentlog", "web", "--db", db_full, "--port", "0"],
                cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", env=env,
            )
            box: list[str] = []

            def reader():
                if proc_w.stdout:
                    box.append(proc_w.stdout.readline())

            th = threading.Thread(target=reader, daemon=True)
            th.start()
            th.join(15)
            first = box[0].strip() if box else ""
            m = re.search(r"agentlog web:\s*http://127\.0\.0\.1:(\d+)", first)
            if not m:
                detail09 = f"no startup line: {first!r}"
            else:
                base = f"http://127.0.0.1:{m.group(1)}"

                def get(path):
                    with urllib.request.urlopen(base + path, timeout=10) as resp:
                        return resp.status, resp.headers.get("Content-Type", ""), resp.read().decode("utf-8", "replace")

                rs, rct, rb = get("/")
                _, _, b1 = get("/api/search?q=orders&tool=claude&limit=1")
                _, _, b2 = get("/api/search?q=orders&since=2026-12-02&until=2026-12-02")
                _, _, b3 = get("/api/stats")
                j1, j2, j3 = json.loads(b1), json.loads(b2), json.loads(b3)
                try:
                    get("/definitely-not-a-route-xyz")
                    nf_ok = False
                except urllib.error.HTTPError as he:
                    nf_ok = he.code == 404
                ok09 = (rs == 200 and "text/html" in rct.lower()
                        and "<input" in rb.lower() and "api/search" in rb and "<title" in rb.lower()
                        and j1.get("count") == 1 and j1["hits"][0].get("tool") == "claude"
                        and j2.get("count", 0) >= 1 and all(x.get("tool") == "codex" for x in j2.get("hits", []))
                        and j3.get("totals", {}).get("input_tokens") == 4800 and nf_ok)
                detail09 = f"root={rs}/{rct} j1={j1.get('count')} j2={[x.get('tool') for x in j2.get('hits', [])]} stats={j3.get('totals', {}).get('input_tokens')} 404={nf_ok}"
        except Exception as exc:  # noqa: BLE001
            detail09 = f"web failed: {exc}"
        finally:
            if proc_w is not None:
                try:
                    proc_w.terminate()
                    proc_w.wait(timeout=10)
                except Exception:  # noqa: BLE001
                    try:
                        proc_w.kill()
                    except Exception:  # noqa: BLE001
                        pass
        if ok09:
            bad = run("web", "--db", db_full, "--host", "0.0.0.0", "--port", "0", timeout=20)
            ok09 = bad.returncode != 0 and "loopback" in (bad.stderr + bad.stdout).lower()
            detail09 += f"; nonloopback rc={bad.returncode}"
        check("R-09", ok09, detail09)

        # R-10 README structure/content
        readme_p = ROOT / "README.md"
        readme = readme_p.read_text(encoding="utf-8", errors="replace") if readme_p.exists() else ""
        low = readme.lower()
        need_ci = ["shields.io", "zero dependencies", "sqlite fts5", "license", "100% local", "offline",
                   "claude code", "codex cli", "gemini cli", "aider", "ccusage", "for ai agents",
                   "pip install", "mit", "```mermaid", "flowchart", "graph ",
                   "agentlog index", "agentlog search", "agentlog stats", "$ ",
                   '"hits"', '"snippet"', '"code_blocks"', '"cost_usd"', '"by_tool"', '"by_project"', '"by_day"',
                   "--tool", "--project", "--since", "--until", "--limit", "--source", "--db", "--json"]
        missing = [w for w in need_ci if w not in low]
        ok10 = readme_p.exists() and len(readme.splitlines()) >= 100 and not missing
        check("R-10", ok10, f"lines={len(readme.splitlines())} missing={missing}")

        # R-11 existing AC + unit tests
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env["PYTHONIOENCODING"] = "utf-8"
        p11a = subprocess.run([PY, str(ACCEPT / "run_ac.py")], cwd=str(ROOT), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=240, env=env)
        lines = [ln.strip() for ln in p11a.stdout.splitlines() if ln.strip()]
        p11b = subprocess.run([PY, "-m", "unittest", "discover", "-s", "tests"], cwd=str(ROOT), capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=240, env=env)
        ok11 = (p11a.returncode == 0 and bool(lines) and lines[-1] == "AC SUMMARY: 20 passed, 0 failed"
                and p11b.returncode == 0)
        check("R-11", ok11, f"ac_rc={p11a.returncode} ac_last={lines[-1] if lines else None!r} ut_rc={p11b.returncode}")

        # R-12 packaging metadata
        bs = pp.get("build-system", {})
        ok12 = ("setuptools" in " ".join(bs.get("requires", [])) and bool(re.fullmatch(r"\d+\.\d+\.\d+", version))
                and proj.get("readme") == "README.md" and str(proj.get("requires-python", "")).replace(" ", "") == ">=3.11"
                and proj.get("dependencies") == [] and proj.get("scripts", {}).get("agentlog") == "agentlog.cli:main"
                and (ROOT / "agentlog" / "__init__.py").exists())
        check("R-12", ok12, f"build={bs} version={version!r} readme={proj.get('readme')!r} py={proj.get('requires-python')!r} deps={proj.get('dependencies')!r}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    passed = sum(1 for _, ok, _ in results if ok)
    failed = len(results) - passed
    print(f"RELEASE AC SUMMARY: {passed} passed, {failed} failed", flush=True)
    return 0 if failed == 0 and len(results) == 12 else 1


if __name__ == "__main__":
    sys.exit(main())
