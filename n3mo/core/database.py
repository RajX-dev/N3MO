# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-or-later).
# You may obtain a copy of the License at
# https://www.gnu.org/licenses/agpl-3.0.html

from __future__ import annotations

from contextlib import contextmanager
import contextvars
from importlib import metadata as importlib_metadata
import os
import secrets
import sqlite3
import threading
import uuid
from typing import Any, Iterator, Protocol

try:
    from psycopg2 import OperationalError as PgOperationalError
    from psycopg2 import pool as pg_pool
    from psycopg2.extras import execute_values

    HAS_PSYCOPG2 = True
    DatabaseConnectionError: type[Exception] = PgOperationalError
except ImportError:  # pragma: no cover - optional when psycopg2 is absent
    pg_pool = None  # type: ignore[assignment]
    execute_values = None  # type: ignore[assignment]
    HAS_PSYCOPG2 = False

    class DatabaseConnectionError(RuntimeError):  # type: ignore[no-redef]
        """Raised when database connectivity fails."""


_pool: Any = None
_pool_lock = threading.Lock()
_sqlite_init_lock = threading.Lock()
_initialized_sqlite_paths: set[str] = set()

_backend_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "n3mo_db_backend", default=None
)
_sqlite_path_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "n3mo_sqlite_path", default=None
)


class StorageBackend(Protocol):
    """Plugin interface for external N3MO storage adapters (e.g. n3mo-enterprise)."""

    def get_connection(self, target_dir: str | None = None) -> Any:
        ...

    def release_connection(self, conn: Any) -> None:
        ...


_registered_backends: dict[str, StorageBackend] = {}
_entrypoints_loaded = False
_registry_lock = threading.Lock()


def _load_entrypoint_backends() -> None:
    """Discover external storage backend plugins registered under 'n3mo.storage_backends'."""
    global _entrypoints_loaded
    if _entrypoints_loaded:
        return
    with _registry_lock:
        if _entrypoints_loaded:
            return
        try:
            raw_eps: Any = importlib_metadata.entry_points()
            if hasattr(raw_eps, "select"):
                eps = raw_eps.select(group="n3mo.storage_backends")
            elif isinstance(raw_eps, dict):
                eps = raw_eps.get("n3mo.storage_backends", ())
            else:
                eps = ()
            for ep in eps:
                try:
                    loaded = ep.load()
                    backend = loaded() if callable(loaded) else loaded
                    _registered_backends.setdefault(ep.name.strip().lower(), backend)
                except Exception:
                    pass
        except Exception:
            pass
        _entrypoints_loaded = True


def register_storage_backend(name: str, backend: StorageBackend) -> None:
    """Register a custom StorageBackend plugin for *name* (e.g. 'postgres', 'enterprise')."""
    _registered_backends[name.strip().lower()] = backend


def get_registered_backends() -> dict[str, StorageBackend]:
    """Return all registered external storage backends (including discovered entry points)."""
    _load_entrypoint_backends()
    return dict(_registered_backends)


class SQLiteCursorWrapper:
    """Thin context-manager cursor wrapper giving sqlite3 psycopg2-like semantics."""

    backend = "sqlite"

    def __init__(self, cursor: sqlite3.Cursor):
        self._cur = cursor

    def __enter__(self) -> "SQLiteCursorWrapper":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def execute(self, sql: str, params: Any = None) -> "SQLiteCursorWrapper":
        if params is None:
            self._cur.execute(sql)
        else:
            self._cur.execute(sql, params)
        return self

    def executemany(self, sql: str, seq_of_params: Any) -> "SQLiteCursorWrapper":
        self._cur.executemany(sql, seq_of_params)
        return self

    def fetchone(self) -> Any:
        return self._cur.fetchone()

    def fetchall(self) -> list[Any]:
        return self._cur.fetchall()

    def close(self) -> None:
        try:
            self._cur.close()
        except Exception:
            pass

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount

    @property
    def description(self) -> Any:
        return self._cur.description


