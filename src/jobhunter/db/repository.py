"""Repository layer encapsulating SQLite/SQLAlchemy operations."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from jobhunter.db.models import (
    Application,
    ApplicationStatus,
    Base,
    EmailEvent,
    FitTrainingSample,
    MasterCVState,
    SentAlert,
    SystemState,
    TailoredCV,
    UnknownQuestion,
    utcnow,
)


class Repository:
    def __init__(self, database_url: str) -> None:
        self.engine = create_engine(database_url, future=True)
        Base.metadata.create_all(self.engine)
        self._session_factory = sessionmaker(self.engine, expire_on_commit=False)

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

    def upsert_application(
        self,
        *,
        linkedin_job_id: str,
        company: str,
        role_title: str,
        job_url: str,
        location: str = "",
        platform: str = "LinkedIn Easy Apply",
        external_url: str = "",
        job_description: str = "",
        fit_score: int = 0,
        fit_reasoning: str = "",
        status: ApplicationStatus = ApplicationStatus.DISCOVERED,
    ) -> Application:
        app_id = f"li-{linkedin_job_id}"
        with self.session() as db:
            existing = db.scalar(
                select(Application).where(Application.linkedin_job_id == linkedin_job_id)
            )
            if existing is None:
                existing = Application(
                    application_id=app_id,
                    linkedin_job_id=linkedin_job_id,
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
                existing.company = company or existing.company
                existing.role_title = role_title or existing.role_title
                existing.location = location or existing.location
                existing.platform = platform or existing.platform
                existing.external_url = external_url or existing.external_url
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
