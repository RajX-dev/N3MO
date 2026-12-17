# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-or-later).
# You may obtain a copy of the License at
# https://www.gnu.org/licenses/agpl-3.0.html

"""Benchmark diff-based test selection and CI runtime savings on N3MO."""

import os
import subprocess
import sys
import time

from n3mo.core.core_engine import (
    get_impact_for_changed_files,
    merge_impacts,
    parse_diff_hunks,
    select_impacted_tests,
)
from n3mo.core.database import get_connection, release_connection, use_db_backend, use_sqlite_target
from n3mo.core.graph_queries import fetch_project_id
from n3mo.core.run_indexer import run_indexer_for_path


def _run_pytest(repo_dir: str, targets: list[str]) -> tuple[float, int, str]:
    start = time.perf_counter()
    if not targets:
        return 0.0, 0, "0 tests needed (non-code change)"
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *targets],
        cwd=repo_dir,
        capture_output=True,
        text=True,
    )
    elapsed = time.perf_counter() - start
    last_line = (proc.stdout.strip().splitlines() or [""])[-1]
    return elapsed, proc.returncode, last_line


def main() -> None:
    repo_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    ok, msg = run_indexer_for_path(repo_dir, backend="sqlite", quiet=True)
    if not ok:
        raise RuntimeError(f"Indexing failed: {msg}")

    with use_db_backend("sqlite"), use_sqlite_target(repo_dir):
        conn = get_connection(target_dir=repo_dir)
        try:
            with conn.cursor() as cur:
                project_id = fetch_project_id(cur, repo_dir, fallback_name="n3mo", conn=conn)
        finally:
            release_connection(conn)

        assert project_id is not None

        # Baseline full test suite
        full_time, full_rc, full_summary = _run_pytest(repo_dir, ["tests/"])
        print(f"Full Suite (`pytest tests/`): {full_time:.2f}s | rc={full_rc} | {full_summary}\n")

        scenarios = [
            ("Docs-only change (README.md)", None, None, ["README.md"]),
            ("PR #47 Security fix (postgres loopback & auth)", "aa105ea~1", "aa105ea", None),
            ("PR #48 Alembic migrations", "0d561dd", "81401e6", None),
            ("Core resolver change (resolve_calls.py)", None, None, ["n3mo/core/resolve_calls.py"]),
            ("MCP server change (mcp_server.py)", None, None, ["n3mo/mcp/mcp_server.py"]),
        ]

        for label, base_ref, head_ref, explicit_files in scenarios:
            t0 = time.perf_counter()
            if base_ref and head_ref:
                diff_info = parse_diff_hunks(repo_dir, base_ref, head_ref)
                changed = diff_info.get("changed_files", [])
                base_imp = get_impact_for_changed_files(
                    project_id,
                    changed,
                    file_line_ranges=diff_info.get("base_ranges", {}),
                    added_files=diff_info.get("added_files", set()),
                    deleted_files=diff_info.get("deleted_files", set()),
                    is_head=False,
                )
                head_imp = get_impact_for_changed_files(
                    project_id,
                    changed,
                    file_line_ranges=diff_info.get("head_ranges", {}),
                    added_files=diff_info.get("added_files", set()),
                    deleted_files=diff_info.get("deleted_files", set()),
                    is_head=True,
                )
                merged = merge_impacts(base_imp, head_imp)
            else:
                changed = explicit_files or []
                merged = (
                    get_impact_for_changed_files(project_id, changed, is_head=True)
                    if any(f.endswith(".py") for f in changed)
                    else {}
                )

            sel = select_impacted_tests(repo_dir, merged, changed)
            sel_time = time.perf_counter() - t0
            run_targets = ["tests/"] if sel["full_suite_recommended"] else sel["selected"]
            test_time, rc, summary = _run_pytest(repo_dir, run_targets)
            total_time = sel_time + test_time
            saved_pct = 100.0 * (full_time - total_time) / max(0.01, full_time)
            print(f"[{label}]")
            print(
                f"  Selected: {len(sel['selected'])}/{sel['total_tests']} files "
                f"(full_suite={sel['full_suite_recommended']}) -> {sel['selected']}"
            )
            print(
                f"  Time: select={sel_time:.2f}s + pytest={test_time:.2f}s = {total_time:.2f}s "
                f"({saved_pct:+.1f}% vs full) | rc={rc} | {summary}\n"
            )


if __name__ == "__main__":
    main()
