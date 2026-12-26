# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-or-later).
# You may obtain a copy of the License at
# https://www.gnu.org/licenses/agpl-3.0.html

"""Replay fault-injection edits and PR hunks to measure test-selection catch rate & CI speedup."""

import os
import subprocess
import sys
import tempfile
import time

from n3mo.core.core_engine import (
    get_impact_for_changed_files,
    merge_impacts,
    parse_diff_hunks,
    select_impacted_tests,
)
from n3mo.core.coverage_ingestor import ingest_coverage_file
from n3mo.core.database import (
    get_connection,
    release_connection,
    replace_project_test_coverage,
    use_db_backend,
    use_sqlite_target,
)
from n3mo.core.graph_queries import fetch_project_id
from n3mo.core.run_indexer import run_indexer_for_path


def _run_pytest_files(repo_dir: str, files: list[str]) -> tuple[float, int, set[str]]:
    if not files:
        return 0.0, 0, set()
    t0 = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *files],
        cwd=repo_dir,
        capture_output=True,
        text=True,
    )
    dt = time.perf_counter() - t0
    failed: set[str] = set()
    for line in (proc.stdout + "\n" + proc.stderr).splitlines():
        if line.startswith("FAILED "):
            tfile = line.split("FAILED ", 1)[1].split("::", 1)[0].strip().replace("\\", "/")
            failed.add(tfile)
    return dt, proc.returncode, failed


def _ensure_cov_collected(repo_dir: str) -> str:
    cov_path = os.path.join(tempfile.gettempdir(), "n3mo_replay.coverage")
    if os.path.isfile(cov_path):
        os.remove(cov_path)
    env = {**os.environ, "COVERAGE_FILE": cov_path}
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--cov=n3mo", "--cov-context=test", "tests/"],
        cwd=repo_dir,
        env=env,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Baseline coverage run failed:\n{proc.stdout}\n{proc.stderr}")
    return cov_path


