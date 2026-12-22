"""Add pipeline v3 columns and indexes on cases, directives, action_plans, and ingestion_jobs.

Revision ID: 0003_pipeline_v3
Revises: 0002_ingestion_jobs_grounding
Create Date: 2026-12-22
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003_pipeline_v3"
down_revision: Union[str, Sequence[str], None] = "0002_ingestion_jobs_grounding"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("cases") as batch_op:
        batch_op.add_column(sa.Column("pdf_sha256", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("truncated", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.create_index("ix_cases_pdf_sha256", ["pdf_sha256"])

    with op.batch_alter_table("directives") as batch_op:
        batch_op.add_column(sa.Column("responsible_entities", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("directive_kind", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("deadline_anchor", sa.String(length=40), nullable=True))
        batch_op.create_index("ix_directives_directive_kind", ["directive_kind"])

    with op.batch_alter_table("action_plans") as batch_op:
        batch_op.add_column(sa.Column("model_used", sa.String(length=100), nullable=True))
        batch_op.add_column(sa.Column("tokens_in", sa.Integer(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("tokens_out", sa.Integer(), nullable=False, server_default="0"))

    with op.batch_alter_table("ingestion_jobs") as batch_op:
        batch_op.add_column(sa.Column("pdf_sha256", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("fallback_plans", sa.Integer(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("repaired_directives", sa.Integer(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("warnings_count", sa.Integer(), nullable=False, server_default="0"))
        batch_op.create_index("ix_ingestion_jobs_pdf_sha256", ["pdf_sha256"])


def downgrade() -> None:
    with op.batch_alter_table("ingestion_jobs") as batch_op:
        batch_op.drop_index("ix_ingestion_jobs_pdf_sha256")
        batch_op.drop_column("warnings_count")
        batch_op.drop_column("repaired_directives")
        batch_op.drop_column("fallback_plans")
        batch_op.drop_column("pdf_sha256")

    with op.batch_alter_table("action_plans") as batch_op:
        batch_op.drop_column("tokens_out")
        batch_op.drop_column("tokens_in")
        batch_op.drop_column("model_used")

    with op.batch_alter_table("directives") as batch_op:
        batch_op.drop_index("ix_directives_directive_kind")
        batch_op.drop_column("deadline_anchor")
        batch_op.drop_column("directive_kind")
        batch_op.drop_column("responsible_entities")

    with op.batch_alter_table("cases") as batch_op:
        batch_op.drop_index("ix_cases_pdf_sha256")
        batch_op.drop_column("truncated")
        batch_op.drop_column("pdf_sha256")
