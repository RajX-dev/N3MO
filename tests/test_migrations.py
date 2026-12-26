# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-or-later).
# You may obtain a copy of the License at
# https://www.gnu.org/licenses/agpl-3.0.html

from __future__ import annotations

import io
import os
import subprocess
import sys
from unittest.mock import MagicMock

import pytest
from alembic import command
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, create_mock_engine, inspect, text
from sqlalchemy.engine import URL

from n3mo.cli import cli
from n3mo.core import database as db
from n3mo.core import run_indexer
from n3mo.db import migrate


def test_alembic_script_directory_and_offline_sql(monkeypatch):
    ini_path, migrations_dir = migrate.get_alembic_paths()
    assert os.path.isfile(ini_path)
    assert os.path.isdir(migrations_dir)

    cfg = migrate.build_alembic_config(configure_logger=False)
    scripts = ScriptDirectory.from_config(cfg)
    heads = scripts.get_heads()
    assert heads == [migrate.HEAD_REVISION]

    rev = scripts.get_revision(migrate.INITIAL_REVISION)
    assert rev is not None
    assert rev.down_revision is None
    rev_head = scripts.get_revision(migrate.HEAD_REVISION)
    assert rev_head is not None
    assert rev_head.down_revision == migrate.INITIAL_REVISION

    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/n3mo")
    buf = io.StringIO()
    cfg_sql = migrate.build_alembic_config(configure_logger=False)
    cfg_sql.print_stdout = lambda text, *args, **kwargs: buf.write(text + "\n")
    # Capture stdout via Alembic Config.output_buffer
    cfg_sql.output_buffer = buf
    command.upgrade(cfg_sql, "head", sql=True)
    sql = buf.getvalue()

    for expected in (
        'CREATE EXTENSION IF NOT EXISTS "uuid-ossp"',
        "CREATE TABLE projects",
        "CREATE TABLE symbols",
        "CREATE TABLE calls",
        "CREATE TABLE imports",
        "CREATE TABLE files",
        "CONSTRAINT unq_symbols UNIQUE NULLS NOT DISTINCT",
        "CONSTRAINT unq_imports UNIQUE NULLS NOT DISTINCT",
        "idx_symbols_name",
        "idx_symbols_file",
        "idx_calls_source",
        "idx_calls_resolved",
        "ADD COLUMN confidence_tier",
        "CREATE TABLE test_line_coverage",
        "idx_test_cov_proj_src",
    ):
        assert expected in sql

    down_buf = io.StringIO()
    cfg_down = migrate.build_alembic_config(configure_logger=False)
    cfg_down.output_buffer = down_buf
    command.downgrade(cfg_down, f"{migrate.HEAD_REVISION}:base", sql=True)
    down_sql = down_buf.getvalue()
    for table in ("test_line_coverage", "files", "imports", "calls", "symbols", "projects"):
        assert f"DROP TABLE {table}" in down_sql