def main() -> None:
    repo_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    ok, msg = run_indexer_for_path(repo_dir, backend="sqlite", quiet=True)
    if not ok:
        raise RuntimeError(msg)

    with use_db_backend("sqlite"), use_sqlite_target(repo_dir):
        conn = get_connection(target_dir=repo_dir)
        try:
            with conn.cursor() as cur:
                project_id = fetch_project_id(cur, repo_dir, fallback_name="n3mo", conn=conn)
        finally:
            release_connection(conn)
        assert project_id is not None

        # 1. Baseline full pytest time
        all_tests = sorted(
            f"tests/{f}" for f in os.listdir(os.path.join(repo_dir, "tests"))
            if f.startswith("test_") and f.endswith(".py")
        )
        full_time, rc, _ = _run_pytest_files(repo_dir, all_tests)
        print(f"Baseline full suite ({len(all_tests)} files): {full_time:.2f}s (rc={rc})\n")

        # 2. Collect dynamic coverage context cleanly
        cov_file = _ensure_cov_collected(repo_dir)
        try:
            # First evaluate STATIC-ONLY (with coverage cleared) vs HYBRID (with coverage ingested)
            fault_scenarios = [
                ("n3mo/core/coverage_ingestor.py", 35, "            if byte_val & (1 << bit_i):\n", "            if not (byte_val & (1 << bit_i)):\n"),
                ("n3mo/core/resolve_calls.py", 275, "                if not matched_id and not is_method_call and not is_super_call and \".\" not in norm_call_name:\n", "                if False:\n"),
                ("n3mo/core/crawler.py", 29, "    if name_lower.endswith(\".t\"):\n", "    if name_lower.endswith(\".py\"):\n"),
                ("n3mo/core/database.py", 220, "    return \"sqlite\"\n", "    return \"postgres\"\n"),
                ("n3mo/core/core_engine.py", 574, "    return f\" — {len(nums)} call site{suffix} ({preview})\"\n", "    return \"\"\n"),
            ]

            static_caught = 0
            hybrid_caught = 0
            evaluated = 0
            hybrid_times: list[float] = []

            for rel_path, approx_line, target_snip, broken_snip in fault_scenarios:
                abs_path = os.path.join(repo_dir, rel_path)
                with open(abs_path, "r", encoding="utf-8") as f:
                    orig_src = f.read()
                if target_snip not in orig_src:
                    print(f"[SKIP] Could not match snippet in {rel_path}")
                    continue

                broken_line = orig_src.split(target_snip, 1)[0].count("\n") + 1
                try:
                    with open(abs_path, "w", encoding="utf-8") as f:
                        f.write(orig_src.replace(target_snip, broken_snip, 1))

                    # Ground truth: which test files actually fail on full suite?
                    _ft, _frc, actual_failed = _run_pytest_files(repo_dir, all_tests)
                    if not actual_failed:
                        print(f"[SKIP] Mutation in {rel_path} caused 0 failures")
                        continue

                    evaluated += 1
                    merged = get_impact_for_changed_files(
                        project_id,
                        [rel_path],
                        file_line_ranges={rel_path: [(broken_line, broken_line)]},
                        is_head=True,
                    )

                    # A. Static-only
                    replace_project_test_coverage(project_id, [])
                    sel_static = select_impacted_tests(
                        repo_dir,
                        merged,
                        [rel_path],
                        project_id=project_id,
                        head_ranges={rel_path: [(broken_line, broken_line)]},
                        mode="balanced",
                    )
                    static_hit = actual_failed.issubset(set(sel_static["selected"]))
                    if static_hit:
                        static_caught += 1

                    # B. Hybrid AST + .coverage
                    ingest_coverage_file(repo_dir, cov_file=cov_file, backend="sqlite")
                    t0 = time.perf_counter()
                    sel_hybrid = select_impacted_tests(
                        repo_dir,
                        merged,
                        [rel_path],
                        project_id=project_id,
                        head_ranges={rel_path: [(broken_line, broken_line)]},
                        mode="fast",
                    )
                    sel_dt = time.perf_counter() - t0
                    run_dt, _rrc, hyb_failed = _run_pytest_files(repo_dir, sel_hybrid["selected"])
                    hybrid_times.append(sel_dt + run_dt)
                    hyb_hit = bool(actual_failed & hyb_failed) and actual_failed.issubset(set(sel_hybrid["selected"]))
                    if hyb_hit:
                        hybrid_caught += 1

                    print(
                        f"Fault [{rel_path}:{broken_line}] actual_failed={sorted(actual_failed)}\n"
                        f"  Static: {len(sel_static['selected'])}/{len(all_tests)} files | caught_all={static_hit}\n"
                        f"  Hybrid: {len(sel_hybrid['selected'])}/{len(all_tests)} files | caught_all={hyb_hit} "
                        f"| time={sel_dt + run_dt:.2f}s (vs {full_time:.2f}s)"
                    )
                finally:
                    with open(abs_path, "w", encoding="utf-8") as f:
                        f.write(orig_src)

            print("\n=== PR / FAULT REPLAY SUMMARY ===")
            print(f"Mutations evaluated:      {evaluated}")
            print(f"Static-only catch rate:   {static_caught}/{evaluated}")
            print(f"Hybrid (.coverage+AST):   {hybrid_caught}/{evaluated}")
            if hybrid_times:
                avg_hyb = sum(hybrid_times) / len(hybrid_times)
                print(
                    f"Avg hybrid runtime:       {avg_hyb:.2f}s vs {full_time:.2f}s "
                    f"({100.0 * (full_time - avg_hyb) / max(0.01, full_time):+.1f}%)"
                )

            # Also report historical PR replay (PR #47 & PR #48) with coverage ingested
            ingest_coverage_file(repo_dir, cov_file=cov_file, backend="sqlite")
            for label, base_ref, head_ref in [
                ("PR #47 Security fix", "aa105ea~1", "aa105ea"),
                ("PR #48 Alembic migrations", "0d561dd", "81401e6"),
            ]:
                dinfo = parse_diff_hunks(repo_dir, base_ref, head_ref)
                ch = dinfo.get("changed_files", [])
                b_imp = get_impact_for_changed_files(project_id, ch, file_line_ranges=dinfo.get("base_ranges", {}), is_head=False)
                h_imp = get_impact_for_changed_files(project_id, ch, file_line_ranges=dinfo.get("head_ranges", {}), is_head=True)
                sel = select_impacted_tests(
                    repo_dir,
                    merge_impacts(b_imp, h_imp),
                    ch,
                    project_id=project_id,
                    base_ranges=dinfo.get("base_ranges", {}),
                    head_ranges=dinfo.get("head_ranges", {}),
                )
                print(f"[{label}] selected={len(sel['selected'])}/{sel['total_tests']} (full_suite={sel['full_suite_recommended']})")
        finally:
            if os.path.isfile(cov_file):
                os.remove(cov_file)


if __name__ == "__main__":
    main()
