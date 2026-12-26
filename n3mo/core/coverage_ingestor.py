# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-or-later).
# You may obtain a copy of the License at
# https://www.gnu.org/licenses/agpl-3.0.html

"""Ingest pytest/coverage.py dynamic test contexts into N3MO's ``test_line_coverage`` table."""

from __future__ import annotations

from collections import defaultdict
import json
import os
import sqlite3
import subprocess
from typing import Iterable

from n3mo.core.crawler import IGNORED_DIRS, is_test_or_mock_file
from n3mo.core.database import (
    ensure_project,
    get_connection,
    get_db_backend,
    release_connection,
    replace_project_test_coverage,
    use_db_backend,
    use_sqlite_target,
)
from n3mo.core.graph_queries import fetch_project_id


def numbits_to_lines(numbits: bytes) -> list[int]:
    """Decode a ``coverage.py`` SQLite ``numbits`` blob into sorted line numbers."""
    lines: list[int] = []
    for byte_i, byte_val in enumerate(numbits):
        if not byte_val:
            continue
        base = byte_i * 8
        for bit_i in range(8):
            if byte_val & (1 << bit_i):
                lines.append(base + bit_i)
    return lines


def compress_line_ranges(lines: Iterable[int]) -> list[list[int]]:
    """Collapse sorted/unsorted line ints into compact inclusive ``[[start, end], ...]`` intervals."""
    unique = sorted({int(ln) for ln in lines if ln and int(ln) > 0})
    if not unique:
        return []
    ranges: list[list[int]] = [[unique[0], unique[0]]]
    for ln in unique[1:]:
        if ln <= ranges[-1][1] + 1:
            ranges[-1][1] = ln
        else:
            ranges.append([ln, ln])
    return ranges


def ranges_intersect(
    cov_ranges: list[list[int]],
    query_ranges: list[tuple[int, int]],
    pad: int = 2,
) -> bool:
    """Return True if any interval in *cov_ranges* intersects any ``(start, end)`` in *query_ranges*."""
    if not cov_ranges or not query_ranges:
        return False
    for q_start, q_end in query_ranges:
        lo = max(1, q_start - pad)
        hi = q_end + pad
        for c_start, c_end in cov_ranges:
            if c_start <= hi and c_end >= lo:
                return True
    return False


def _normalize_source_path(raw_path: str, repo_abs: str) -> str | None:
    if not raw_path:
        return None
    candidate = raw_path
    if os.path.isabs(candidate):
        try:
            rel = os.path.relpath(os.path.abspath(candidate), repo_abs)
        except ValueError:
            return None
        if rel.startswith(".."):
            return None
        norm = rel.replace("\\", "/").lstrip("./")
    else:
        norm = candidate.replace("\\", "/").lstrip("./")

    parts = [p.lower() for p in norm.split("/") if p]
    if any(p in IGNORED_DIRS for p in parts):
        return None
    if norm and is_test_or_mock_file(os.path.basename(norm)):
        return None
    return norm or None


def parse_coverage_context(ctx: str, repo_abs: str) -> str | None:
    """Map a coverage dynamic context string to a repository-relative test file path."""
    if not ctx:
        return None
    cleaned = ctx.strip()
    if not cleaned:
        return None
    # Strip pytest-cov phase suffix: "...::test_name|run" -> "...::test_name"
    if "|" in cleaned:
        cleaned = cleaned.rsplit("|", 1)[0].strip()
    if not cleaned:
        return None

    # Pytest node ID format: "tests/test_foo.py::TestCls::test_bar"
    if "::" in cleaned:
        test_part = cleaned.split("::", 1)[0].replace("\\", "/").lstrip("./")
        if os.path.isabs(test_part):
            try:
                test_part = os.path.relpath(test_part, repo_abs).replace("\\", "/")
            except ValueError:
                return None
        return test_part if not test_part.startswith("..") else None

    # Dotted unittest/module format: "tests.test_foo.MyTest.test_bar"
    if "." in cleaned and "/" not in cleaned and "\\" not in cleaned:
        parts = cleaned.split(".")
        for end in range(len(parts), 0, -1):
            rel_py = "/".join(parts[:end]) + ".py"
            if os.path.isfile(os.path.join(repo_abs, rel_py)):
                return rel_py
            rel_tests_py = "tests/" + rel_py
            if os.path.isfile(os.path.join(repo_abs, rel_tests_py)):
                return rel_tests_py

    norm = cleaned.replace("\\", "/").lstrip("./")
    if norm.endswith(".py") and os.path.isfile(os.path.join(repo_abs, norm)):
        return norm
    return None


