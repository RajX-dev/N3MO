# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-or-later).
# You may obtain a copy of the License at
# https://www.gnu.org/licenses/agpl-3.0.html

"""Add confidence_tier to calls and test_line_coverage table.

Revision ID: 0002_coverage_and_confidence
Revises: 0001_initial_schema
Create Date: 2026-12-26 00:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0002_coverage_and_confidence"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _uuid_type() -> sa.types.TypeEngine:
    return postgresql.UUID(as_uuid=True).with_variant(sa.Text(), "sqlite")


def upgrade() -> None:
    if context.is_offline_mode():
        op.add_column(
            "calls",
            sa.Column("confidence_tier", sa.Text(), server_default=sa.text("'DIRECT'"), nullable=True),
        )
    else:
        bind = op.get_bind()
        insp = sa.inspect(bind)
        if insp.has_table("calls"):
            cols = {c["name"] for c in insp.get_columns("calls")}
            if "confidence_tier" not in cols:
                op.add_column(
                    "calls",
                    sa.Column("confidence_tier", sa.Text(), server_default=sa.text("'DIRECT'"), nullable=True),
                )

    is_pg = context.is_offline_mode() or op.get_bind().dialect.name == "postgresql"
    uq_constraint = (
        sa.UniqueConstraint(
            "project_id", "source_file", "test_file", "test_node",
            name="unq_test_line_cov",
            postgresql_nulls_not_distinct=True,
        )
        if is_pg
        else sa.UniqueConstraint(
            "project_id", "source_file", "test_file", "test_node",
            name="unq_test_line_cov",
        )
    )

    op.create_table(
        "test_line_coverage",
        sa.Column("id", _uuid_type(), primary_key=True),
        sa.Column(
            "project_id",
            _uuid_type(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_file", sa.Text(), nullable=False),
        sa.Column("test_file", sa.Text(), nullable=False),
        sa.Column("test_node", sa.Text(), nullable=True),
        sa.Column("lines_json", sa.Text(), nullable=False),
        sa.Column("commit_sha", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("NOW()"), nullable=True),
        uq_constraint,
    )
    op.create_index("idx_test_cov_proj_src", "test_line_coverage", ["project_id", "source_file"])


def downgrade() -> None:
    op.drop_index("idx_test_cov_proj_src", table_name="test_line_coverage")
    op.drop_table("test_line_coverage")
    if context.is_offline_mode():
        op.drop_column("calls", "confidence_tier")
    else:
        bind = op.get_bind()
        insp = sa.inspect(bind)
        if insp.has_table("calls"):
            cols = {c["name"] for c in insp.get_columns("calls")}
            if "confidence_tier" in cols:
                op.drop_column("calls", "confidence_tier")
