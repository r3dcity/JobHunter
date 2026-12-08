"""Repository layer encapsulating SQLite/SQLAlchemy operations."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import re
from typing import Any

from sqlalchemy import create_engine, event, func, or_, select, text
from sqlalchemy.orm import Session, sessionmaker

from jobhunter.db.models import (
    Application,
    ApplicationStatus,
    Base,
    EmailEvent,
    FitScoreCache,
    FitTrainingSample,
    LLMUsageLog,
    MasterCVState,
    QAMemory,
    SentAlert,
    SystemState,
    TailoredCV,
    UnknownQuestion,
    utcnow,
)


_LEGAL_SUFFIX_RE = re.compile(
    r"\b(s\.?r\.?l\.?|s\.?a\.?|inc\.?|llc|ltd\.?|gmbh|corp\.?|co\.?|plc|b\.?v\.?|ag|technologies|technology|software|solutions)\b",
    re.I,
)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

SOURCE_PREFIX_MAP: dict[str, str] = {
    "linkedin": "li",
    "greenhouse": "gh",
    "lever": "lv",
    "ashby": "ash",
    "workable": "wk",
    "devjob": "dj",
    "ejobs": "ej",
    "bestjobs": "bj",
    "nofluffjobs": "nfj",
    "justjoinit": "jji",
    "remoteok": "rok",
    "weworkremotely": "wwr",
    "indeed": "ind",
    "glassdoor": "gd",
    "wellfound": "wf",
}


def compute_dedup_fingerprint(company: str, role_title: str, location: str = "") -> str:
    """Compute a normalized cross-platform fingerprint for (company, role_title)."""
    comp_norm = _LEGAL_SUFFIX_RE.sub(" ", (company or "").lower())
    comp_norm = _NON_ALNUM_RE.sub(" ", comp_norm).strip()
    title_norm = _NON_ALNUM_RE.sub(" ", (role_title or "").lower()).strip()
    raw = f"{comp_norm}|{title_norm}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def build_application_id(source: str, source_job_id: str) -> str:
    src = (source or "linkedin").strip().lower()
    prefix = SOURCE_PREFIX_MAP.get(src, src[:6] or "job")
    clean_id = re.sub(r"[^A-Za-z0-9_-]+", "_", str(source_job_id).strip())[:96]
    return f"{prefix}-{clean_id}"


class Repository:
    def __init__(self, database_url: str) -> None:
        self.engine = create_engine(database_url, future=True)
        if database_url.startswith("sqlite"):
            @event.listens_for(self.engine, "connect")
            def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA busy_timeout=5000;")
                try:
                    cursor.execute("PRAGMA journal_mode=WAL;")
                except Exception:
                    pass
                cursor.close()
        Base.metadata.create_all(self.engine)
        self._ensure_schema_migrations()
        self._session_factory = sessionmaker(self.engine, expire_on_commit=False)

    def _ensure_schema_migrations(self) -> None:
        """Non-destructively migrate existing SQLite databases with new multi-source & YoE columns."""
        if not str(self.engine.url).startswith("sqlite"):
            return
        required_columns: dict[str, str] = {
            "source": "VARCHAR(64) DEFAULT 'linkedin'",
            "source_job_id": "VARCHAR(128) DEFAULT ''",
            "dedup_fingerprint": "VARCHAR(128) DEFAULT ''",
            "required_yoe_min": "FLOAT",
            "required_yoe_max": "FLOAT",
        }
        with self.engine.begin() as conn:
            rows = conn.execute(text("PRAGMA table_info(applications)")).fetchall()
            existing = {row[1] for row in rows}
            added_any = False
            for col_name, col_def in required_columns.items():
                if col_name not in existing:
                    conn.execute(text(f"ALTER TABLE applications ADD COLUMN {col_name} {col_def}"))
                    added_any = True
            if added_any:
                conn.execute(
                    text(
                        "UPDATE applications SET source = 'linkedin' "
                        "WHERE source IS NULL OR source = ''"
                    )
                )
                conn.execute(
                    text(
                        "UPDATE applications SET source_job_id = linkedin_job_id "
                        "WHERE source_job_id IS NULL OR source_job_id = ''"
                    )
                )

    def session(self) -> Session:
        return self._session_factory()

    # --- Applications ---

    def get_application_by_linkedin_id(self, linkedin_job_id: str) -> Application | None:
        with self.session() as db:
            return db.scalar(
                select(Application).where(Application.linkedin_job_id == linkedin_job_id)
            )

    def get_application_by_app_id(self, application_id: str) -> Application | None:
        with self.session() as db:
            return db.scalar(
                select(Application).where(Application.application_id == application_id)
            )

    def find_duplicate_application(
        self,
        *,
        source: str,
        source_job_id: str,
        dedup_fingerprint: str = "",
    ) -> Application | None:
        """Find an existing application by (source, source_job_id), legacy linkedin_job_id, or cross-site fingerprint."""
        app_id = build_application_id(source, source_job_id)
        with self.session() as db:
            existing = db.scalar(
                select(Application).where(
                    or_(
                        Application.application_id == app_id,
                        (Application.source == source) & (Application.source_job_id == source_job_id),
                        Application.linkedin_job_id == source_job_id,
                    )
                )
            )
            if existing is not None:
                return existing
            if dedup_fingerprint:
                return db.scalar(
                    select(Application).where(Application.dedup_fingerprint == dedup_fingerprint)
                )
            return None

    def upsert_application(
        self,
        *,
        linkedin_job_id: str = "",
        source: str = "linkedin",
        source_job_id: str = "",
        company: str,
        role_title: str,
        job_url: str,
        location: str = "",
        platform: str = "LinkedIn Easy Apply",
        external_url: str = "",
        job_description: str = "",
        fit_score: int = 0,
        fit_reasoning: str = "",
        required_yoe_min: float | None = None,
        required_yoe_max: float | None = None,
        status: ApplicationStatus = ApplicationStatus.DISCOVERED,
    ) -> Application:
        eff_source = (source or "linkedin").strip().lower()
        eff_source_job_id = source_job_id or linkedin_job_id
        app_id = build_application_id(eff_source, eff_source_job_id)
        legacy_key = linkedin_job_id or (eff_source_job_id if eff_source == "linkedin" else app_id)
        fingerprint = compute_dedup_fingerprint(company, role_title, location)

        with self.session() as db:
            existing = db.scalar(
                select(Application).where(
                    or_(
                        Application.application_id == app_id,
                        Application.linkedin_job_id == legacy_key,
                    )
                )
            )
            if existing is None:
                existing = Application(
                    application_id=app_id,
                    linkedin_job_id=legacy_key,
                    source=eff_source,
                    source_job_id=eff_source_job_id,
                    dedup_fingerprint=fingerprint,
                    required_yoe_min=required_yoe_min,
                    required_yoe_max=required_yoe_max,
                    company=company,
                    role_title=role_title,
                    location=location,
                    platform=platform,
                    job_url=job_url,
                    external_url=external_url,
                    job_description=job_description,
                    fit_score=fit_score,
                    fit_reasoning=fit_reasoning,
                    status=status,
                )
                db.add(existing)
            else:
                existing.source = eff_source or existing.source
                existing.source_job_id = eff_source_job_id or existing.source_job_id
                existing.dedup_fingerprint = fingerprint or existing.dedup_fingerprint
                existing.company = company or existing.company
                existing.role_title = role_title or existing.role_title
                existing.location = location or existing.location
                existing.platform = platform or existing.platform
                existing.external_url = external_url or existing.external_url
                if required_yoe_min is not None:
                    existing.required_yoe_min = required_yoe_min
                if required_yoe_max is not None:
                    existing.required_yoe_max = required_yoe_max
                if job_description:
                    existing.job_description = job_description
                if fit_score:
                    existing.fit_score = fit_score
                if fit_reasoning:
                    existing.fit_reasoning = fit_reasoning
            db.commit()
            db.refresh(existing)
            return existing

    def update_application(self, application_id: str, **fields: object) -> Application:
        with self.session() as db:
            app = db.scalar(
                select(Application).where(Application.application_id == application_id)
            )
            if app is None:
                raise KeyError(f"Application not found: {application_id}")
            for key, value in fields.items():
                setattr(app, key, value)
            app.updated_at = utcnow()
            db.commit()
            db.refresh(app)
            return app

    def list_applications(
        self,
        *,
        statuses: list[ApplicationStatus] | None = None,
        recent_days: int | None = None,
    ) -> list[Application]:
        with self.session() as db:
            stmt = select(Application).order_by(Application.created_at.desc())
            if statuses:
                stmt = stmt.where(Application.status.in_(statuses))
            if recent_days is not None:
                cutoff = datetime.now(timezone.utc) - timedelta(days=recent_days)
                stmt = stmt.where(Application.created_at >= cutoff)
            return list(db.scalars(stmt))

    def count_applications_today(self) -> int:
        start_of_day = datetime.now(timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        applied_statuses = [
            ApplicationStatus.APPLIED,
            ApplicationStatus.APPLIED_CONFIRMED,
            ApplicationStatus.DRY_RUN_READY,
        ]
        with self.session() as db:
            count = db.scalar(
                select(func.count(Application.id)).where(
                    Application.applied_at >= start_of_day,
                    Application.status.in_(applied_statuses),
                )
            )
            return int(count or 0)

    def list_applications_filtered(
        self,
        *,
        status: ApplicationStatus | None = None,
        search: str | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[list[Application], int]:
        with self.session() as db:
            stmt = select(Application)
            count_stmt = select(func.count(Application.id))

            if status is not None:
                stmt = stmt.where(Application.status == status)
                count_stmt = count_stmt.where(Application.status == status)

            if search:
                pattern = f"%{search.strip()}%"
                cond = or_(
                    Application.company.ilike(pattern),
                    Application.role_title.ilike(pattern),
                    Application.location.ilike(pattern),
                    Application.platform.ilike(pattern),
                )
                stmt = stmt.where(cond)
                count_stmt = count_stmt.where(cond)

            stmt = (
                stmt.order_by(Application.updated_at.desc(), Application.id.desc())
                .limit(limit)
                .offset(offset)
            )
            items = list(db.scalars(stmt))
            total = int(db.scalar(count_stmt) or 0)
            return items, total

    def get_application_stats(self) -> dict[str, Any]:
        with self.session() as db:
            rows = db.execute(
                select(Application.status, func.count(Application.id)).group_by(Application.status)
            ).all()
            by_status = {status.value: int(count) for status, count in rows}
            total = sum(by_status.values())

            platform_rows = db.execute(
                select(Application.platform, func.count(Application.id)).group_by(Application.platform)
            ).all()
            by_platform = {str(platform): int(count) for platform, count in platform_rows}

        return {
            "total": total,
            "applied_today": self.count_applications_today(),
            "by_status": by_status,
            "by_platform": by_platform,
        }

    def list_recent_email_events(self, limit: int = 25) -> list[EmailEvent]:
        with self.session() as db:
            stmt = select(EmailEvent).order_by(EmailEvent.received_at.desc()).limit(limit)
            return list(db.scalars(stmt))

    # --- Tailored CVs ---

    def record_tailored_cv(
        self,
        *,
        application_db_id: int,
        master_cv_checksum: str,
        docx_path: str,
        pdf_path: str,
        drive_file_id: str = "",
        drive_url: str = "",
        page_count: int = 1,
        keywords_added: str = "",
    ) -> TailoredCV:
        with self.session() as db:
            record = TailoredCV(
                application_db_id=application_db_id,
                master_cv_checksum=master_cv_checksum,
                docx_path=docx_path,
                pdf_path=pdf_path,
                drive_file_id=drive_file_id,
                drive_url=drive_url,
                page_count=page_count,
                keywords_added=keywords_added,
            )
            db.add(record)
            db.commit()
            db.refresh(record)
            return record

    # --- Email Events & Alerts ---

    def email_event_exists(self, gmail_message_id: str) -> bool:
        with self.session() as db:
            found = db.scalar(
                select(EmailEvent.id).where(EmailEvent.gmail_message_id == gmail_message_id)
            )
            return found is not None

    def record_email_event(
        self,
        *,
        gmail_message_id: str,
        gmail_thread_id: str,
        sender: str,
        subject: str,
        received_at: datetime,
        classification: str,
        summary: str = "",
        deadline: str = "",
        application_db_id: int | None = None,
        alert_sent: bool = False,
    ) -> EmailEvent:
        with self.session() as db:
            event = EmailEvent(
                gmail_message_id=gmail_message_id,
                gmail_thread_id=gmail_thread_id,
                application_db_id=application_db_id,
                sender=sender,
                subject=subject,
                received_at=received_at,
                classification=classification,
                summary=summary,
                deadline=deadline,
                alert_sent=alert_sent,
            )
            db.add(event)
            db.commit()
            db.refresh(event)
            return event

    def record_sent_alert(
        self, *, gmail_message_id: str, subject: str, rfc_message_id: str = ""
    ) -> SentAlert:
        with self.session() as db:
            alert = SentAlert(
                gmail_message_id=gmail_message_id,
                rfc_message_id=rfc_message_id,
                subject=subject,
            )
            db.add(alert)
            db.commit()
            db.refresh(alert)
            return alert

    def is_sent_alert(self, gmail_message_id: str, subject: str = "") -> bool:
        if subject.strip().startswith("[JobHunter"):
            return True
        with self.session() as db:
            found = db.scalar(
                select(SentAlert.id).where(SentAlert.gmail_message_id == gmail_message_id)
            )
            return found is not None

    # --- Unknown Questions ---

    def record_unknown_question(
        self,
        *,
        platform: str,
        company: str,
        question_text: str,
        generated_answer: str = "",
        was_unanswerable: bool = False,
    ) -> UnknownQuestion:
        with self.session() as db:
            row = UnknownQuestion(
                platform=platform,
                company=company,
                question_text=question_text,
                generated_answer=generated_answer,
                was_unanswerable=was_unanswerable,
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            return row

    # --- Master CV State ---

    def get_master_cv_state(self, drive_file_id: str) -> MasterCVState | None:
        with self.session() as db:
            return db.scalar(
                select(MasterCVState).where(MasterCVState.drive_file_id == drive_file_id)
            )

    def save_master_cv_state(
        self,
        *,
        drive_file_id: str,
        checksum: str,
        local_docx_path: str,
        parsed_json: str = "",
    ) -> MasterCVState:
        with self.session() as db:
            state = db.scalar(
                select(MasterCVState).where(MasterCVState.drive_file_id == drive_file_id)
            )
            if state is None:
                state = MasterCVState(
                    drive_file_id=drive_file_id,
                    checksum=checksum,
                    local_docx_path=local_docx_path,
                    parsed_json=parsed_json,
                )
                db.add(state)
            else:
                state.checksum = checksum
                state.local_docx_path = local_docx_path
                if parsed_json:
                    state.parsed_json = parsed_json
            db.commit()
            db.refresh(state)
            return state

    # --- System State (e.g., gmail_history_id) ---

    def get_state(self, key: str) -> str | None:
        with self.session() as db:
            row = db.get(SystemState, key)
            return row.value if row else None

    def set_state(self, key: str, value: str) -> None:
        with self.session() as db:
            row = db.get(SystemState, key)
            if row is None:
                db.add(SystemState(key=key, value=value))
            else:
                row.value = value
            db.commit()

    # --- ML Fit Training & Calibration Samples ---

    def record_fit_training_sample(
        self,
        *,
        linkedin_job_id: str,
        company: str,
        role_title: str,
        source: str,
        final_score: int,
        teacher_score: int | None = None,
        stage1_features_json: str = "{}",
        laya_raw_json: str = "{}",
    ) -> FitTrainingSample:
        with self.session() as db:
            row = FitTrainingSample(
                linkedin_job_id=linkedin_job_id,
                company=company,
                role_title=role_title,
                source=source,
                final_score=final_score,
                teacher_score=teacher_score,
                stage1_features_json=stage1_features_json,
                laya_raw_json=laya_raw_json,
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            return row

    def list_fit_training_samples(self) -> list[FitTrainingSample]:
        with self.session() as db:
            return list(
                db.scalars(select(FitTrainingSample).order_by(FitTrainingSample.created_at.desc()))
            )

    # --- Q&A Memory Cache ---

    def get_qa_memory(self, question_norm: str) -> QAMemory | None:
        with self.session() as db:
            return db.scalar(select(QAMemory).where(QAMemory.question_norm == question_norm))

    def list_qa_memory(self, limit: int = 500) -> list[QAMemory]:
        with self.session() as db:
            return list(
                db.scalars(
                    select(QAMemory).order_by(QAMemory.use_count.desc()).limit(limit)
                )
            )

    def upsert_qa_memory(
        self,
        *,
        question_norm: str,
        question_raw: str,
        answer: str,
        input_kind: str = "text",
        source: str = "llm",
    ) -> QAMemory:
        with self.session() as db:
            row = db.scalar(select(QAMemory).where(QAMemory.question_norm == question_norm))
            if row is None:
                row = QAMemory(
                    question_norm=question_norm[:256],
                    question_raw=question_raw[:500],
                    input_kind=input_kind[:32],
                    answer=answer[:1000],
                    source=source[:32],
                    use_count=1,
                )
                db.add(row)
            else:
                row.answer = answer[:1000]
                row.use_count = int(row.use_count or 0) + 1
                row.updated_at = utcnow()
            db.commit()
            db.refresh(row)
            return row

    # --- Fit Score Cache ---

    def get_fit_score_cache(self, cache_key: str) -> FitScoreCache | None:
        with self.session() as db:
            return db.get(FitScoreCache, cache_key)

    def save_fit_score_cache(
        self,
        *,
        cache_key: str,
        fit_score: int,
        eligible: bool,
        source: str,
        reasoning: str,
    ) -> None:
        with self.session() as db:
            row = db.get(FitScoreCache, cache_key)
            if row is None:
                db.add(
                    FitScoreCache(
                        cache_key=cache_key[:128],
                        fit_score=fit_score,
                        eligible=eligible,
                        source=source[:64],
                        reasoning=reasoning[:1000],
                    )
                )
            else:
                row.fit_score = fit_score
                row.eligible = eligible
                row.source = source[:64]
                row.reasoning = reasoning[:1000]
            db.commit()

    # --- LLM Usage Ledger ---

    def record_llm_usage(
        self,
        *,
        component: str,
        provider: str,
        model: str = "",
        prompt_chars: int = 0,
        response_chars: int = 0,
        saved_locally: bool = False,
    ) -> None:
        with self.session() as db:
            db.add(
                LLMUsageLog(
                    component=component[:64],
                    provider=provider[:32],
                    model=model[:128],
                    prompt_chars=prompt_chars,
                    response_chars=response_chars,
                    saved_locally=saved_locally,
                )
            )
            db.commit()

    def get_llm_usage_summary(self, recent_days: int = 30) -> dict[str, Any]:
        cutoff = datetime.now(timezone.utc) - timedelta(days=recent_days)
        with self.session() as db:
            rows = db.execute(
                select(
                    LLMUsageLog.provider,
                    LLMUsageLog.saved_locally,
                    func.count(LLMUsageLog.id),
                    func.coalesce(func.sum(LLMUsageLog.prompt_chars), 0),
                )
                .where(LLMUsageLog.created_at >= cutoff)
                .group_by(LLMUsageLog.provider, LLMUsageLog.saved_locally)
            ).all()
        cloud_calls = 0
        local_saved = 0
        by_provider: dict[str, int] = {}
        for provider, saved_locally, cnt, _chars in rows:
            by_provider[str(provider)] = by_provider.get(str(provider), 0) + int(cnt)
            if saved_locally:
                local_saved += int(cnt)
            else:
                cloud_calls += int(cnt)
        total = cloud_calls + local_saved
        return {
            "cloud_calls": cloud_calls,
            "local_saved": local_saved,
            "local_ratio": round(local_saved / total, 3) if total else 0.0,
            "by_provider": by_provider,
        }

