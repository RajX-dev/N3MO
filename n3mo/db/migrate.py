# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-or-later).
# You may obtain a copy of the License at
# https://www.gnu.org/licenses/agpl-3.0.html

from __future__ import annotations

import logging
import os
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL

from n3mo.core.database import DatabaseConnectionError, load_postgres_password

logger = logging.getLogger(__name__)

INITIAL_REVISION = "0001_initial_schema"
HEAD_REVISION = "0002_coverage_and_confidence"


def get_alembic_paths() -> tuple[str, str]:
    """Return absolute ``(alembic_ini_path, migrations_dir)`` inside the n3mo package."""
    db_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(db_dir, "alembic.ini"), os.path.join(db_dir, "migrations")


def get_postgres_sqlalchemy_url() -> str | URL:
    """Resolve the SQLAlchemy PostgreSQL URL from DATABASE_URL or POSTGRES_* env vars."""
    db_url = (os.getenv("DATABASE_URL") or "").strip()
    if db_url:
        if db_url.startswith("postgres://"):
            return "postgresql+psycopg2://" + db_url[len("postgres://") :]
        if db_url.startswith("postgresql://"):
            return "postgresql+psycopg2://" + db_url[len("postgresql://") :]
        return db_url

    pg_password = load_postgres_password()
    if not pg_password:
        raise DatabaseConnectionError(
            "POSTGRES_PASSWORD is not set. Run `n3mo setup --postgres` "
            "or set POSTGRES_PASSWORD / DATABASE_URL."
        )

    raw_port = (os.getenv("POSTGRES_PORT") or "").strip() or "5432"
    try:
        port = int(raw_port)
    except ValueError as exc:
        raise DatabaseConnectionError(f"Invalid POSTGRES_PORT: {raw_port!r}") from exc

    return URL.create(
        drivername="postgresql+psycopg2",
        username=(os.getenv("POSTGRES_USER") or "").strip() or "n3mo",
        password=pg_password,
        host=(os.getenv("POSTGRES_HOST") or "").strip() or "localhost",
        port=port,
        database=(os.getenv("POSTGRES_DB") or "").strip() or "n3mo",
    )


def build_alembic_config(
    *,
    configure_logger: bool = False,
    connection: Any = None,
) -> Config:
    """Build an Alembic Config bound to packaged migration scripts."""
    ini_path, migrations_dir = get_alembic_paths()
    cfg = Config(ini_path)
    cfg.set_main_option("script_location", migrations_dir.replace("%", "%%"))
    cfg.attributes["configure_logger"] = configure_logger
    if connection is not None:
        cfg.attributes["connection"] = connection
    return cfg


def _stamp_existing_schema_if_needed(engine: Any, cfg: Config) -> None:
    """Stamp pre-Alembic databases at the initial revision before upgrading."""
    inspector = inspect(engine)
    has_projects = inspector.has_table("projects")
    if not has_projects:
        return

    has_alembic = inspector.has_table("alembic_version")
    if has_alembic:
        with engine.connect() as check_conn:
            has_version = check_conn.execute(
                text("SELECT 1 FROM alembic_version LIMIT 1")
            ).first()
        if has_version is not None:
            return

    logger.info(
        "Existing N3MO schema detected without alembic_version; "
        "ensuring baseline tables and stamping %s...",
        INITIAL_REVISION,
    )
    has_files = inspector.has_table("files")
    with engine.begin() as conn:
        if not has_files:
            conn.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS files (
                        project_id UUID REFERENCES projects(id) ON DELETE CASCADE,
                        file_path TEXT NOT NULL,
                        sha256 TEXT NOT NULL,
                        PRIMARY KEY (project_id, file_path)
                    )
                    """
                )
            )
        prev_conn = cfg.attributes.get("connection")
        cfg.attributes["connection"] = conn
        try:
            command.stamp(cfg, INITIAL_REVISION)
        finally:
            if prev_conn is None:
                cfg.attributes.pop("connection", None)
            else:
                cfg.attributes["connection"] = prev_conn


def run_postgres_migrations(target_revision: str = "head") -> None:
    """Run Alembic migrations against the configured PostgreSQL database."""
    url = get_postgres_sqlalchemy_url()
    engine = create_engine(url)
    try:
        cfg = build_alembic_config(configure_logger=False)
        _stamp_existing_schema_if_needed(engine, cfg)
        with engine.begin() as conn:
            cfg.attributes["connection"] = conn
            try:
                command.upgrade(cfg, target_revision)
            finally:
                cfg.attributes.pop("connection", None)
    finally:
        engine.dispose()
