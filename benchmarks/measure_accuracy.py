# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-or-later).
# You may obtain a copy of the License at
# https://www.gnu.org/licenses/agpl-3.0.html

"""Measure static call-graph precision and recall against sys.setprofile ground truth on a Python repo."""

import argparse
from collections import defaultdict
import os
import runpy
import sys

from n3mo.core.database import get_connection, release_connection, use_db_backend, use_sqlite_target
from n3mo.core.run_indexer import run_indexer_for_path


def _find_enclosing_symbol(symbols_in_file: list[dict], line_no: int) -> dict | None:
    cands = [s for s in symbols_in_file if s["kind"] == "FUNCTION" and s["start_line"] <= line_no <= s["end_line"]]
    if not cands:
        cands = [s for s in symbols_in_file if s["start_line"] <= line_no <= s["end_line"]]
    if not cands:
        return None
    cands.sort(key=lambda s: (s["end_line"] - s["start_line"], -s["start_line"]))
    return cands[0]


def _match_callee_symbol(symbols_in_file: list[dict], func_name: str, firstlineno: int) -> dict | None:
    if func_name in ("<module>", "<listcomp>", "<dictcomp>", "<setcomp>", "<genexpr>", "<lambda>"):
        return None
    cands = [s for s in symbols_in_file if s["name"] == func_name and s["kind"] == "FUNCTION"]
    if not cands:
        return None
    if len(cands) == 1:
        return cands[0]
    cands.sort(key=lambda s: abs(s["start_line"] - firstlineno))
    return cands[0]


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure N3MO call-graph precision and recall using sys.setprofile.")
    parser.add_argument("--repo", required=True, help="Path to repository root (e.g. local Django checkout)")
    parser.add_argument("--pkg-subdir", default="django", help="Package subdirectory to trace under --repo")
    parser.add_argument("--deps-dir", default="", help="Optional extra site-packages directory to add to sys.path")
    parser.add_argument(
        "--test-labels",
        nargs="+",
        default=["view_tests", "generic_views", "model_forms", "urls", "middleware"],
        help="Django test labels to run under sys.setprofile",
    )
    args = parser.parse_args()

    repo_root = os.path.abspath(args.repo)
    if args.deps_dir and os.path.isdir(args.deps_dir):
        sys.path.insert(0, os.path.abspath(args.deps_dir))
    sys.path.insert(0, repo_root)
    sys.path.insert(0, os.path.join(repo_root, "tests"))

    ok, msg = run_indexer_for_path(repo_root, backend="sqlite", quiet=True)
    if not ok:
        raise RuntimeError(f"Indexing failed: {msg}")

    with use_db_backend("sqlite"), use_sqlite_target(repo_root):
        conn = get_connection(target_dir=repo_root)
        try:
            with conn.cursor() as cur:
                project_id = cur.execute("SELECT id FROM projects LIMIT 1").fetchone()[0]
                symbols_rows = cur.execute(
                    "SELECT id, name, file_path, parent_id, kind, start_line, end_line "
                    "FROM symbols WHERE project_id = ?",
                    (project_id,),
                ).fetchall()
                calls_rows = cur.execute(
                    "SELECT id, source_symbol_id, call_name, line_number, resolved_symbol_id "
                    "FROM calls WHERE project_id = ?",
                    (project_id,),
                ).fetchall()
        finally:
            release_connection(conn)

    symbol_by_id: dict[str, dict] = {}
    symbols_by_file: dict[str, list[dict]] = defaultdict(list)
    for s_id, s_name, s_file, s_parent, s_kind, s_start, s_end in symbols_rows:
        f_norm = s_file.replace("\\", "/")
        info = {
            "id": s_id,
            "name": s_name,
            "file_path": f_norm,
            "parent_id": s_parent,
            "kind": s_kind,
            "start_line": s_start,
            "end_line": s_end,
        }
        symbol_by_id[s_id] = info
        symbols_by_file[f_norm].append(info)

    pkg_prefix = os.path.join(repo_root, args.pkg_subdir).replace("\\", "/").rstrip("/") + "/"
    root_norm = repo_root.replace("\\", "/").rstrip("/") + "/"
    root_len = len(root_norm)

    raw_site_edges: dict[tuple[str, int], set[tuple[str, str, int]]] = defaultdict(set)

    def profiler(frame, event, _arg):
        if event != "call":
            return
        callee_code = frame.f_code
        callee_file = callee_code.co_filename.replace("\\", "/")
        if not callee_file.startswith(pkg_prefix):
            return
        back = frame.f_back
        if back is None:
            return
        caller_file = back.f_code.co_filename.replace("\\", "/")
        if not caller_file.startswith(pkg_prefix):
            return
        raw_site_edges[(caller_file[root_len:], back.f_lineno)].add(
            (callee_file[root_len:], callee_code.co_name, callee_code.co_firstlineno)
        )

    runtests_py = os.path.join(repo_root, "tests", "runtests.py")
    sys.argv = [runtests_py, *args.test_labels, "--parallel", "1", "-v", "0"]
    old_cwd = os.getcwd()
    os.chdir(os.path.join(repo_root, "tests"))
    sys.setprofile(profiler)
    try:
        try:
            runpy.run_path(runtests_py, run_name="__main__")
        except SystemExit:
            pass
    finally:
        sys.setprofile(None)
        os.chdir(old_cwd)

    runtime_edges: set[tuple[str, str]] = set()
    runtime_site_callees: dict[tuple[str, int], set[str]] = defaultdict(set)

    for (caller_rel, caller_line), targets in raw_site_edges.items():
        csym = _find_enclosing_symbol(symbols_by_file.get(caller_rel, []), caller_line)
        if not csym:
            continue
        for callee_rel, callee_name, callee_first in targets:
            tsym = _match_callee_symbol(symbols_by_file.get(callee_rel, []), callee_name, callee_first)
            if not tsym:
                continue
            runtime_edges.add((csym["id"], tsym["id"]))
            runtime_site_callees[(csym["id"], caller_line)].add(tsym["id"])
            if callee_name in ("__init__", "__new__") and tsym.get("parent_id"):
                runtime_site_callees[(csym["id"], caller_line)].add(tsym["parent_id"])

    n3mo_resolved_edges: set[tuple[str, str]] = set()
    site_preds: dict[tuple[str, int], list[str]] = defaultdict(list)
    total_resolved = 0
    for _cid, src_id, _cname, line_no, res_id in calls_rows:
        if res_id:
            total_resolved += 1
            n3mo_resolved_edges.add((src_id, res_id))
            site_preds[(src_id, line_no)].append(res_id)

    matched_exact = runtime_edges & n3mo_resolved_edges
    matched_with_class = {
        e for e in runtime_edges
        if e in n3mo_resolved_edges
        or (
            symbol_by_id[e[1]]["name"] in ("__init__", "__new__")
            and symbol_by_id[e[1]].get("parent_id")
            and (e[0], symbol_by_id[e[1]]["parent_id"]) in n3mo_resolved_edges
        )
    }

    corr, tot = 0, 0
    for site, actuals in runtime_site_callees.items():
        for res_id in site_preds.get(site, []):
            tot += 1
            if res_id in actuals:
                corr += 1

    print("=== PRODUCTION N3MO ACCURACY REPORT ===")
    print(f"Indexed files:              {len(symbols_by_file)}")
    print(f"Total symbols:              {len(symbol_by_id)}")
    print(f"Extracted calls:            {len(calls_rows)}")
    print(f"Resolved calls:             {total_resolved} ({100.0 * total_resolved / max(1, len(calls_rows)):.1f}%)")
    print(f"Observed runtime edges:     {len(runtime_edges)}")
    print(f"Executed-site Precision:    {corr} / {tot} = {100.0 * corr / max(1, tot):.1f}%")
    print(f"Exact fn Recall:            {len(matched_exact)} / {len(runtime_edges)} = {100.0 * len(matched_exact) / max(1, len(runtime_edges)):.1f}%")
    print(f"Recall (+Class->__init__):  {len(matched_with_class)} / {len(runtime_edges)} = {100.0 * len(matched_with_class) / max(1, len(runtime_edges)):.1f}%")


if __name__ == "__main__":
    main()
