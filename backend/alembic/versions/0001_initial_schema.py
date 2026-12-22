"""Initial schema for AdhikarAI.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-22
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0001_initial_schema"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "cases",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("case_number", sa.String(length=200), nullable=False),
        sa.Column("court_name", sa.String(length=255), nullable=True),
        sa.Column("date_of_order", sa.Date(), nullable=True),
        sa.Column("pdf_path", sa.String(length=500), nullable=True),
        sa.Column("pdf_filename", sa.String(length=255), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("source", sa.String(length=50), nullable=False, server_default="upload"),
        sa.Column("status", sa.String(length=50), nullable=False, server_default="pending_review"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_cases_id", "cases", ["id"])
    op.create_index("ix_cases_case_number", "cases", ["case_number"], unique=True)
    op.create_index("ix_cases_status", "cases", ["status"])

    op.create_table(
        "directives",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey("cases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("directive_code", sa.String(length=50), nullable=True),
        sa.Column("directive_text", sa.Text(), nullable=False),
        sa.Column("responsible_entity", sa.String(length=255), nullable=True),
        sa.Column("responsible_entity_raw", sa.String(length=255), nullable=True),
        sa.Column("deadline", sa.Date(), nullable=True),
        sa.Column("deadline_raw", sa.String(length=300), nullable=True),
        sa.Column("appeal_flag", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("ambiguity_flag", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("ambiguity_reason", sa.Text(), nullable=True),
        sa.Column("directive_confidence_score", sa.Float(), nullable=True),
        sa.Column("source_page", sa.Integer(), nullable=True),
        sa.Column("source_quote", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Enum("pending", "verified", "rejected", name="directive_review_status", native_enum=False, length=50),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_directives_id", "directives", ["id"])
    op.create_index("ix_directives_case_id", "directives", ["case_id"])
    op.create_index("ix_directives_responsible_entity", "directives", ["responsible_entity"])
    op.create_index("ix_directives_deadline", "directives", ["deadline"])
    op.create_index("ix_directives_source_page", "directives", ["source_page"])
    op.create_index("ix_directives_status", "directives", ["status"])

    op.create_table(
        "directive_fields_confidence",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("directive_id", sa.Integer(), sa.ForeignKey("directives.id", ondelete="CASCADE"), nullable=False),
        sa.Column("field_name", sa.String(length=100), nullable=False),
        sa.Column("confidence_score", sa.Float(), nullable=False),
        sa.UniqueConstraint("directive_id", "field_name", name="uq_directive_field_name"),
    )
    op.create_index("ix_directive_fields_confidence_id", "directive_fields_confidence", ["id"])
    op.create_index("ix_directive_fields_confidence_directive_id", "directive_fields_confidence", ["directive_id"])

    op.create_table(
        "action_plans",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("directive_id", sa.Integer(), sa.ForeignKey("directives.id", ondelete="CASCADE"), nullable=False),
        sa.Column("action", sa.Text(), nullable=True),
        sa.Column("department", sa.String(length=255), nullable=True),
        sa.Column("timeline_days", sa.Integer(), nullable=True),
        sa.Column("nature", sa.String(length=100), nullable=True),
        sa.Column("appeal_consideration", sa.Text(), nullable=True),
        sa.Column("compliance_steps", sa.JSON(), nullable=True),
        sa.Column("generation_source", sa.String(length=50), nullable=False, server_default="llm"),
        sa.Column("generation_time_seconds", sa.Float(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=50), nullable=False, server_default="pending_review"),
        sa.UniqueConstraint("directive_id", name="uq_action_plan_directive"),
    )
    op.create_index("ix_action_plans_id", "action_plans", ["id"])
    op.create_index("ix_action_plans_directive_id", "action_plans", ["directive_id"])
    op.create_index("ix_action_plans_status", "action_plans", ["status"])

    op.create_table(
        "review_logs",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("directive_id", sa.Integer(), sa.ForeignKey("directives.id", ondelete="CASCADE"), nullable=False),
        sa.Column("reviewer_id", sa.String(length=100), nullable=False, server_default="reviewer"),
        sa.Column("action", sa.String(length=50), nullable=False),
        sa.Column("original_value", sa.JSON(), nullable=False),
        sa.Column("corrected_value", sa.JSON(), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("timestamp", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_review_logs_id", "review_logs", ["id"])
    op.create_index("ix_review_logs_directive_id", "review_logs", ["directive_id"])
    op.create_index("ix_review_logs_timestamp", "review_logs", ["timestamp"])

    op.create_table(
        "alerts",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("directive_id", sa.Integer(), sa.ForeignKey("directives.id", ondelete="CASCADE"), nullable=False),
        sa.Column("officer_email", sa.String(length=255), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deadline", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=50), nullable=False, server_default="pending"),
    )
    op.create_index("ix_alerts_id", "alerts", ["id"])
    op.create_index("ix_alerts_directive_id", "alerts", ["directive_id"])
    op.create_index("ix_alerts_sent_at", "alerts", ["sent_at"])
    op.create_index("ix_alerts_deadline", "alerts", ["deadline"])


def downgrade() -> None:
    op.drop_index("ix_alerts_deadline", table_name="alerts")
    op.drop_index("ix_alerts_sent_at", table_name="alerts")
    op.drop_index("ix_alerts_directive_id", table_name="alerts")
    op.drop_index("ix_alerts_id", table_name="alerts")
    op.drop_table("alerts")

    op.drop_index("ix_review_logs_timestamp", table_name="review_logs")
    op.drop_index("ix_review_logs_directive_id", table_name="review_logs")
    op.drop_index("ix_review_logs_id", table_name="review_logs")
    op.drop_table("review_logs")

    op.drop_index("ix_action_plans_status", table_name="action_plans")
    op.drop_index("ix_action_plans_directive_id", table_name="action_plans")
    op.drop_index("ix_action_plans_id", table_name="action_plans")
    op.drop_table("action_plans")

    op.drop_index("ix_directive_fields_confidence_directive_id", table_name="directive_fields_confidence")
    op.drop_index("ix_directive_fields_confidence_id", table_name="directive_fields_confidence")
    op.drop_table("directive_fields_confidence")

    op.drop_index("ix_directives_status", table_name="directives")
    op.drop_index("ix_directives_source_page", table_name="directives")
    op.drop_index("ix_directives_deadline", table_name="directives")
    op.drop_index("ix_directives_responsible_entity", table_name="directives")
    op.drop_index("ix_directives_case_id", table_name="directives")
    op.drop_index("ix_directives_id", table_name="directives")
    op.drop_table("directives")

    op.drop_index("ix_cases_status", table_name="cases")
    op.drop_index("ix_cases_case_number", table_name="cases")
    op.drop_index("ix_cases_id", table_name="cases")
    op.drop_table("cases")
