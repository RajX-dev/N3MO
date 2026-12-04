# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-or-later).
# You may obtain a copy of the License at
# https://www.gnu.org/licenses/agpl-3.0.html

"""Backend-agnostic graph and symbol queries for SQLite and PostgreSQL."""

from __future__ import annotations

import os
from typing import Any


def cursor_is_sqlite(cur: Any, conn: Any = None) -> bool:
    """Return True when the active cursor/connection is N3MO's SQLite wrapper."""
    if getattr(cur, "backend", None) == "sqlite":
        return True
    if conn is not None and getattr(conn, "backend", None) == "sqlite":
        return True
    return False


def placeholder(cur: Any, conn: Any = None) -> str:
    """Return parameter placeholder for the active cursor ('?' or '%s')."""
    return "?" if cursor_is_sqlite(cur, conn) else "%s"


def fetch_project_id(
    cur: Any, repo_url: str, fallback_name: str | None = None, conn: Any = None
) -> str | None:
    """Look up project ID by repo_url (with optional folder-name fallback)."""
    ph = placeholder(cur, conn)
    # Test PR trigger: verify final verdict report with test-ref scan
    cur.execute(f"SELECT id FROM projects WHERE repo_url = {ph}", (repo_url,))
    proj = cur.fetchone()
    if not proj and fallback_name is not None:
        cur.execute(f"SELECT id FROM projects WHERE name = {ph}", (fallback_name,))
        proj = cur.fetchone()
    return str(proj[0]) if proj else None


def fetch_changed_file_symbols(
    cur: Any, project_id: str, changed_files: list[str], conn: Any = None
) -> list[tuple[Any, ...]]:
    """Fetch (id, name, file_path, start_line, end_line) for symbols inside changed files."""
    if not changed_files:
        return []
    norm_changed = [f.replace("\\", "/") for f in changed_files]

    if cursor_is_sqlite(cur, conn):
        placeholders = ", ".join(["?"] * len(changed_files))
        norm_placeholders = ", ".join(["?"] * len(norm_changed))
        sql = f"""
        SELECT id, name, file_path, start_line, end_line
        FROM symbols
        WHERE project_id = ?
          AND (
              file_path IN ({placeholders})
              OR REPLACE(file_path, '\\', '/') IN ({norm_placeholders})
          )
        """
        params: tuple[Any, ...] = (project_id, *changed_files, *norm_changed)
        cur.execute(sql, params)
    else:
        cur.execute(
            """
            SELECT id, name, file_path, start_line, end_line
            FROM symbols
            WHERE project_id = %s
              AND (file_path = ANY(%s) OR replace(file_path, '\\', '/') = ANY(%s))
            """,
            (project_id, changed_files, norm_changed),
        )
    return cur.fetchall()


