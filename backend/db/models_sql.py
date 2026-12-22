from __future__ import annotations

import enum

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Enum as SqlEnum,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from db.database import Base


class DirectiveReviewStatus(str, enum.Enum):
    PENDING = "pending"
    VERIFIED = "verified"
    REJECTED = "rejected"


# Backwards-compatible alias
DirectiveStatus = DirectiveReviewStatus


class ComplianceStatus(str, enum.Enum):
    PENDING_REVIEW = "pending_review"
    VERIFIED = "verified"
    IN_PROGRESS = "in_progress"
    COMPLIED = "complied"
    OVERDUE = "overdue"
    REJECTED = "rejected"


def _enum_column(enum_cls: type[enum.Enum], name: str) -> SqlEnum:
    return SqlEnum(
        enum_cls,
        name=name,
        values_callable=lambda cls: [member.value for member in cls],
        native_enum=False,
        validate_strings=True,
        length=50,
    )


class Case(Base):
    __tablename__ = "cases"

    id = Column(Integer, primary_key=True, index=True)
    case_number = Column(String(200), nullable=False, unique=True, index=True)
    court_name = Column(String(255), nullable=True)
    date_of_order = Column(Date, nullable=True)
    pdf_path = Column(String(500), nullable=True)
    pdf_filename = Column(String(255), nullable=True)
    pdf_sha256 = Column(String(64), nullable=True, index=True)
    page_count = Column(Integer, nullable=True)
    truncated = Column(Boolean, nullable=False, default=False)
    source = Column(String(50), nullable=False, default="upload")
    status = Column(String(50), nullable=False, default="pending_review", index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    directives = relationship(
        "Directive",
        back_populates="case",
        cascade="all, delete-orphan",
        order_by="Directive.id",
    )


class Directive(Base):
    __tablename__ = "directives"

    id = Column(Integer, primary_key=True, index=True)
    case_id = Column(
        Integer,
        ForeignKey("cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    directive_code = Column(String(50), nullable=True)
    directive_text = Column(Text, nullable=False)
    responsible_entity = Column(String(255), nullable=True, index=True)
    responsible_entity_raw = Column(String(255), nullable=True)
    responsible_entities = Column(JSON, nullable=True)
    directive_kind = Column(String(32), nullable=True, index=True)
    deadline = Column(Date, nullable=True, index=True)
    deadline_raw = Column(String(300), nullable=True)
    deadline_anchor = Column(String(40), nullable=True)
    appeal_flag = Column(Boolean, default=False, nullable=False)
    ambiguity_flag = Column(Boolean, default=False, nullable=False)
    ambiguity_reason = Column(Text, nullable=True)
    directive_confidence_score = Column(Float, nullable=True)
    source_page = Column(Integer, nullable=True, index=True)
    source_quote = Column(Text, nullable=True)
    grounding_status = Column(String(32), nullable=True, index=True)
    grounding_note = Column(Text, nullable=True)
    status = Column(
        _enum_column(DirectiveReviewStatus, "directive_review_status"),
        default=DirectiveReviewStatus.PENDING,
        nullable=False,
        index=True,
    )
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    case = relationship("Case", back_populates="directives")
    confidence_fields = relationship(
        "DirectiveFieldConfidence",
        back_populates="directive",
        cascade="all, delete-orphan",
    )
    action_plan = relationship(
        "ActionPlan",
        back_populates="directive",
        uselist=False,
        cascade="all, delete-orphan",
    )
    review_logs = relationship(
        "ReviewLog",
        back_populates="directive",
        cascade="all, delete-orphan",
        order_by="ReviewLog.timestamp.desc(), ReviewLog.id.desc()",
    )
    alerts = relationship(
        "Alert",
        back_populates="directive",
        cascade="all, delete-orphan",
    )


class DirectiveFieldConfidence(Base):
    __tablename__ = "directive_fields_confidence"
    __table_args__ = (
        UniqueConstraint("directive_id", "field_name", name="uq_directive_field_name"),
    )

    id = Column(Integer, primary_key=True, index=True)
    directive_id = Column(
        Integer,
        ForeignKey("directives.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    field_name = Column(String(100), nullable=False)
    confidence_score = Column(Float, nullable=False)

    directive = relationship("Directive", back_populates="confidence_fields")


class ActionPlan(Base):
    __tablename__ = "action_plans"
    __table_args__ = (
        UniqueConstraint("directive_id", name="uq_action_plan_directive"),
    )

    id = Column(Integer, primary_key=True, index=True)
    directive_id = Column(
        Integer,
        ForeignKey("directives.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    action = Column(Text, nullable=True)
    department = Column(String(255), nullable=True)
    timeline_days = Column(Integer, nullable=True)
    nature = Column(String(100), nullable=True)
    appeal_consideration = Column(Text, nullable=True)
    compliance_steps = Column(JSON, nullable=True)
    generation_source = Column(String(50), nullable=False, default="llm")
    model_used = Column(String(100), nullable=True)
    tokens_in = Column(Integer, nullable=False, default=0)
    tokens_out = Column(Integer, nullable=False, default=0)
    generation_time_seconds = Column(Float, nullable=False, default=0.0)
    status = Column(String(50), nullable=False, default="pending_review", index=True)

    directive = relationship("Directive", back_populates="action_plan")


class ReviewLog(Base):
    __tablename__ = "review_logs"

    id = Column(Integer, primary_key=True, index=True)
    directive_id = Column(
        Integer,
        ForeignKey("directives.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    reviewer_id = Column(String(100), nullable=False, default="reviewer")
    action = Column(String(50), nullable=False)
    original_value = Column(JSON, nullable=False)
    corrected_value = Column(JSON, nullable=True)
    rejection_reason = Column(Text, nullable=True)
    timestamp = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)

    directive = relationship("Directive", back_populates="review_logs")


class Alert(Base):
    __tablename__ = "alerts"

    id = Column(Integer, primary_key=True, index=True)
    directive_id = Column(
        Integer,
        ForeignKey("directives.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    officer_email = Column(String(255), nullable=True)
    sent_at = Column(DateTime(timezone=True), nullable=True, index=True)
    deadline = Column(Date, nullable=True, index=True)
    status = Column(String(50), nullable=False, default="pending")

    directive = relationship("Directive", back_populates="alerts")


class IngestionJob(Base):
    __tablename__ = "ingestion_jobs"

    id = Column(String(36), primary_key=True, index=True)
    source = Column(String(50), nullable=False, default="upload")
    source_ref = Column(String(200), nullable=True)
    pdf_path = Column(String(500), nullable=False)
    pdf_filename = Column(String(255), nullable=True)
    pdf_sha256 = Column(String(64), nullable=True, index=True)
    case_id = Column(Integer, ForeignKey("cases.id", ondelete="SET NULL"), nullable=True, index=True)

    status = Column(String(32), nullable=False, default="queued", index=True)
    stage = Column(String(40), nullable=False, default="queued")
    progress_pct = Column(Integer, nullable=False, default=5)
    message = Column(Text, nullable=True)
    error_message = Column(Text, nullable=True)

    model_used = Column(String(100), nullable=True)
    extraction_mode = Column(String(32), nullable=True)
    directives_found = Column(Integer, nullable=False, default=0)
    quotes_verified = Column(Integer, nullable=False, default=0)
    quotes_relocated = Column(Integer, nullable=False, default=0)
    quotes_ungrounded = Column(Integer, nullable=False, default=0)
    truncated = Column(Boolean, nullable=False, default=False)
    tokens_in = Column(Integer, nullable=False, default=0)
    tokens_out = Column(Integer, nullable=False, default=0)
    fallback_plans = Column(Integer, nullable=False, default=0)
    repaired_directives = Column(Integer, nullable=False, default=0)
    warnings_count = Column(Integer, nullable=False, default=0)
    duration_seconds = Column(Float, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
    completed_at = Column(DateTime(timezone=True), nullable=True)

    case = relationship("Case")