class SQLiteConnectionWrapper:
    """Thin connection wrapper providing a psycopg2-compatible interface for sqlite3."""

    backend = "sqlite"

    def __init__(self, conn: sqlite3.Connection, db_path: str):
        self._conn = conn
        self.db_path = db_path
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    def cursor(self) -> SQLiteCursorWrapper:
        return SQLiteCursorWrapper(self._conn.cursor())

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        if not self._closed:
            try:
                self._conn.close()
            finally:
                self._closed = True


def is_postgres_configured() -> bool:
    """Return True when PostgreSQL environment variables explicitly configure a server."""
    env_backend = os.getenv("N3MO_DB_BACKEND", "").strip().lower()
    if env_backend == "postgres":
        return True
    if env_backend == "sqlite":
        return False
    return bool((os.getenv("DATABASE_URL") or "").strip() or (os.getenv("POSTGRES_HOST") or "").strip())


def get_db_backend(backend_override: str | None = None) -> str:
    """Resolve active DB backend ('sqlite' default locally, 'postgres', or registered plugin)."""
    _load_entrypoint_backends()
    valid = {"sqlite", "postgres", *_registered_backends.keys()}

    if backend_override:
        norm = backend_override.strip().lower()
        if norm in valid:
            return norm

    ctx_backend = _backend_var.get()
    if ctx_backend:
        norm_ctx = ctx_backend.strip().lower()
        if norm_ctx in valid:
            return norm_ctx

    env_backend = os.getenv("N3MO_DB_BACKEND", "").strip().lower()
    if env_backend in valid:
        return env_backend

    if (os.getenv("DATABASE_URL") or "").strip() or (os.getenv("POSTGRES_HOST") or "").strip():
        return "postgres"

    return "sqlite"


def set_db_backend(backend: str | None) -> None:
    """Set process/context DB backend override ('sqlite', 'postgres', or None)."""
    _backend_var.set(backend)


@contextmanager
def use_db_backend(backend: str | None) -> Iterator[None]:
    """Temporarily override active DB backend inside a context."""
    token = _backend_var.set(backend)
    try:
        yield
    finally:
        _backend_var.reset(token)


def get_sqlite_path(target_dir: str | None = None) -> str:
    """Determine SQLite DB path for a repository or active context."""
    if target_dir:
        return os.path.join(os.path.abspath(target_dir), ".n3mo", "n3mo.db")

    env_path = os.getenv("N3MO_SQLITE_PATH", "").strip()
    if env_path:
        return os.path.abspath(env_path)

    ctx_path = _sqlite_path_var.get()
    if ctx_path:
        return os.path.abspath(ctx_path)

    base = os.getenv("TARGET_CODE_DIR") or os.getcwd()
    return os.path.join(os.path.abspath(base), ".n3mo", "n3mo.db")


@contextmanager
def use_sqlite_target(target_dir: str | None) -> Iterator[None]:
    """Scope SQLite database path cleanly to a target repository."""
    if not target_dir or os.getenv("N3MO_SQLITE_PATH", "").strip():
        yield
        return
    token = _sqlite_path_var.set(get_sqlite_path(target_dir))
    try:
        yield
    finally:
        _sqlite_path_var.reset(token)


def _find_sqlite_schema_path() -> str:
    core_dir = os.path.dirname(os.path.abspath(__file__))
    pkg_dir = os.path.dirname(core_dir)
    schema_path = os.path.join(pkg_dir, "db", "sqlite_schema.sql")
    if os.path.exists(schema_path):
        return schema_path
    root_dir = os.path.dirname(pkg_dir)
    return os.path.join(root_dir, "n3mo", "db", "sqlite_schema.sql")


