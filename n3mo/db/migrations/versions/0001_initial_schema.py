# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-or-later).
# You may obtain a copy of the License at
# https://www.gnu.org/licenses/agpl-3.0.html

"""Initial N3MO PostgreSQL schema.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-15 00:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute('CREATE EXTENSION IF NOT EXISTS "uuid-ossp"')

    op.create_table(
        "projects",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("uuid_generate_v4()"),
        ),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("repo_url", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("NOW()"), nullable=True),
    )

    op.create_table(
        "symbols",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=True),
        sa.Column("signature", sa.Text(), nullable=True),
        sa.Column("start_line", sa.Integer(), nullable=True),
        sa.Column("end_line", sa.Integer(), nullable=True),
        sa.Column("parent_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("NOW()"), nullable=True),
        sa.UniqueConstraint(
            "project_id",
            "file_path",
            "parent_id",
            "name",
            name="unq_symbols",
            postgresql_nulls_not_distinct=True,
        ),
    )

    op.create_table(
        "calls",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "source_symbol_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("symbols.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("call_name", sa.Text(), nullable=False),
        sa.Column("line_number", sa.Integer(), nullable=True),
        sa.Column("resolved_symbol_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("NOW()"), nullable=True),
    )

    op.create_table(
        "imports",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("module", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("alias", sa.Text(), nullable=True),
        sa.Column("resolved_symbol_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("NOW()"), nullable=True),
        sa.UniqueConstraint(
            "project_id",
            "file_path",
            "module",
            "name",
            name="unq_imports",
            postgresql_nulls_not_distinct=True,
        ),
    )

    op.create_table(
        "files",
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("file_path", sa.Text(), primary_key=True, nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
    )

    op.create_index("idx_symbols_name", "symbols", ["name"])
    op.create_index("idx_symbols_file", "symbols", ["file_path"])
    op.create_index("idx_calls_source", "calls", ["source_symbol_id"])
    op.create_index("idx_calls_resolved", "calls", ["resolved_symbol_id"])


def downgrade() -> None:
    op.drop_index("idx_calls_resolved", table_name="calls")
    op.drop_index("idx_calls_source", table_name="calls")
    op.drop_index("idx_symbols_file", table_name="symbols")
    op.drop_index("idx_symbols_name", table_name="symbols")

    op.drop_table("files")
    op.drop_table("imports")
    op.drop_table("calls")
    op.drop_table("symbols")
    op.drop_table("projects")