def test_get_postgres_sqlalchemy_url_precedence(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", "postgres://alice:s3cr3t@db.local:5433/n3mo_db")
    assert (
        migrate.get_postgres_sqlalchemy_url()
        == "postgresql+psycopg2://alice:s3cr3t@db.local:5433/n3mo_db"
    )

    monkeypatch.setenv("DATABASE_URL", "postgresql://alice:s3cr3t@db.local:5433/n3mo_db")
    assert (
        migrate.get_postgres_sqlalchemy_url()
        == "postgresql+psycopg2://alice:s3cr3t@db.local:5433/n3mo_db"
    )

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("POSTGRES_HOST", "pg-host")
    monkeypatch.setenv("POSTGRES_PORT", "5434")
    monkeypatch.setenv("POSTGRES_DB", "custom_db")
    monkeypatch.setenv("POSTGRES_USER", "custom_user")
    monkeypatch.setenv("POSTGRES_PASSWORD", "p@ss%word")

    url = migrate.get_postgres_sqlalchemy_url()
    assert isinstance(url, URL)
    assert url.drivername == "postgresql+psycopg2"
    assert url.host == "pg-host"
    assert url.port == 5434
    assert url.database == "custom_db"
    assert url.username == "custom_user"
    assert url.password == "p@ss%word"

    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    monkeypatch.setattr(db, "get_postgres_env_path", lambda: str(tmp_path / "missing.env"))
    monkeypatch.chdir(tmp_path)
    with pytest.raises(db.DatabaseConnectionError, match="POSTGRES_PASSWORD is not set"):
        migrate.get_postgres_sqlalchemy_url()

    # Empty or whitespace-only env vars should fall back cleanly
    monkeypatch.setenv("DATABASE_URL", "   ")
    monkeypatch.setenv("POSTGRES_HOST", "   ")
    monkeypatch.setenv("POSTGRES_PORT", "   ")
    monkeypatch.setenv("POSTGRES_DB", "   ")
    monkeypatch.setenv("POSTGRES_USER", "   ")
    monkeypatch.setenv("POSTGRES_PASSWORD", "secret")
    fallback_url = migrate.get_postgres_sqlalchemy_url()
    assert isinstance(fallback_url, URL)
    assert fallback_url.host == "localhost"
    assert fallback_url.port == 5432
    assert fallback_url.database == "n3mo"
    assert fallback_url.username == "n3mo"

    monkeypatch.setenv("POSTGRES_PORT", "not-a-port")
    with pytest.raises(db.DatabaseConnectionError, match="Invalid POSTGRES_PORT"):
        migrate.get_postgres_sqlalchemy_url()


def test_database_backend_and_pool_ignore_whitespace_env_vars(monkeypatch):
    monkeypatch.delenv("N3MO_DB_BACKEND", raising=False)
    monkeypatch.setenv("DATABASE_URL", "   ")
    monkeypatch.setenv("POSTGRES_HOST", "  ")
    assert db.is_postgres_configured() is False
    assert db.get_db_backend() == "sqlite"

    monkeypatch.setenv("POSTGRES_PORT", "  ")
    monkeypatch.setenv("POSTGRES_DB", "")
    monkeypatch.setenv("POSTGRES_USER", " ")
    monkeypatch.setenv("POSTGRES_PASSWORD", "secret")

    captured: dict[str, object] = {}

    class _FakePoolModule:
        @staticmethod
        def ThreadedConnectionPool(**kwargs):
            captured.update(kwargs)
            return "fake-pool"

    monkeypatch.setattr(db, "HAS_PSYCOPG2", True)
    monkeypatch.setattr(db, "pg_pool", _FakePoolModule)
    db.reset_pool()
    try:
        pool_obj = db.get_pool()
        assert pool_obj == "fake-pool"
        assert captured["host"] == "localhost"
        assert captured["port"] == "5432"
        assert captured["database"] == "n3mo"
        assert captured["user"] == "n3mo"
    finally:
        db.reset_pool()


def test_build_alembic_config_escapes_percent_in_path(monkeypatch):
    ini_path, _ = migrate.get_alembic_paths()
    monkeypatch.setattr(
        migrate,
        "get_alembic_paths",
        lambda: (ini_path, r"C:\tmp\100%safe\migrations"),
    )
    cfg = migrate.build_alembic_config(configure_logger=False)
    assert cfg.get_main_option("script_location") == r"C:\tmp\100%safe\migrations"


def test_alembic_cli_offline_sql_works_without_credentials(monkeypatch, tmp_path):
    env = os.environ.copy()
    env.pop("DATABASE_URL", None)
    env.pop("POSTGRES_PASSWORD", None)
    env["HOME"] = str(tmp_path)
    env["USERPROFILE"] = str(tmp_path)
    ini_path, _ = migrate.get_alembic_paths()

    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", ini_path, "upgrade", "head", "--sql"],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "CREATE TABLE projects" in proc.stdout
    assert "CREATE TABLE alembic_version" in proc.stdout


@pytest.mark.parametrize(
    "has_projects,has_alembic,has_version_row,has_files,expect_stamp,expect_create_files",
    [
        (False, False, False, False, False, False),
        (True, True, True, True, False, False),
        (True, True, False, False, True, True),
        (True, False, False, True, True, False),
        (True, False, False, False, True, True),
    ],
)
def test_stamp_existing_schema_if_needed(
    monkeypatch,
    has_projects,
    has_alembic,
    has_version_row,
    has_files,
    expect_stamp,
    expect_create_files,
):
    fake_inspector = MagicMock()
    fake_inspector.has_table.side_effect = lambda name: {
        "projects": has_projects,
        "alembic_version": has_alembic,
        "files": has_files,
    }[name]

    fake_check_conn = MagicMock()
    fake_check_conn.execute.return_value.first.return_value = (
        ("0001_initial_schema",) if has_version_row else None
    )
    fake_check_ctx = MagicMock()
    fake_check_ctx.__enter__.return_value = fake_check_conn
    fake_check_ctx.__exit__.return_value = None

    fake_conn = MagicMock()
    fake_ctx = MagicMock()
    fake_ctx.__enter__.return_value = fake_conn
    fake_ctx.__exit__.return_value = None

    fake_engine = MagicMock()
    fake_engine.connect.return_value = fake_check_ctx
    fake_engine.begin.return_value = fake_ctx

    stamped: list[tuple[str, object]] = []
    monkeypatch.setattr(migrate, "inspect", lambda _engine: fake_inspector)
    monkeypatch.setattr(
        migrate.command,
        "stamp",
        lambda cfg_arg, rev: stamped.append((rev, cfg_arg.attributes.get("connection"))),
    )

    cfg = migrate.build_alembic_config(configure_logger=False)
    migrate._stamp_existing_schema_if_needed(fake_engine, cfg)

    assert stamped == ([(migrate.INITIAL_REVISION, fake_conn)] if expect_stamp else [])
    assert "connection" not in cfg.attributes
    if expect_create_files:
        fake_conn.execute.assert_called_once()
    else:
        fake_conn.execute.assert_not_called()


def test_real_env_stamp_and_upgrade_with_sqlalchemy_engine(monkeypatch, tmp_path):
    # 1. Pre-Alembic database with projects table (no files, no alembic_version)
    db_file = tmp_path / "pre_alembic.db"
    eng = create_engine(f"sqlite:///{db_file}")
    try:
        with eng.begin() as conn:
            conn.execute(text("CREATE TABLE projects (id TEXT PRIMARY KEY)"))
            conn.execute(text("CREATE TABLE calls (id TEXT PRIMARY KEY, call_name TEXT NOT NULL)"))

        cfg = migrate.build_alembic_config(configure_logger=False)
        migrate._stamp_existing_schema_if_needed(eng, cfg)
        assert "connection" not in cfg.attributes

        with eng.connect() as conn:
            tables = set(inspect(conn).get_table_names())
            assert {"projects", "files", "alembic_version"} <= tables
            versions = conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
            assert versions == [(migrate.INITIAL_REVISION,)]

        # Upgrading to head applies 0002 (confidence_tier + test_line_coverage)
        with eng.begin() as conn:
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
        with eng.connect() as conn:
            tables_after = set(inspect(conn).get_table_names())
            assert "test_line_coverage" in tables_after
            call_cols = {c["name"] for c in inspect(conn).get_columns("calls")}
            assert "confidence_tier" in call_cols
            versions_after = conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
            assert versions_after == [(migrate.HEAD_REVISION,)]
    finally:
        eng.dispose()

    # 2. Pre-Alembic database with projects AND an empty alembic_version table (0 rows)
    db_empty_ver = tmp_path / "empty_alembic_ver.db"
    eng2 = create_engine(f"sqlite:///{db_empty_ver}")
    try:
        with eng2.begin() as conn:
            conn.execute(text("CREATE TABLE projects (id TEXT PRIMARY KEY)"))
            conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))

        cfg2 = migrate.build_alembic_config(configure_logger=False)
        migrate._stamp_existing_schema_if_needed(eng2, cfg2)
        with eng2.connect() as conn:
            tables2 = set(inspect(conn).get_table_names())
            assert "files" in tables2
            versions2 = conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
            assert versions2 == [(migrate.INITIAL_REVISION,)]
    finally:
        eng2.dispose()

    # 3. Exercise env.py run_migrations_online() without pre-bound connection
    db_online = tmp_path / "online_env.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_online}")
    cfg_online = migrate.build_alembic_config(configure_logger=False)
    command.stamp(cfg_online, migrate.INITIAL_REVISION)

    eng3 = create_engine(f"sqlite:///{db_online}")
    try:
        with eng3.connect() as conn:
            versions3 = conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
            assert versions3 == [(migrate.INITIAL_REVISION,)]
    finally:
        eng3.dispose()