def _migrate_sqlite_schema(raw_conn: sqlite3.Connection) -> None:
    """Idempotently add new columns/tables on pre-existing SQLite indexes."""
    calls_cols = {row[1] for row in raw_conn.execute("PRAGMA table_info(calls)").fetchall()}
    if calls_cols and "confidence_tier" not in calls_cols:
        raw_conn.execute("ALTER TABLE calls ADD COLUMN confidence_tier TEXT DEFAULT 'DIRECT'")

    raw_conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS test_line_coverage (
            id TEXT PRIMARY KEY,
            project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
            source_file TEXT NOT NULL,
            test_file TEXT NOT NULL,
            test_node TEXT,
            lines_json TEXT NOT NULL,
            commit_sha TEXT,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE UNIQUE INDEX IF NOT EXISTS unq_test_line_cov
            ON test_line_coverage(project_id, source_file, test_file, COALESCE(test_node, ''));
        CREATE INDEX IF NOT EXISTS idx_test_cov_proj_src
            ON test_line_coverage(project_id, source_file);
        """
    )


def ensure_sqlite_schema(raw_conn: sqlite3.Connection, db_path: str) -> None:
    """Ensure SQLite tables and indexes exist for *db_path*."""
    with _sqlite_init_lock:
        exists = raw_conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'projects'"
        ).fetchone()
        if not exists:
            schema_path = _find_sqlite_schema_path()
            with open(schema_path, "r", encoding="utf-8") as f:
                schema_sql = f.read()
            raw_conn.executescript(schema_sql)
            raw_conn.commit()
        else:
            _migrate_sqlite_schema(raw_conn)
            raw_conn.commit()
        _initialized_sqlite_paths.add(db_path)


def _is_sqlite_conn(conn: Any) -> bool:
    return getattr(conn, "backend", None) == "sqlite"


def get_postgres_env_path() -> str:
    """Return path to N3MO's local PostgreSQL credentials file (~/.n3mo/postgres.env)."""
    return os.path.join(os.path.expanduser("~"), ".n3mo", "postgres.env")


def _read_env_value(env_path: str, key: str) -> str | None:
    if not os.path.isfile(env_path):
        return None
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                if k.strip() == key:
                    val = v.strip().strip('"').strip("'")
                    return val or None
    except OSError:
        return None
    return None


def load_postgres_password() -> str | None:
    """Return POSTGRES_PASSWORD from env, ~/.n3mo/postgres.env, or CWD .env (never a hardcoded default)."""
    env_pw = os.getenv("POSTGRES_PASSWORD")
    if env_pw:
        return env_pw
    for candidate in (get_postgres_env_path(), os.path.join(os.getcwd(), ".env")):
        val = _read_env_value(candidate, "POSTGRES_PASSWORD")
        if val:
            return val
    return None


def ensure_postgres_env() -> tuple[str, str]:
    """Ensure ~/.n3mo/postgres.env exists with a generated random password if unset.

    Returns ``(env_file_path, password)``.
    """
    env_path = get_postgres_env_path()
    pg_db = (os.getenv("POSTGRES_DB") or "").strip() or "n3mo"
    pg_user = (os.getenv("POSTGRES_USER") or "").strip() or "n3mo"
    existing = load_postgres_password()
    if existing:
        # Ensure env_path exists for docker compose --env-file when password came from env
        if not os.path.isfile(env_path):
            os.makedirs(os.path.dirname(env_path), exist_ok=True)
            with open(env_path, "w", encoding="utf-8") as f:
                f.write(
                    f"POSTGRES_DB={pg_db}\n"
                    f"POSTGRES_USER={pg_user}\n"
                    f"POSTGRES_PASSWORD={existing}\n"
                )
            try:
                os.chmod(env_path, 0o600)
            except OSError:
                pass
        return env_path, existing

    password = secrets.token_hex(32)
    os.makedirs(os.path.dirname(env_path), exist_ok=True)
    with open(env_path, "w", encoding="utf-8") as f:
        f.write(
            f"POSTGRES_DB={pg_db}\n"
            f"POSTGRES_USER={pg_user}\n"
            f"POSTGRES_PASSWORD={password}\n"
        )
    try:
        os.chmod(env_path, 0o600)
    except OSError:
        pass
    return env_path, password


def get_pool() -> Any:
    """Return or initialize the PostgreSQL threaded connection pool."""
    if not HAS_PSYCOPG2 or pg_pool is None:
        raise DatabaseConnectionError(
            "psycopg2 is not installed. Install `psycopg2-binary` to use PostgreSQL, "
            "or omit Postgres configuration to use N3MO's default SQLite backend."
        )

    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                db_url = (os.getenv("DATABASE_URL") or "").strip()
                if db_url:
                    _pool = pg_pool.ThreadedConnectionPool(
                        minconn=2,
                        maxconn=10,
                        dsn=db_url,
                    )
                else:
                    pg_password = load_postgres_password()
                    if not pg_password:
                        raise DatabaseConnectionError(
                            "POSTGRES_PASSWORD is not set. Run `n3mo setup --postgres` "
                            "or set POSTGRES_PASSWORD / DATABASE_URL."
                        )
                    _pool = pg_pool.ThreadedConnectionPool(
                        minconn=2,
                        maxconn=10,
                        host=(os.getenv("POSTGRES_HOST") or "").strip() or "localhost",
                        port=(os.getenv("POSTGRES_PORT") or "").strip() or "5432",
                        database=(os.getenv("POSTGRES_DB") or "").strip() or "n3mo",
                        user=(os.getenv("POSTGRES_USER") or "").strip() or "n3mo",
                        password=pg_password,
                    )
    return _pool


def reset_pool() -> None:
    """Close and clear the cached PostgreSQL connection pool (for tests/reconfig)."""
    global _pool
    with _pool_lock:
        if _pool is not None:
            try:
                _pool.closeall()
            except Exception:
                pass
            _pool = None


def get_connection(
    target_dir: str | None = None,
    backend_override: str | None = None,
) -> Any:
    """Acquire a connection for the active backend (SQLite default, PostgreSQL, or plugin)."""
    backend = get_db_backend(backend_override)
    plugin = _registered_backends.get(backend)
    if plugin is not None:
        return plugin.get_connection(target_dir=target_dir)

    if backend == "sqlite":
        db_path = get_sqlite_path(target_dir)
        parent_dir = os.path.dirname(db_path)
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)
            if os.path.basename(parent_dir) == ".n3mo":
                gi_path = os.path.join(parent_dir, ".gitignore")
                if not os.path.exists(gi_path):
                    with open(gi_path, "w", encoding="utf-8") as gf:
                        gf.write("# Auto-generated by N3MO local SQLite index\n*\n")

        raw_conn = sqlite3.connect(db_path, check_same_thread=False, timeout=30.0)
        raw_conn.execute("PRAGMA foreign_keys = ON;")
        raw_conn.execute("PRAGMA journal_mode = WAL;")
        raw_conn.execute("PRAGMA synchronous = NORMAL;")
        ensure_sqlite_schema(raw_conn, db_path)
        return SQLiteConnectionWrapper(raw_conn, db_path)

    return get_pool().getconn()


