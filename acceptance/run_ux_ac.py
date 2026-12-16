#!/usr/bin/env python3
"""Frozen UX/interaction acceptance suite for agentlog (UX spec v1).

Run from the repository root:  python acceptance/run_ux_ac.py
Exit code 0 and final line "UX AC SUMMARY: 12 passed, 0 failed" means all UX ACs pass.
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
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "acceptance" / "fixtures" / "sources"
PRICING = ROOT / "acceptance" / "pricing.json"
PY = sys.executable
TIMEOUT = 120

results: list[tuple[str, bool, str]] = []


def check(ac: str, ok: bool, detail: str = "") -> bool:
    results.append((ac, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'} {ac}" + (f": {detail}" if detail and not ok else ""), flush=True)
    return bool(ok)


def run(*args: str, timeout: int = TIMEOUT, env_extra: dict | None = None,
        encoding: str = "utf-8", errors: str = "replace") -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env.pop("PYTHONIOENCODING", None)
    env.pop("NO_COLOR", None)
    env.pop("FORCE_COLOR", None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [PY, "-m", "agentlog", *args],
        cwd=str(ROOT), capture_output=True, text=True, encoding=encoding,
        errors=errors, timeout=timeout, env=env,
    )


def jload(proc: subprocess.CompletedProcess):
    return json.loads(proc.stdout.strip())


HINT_WORDS = ("try:", "try ", "example", "e.g.", "usage:")
ANSI = "\x1b["
ICON_OK = "✔"
ICON_WARN = "⚠"
ICON_ERR = "✖"


def has_hint(text: str) -> bool:
    low = text.lower()
    return any(w in low for w in HINT_WORDS)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="agentlog-uxac-"))
    db = str(tmp / "index.db")
    empty = tmp / "empty-src"
    empty.mkdir()
    db_empty = str(tmp / "empty.db")
    run("index", "--source", str(FIXTURES), "--db", db, "--json")
    run("index", "--source", str(empty), "--db", db_empty, "--json")
    try:
        # U-01 no-arg / unknown command guidance
        p1a = run()
        p1b = run("frobnicate")
        e1 = (p1a.stderr + p1a.stdout).lower()
        e1b = (p1b.stderr + p1b.stdout).lower()
        ok01 = (p1a.returncode != 0 and "usage" in e1 and has_hint(p1a.stderr + p1a.stdout)
                and p1b.returncode != 0 and "traceback" not in e1b and has_hint(p1b.stderr + p1b.stdout))
        check("U-01", ok01, f"noarg rc={p1a.returncode} out={e1[:160]!r} unk rc={p1b.returncode}")

        # U-02 missing source guidance
        p2 = run("index", "--source", str(tmp / "nope-dir"), "--db", db)
        t2 = (p2.stderr + p2.stdout).lower()
        ok02 = (p2.returncode == 1 and "not found" in t2 and has_hint(p2.stderr) and "traceback" not in t2)
        check("U-02", ok02, f"rc={p2.returncode} stderr={p2.stderr[:240]!r}")

        # U-03 bad date guidance
        p3 = run("search", "orders", "--db", db, "--since", "bad-date")
        t3 = (p3.stderr + p3.stdout).lower()
        ok03 = (p3.returncode == 2 and "invalid date" in t3 and has_hint(p3.stderr) and "traceback" not in t3)
        check("U-03", ok03, f"rc={p3.returncode} stderr={p3.stderr[:240]!r}")

        # U-04 bad pricing guidance
        bad_price = tmp / "bad-pricing.json"
        bad_price.write_text('{"claude-sonnet-4-5":{"input":"abc"}}', encoding="utf-8")
        p4 = run("stats", "--db", db, "--pricing", str(bad_price))
        t4 = (p4.stderr + p4.stdout).lower()
        ok04 = (p4.returncode in (1, 2) and "input" in t4 and has_hint(p4.stderr)
                and "traceback" not in t4 and p4.stdout.strip() == "")
        check("U-04", ok04, f"rc={p4.returncode} stderr={p4.stderr[:240]!r}")

        # U-05 JSON purity under forced color
        purity_ok = True
        detail05 = ""
        for args in (("--color", "always", "index", "--source", str(FIXTURES), "--db", db, "--json"),
                     ("--color", "always", "search", "orders", "--db", db, "--json"),
                     ("--color", "always", "stats", "--db", db, "--pricing", str(PRICING), "--json")):
            p = run(*args, env_extra={"FORCE_COLOR": "1"})
            try:
                j = json.loads(p.stdout)
                good = (p.returncode == 0 and isinstance(j, dict) and ANSI not in p.stdout
                        and ICON_OK not in p.stdout and ICON_WARN not in p.stdout)
            except Exception as exc:  # noqa: BLE001
                good, detail05 = False, f"{args[:3]} json err {exc} out={p.stdout[:120]!r}"
            purity_ok = purity_ok and good
        check("U-05", purity_ok, detail05)

        # U-06 plain non-TTY output (auto)
        p6a = run("index", "--source", str(FIXTURES), "--db", db)
        p6b = run("search", "orders", "--db", db)
        p6c = run("stats", "--db", db, "--pricing", str(PRICING))
        a6, b6, c6 = p6a.stdout, p6b.stdout, p6c.stdout
        ok06 = (p6a.returncode == 0 and ANSI not in a6 and "sessions" in a6.lower()
                and "files" in a6.lower() and "warnings" in a6.lower()
                and re.search(r"\d+(\.\d+)?\s*(ms|s)\b", a6) is not None
                and p6b.returncode == 0 and ANSI not in b6 and "orders" in b6.lower()
                and p6c.returncode == 0 and ANSI not in c6 and "$" in c6 and "claude" in c6.lower())
        check("U-06", ok06, f"index={a6[:180]!r} search={b6[:120]!r} stats={c6[:120]!r}")

        # U-07 NO_COLOR disables styling
        p7a = run("index", "--source", str(FIXTURES), "--db", db, env_extra={"NO_COLOR": "1"})
        p7b = run("search", "orders", "--db", db, env_extra={"NO_COLOR": "1"})
        p7c = run("stats", "--db", db, env_extra={"NO_COLOR": "1"})
        ok07 = all(x.returncode == 0 and ANSI not in x.stdout for x in (p7a, p7b, p7c))
        check("U-07", ok07, f"rcs={[x.returncode for x in (p7a, p7b, p7c)]}")

        # U-08 styled color output: icons + ANSI + summary + highlights
        p8a = run("--color", "always", "index", "--source", str(FIXTURES), "--db", db)
        p8e = run("--color", "always", "index", "--source", str(empty), "--db", db_empty)
        p8b = run("--color", "always", "search", "orders", "--db", db, "--limit", "1")
        p8c = run("--color", "always", "stats", "--db", db, "--pricing", str(PRICING))
        a8, b8, c8 = p8a.stdout, p8b.stdout, p8c.stdout
        ok08 = (p8a.returncode == 0 and ANSI in a8 and (ICON_WARN in a8 or ICON_OK in a8)
                and "elapsed" in a8.lower()
                and p8e.returncode == 0 and ICON_OK in p8e.stdout
                and p8b.returncode == 0 and ANSI in b8 and "orders" in b8.lower()
                and p8c.returncode == 0 and ANSI in c8 and "$" in c8)
        check("U-08", ok08, f"index_has_ansi={ANSI in a8} icon_ok={ICON_OK in p8e.stdout} search_ansi={ANSI in b8} stats_ansi={ANSI in c8} idx={a8[:140]!r}")

        # U-09 legacy Windows encodings: cp1252 and ascii must not crash or garble
        p9a = run("index", "--source", str(FIXTURES), "--db", db, env_extra={"PYTHONIOENCODING": "cp1252"}, encoding="cp1252")
        p9b = run("search", "orders", "--db", db, env_extra={"PYTHONIOENCODING": "cp1252"}, encoding="cp1252")
        p9c = run("index", "--source", str(FIXTURES), "--db", db, env_extra={"PYTHONIOENCODING": "ascii"}, encoding="ascii")
        ok09 = (p9a.returncode == 0 and "traceback" not in (p9a.stderr or "").lower()
                and "sessions" in (p9a.stdout or "").lower()
                and p9b.returncode == 0 and "orders" in (p9b.stdout or "").lower()
                and p9c.returncode == 0 and "sessions" in (p9c.stdout or "").lower())
        check("U-09", ok09, f"cp1252={p9a.returncode}/{p9b.returncode} ascii={p9c.returncode} err={p9a.stderr[:160]!r}")

        # U-10 friendly empty search state
        p10 = run("search", "zzz_no_such_token_qq", "--db", db)
        t10 = p10.stdout.lower()
        ok10 = (p10.returncode == 0 and ("no match" in t10 or "no result" in t10 or "0 hit" in t10)
                and "try:" in t10)
        check("U-10", ok10, f"rc={p10.returncode} out={p10.stdout[:200]!r}")

        # U-11 help examples
        p11 = run("--help")
        h11 = (p11.stdout + p11.stderr).lower()
        sub11 = all("example" in (run(s, "--help").stdout + run(s, "--help").stderr).lower()
                    for s in ("index", "search", "stats", "web"))
        ok11 = (p11.returncode == 0 and "example" in h11 and "agentlog index" in h11
                and "agentlog search" in h11 and "agentlog stats" in h11 and sub11)
        check("U-11", ok11, f"main_example={'example' in h11} sub={sub11}")

        # U-12 web polish: styles, empty state, highlight css, viewport, 404 JSON
        ok12 = False
        detail12 = ""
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
            box: list[str] = []

            def reader():
                if proc_w.stdout:
                    box.append(proc_w.stdout.readline())

            th = threading.Thread(target=reader, daemon=True)
            th.start()
            th.join(15)
            m = re.search(r"agentlog web:\s*http://127\.0\.0\.1:(\d+)", box[0].strip() if box else "")
            if not m:
                detail12 = f"no startup line: {box[:1]!r}"
            else:
                base = f"http://127.0.0.1:{m.group(1)}"

                def get(path):
                    with urllib.request.urlopen(base + path, timeout=10) as resp:
                        return resp.status, resp.read().decode("utf-8", "replace")

                rs, rb = get("/")
                _, eb = get("/api/search?q=zzz_no_such_token_qq")
                ej = json.loads(eb)
                low = rb.lower()
                try:
                    get("/no-such-route-xyz")
                    nf = False
                except urllib.error.HTTPError as he:
                    nf = he.code == 404
                ok12 = (rs == 200 and "<style" in low and "mark" in low and "viewport" in low
                        and ("no matches" in low or "no results" in low or "no hits" in low)
                        and ej.get("count") == 0 and nf)
                detail12 = f"root={rs} empty_state={'no matches' in low or 'no results' in low or 'no hits' in low} 404={nf}"
        except Exception as exc:  # noqa: BLE001
            detail12 = f"web failed: {exc}"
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
        check("U-12", ok12, detail12)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    passed = sum(1 for _, ok, _ in results if ok)
    failed = len(results) - passed
    print(f"UX AC SUMMARY: {passed} passed, {failed} failed", flush=True)
    return 0 if failed == 0 and len(results) == 12 else 1


if __name__ == "__main__":
    sys.exit(main())