def test_initial_revision_compiles_upgrade_and_downgrade_postgresql_ddl():
    cfg = migrate.build_alembic_config(configure_logger=False)
    scripts = ScriptDirectory.from_config(cfg)
    rev = scripts.get_revision(migrate.INITIAL_REVISION)
    assert rev is not None

    emitted_up: list[str] = []
    mock_up_engine = create_mock_engine(
        "postgresql+psycopg2://",
        lambda sql, *_args, **_kw: emitted_up.append(str(sql.compile(dialect=mock_up_engine.dialect))),
    )
    up_ctx = MigrationContext.configure(
        connection=mock_up_engine.connect(),
        opts={"dialect_name": "postgresql"},
    )
    with Operations.context(up_ctx):
        rev.module.upgrade()

    up_sql = "\n".join(emitted_up)
    assert 'CREATE EXTENSION IF NOT EXISTS "uuid-ossp"' in up_sql
    assert "CREATE TABLE projects" in up_sql
    assert "CONSTRAINT unq_symbols UNIQUE NULLS NOT DISTINCT" in up_sql
    assert "CONSTRAINT unq_imports UNIQUE NULLS NOT DISTINCT" in up_sql
    assert "CREATE INDEX idx_calls_resolved ON calls (resolved_symbol_id)" in up_sql

    emitted_down: list[str] = []
    mock_down_engine = create_mock_engine(
        "postgresql+psycopg2://",
        lambda sql, *_args, **_kw: emitted_down.append(str(sql.compile(dialect=mock_down_engine.dialect))),
    )
    down_ctx = MigrationContext.configure(
        connection=mock_down_engine.connect(),
        opts={"dialect_name": "postgresql"},
    )
    with Operations.context(down_ctx):
        rev.module.downgrade()

    down_sql = "\n".join(emitted_down)
    for table in ("files", "imports", "calls", "symbols", "projects"):
        assert f"DROP TABLE {table}" in down_sql