def release_connection(conn: Any) -> None:
    """Rollback aborted state and return PostgreSQL/plugin connections or close SQLite ones."""
    if not conn:
        return

    plugin = _registered_backends.get(str(getattr(conn, "backend", "") or "").lower())
    if plugin is not None:
        plugin.release_connection(conn)
        return

    if _is_sqlite_conn(conn):
        try:
            if not conn.closed:
                conn.rollback()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass
        return

    try:
        if not conn.closed:
            conn.rollback()
    except Exception:
        pass
    try:
        get_pool().putconn(conn)
    except Exception:
        pass


def ensure_project(name: str, repo_url: str) -> str:
    """Ensure a project row exists for *repo_url* and return its ID."""
    conn = get_connection()
    is_sqlite = _is_sqlite_conn(conn)
    ph = "?" if is_sqlite else "%s"
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT id FROM projects WHERE repo_url = {ph}", (repo_url,))
            result = cur.fetchone()
            if result:
                return str(result[0])

            new_id = str(uuid.uuid4())
            cur.execute(
                f"INSERT INTO projects (id, name, repo_url) VALUES ({ph}, {ph}, {ph})",
                (new_id, name, repo_url),
            )
            conn.commit()
            return new_id
    finally:
        release_connection(conn)


def delete_project_by_url(repo_url: str) -> str | None:
    """Delete a project row by repo_url and return its name if present."""
    conn = get_connection()
    is_sqlite = _is_sqlite_conn(conn)
    ph = "?" if is_sqlite else "%s"
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT id, name FROM projects WHERE repo_url = {ph}", (repo_url,))
            row = cur.fetchone()
            if not row:
                return None
            proj_id, proj_name = row[0], row[1]
            cur.execute(f"DELETE FROM projects WHERE id = {ph}", (proj_id,))
            conn.commit()
            return str(proj_name) if proj_name else repo_url
    finally:
        release_connection(conn)


