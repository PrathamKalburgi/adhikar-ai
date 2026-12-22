"""Add persistent ingestion_jobs table and directive grounding columns.

Revision ID: 0002_ingestion_jobs_grounding
Revises: 0001_initial_schema
Create Date: 2026-12-22
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_ingestion_jobs_grounding"
down_revision: Union[str, Sequence[str], None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("directives") as batch_op:
        batch_op.add_column(sa.Column("grounding_status", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("grounding_note", sa.Text(), nullable=True))
        batch_op.create_index("ix_directives_grounding_status", ["grounding_status"])

    op.create_table(
        "ingestion_jobs",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column("source", sa.String(length=50), nullable=False, server_default="upload"),
        sa.Column("source_ref", sa.String(length=200), nullable=True),
        sa.Column("pdf_path", sa.String(length=500), nullable=False),
        sa.Column("pdf_filename", sa.String(length=255), nullable=True),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey("cases.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("stage", sa.String(length=40), nullable=False, server_default="queued"),
        sa.Column("progress_pct", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("model_used", sa.String(length=100), nullable=True),
        sa.Column("extraction_mode", sa.String(length=32), nullable=True),
        sa.Column("directives_found", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("quotes_verified", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("quotes_relocated", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("quotes_ungrounded", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("truncated", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("tokens_in", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tokens_out", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_ingestion_jobs_id", "ingestion_jobs", ["id"])
    op.create_index("ix_ingestion_jobs_case_id", "ingestion_jobs", ["case_id"])
    op.create_index("ix_ingestion_jobs_status", "ingestion_jobs", ["status"])
    op.create_index("ix_ingestion_jobs_created_at", "ingestion_jobs", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_ingestion_jobs_created_at", table_name="ingestion_jobs")
    op.drop_index("ix_ingestion_jobs_status", table_name="ingestion_jobs")
    op.drop_index("ix_ingestion_jobs_case_id", table_name="ingestion_jobs")
    op.drop_index("ix_ingestion_jobs_id", table_name="ingestion_jobs")
    op.drop_table("ingestion_jobs")

    with op.batch_alter_table("directives") as batch_op:
        batch_op.drop_index("ix_directives_grounding_status")
        batch_op.drop_column("grounding_note")
        batch_op.drop_column("grounding_status")