def test_run_postgres_migrations_reuses_connection_and_disposes_on_error(monkeypatch):
    fake_conn = MagicMock()
    fake_ctx = MagicMock()
    fake_ctx.__enter__.return_value = fake_conn
    fake_ctx.__exit__.return_value = None

    fake_engine = MagicMock()
    fake_engine.begin.return_value = fake_ctx

    monkeypatch.setattr(
        migrate,
        "get_postgres_sqlalchemy_url",
        lambda: "postgresql+psycopg2://user:pass@localhost:5432/n3mo",
    )
    monkeypatch.setattr(migrate, "create_engine", lambda _url: fake_engine)
    monkeypatch.setattr(migrate, "_stamp_existing_schema_if_needed", lambda _eng, _cfg: None)

    seen: list[tuple[object, str]] = []

    def fake_upgrade(cfg_arg, rev):
        seen.append((cfg_arg.attributes.get("connection"), rev))

    monkeypatch.setattr(migrate.command, "upgrade", fake_upgrade)
    migrate.run_postgres_migrations("head")
    assert seen == [(fake_conn, "head")]
    fake_engine.dispose.assert_called_once()

    fake_engine.dispose.reset_mock()

    def failing_upgrade(_cfg_arg, _rev):
        raise RuntimeError("boom")

    monkeypatch.setattr(migrate.command, "upgrade", failing_upgrade)
    with pytest.raises(RuntimeError, match="boom"):
        migrate.run_postgres_migrations("head")
    fake_engine.dispose.assert_called_once()