def clear_other_projects(exclude_url: str | None = None) -> None:
    """Delete projects from the DB, optionally preserving *exclude_url*."""
    conn = get_connection()
    is_sqlite = _is_sqlite_conn(conn)
    ph = "?" if is_sqlite else "%s"
    try:
        with conn.cursor() as cur:
            if exclude_url:
                cur.execute(f"DELETE FROM projects WHERE repo_url != {ph}", (exclude_url,))
            else:
                cur.execute("DELETE FROM projects")
            conn.commit()
    finally:
        release_connection(conn)


def replace_file_index(
    project_id: str,
    file_path: str,
    symbols: list[dict[str, Any]],
    imports: list[dict[str, Any]],
    calls: list[dict[str, Any]],
) -> None:
    """Replace one file's graph records using a single transaction."""
    conn = get_connection()
    is_sqlite = _is_sqlite_conn(conn)
    ph = "?" if is_sqlite else "%s"
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE calls
                SET resolved_symbol_id = NULL
                WHERE resolved_symbol_id IN (
                    SELECT id
                    FROM symbols
                    WHERE project_id = {ph} AND file_path = {ph}
                )
                """,
                (project_id, file_path),
            )
            cur.execute(
                f"""
                DELETE FROM calls
                WHERE project_id = {ph}
                  AND source_symbol_id IN (
                      SELECT id
                      FROM symbols
                      WHERE project_id = {ph} AND file_path = {ph}
                  )
                """,
                (project_id, project_id, file_path),
            )
            cur.execute(
                f"DELETE FROM imports WHERE project_id = {ph} AND file_path = {ph}",
                (project_id, file_path),
            )
            cur.execute(
                f"DELETE FROM symbols WHERE project_id = {ph} AND file_path = {ph}",
                (project_id, file_path),
            )

            if symbols:
                seen_syms = set()
                unique_syms = []
                for sym in symbols:
                    key = (sym["parent_id"], sym["name"])
                    if key not in seen_syms:
                        seen_syms.add(key)
                        unique_syms.append(sym)

                sym_rows = [
                    (
                        sym["id"],
                        project_id,
                        sym["parent_id"],
                        file_path,
                        sym["name"],
                        sym["kind"],
                        sym["signature"],
                        sym["start_line"],
                        sym["end_line"],
                    )
                    for sym in unique_syms
                ]
                if is_sqlite:
                    cur.executemany(
                        """
                        INSERT INTO symbols
                            (id, project_id, parent_id, file_path, name, kind,
                             signature, start_line, end_line)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        sym_rows,
                    )
                else:
                    execute_values(
                        cur,
                        """
                        INSERT INTO symbols
                            (id, project_id, parent_id, file_path, name, kind,
                             signature, start_line, end_line)
                        VALUES %s
                        """,
                        sym_rows,
                    )

            if imports:
                seen_imps = set()
                unique_imps = []
                for imp in imports:
                    key = (imp["module"], imp.get("name"))
                    if key not in seen_imps:
                        seen_imps.add(key)
                        unique_imps.append(imp)

                imp_rows = [
                    (
                        imp["id"],
                        project_id,
                        file_path,
                        imp["module"],
                        imp["name"],
                        imp["alias"],
                    )
                    for imp in unique_imps
                ]
                if is_sqlite:
                    cur.executemany(
                        """
                        INSERT INTO imports
                            (id, project_id, file_path, module, name, alias)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        imp_rows,
                    )
                else:
                    execute_values(
                        cur,
                        """
                        INSERT INTO imports
                            (id, project_id, file_path, module, name, alias)
                        VALUES %s
                        """,
                        imp_rows,
                    )

            if calls:
                call_rows = [
                    (
                        call["id"],
                        project_id,
                        call["source_symbol_id"],
                        call["call_name"],
                        call["line_number"],
                    )
                    for call in calls
                ]
                if is_sqlite:
                    cur.executemany(
                        """
                        INSERT INTO calls
                            (id, project_id, source_symbol_id, call_name, line_number)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        call_rows,
                    )
                else:
                    execute_values(
                        cur,
                        """
                        INSERT INTO calls
                            (id, project_id, source_symbol_id, call_name, line_number)
                        VALUES %s
                        """,
                        call_rows,
                    )

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        release_connection(conn)