def fetch_blast_radius_rows(
    cur: Any,
    target_symbol_id: str,
    max_depth: int = 3,
    conn: Any = None,
) -> list[tuple[Any, ...]]:
    """
    Run cycle-guarded recursive blast-radius traversal up to *max_depth*.
    Returns tuples: (source_id, source_name, source_file, target_id, target_name, depth).
    """
    if cursor_is_sqlite(cur, conn):
        query = """
        WITH RECURSIVE impact_chain AS (
            SELECT
                c.source_symbol_id AS source_id,
                s.name AS source_name,
                s.file_path AS source_file,
                c.resolved_symbol_id AS target_id,
                target_sym.name AS target_name,
                1 AS depth,
                ',' || c.source_symbol_id || ',' AS path,
                0 AS cycle
            FROM calls c
            JOIN symbols s ON c.source_symbol_id = s.id
            JOIN symbols target_sym ON c.resolved_symbol_id = target_sym.id
            WHERE c.resolved_symbol_id = ?
              AND c.source_symbol_id != ?

            UNION

            SELECT
                c.source_symbol_id AS source_id,
                s.name AS source_name,
                s.file_path AS source_file,
                ic.source_id AS target_id,
                ic.source_name AS target_name,
                ic.depth + 1 AS depth,
                ic.path || c.source_symbol_id || ',',
                CASE WHEN INSTR(ic.path, ',' || c.source_symbol_id || ',') > 0 THEN 1 ELSE 0 END
            FROM impact_chain ic
            JOIN calls c ON c.resolved_symbol_id = ic.source_id
            JOIN symbols s ON c.source_symbol_id = s.id
            WHERE ic.depth < ?
              AND ic.cycle = 0
              AND c.source_symbol_id != ic.source_id
              AND INSTR(ic.path, ',' || c.source_symbol_id || ',') = 0
        )
        SELECT DISTINCT
            source_id,
            source_name,
            source_file,
            target_id,
            target_name,
            depth
        FROM impact_chain
        WHERE cycle = 0
        ORDER BY depth ASC, source_file, source_name;
        """
        cur.execute(query, (target_symbol_id, target_symbol_id, max_depth))
    else:
        query = """
        WITH RECURSIVE impact_chain AS (
            SELECT
                c.source_symbol_id AS source_id,
                s.name AS source_name,
                s.file_path AS source_file,
                c.resolved_symbol_id AS target_id,
                target_sym.name AS target_name,
                1 AS depth,
                ARRAY[c.source_symbol_id] AS path,
                FALSE AS cycle
            FROM calls c
            JOIN symbols s ON c.source_symbol_id = s.id
            JOIN symbols target_sym ON c.resolved_symbol_id = target_sym.id
            WHERE c.resolved_symbol_id = %s
              AND c.source_symbol_id != %s
            GROUP BY c.source_symbol_id, s.name, s.file_path, c.resolved_symbol_id, target_sym.name

            UNION ALL

            SELECT
                c.source_symbol_id AS source_id,
                s.name AS source_name,
                s.file_path AS source_file,
                ic.source_id AS target_id,
                ic.source_name AS target_name,
                ic.depth + 1 AS depth,
                ic.path || c.source_symbol_id,
                c.source_symbol_id = ANY(ic.path)
            FROM impact_chain ic
            JOIN calls c ON c.resolved_symbol_id = ic.source_id
            JOIN symbols s ON c.source_symbol_id = s.id
            WHERE ic.depth < %s
              AND NOT ic.cycle
              AND c.source_symbol_id != ic.source_id
              AND NOT (c.source_symbol_id = ANY(ic.path))
            GROUP BY c.source_symbol_id, s.name, s.file_path, ic.source_id, ic.source_name, ic.depth, ic.path
        )
        SELECT
            source_id,
            source_name,
            source_file,
            target_id,
            target_name,
            depth
        FROM impact_chain
        WHERE NOT cycle
        ORDER BY depth ASC, source_file, source_name;
        """
        cur.execute(query, (target_symbol_id, target_symbol_id, max_depth))
    return cur.fetchall()