def test_wait_for_postgres_and_schema_runs_migrations(monkeypatch):
    backends_seen: list[str | None] = []
    mock_cursor = MagicMock()
    mock_cursor.__enter__.return_value = mock_cursor
    mock_cursor.__exit__.return_value = None

    mock_conn = MagicMock()
    mock_conn.cursor.return_value = mock_cursor

    def fake_get_connection(target_dir=None, backend_override=None):
        backends_seen.append(backend_override)
        return mock_conn

    released: list[object] = []
    migrated: list[bool] = []

    monkeypatch.setattr(db, "get_connection", fake_get_connection)
    monkeypatch.setattr(db, "release_connection", lambda conn: released.append(conn))
    monkeypatch.setattr(migrate, "run_postgres_migrations", lambda: migrated.append(True))

    ok = run_indexer.wait_for_postgres_and_schema(timeout=5)
    assert ok is True
    assert backends_seen == ["postgres"]
    assert released == [mock_conn]
    assert migrated == [True]


def test_wait_for_postgres_and_schema_returns_false_on_migration_failure_and_timeout(monkeypatch):
    mock_cursor = MagicMock()
    mock_cursor.__enter__.return_value = mock_cursor
    mock_cursor.__exit__.return_value = None
    mock_conn = MagicMock()
    mock_conn.cursor.return_value = mock_cursor

    monkeypatch.setattr(db, "get_connection", lambda **_kw: mock_conn)
    monkeypatch.setattr(db, "release_connection", lambda _conn: None)
    monkeypatch.setattr(
        migrate,
        "run_postgres_migrations",
        lambda: (_ for _ in ()).throw(RuntimeError("migration failed")),
    )
    assert run_indexer.wait_for_postgres_and_schema(timeout=5) is False

    monkeypatch.setattr(
        db,
        "get_connection",
        lambda **_kw: (_ for _ in ()).throw(db.DatabaseConnectionError("down")),
    )
    assert run_indexer.wait_for_postgres_and_schema(timeout=0) is False


def test_cli_setup_sqlite_default_and_postgres_flag(monkeypatch, capsys):
    docker_calls: list[str] = []
    monkeypatch.setattr(run_indexer, "start_docker_services", lambda: docker_calls.append("docker"))
    monkeypatch.setattr(
        run_indexer,
        "wait_for_postgres_and_schema",
        lambda timeout=30: docker_calls.append(f"wait:{db.get_db_backend()}") is None or True,
    )

    monkeypatch.setattr(sys, "argv", ["n3mo", "setup"])
    cli.main()
    out_sqlite = capsys.readouterr().out
    assert "zero Docker" in out_sqlite
    assert docker_calls == []

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: MagicMock(stdout="Docker 29.0"))
    monkeypatch.setattr(db, "ensure_postgres_env", lambda: ("/tmp/postgres.env", "pw"))
    monkeypatch.setattr(sys, "argv", ["n3mo", "setup", "--postgres"])
    cli.main()
    out_pg = capsys.readouterr().out
    assert "fully set up" in out_pg
    assert docker_calls == ["docker", "wait:postgres"]

    # Docker daemon stopped should guide user to re-run `n3mo setup --postgres`, not `n3mo setup`
    def fake_subproc_run(cmd, *a, **kw):
        if cmd[:2] == ["docker", "info"]:
            raise subprocess.CalledProcessError(1, cmd)
        return MagicMock(stdout="Docker 29.0")

    monkeypatch.setattr(subprocess, "run", fake_subproc_run)
    cli.main()
    out_daemon_err = capsys.readouterr().out
    assert "n3mo setup --postgres" in out_daemon_err


def test_postgres_alembic_upgrade_head_integration():
    if not db.is_postgres_configured():
        pytest.skip("PostgreSQL not configured locally; skipping live Alembic Postgres test")

    migrate.run_postgres_migrations("head")
    conn = db.get_connection(backend_override="postgres")
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT version_num FROM alembic_version")
            versions = [row[0] for row in cur.fetchall()]
            assert versions == [migrate.HEAD_REVISION]

            cur.execute(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public'
                """
            )
            tables = {row[0] for row in cur.fetchall()}
            assert {
                "projects", "symbols", "calls", "imports", "files", "test_line_coverage", "alembic_version"
            } <= tables
    finally:
        db.release_connection(conn)