def get_file_hashes(project_id: str) -> dict[str, str]:
    """Retrieve all file paths and their SHA-256 hashes for a project."""
    conn = get_connection()
    is_sqlite = _is_sqlite_conn(conn)
    ph = "?" if is_sqlite else "%s"
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT file_path, sha256 FROM files WHERE project_id = {ph}",
                (project_id,),
            )
            return {row[0]: row[1] for row in cur.fetchall()}
    finally:
        release_connection(conn)


def upsert_file_hash(project_id: str, file_path: str, sha256: str) -> None:
    """Insert or update a file's SHA-256 hash."""
    conn = get_connection()
    is_sqlite = _is_sqlite_conn(conn)
    ph = "?" if is_sqlite else "%s"
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO files (project_id, file_path, sha256)
                VALUES ({ph}, {ph}, {ph})
                ON CONFLICT (project_id, file_path)
                DO UPDATE SET sha256 = excluded.sha256
                """,
                (project_id, file_path, sha256),
            )
            conn.commit()
    finally:
        release_connection(conn)


def delete_file_index(project_id: str, file_path: str) -> None:
    """Fully remove a file's index records and hash from the database."""
    conn = get_connection()
    is_sqlite = _is_sqlite_conn(conn)
    ph = "?" if is_sqlite else "%s"
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE calls
                SET resolved_symbol_id = NULL
                WHERE resolved_symbol_id IN (
                    SELECT id
                    FROM symbols
                    WHERE project_id = {ph} AND file_path = {ph}
                )
                """,
                (project_id, file_path),
            )
            cur.execute(
                f"""
                DELETE FROM calls
                WHERE project_id = {ph}
                  AND source_symbol_id IN (
                      SELECT id
                      FROM symbols
                      WHERE project_id = {ph} AND file_path = {ph}
                  )
                """,
                (project_id, project_id, file_path),
            )
            cur.execute(
                f"DELETE FROM imports WHERE project_id = {ph} AND file_path = {ph}",
                (project_id, file_path),
            )
            cur.execute(
                f"DELETE FROM symbols WHERE project_id = {ph} AND file_path = {ph}",
                (project_id, file_path),
            )
            cur.execute(
                f"DELETE FROM files WHERE project_id = {ph} AND file_path = {ph}",
                (project_id, file_path),
            )
            conn.commit()
    finally:
        release_connection(conn)


def bulk_update_import_resolutions(
    cur: Any, resolved_imports: list[tuple[str, str]], is_sqlite: bool
) -> None:
    """Persist resolved_symbol_id values onto the imports table."""
    if not resolved_imports:
        return
    if is_sqlite:
        cur.executemany(
            "UPDATE imports SET resolved_symbol_id = ? WHERE id = ?",
            resolved_imports,
        )
    else:
        execute_values(
            cur,
            """
            UPDATE imports AS i
            SET resolved_symbol_id = v.resolved_id::uuid
            FROM (VALUES %s) AS v(resolved_id, import_id)
            WHERE i.id = v.import_id::uuid;
            """,
            resolved_imports,
        )


def bulk_update_call_resolutions(
    cur: Any,
    resolved_calls: list[tuple[str, str]] | list[tuple[str, str, str]],
    is_sqlite: bool,
) -> None:
    """Persist resolved_symbol_id (and optional confidence_tier) onto the calls table."""
    if not resolved_calls:
        return
    normalized: list[tuple[str, str, str]] = [
        (r[0], "DIRECT", r[1]) if len(r) == 2 else (r[0], r[1], r[2])
        for r in resolved_calls
    ]
    if is_sqlite:
        cur.executemany(
            "UPDATE calls SET resolved_symbol_id = ?, confidence_tier = ? WHERE id = ?",
            normalized,
        )
    else:
        execute_values(
            cur,
            """
            UPDATE calls AS c
            SET resolved_symbol_id = v.resolved_id::uuid,
                confidence_tier = v.confidence_tier
            FROM (VALUES %s) AS v(resolved_id, confidence_tier, call_id)
            WHERE c.id = v.call_id::uuid;
            """,
            normalized,
        )


def replace_project_test_coverage(
    project_id: str,
    entries: list[tuple[str, str, str | None, str, str | None]],
) -> int:
    """Replace dynamic test-line coverage rows for *project_id*.

    Each entry is ``(source_file, test_file, test_node, lines_json, commit_sha)``.
    Returns number of inserted rows.
    """
    conn = get_connection()
    is_sqlite = _is_sqlite_conn(conn)
    ph = "?" if is_sqlite else "%s"
    rows = [
        (str(uuid.uuid4()), project_id, src_file, test_file, test_node, lines_json, commit_sha)
        for src_file, test_file, test_node, lines_json, commit_sha in entries
    ]
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"DELETE FROM test_line_coverage WHERE project_id = {ph}",
                (project_id,),
            )
            if rows:
                if is_sqlite:
                    cur.executemany(
                        """
                        INSERT INTO test_line_coverage
                            (id, project_id, source_file, test_file, test_node, lines_json, commit_sha)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        rows,
                    )
                else:
                    execute_values(
                        cur,
                        """
                        INSERT INTO test_line_coverage
                            (id, project_id, source_file, test_file, test_node, lines_json, commit_sha)
                        VALUES %s
                        """,
                        rows,
                    )
        conn.commit()
        return len(rows)
    except Exception:
        conn.rollback()
        raise
    finally:
        release_connection(conn)