def fetch_cli_blast_radius_rows(
    cur: Any,
    target_symbol_id: str,
    depth: int = 3,
    conn: Any = None,
) -> list[tuple[Any, ...]]:
    """
    Return distinct CLI caller tuples: (source, file_path, line_number, depth, target).
    """
    if cursor_is_sqlite(cur, conn):
        query = """
        WITH RECURSIVE impact_chain AS (
            SELECT
                s.name AS source,
                s.file_path,
                c.line_number,
                1 AS depth,
                target_sym.name AS target,
                c.source_symbol_id AS source_id,
                ',' || c.source_symbol_id || ',' AS path,
                0 AS cycle
            FROM calls c
            JOIN symbols s ON c.source_symbol_id = s.id
            JOIN symbols target_sym ON c.resolved_symbol_id = target_sym.id
            WHERE c.resolved_symbol_id = ?

            UNION ALL

            SELECT
                s.name,
                s.file_path,
                c.line_number,
                ic.depth + 1,
                ic.source,
                c.source_symbol_id,
                ic.path || c.source_symbol_id || ',',
                CASE WHEN INSTR(ic.path, ',' || c.source_symbol_id || ',') > 0 THEN 1 ELSE 0 END
            FROM impact_chain ic
            JOIN calls c ON c.resolved_symbol_id = ic.source_id
            JOIN symbols s ON c.source_symbol_id = s.id
            WHERE ic.depth < ? + 1
              AND ic.cycle = 0
              AND INSTR(ic.path, ',' || c.source_symbol_id || ',') = 0
        )
        SELECT DISTINCT source, file_path, line_number, depth, target
        FROM impact_chain
        WHERE cycle = 0
        ORDER BY depth ASC, file_path;
        """
        cur.execute(query, (target_symbol_id, depth))
    else:
        query = """
        WITH RECURSIVE impact_chain AS (
            SELECT s.name AS source, s.file_path, c.line_number, 1 AS depth, target_sym.name AS target, c.source_symbol_id AS source_id,
                   ARRAY[c.source_symbol_id] AS path,
                   FALSE AS cycle
            FROM calls c
            JOIN symbols s ON c.source_symbol_id = s.id
            JOIN symbols target_sym ON c.resolved_symbol_id = target_sym.id
            WHERE c.resolved_symbol_id = %s
            UNION ALL
            SELECT s.name, s.file_path, c.line_number, ic.depth + 1, ic.source, c.source_symbol_id,
                   ic.path || c.source_symbol_id,
                   c.source_symbol_id = ANY(ic.path)
            FROM impact_chain ic
            JOIN calls c ON c.resolved_symbol_id = ic.source_id
            JOIN symbols s ON c.source_symbol_id = s.id
            WHERE ic.depth < %s + 1 AND NOT ic.cycle
        )
        SELECT DISTINCT source, file_path, line_number, depth, target
        FROM impact_chain WHERE NOT cycle ORDER BY depth ASC, file_path;
        """
        cur.execute(query, (target_symbol_id, depth))
    return cur.fetchall()


def fetch_call_sites(
    cur: Any, src_ids: list[Any], tgt_ids: list[Any], conn: Any = None
) -> list[tuple[Any, ...]]:
    """Fetch (source_symbol_id, resolved_symbol_id, line_number) for caller edges."""
    if not src_ids or not tgt_ids:
        return []
    if cursor_is_sqlite(cur, conn):
        src_ph = ", ".join(["?"] * len(src_ids))
        tgt_ph = ", ".join(["?"] * len(tgt_ids))
        sql = f"""
        SELECT source_symbol_id, resolved_symbol_id, line_number
        FROM calls
        WHERE source_symbol_id IN ({src_ph}) AND resolved_symbol_id IN ({tgt_ph})
        ORDER BY line_number
        """
        cur.execute(sql, tuple(str(s) for s in src_ids) + tuple(str(t) for t in tgt_ids))
    else:
        cur.execute(
            """
            SELECT source_symbol_id, resolved_symbol_id, line_number
            FROM calls
            WHERE source_symbol_id = ANY(%s::uuid[]) AND resolved_symbol_id = ANY(%s::uuid[])
            ORDER BY line_number
            """,
            ([str(s) for s in src_ids], [str(t) for t in tgt_ids]),
        )
    return cur.fetchall()


