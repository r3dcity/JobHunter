"""SQLAlchemy ORM models for JobHunter state management."""

from __future__ import annotations

import enum
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class ApplicationStatus(str, enum.Enum):
    DISCOVERED = "Discovered"
    SKIPPED_LOW_MATCH = "Skipped - Low Match"
    SKIPPED_EXPERIENCE = "Skipped - Experience Mismatch"
    TAILORING_CV = "Tailoring CV"
    APPLYING = "Applying"
    APPLIED = "Applied"
    APPLIED_CONFIRMED = "Applied (Confirmed)"
    DRY_RUN_READY = "Dry Run Ready"
    ACTION_NEEDED_MANUAL = "Action Needed - Manual Apply"
    ASSESSMENT = "Assessment"
    INTERVIEW = "Interview"
    ACTION_REQUIRED = "Action Required"
    OFFER = "Offer"
    REJECTED = "Rejected"
    GHOSTED = "Ghosted"
    FAILED = "Failed"


class Application(Base):
    __tablename__ = "applications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    application_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    linkedin_job_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    source: Mapped[str] = mapped_column(String(64), default="linkedin", index=True)
    source_job_id: Mapped[str] = mapped_column(String(128), default="", index=True)
    dedup_fingerprint: Mapped[str] = mapped_column(String(128), default="", index=True)
    required_yoe_min: Mapped[float | None] = mapped_column(Float, nullable=True)
    required_yoe_max: Mapped[float | None] = mapped_column(Float, nullable=True)
    company: Mapped[str] = mapped_column(String(256), index=True)
    role_title: Mapped[str] = mapped_column(String(256))
    location: Mapped[str] = mapped_column(String(256), default="")
    platform: Mapped[str] = mapped_column(String(128), default="LinkedIn Easy Apply")
    job_url: Mapped[str] = mapped_column(Text)
    external_url: Mapped[str] = mapped_column(Text, default="")
    job_description: Mapped[str] = mapped_column(Text, default="")
    fit_score: Mapped[int] = mapped_column(Integer, default=0)
    fit_reasoning: Mapped[str] = mapped_column(Text, default="")

    status: Mapped[ApplicationStatus] = mapped_column(
        Enum(ApplicationStatus),
        default=ApplicationStatus.DISCOVERED,
        index=True,
    )
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    tailored_cv_local_path: Mapped[str] = mapped_column(Text, default="")
    tailored_cv_drive_url: Mapped[str] = mapped_column(Text, default="")

    last_email_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_email_summary: Mapped[str] = mapped_column(Text, default="")
    gmail_thread_url: Mapped[str] = mapped_column(Text, default="")
    notes: Mapped[str] = mapped_column(Text, default="")

    # 1-indexed row number in the Google Sheet (row 1 is header, data starts at row 2)
    sheet_row_index: Mapped[int | None] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    tailored_cvs: Mapped[list[TailoredCV]] = relationship(back_populates="application")
    email_events: Mapped[list[EmailEvent]] = relationship(back_populates="application")


class TailoredCV(Base):
    __tablename__ = "tailored_cvs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    application_db_id: Mapped[int] = mapped_column(ForeignKey("applications.id"), index=True)
    master_cv_checksum: Mapped[str] = mapped_column(String(128))
    docx_path: Mapped[str] = mapped_column(Text)
    pdf_path: Mapped[str] = mapped_column(Text)
    drive_file_id: Mapped[str] = mapped_column(String(128), default="")
    drive_url: Mapped[str] = mapped_column(Text, default="")
    page_count: Mapped[int] = mapped_column(Integer, default=1)
    keywords_added: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    application: Mapped[Application] = relationship(back_populates="tailored_cvs")


class EmailEvent(Base):
    __tablename__ = "email_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    gmail_message_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    gmail_thread_id: Mapped[str] = mapped_column(String(128), index=True)
    application_db_id: Mapped[int | None] = mapped_column(
        ForeignKey("applications.id"), nullable=True, index=True
    )
    sender: Mapped[str] = mapped_column(String(512))
    subject: Mapped[str] = mapped_column(Text)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    classification: Mapped[str] = mapped_column(String(64))
    summary: Mapped[str] = mapped_column(Text, default="")
    deadline: Mapped[str] = mapped_column(String(128), default="")
    alert_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    application: Mapped[Application | None] = relationship(back_populates="email_events")


class SentAlert(Base):
    """Tracks outgoing alert Message-IDs to prevent Gmail watcher feedback loops."""

    __tablename__ = "sent_alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    gmail_message_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    rfc_message_id: Mapped[str] = mapped_column(String(256), default="")
    subject: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class UnknownQuestion(Base):
    """Stores novel form questions seen during Easy Apply or external ATS flows."""

    __tablename__ = "unknown_questions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    platform: Mapped[str] = mapped_column(String(128))
    company: Mapped[str] = mapped_column(String(256))
    question_text: Mapped[str] = mapped_column(Text)
    generated_answer: Mapped[str] = mapped_column(Text, default="")
    was_unanswerable: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MasterCVState(Base):
    """Tracks the latest synced Master CV revision from Google Drive."""

    __tablename__ = "master_cv_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    drive_file_id: Mapped[str] = mapped_column(String(128), unique=True)
    checksum: Mapped[str] = mapped_column(String(128))
    local_docx_path: Mapped[str] = mapped_column(Text)
    parsed_json: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class SystemState(Base):
    """Key-value store for cursors such as Gmail historyId."""

    __tablename__ = "system_state"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class FitTrainingSample(Base):
    """Stores Stage-1 features, Laya System-1 outputs, and teacher/outcome labels for calibration."""

    __tablename__ = "fit_training_samples"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    linkedin_job_id: Mapped[str] = mapped_column(String(64), index=True)
    company: Mapped[str] = mapped_column(String(256), default="")
    role_title: Mapped[str] = mapped_column(String(256), default="")
    source: Mapped[str] = mapped_column(String(64), default="hybrid_laya")
    final_score: Mapped[int] = mapped_column(Integer, default=0)
    teacher_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stage1_features_json: Mapped[str] = mapped_column(Text, default="{}")
    laya_raw_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class QAMemory(Base):
    """Self-learning canonical Q&A cache for screening questions across ATS portals."""

    __tablename__ = "qa_memory"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    question_norm: Mapped[str] = mapped_column(String(256), unique=True, index=True)
    question_raw: Mapped[str] = mapped_column(Text, default="")
    input_kind: Mapped[str] = mapped_column(String(32), default="text")
    answer: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(32), default="llm")  # kb | user | llm
    use_count: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class FitScoreCache(Base):
    """Caches candidate-job fit evaluations keyed by (JD hash, CV checksum, mode)."""

    __tablename__ = "fit_score_cache"

    cache_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    fit_score: Mapped[int] = mapped_column(Integer, default=0)
    eligible: Mapped[bool] = mapped_column(Boolean, default=True)
    source: Mapped[str] = mapped_column(String(64), default="hybrid_laya")
    reasoning: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LLMUsageLog(Base):
    """Tracks cloud LLM calls vs locally-resolved operations for cost visibility."""

    __tablename__ = "llm_usage_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    component: Mapped[str] = mapped_column(String(64), index=True)  # form_agent | fit | cv_tailor | gmail | vision
    provider: Mapped[str] = mapped_column(String(32), index=True)  # local_rule | local_laya | local_llm | gemini
    model: Mapped[str] = mapped_column(String(128), default="")
    prompt_chars: Mapped[int] = mapped_column(Integer, default=0)
    response_chars: Mapped[int] = mapped_column(Integer, default=0)
    saved_locally: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