def _load_from_coverage_sqlite(cov_path: str, repo_abs: str) -> dict[tuple[str, str], set[int]]:
    per_pair: dict[tuple[str, str], set[int]] = defaultdict(set)
    conn = sqlite3.connect(cov_path)
    try:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        }
        if not {"file", "context"}.issubset(tables):
            raise ValueError(f"'{cov_path}' does not appear to be a valid coverage.py SQLite file.")

        files_map = {
            fid: _normalize_source_path(fpath, repo_abs)
            for fid, fpath in conn.execute("SELECT id, path FROM file").fetchall()
        }
        ctx_map = {
            cid: parse_coverage_context(cname, repo_abs)
            for cid, cname in conn.execute("SELECT id, context FROM context").fetchall()
        }

        has_line_bits = "line_bits" in tables
        row_found = False
        if has_line_bits:
            for fid, cid, blob in conn.execute("SELECT file_id, context_id, numbits FROM line_bits"):
                row_found = True
                src_rel = files_map.get(fid)
                test_rel = ctx_map.get(cid)
                if not src_rel or not test_rel or not blob:
                    continue
                per_pair[(src_rel, test_rel)].update(numbits_to_lines(bytes(blob)))

        if not row_found and "arc" in tables:
            for fid, cid, fromno, tono in conn.execute(
                "SELECT file_id, context_id, fromno, tono FROM arc"
            ):
                src_rel = files_map.get(fid)
                test_rel = ctx_map.get(cid)
                if not src_rel or not test_rel:
                    continue
                if fromno and fromno > 0:
                    per_pair[(src_rel, test_rel)].add(int(fromno))
                if tono and tono > 0:
                    per_pair[(src_rel, test_rel)].add(int(tono))
    finally:
        conn.close()
    return per_pair


def _load_from_coverage_json(cov_path: str, repo_abs: str) -> dict[tuple[str, str], set[int]]:
    per_pair: dict[tuple[str, str], set[int]] = defaultdict(set)
    with open(cov_path, "r", encoding="utf-8") as f:
        payload = json.load(f)

    files_obj = payload.get("files", {})
    if not isinstance(files_obj, dict):
        return per_pair

    for raw_file, info in files_obj.items():
        src_rel = _normalize_source_path(raw_file, repo_abs)
        if not src_rel or not isinstance(info, dict):
            continue
        contexts = info.get("contexts", {})
        if not isinstance(contexts, dict):
            continue
        for line_str, ctx_list in contexts.items():
            try:
                ln = int(line_str)
            except (TypeError, ValueError):
                continue
            if not isinstance(ctx_list, list):
                continue
            for ctx in ctx_list:
                test_rel = parse_coverage_context(str(ctx), repo_abs)
                if test_rel:
                    per_pair[(src_rel, test_rel)].add(ln)
    return per_pair


def load_coverage_entries(
    cov_path: str,
    repo_dir: str,
    commit_sha: str | None = None,
) -> list[tuple[str, str, str | None, str, str | None]]:
    """Parse ``.coverage`` SQLite or ``coverage.json`` into DB-ready rows."""
    if not os.path.isfile(cov_path):
        raise FileNotFoundError(f"Coverage file not found: {cov_path}")

    repo_abs = os.path.abspath(repo_dir)
    if cov_path.lower().endswith(".json"):
        per_pair = _load_from_coverage_json(cov_path, repo_abs)
    else:
        per_pair = _load_from_coverage_sqlite(cov_path, repo_abs)

    entries: list[tuple[str, str, str | None, str, str | None]] = []
    for (src_rel, test_rel), lines in sorted(per_pair.items()):
        ranges = compress_line_ranges(lines)
        if not ranges:
            continue
        entries.append((src_rel, test_rel, None, json.dumps(ranges), commit_sha))
    return entries


def _current_head_sha(repo_dir: str) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_dir,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0:
            return proc.stdout.strip() or None
    except Exception:
        pass
    return None


def ingest_coverage_file(
    target_dir: str,
    cov_file: str | None = None,
    backend: str | None = None,
    commit_sha: str | None = None,
) -> dict:
    """Ingest dynamic test coverage from *cov_file* into *target_dir*'s N3MO database."""
    repo_abs = os.path.abspath(target_dir)
    cov_path = os.path.abspath(cov_file) if cov_file else os.path.join(repo_abs, ".coverage")
    sha = commit_sha or _current_head_sha(repo_abs)

    entries = load_coverage_entries(cov_path, repo_abs, commit_sha=sha)
    active_backend = get_db_backend(backend)

    with use_db_backend(active_backend), use_sqlite_target(repo_abs):
        conn = get_connection(target_dir=repo_abs, backend_override=active_backend)
        project_id: str | None = None
        try:
            with conn.cursor() as cur:
                project_id = fetch_project_id(
                    cur, repo_abs, fallback_name=os.path.basename(repo_abs), conn=conn
                )
        finally:
            release_connection(conn)

        if not project_id:
            project_id = ensure_project(os.path.basename(repo_abs), repo_url=repo_abs)

        written = replace_project_test_coverage(project_id, entries)

    return {
        "project_id": project_id,
        "backend": active_backend,
        "cov_file": cov_path,
        "rows_written": written,
        "source_files": len({e[0] for e in entries}),
        "test_files": len({e[1] for e in entries}),
        "commit_sha": sha,
    }