def fetch_target_symbols(
    cur: Any,
    project_id: str,
    symbol_name: str,
    file_path: str | None = None,
    order_by_call_count: bool = False,
    limit: int | None = None,
    conn: Any = None,
) -> list[tuple[Any, ...]]:
    """Return candidate symbols as (id, name, file_path, start_line)."""
    ph = placeholder(cur, conn)
    limit_sql = f" LIMIT {int(limit)}" if limit is not None else ""

    if order_by_call_count:
        order_clause = "ORDER BY COALESCE(c.call_count, 0) DESC, s.start_line ASC"
        join_clause = (
            "LEFT JOIN (SELECT resolved_symbol_id, COUNT(*) AS call_count "
            "FROM calls GROUP BY resolved_symbol_id) c ON s.id = c.resolved_symbol_id"
        )
    else:
        order_clause = "ORDER BY s.start_line ASC" if file_path else "ORDER BY s.file_path, s.start_line ASC"
        join_clause = ""

    if file_path:
        norm_fpath = file_path.replace("\\", "/")
        cur.execute(
            f"""
            SELECT s.id, s.name, s.file_path, s.start_line
            FROM symbols s
            {join_clause}
            WHERE s.name = {ph} AND s.project_id = {ph}
              AND (s.file_path = {ph} OR replace(s.file_path, '\\', '/') LIKE {ph})
            {order_clause}{limit_sql}
            """,
            (symbol_name, project_id, file_path, f"%{norm_fpath}%"),
        )
    else:
        cur.execute(
            f"""
            SELECT s.id, s.name, s.file_path, s.start_line
            FROM symbols s
            {join_clause}
            WHERE s.name = {ph} AND s.project_id = {ph}
            {order_clause}{limit_sql}
            """,
            (symbol_name, project_id),
        )
    return cur.fetchall()


def fetch_symbol_definitions(
    cur: Any, project_id: str, symbol_name: str, conn: Any = None
) -> list[tuple[Any, ...]]:
    """Return (name, file_path, kind, signature, start_line) for *symbol_name*."""
    ph = placeholder(cur, conn)
    cur.execute(
        f"SELECT name, file_path, kind, signature, start_line FROM symbols WHERE name = {ph} AND project_id = {ph}",
        (symbol_name, project_id),
    )
    return cur.fetchall()


def fetch_forward_dependencies(cur: Any, target_symbol_id: str, conn: Any = None) -> list[tuple[Any, ...]]:
    """Return (call_name, line_number, file_path, resolved_name, kind) called by *target_symbol_id*."""
    ph = placeholder(cur, conn)
    cur.execute(
        f"""
        SELECT c.call_name, c.line_number, s.file_path, s.name, s.kind
        FROM calls c
        LEFT JOIN symbols s ON c.resolved_symbol_id = s.id
        WHERE c.source_symbol_id = {ph}
        ORDER BY c.line_number ASC
        """,
        (target_symbol_id,),
    )
    return cur.fetchall()


def fetch_file_symbols(
    cur: Any, project_id: str, file_path: str, conn: Any = None
) -> list[tuple[Any, ...]]:
    """Return (name, kind, signature, start_line, end_line) in files matching *file_path*."""
    ph = placeholder(cur, conn)
    norm_fpath = file_path.replace("\\", "/")
    cur.execute(
        f"""
        SELECT name, kind, signature, start_line, end_line
        FROM symbols
        WHERE project_id = {ph}
          AND (file_path LIKE {ph} OR replace(file_path, '\\', '/') LIKE {ph})
        ORDER BY start_line ASC
        """,
        (project_id, f"%{file_path}%", f"%{norm_fpath}%"),
    )
    return cur.fetchall()


def fetch_project_summary(cur: Any, project_id: str, conn: Any = None) -> dict[str, int]:
    """Return symbol/call/file counts for a project."""
    ph = placeholder(cur, conn)
    cur.execute(f"SELECT COUNT(*) FROM files WHERE project_id = {ph}", (project_id,))
    file_count = int((cur.fetchone() or (0,))[0])
    cur.execute(f"SELECT COUNT(*) FROM symbols WHERE project_id = {ph}", (project_id,))
    symbol_count = int((cur.fetchone() or (0,))[0])
    cur.execute(f"SELECT COUNT(*) FROM calls WHERE project_id = {ph}", (project_id,))
    call_count = int((cur.fetchone() or (0,))[0])
    return {"files": file_count, "symbols": symbol_count, "calls": call_count}


def resolve_project_path_for_db(project_path: str | None) -> str:
    """Resolve canonical repository path from explicit arg, env, or cwd."""
    return os.path.abspath(project_path or os.getenv("TARGET_CODE_DIR") or os.getcwd())
