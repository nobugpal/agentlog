#!/usr/bin/env python3
"""Frozen acceptance suite for agentlog MVP (spec v1).

Run from the repository root:  python acceptance/run_ac.py
Exit code 0 and final line "AC SUMMARY: 20 passed, 0 failed" means all ACs pass.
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
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ACCEPT = ROOT / "acceptance"
FIXTURES = ACCEPT / "fixtures" / "sources"
PRICING = ACCEPT / "pricing.json"
PY = sys.executable
TIMEOUT = 90

results: list[tuple[str, bool, str]] = []


def check(ac: str, ok: bool, detail: str = "") -> bool:
    results.append((ac, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'} {ac}" + (f": {detail}" if detail and not ok else ""), flush=True)
    return bool(ok)


def run(*args: str, timeout: int = TIMEOUT, env_extra: dict | None = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONIOENCODING"] = "utf-8"
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [PY, "-m", "agentlog", *args],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=timeout, env=env,
    )


def jload(proc: subprocess.CompletedProcess):
    return json.loads(proc.stdout.strip())


def close(a: float, b: float, tol: float = 1e-6) -> bool:
    return abs(float(a) - float(b)) <= tol


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="agentlog-ac-"))
    db = str(tmp / "index.db")
    try:
        # AC-01 CLI surface
        proc = run("--help")
        text = (proc.stdout + proc.stderr).lower()
        check("AC-01", proc.returncode == 0 and all(w in text for w in ("index", "search", "stats", "web")),
              f"rc={proc.returncode} out={text[:200]!r}")

        # AC-02 pyproject contract
        try:
            pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
            proj = pyproject.get("project", {})
            ok02 = (proj.get("name") == "agentlog"
                    and proj.get("dependencies") == []
                    and proj.get("scripts", {}).get("agentlog") == "agentlog.cli:main")
            detail02 = f"name={proj.get('name')} deps={proj.get('dependencies')} scripts={proj.get('scripts')}"
        except Exception as exc:  # noqa: BLE001
            ok02, detail02 = False, f"pyproject unreadable: {exc}"
        check("AC-02", ok02, detail02)

        # AC-03 index fixtures
        proc = run("index", "--source", str(FIXTURES), "--db", db, "--json")
        try:
            idx = jload(proc)
        except Exception:
            idx = {}
        check("AC-03", proc.returncode == 0 and idx.get("sessions") == 4 and idx.get("messages") == 10
              and idx.get("warnings") == 1,
              f"rc={proc.returncode} json={idx} stderr={proc.stderr[:300]!r}")

        # AC-04 idempotent re-index
        try:
            stats1 = jload(run("stats", "--db", db, "--pricing", str(PRICING), "--json"))
            hits1 = jload(run("search", "orders", "--db", db, "--json"))
            proc2 = run("index", "--source", str(FIXTURES), "--db", db, "--json")
            idx2 = jload(proc2)
            stats2 = jload(run("stats", "--db", db, "--pricing", str(PRICING), "--json"))
            hits2 = jload(run("search", "orders", "--db", db, "--json"))
            ok04 = (proc2.returncode == 0 and idx2.get("sessions") == 4 and idx2.get("messages") == 10
                    and stats2 == stats1 and hits2.get("count") == hits1.get("count")
                    and stats2.get("totals", {}).get("input_tokens") == 4800)
            detail04 = f"idx2={idx2} same_stats={stats2 == stats1} hits={hits1.get('count')}->{hits2.get('count')}"
        except Exception as exc:  # noqa: BLE001
            ok04, detail04 = False, f"reindex failed: {exc}"
        check("AC-04", ok04, detail04)

        # AC-05 missing source
        proc = run("index", "--source", str(tmp / "no-such-source"), "--db", db)
        check("AC-05", proc.returncode == 1 and "not found" in (proc.stderr + proc.stdout).lower(),
              f"rc={proc.returncode} stderr={proc.stderr[:300]!r}")

        # AC-06 search hits shape
        proc = run("search", "orders", "--db", db, "--json")
        try:
            res = jload(proc)
        except Exception:
            res = {}
        hits = res.get("hits", [])
        tools = {h.get("tool") for h in hits}
        fields = {"tool", "project", "session_id", "timestamp", "role", "snippet", "code_blocks", "file"}
        ok06 = (proc.returncode == 0 and res.get("count") == len(hits) and hits
                and {"claude", "codex"} <= tools
                and all(fields <= set(h) for h in hits)
                and all("<mark>" in h.get("snippet", "") for h in hits)
                and [h.get("timestamp") for h in hits] == sorted((h.get("timestamp") for h in hits), reverse=True))
        check("AC-06", ok06, f"tools={tools} count={res.get('count')} snip={hits[0].get('snippet') if hits else None!r}")

        # AC-07 tool filter + code blocks
        proc = run("search", "orders", "--db", db, "--tool", "claude", "--json")
        try:
            res7 = jload(proc)
        except Exception:
            res7 = {}
        hits7 = res7.get("hits", [])
        sql = "SELECT id, email FROM orders WHERE created_at >= ?"
        ok07 = (proc.returncode == 0 and hits7 and {h.get("tool") for h in hits7} == {"claude"}
                and any(sql in [b.strip() for b in h.get("code_blocks", [])] for h in hits7))
        check("AC-07", ok07, f"hits={[(h.get('tool'), h.get('code_blocks')) for h in hits7][:3]}")

        # AC-08 project filter
        proc = run("search", "orders", "--db", db, "--project", "shop-api", "--json")
        try:
            res8 = jload(proc)
        except Exception:
            res8 = {}
        tools8 = {h.get("tool") for h in res8.get("hits", [])}
        proc8b = run("search", "webpack", "--db", db, "--project", "abc123", "--json")
        try:
            res8b = jload(proc8b)
        except Exception:
            res8b = {}

        def proj_ok(r, tool):
            hs = r.get("hits", [])
            return bool(hs) and all(h.get("tool") == tool for h in hs)

        ok08 = (proc.returncode == 0 and tools8 == {"claude", "codex"}
                and proj_ok(res8b, "gemini"))
        check("AC-08", ok08, f"shop-api={tools8} abc123={[(h.get('tool'), h.get('project')) for h in res8b.get('hits', [])]}")

        # AC-09 underscore token
        proc = run("search", "created_at", "--db", db, "--json")
        try:
            res9 = jload(proc)
        except Exception:
            res9 = {}
        ok09 = proc.returncode == 0 and any(h.get("tool") == "claude" for h in res9.get("hits", []))
        check("AC-09", ok09, f"rc={proc.returncode} tools={[h.get('tool') for h in res9.get('hits', [])]}")

        # AC-10 date range
        proc = run("search", "orders", "--db", db, "--since", "2026-12-02", "--until", "2026-12-02", "--json")
        try:
            res10 = jload(proc)
        except Exception:
            res10 = {}
        ok10 = proc.returncode == 0 and {h.get("tool") for h in res10.get("hits", [])} == {"codex"}
        check("AC-10", ok10, f"rc={proc.returncode} tools={[h.get('tool') for h in res10.get('hits', [])]}")

        # AC-11 codex code block
        proc = run("search", "refunds", "--db", db, "--tool", "codex", "--json")
        try:
            res11 = jload(proc)
        except Exception:
            res11 = {}
        ok11 = (proc.returncode == 0 and any(
            any("CREATE TABLE refunds" in b for b in h.get("code_blocks", []))
            for h in res11.get("hits", [])))
        check("AC-11", ok11, f"rc={proc.returncode} hits={[(h.get('tool'), h.get('code_blocks')) for h in res11.get('hits', [])]}")

        # AC-12 gemini + aider
        pg = run("search", "webpack", "--db", db, "--json")
        pa = run("search", "deploy.sh", "--db", db, "--json")
        try:
            rg, ra = jload(pg), jload(pa)
        except Exception:
            rg, ra = {}, {}
        gh = rg.get("hits", [])
        ah = ra.get("hits", [])
        ok12 = (pg.returncode == 0 and gh and all(h.get("tool") == "gemini" and h.get("project") == "abc123" for h in gh)
                and pa.returncode == 0 and ah and all(h.get("tool") == "aider" and h.get("project") == "my-scripts" for h in ah))
        check("AC-12", ok12, f"gemini={[(h.get('tool'), h.get('project')) for h in gh]} aider={[(h.get('tool'), h.get('project')) for h in ah]}")

        # AC-13 tool_use searchable
        proc = run("search", "psql", "--db", db, "--tool", "claude", "--json")
        try:
            res13 = jload(proc)
        except Exception:
            res13 = {}
        ok13 = proc.returncode == 0 and any("psql" in h.get("snippet", "").lower() for h in res13.get("hits", []))
        check("AC-13", ok13, f"rc={proc.returncode} hits={[h.get('snippet') for h in res13.get('hits', [])][:2]}")

        # AC-14 hostile / empty queries
        p14a = run("search", "zzz_no_such_token_qq", "--db", db, "--json")
        p14b = run("search", 'orders OR )', "--db", db, "--json")
        try:
            r14a, r14b = jload(p14a), jload(p14b)
        except Exception:
            r14a, r14b = {}, {}
        ok14 = (p14a.returncode == 0 and r14a.get("count") == 0 and r14a.get("hits") == []
                and p14b.returncode == 0 and isinstance(r14b.get("hits"), list))
        check("AC-14", ok14, f"a=({p14a.returncode},{r14a}) b=({p14b.returncode},{str(p14b.stdout)[:100]})")

        # AC-15 limit
        proc = run("search", "orders", "--db", db, "--limit", "1", "--json")
        try:
            res15 = jload(proc)
        except Exception:
            res15 = {}
        ok15 = proc.returncode == 0 and res15.get("count") == 1 and len(res15.get("hits", [])) == 1
        check("AC-15", ok15, f"rc={proc.returncode} count={res15.get('count')} n={len(res15.get('hits', []))}")

        # AC-16 stats exact with pricing
        proc = run("stats", "--db", db, "--pricing", str(PRICING), "--json")
        try:
            st = jload(proc)
        except Exception:
            st = {}
        totals = st.get("totals", {})
        by_tool = {t.get("tool"): t for t in st.get("by_tool", [])}
        by_proj = st.get("by_project", [])
        by_day = st.get("by_day", [])
        expected_tokens = {
            "claude": (1000, 500, 200, 100), "codex": (3000, 600, 500, 0),
            "gemini": (800, 250, 100, 0), "aider": (0, 0, 0, 0),
        }
        expected_cost = {"claude": 0.010935, "codex": 0.0098125, "gemini": 0.003531, "aider": 0.0}
        token_ok = all(
            (by_tool.get(n, {}).get("input_tokens"), by_tool.get(n, {}).get("output_tokens"),
             by_tool.get(n, {}).get("cache_read_tokens"), by_tool.get(n, {}).get("cache_write_tokens")) == vals
            for n, vals in expected_tokens.items()
        )
        cost_ok = all(close(by_tool.get(n, {}).get("cost_usd", -1), c) for n, c in expected_cost.items())
        totals_ok = (totals.get("sessions") == 4 and totals.get("messages") == 10
                     and totals.get("input_tokens") == 4800 and totals.get("output_tokens") == 1350
                     and totals.get("cache_read_tokens") == 800 and totals.get("cache_write_tokens") == 100
                     and close(totals.get("cost_usd", -1), 0.0242785))
        order_ok = [t.get("tool") for t in st.get("by_tool", [])] == ["claude", "codex", "gemini", "aider"]
        proj_order = [p.get("project") for p in by_proj]
        day_order = [d.get("day") for d in by_day]
        grouping_ok = (proj_order == ["/home/dev/shop-api", "abc123", "my-scripts"]
                       and day_order == ["2026-12-01", "2026-12-02", "2026-12-03"]
                       and bool(by_day) and by_day[-1].get("input_tokens") == 800)
        ok16 = proc.returncode == 0 and totals_ok and token_ok and cost_ok and order_ok and grouping_ok
        check("AC-16", ok16,
              f"rc={proc.returncode} totals={totals} tokens_ok={token_ok} cost_ok={cost_ok} "
              f"order={[t.get('tool') for t in st.get('by_tool', [])]} proj={proj_order} day={day_order}")

        # AC-17 built-in pricing + human table
        p17a = run("stats", "--db", db, "--json")
        p17b = run("stats", "--db", db)
        try:
            r17 = jload(p17a)
        except Exception:
            r17 = {}
        human = p17b.stdout.lower()
        ok17 = (p17a.returncode == 0 and float(r17.get("totals", {}).get("cost_usd", 0)) > 0
                and p17b.returncode == 0 and "claude" in human and "$" in p17b.stdout)
        check("AC-17", ok17, f"rc={p17a.returncode}/{p17b.returncode} cost={r17.get('totals', {}).get('cost_usd')}")

        # AC-18 web dashboard
        ok18 = False
        detail18 = ""
        proc_w = None
        try:
            env = os.environ.copy()
            env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
            env["PYTHONIOENCODING"] = "utf-8"
            proc_w = subprocess.Popen(
                [PY, "-m", "agentlog", "web", "--db", db, "--port", "0"],
                cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", env=env,
            )
            line_box: list[str] = []

            def reader():
                if proc_w.stdout:
                    line_box.append(proc_w.stdout.readline())

            th = threading.Thread(target=reader, daemon=True)
            th.start()
            th.join(15)
            first = line_box[0].strip() if line_box else ""
            m = re.search(r"agentlog web:\s*http://127\.0\.0\.1:(\d+)", first)
            if not m:
                detail18 = f"no startup line: {first!r}"
            else:
                port = m.group(1)
                base = f"http://127.0.0.1:{port}"

                def get(path):
                    with urllib.request.urlopen(base + path, timeout=10) as resp:
                        return resp.status, resp.read().decode("utf-8", "replace")

                root_status, root_body = get("/")
                s_status, s_body = get("/api/search?q=webpack")
                st_status, st_body = get("/api/stats")
                sj = json.loads(s_body)
                stj = json.loads(st_body)
                ok18 = (root_status == 200 and "agentlog" in root_body.lower()
                        and s_status == 200 and any(h.get("tool") == "gemini" for h in sj.get("hits", []))
                        and st_status == 200 and stj.get("totals", {}).get("input_tokens") == 4800)
                detail18 = f"root={root_status} search={[(h.get('tool')) for h in sj.get('hits', [])]} stats={stj.get('totals', {}).get('input_tokens')}"
        except Exception as exc:  # noqa: BLE001
            detail18 = f"web failed: {exc}"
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
        if ok18:
            bad = run("web", "--db", db, "--host", "0.0.0.0", "--port", "0", timeout=20)
            ok18 = bad.returncode != 0 and "loopback" in (bad.stderr + bad.stdout).lower()
            detail18 += f"; nonloopback rc={bad.returncode}"
        check("AC-18", ok18, detail18)

        # AC-19 README
        readme = ROOT / "README.md"
        if readme.exists():
            r = readme.read_text(encoding="utf-8", errors="replace").lower()
            ok19 = (all(w in r for w in ("100% local", "offline", "claude code", "codex", "gemini", "aider",
                                         "agentlog index", "agentlog search", "agentlog stats")))
            detail19 = "missing terms"
        else:
            ok19, detail19 = False, "README.md missing"
        check("AC-19", ok19, detail19)

        # AC-20 no third-party deps / no outbound network code
        src_dir = ROOT / "agentlog"
        forbidden = re.compile(
            r"^\s*(?:import|from)\s+(?:requests|httpx|urllib\.request|http\.client)\b|socket\.create_connection",
            re.MULTILINE,
        )
        offenders = []
        if src_dir.is_dir():
            for py in src_dir.rglob("*.py"):
                txt = py.read_text(encoding="utf-8", errors="replace")
                for m in forbidden.finditer(txt):
                    offenders.append(f"{py.relative_to(ROOT)}:{m.group(0).strip()}")
        try:
            deps = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8")).get("project", {}).get("dependencies")
        except Exception:
            deps = None
        ok20 = src_dir.is_dir() and not offenders and deps == []
        check("AC-20", ok20, f"offenders={offenders} deps={deps}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    passed = sum(1 for _, ok, _ in results if ok)
    failed = len(results) - passed
    print(f"AC SUMMARY: {passed} passed, {failed} failed", flush=True)
    return 0 if failed == 0 and len(results) == 20 else 1


if __name__ == "__main__":
    sys.exit(main())