def fetch_test_coverage_for_files(
    project_id: str,
    source_files: list[str],
) -> list[tuple[str, str, str | None, str]]:
    """Return ``(source_file, test_file, test_node, lines_json)`` rows for *source_files*."""
    if not source_files:
        return []
    conn = get_connection()
    is_sqlite = _is_sqlite_conn(conn)
    norm_files = sorted({f.replace("\\", "/").lstrip("./") for f in source_files if f})
    if not norm_files:
        return []
    try:
        with conn.cursor() as cur:
            if is_sqlite:
                placeholders = ",".join("?" for _ in norm_files)
                cur.execute(
                    f"""
                    SELECT source_file, test_file, test_node, lines_json
                    FROM test_line_coverage
                    WHERE project_id = ? AND source_file IN ({placeholders})
                    """,
                    (project_id, *norm_files),
                )
            else:
                cur.execute(
                    """
                    SELECT source_file, test_file, test_node, lines_json
                    FROM test_line_coverage
                    WHERE project_id = %s AND source_file = ANY(%s)
                    """,
                    (project_id, norm_files),
                )
            return list(cur.fetchall())
    finally:
        release_connection(conn)


def project_has_test_coverage(project_id: str) -> bool:
    """Return True if *project_id* has at least one ingested dynamic coverage mapping."""
    conn = get_connection()
    ph = "?" if _is_sqlite_conn(conn) else "%s"
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT 1 FROM test_line_coverage WHERE project_id = {ph} LIMIT 1",
                (project_id,),
            )
            return cur.fetchone() is not None
    finally:
        release_connection(conn)
