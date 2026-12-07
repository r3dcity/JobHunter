"""Loop-safe real-time email alert dispatcher using the Gmail API."""

from __future__ import annotations

import base64
import html
import logging
from email.mime.text import MIMEText
from typing import Any

from jobhunter.db.models import Application
from jobhunter.db.repository import Repository

logger = logging.getLogger(__name__)


class EmailAlerter:
    """Sends HTML alert emails via Gmail API and logs Message-IDs to prevent watcher loops."""

    def __init__(
        self,
        gmail_service: Any,
        repo: Repository,
        *,
        email_to: str,
        email_from: str = "",
        sheet_id: str = "",
    ) -> None:
        self.gmail = gmail_service
        self.repo = repo
        self.email_to = email_to
        self.email_from = email_from or email_to
        self.sheet_id = sheet_id

    def send_response_alert(
        self,
        *,
        app: Application | None,
        category: str,
        sender: str,
        original_subject: str,
        summary: str,
        deadline: str,
        gmail_thread_url: str,
    ) -> str:
        company = app.company if app else "Unknown Company"
        role = app.role_title if app else "Unknown Role"
        subject = f"[JobHunter Alert] {category}: {company} — {role}"

        sheet_url = (
            f"https://docs.google.com/spreadsheets/d/{self.sheet_id}"
            if self.sheet_id
            else ""
        )
        cv_link = app.tailored_cv_drive_url if app else ""

        rows = [
            ("Status", category),
            ("Company", company),
            ("Role", role),
            ("From", sender),
            ("Original Subject", original_subject),
            ("Summary", summary),
        ]
        if deadline:
            rows.append(("Deadline", deadline))

        table_html = "".join(
            f"<tr><td style='padding:6px 10px;font-weight:bold;'>{html.escape(k)}</td>"
            f"<td style='padding:6px 10px;'>{html.escape(v)}</td></tr>"
            for k, v in rows
        )
        links = [f"<a href='{html.escape(gmail_thread_url)}'>Open Gmail Thread</a>"]
        if cv_link:
            links.append(f"<a href='{html.escape(cv_link)}'>Open Submitted Tailored CV</a>")
        if sheet_url:
            links.append(f"<a href='{html.escape(sheet_url)}'>Open Google Sheet Tracker</a>")

        body_html = (
            f"<h3>JobHunter Detected a New Response</h3>"
            f"<table border='1' cellspacing='0' style='border-collapse:collapse;'>{table_html}</table>"
            f"<p style='margin-top:14px;'>{' &nbsp;|&nbsp; '.join(links)}</p>"
        )
        return self._send_html(subject=subject, body_html=body_html)

    def send_manual_apply_packet(
        self,
        *,
        app: Application,
        reason: str,
        drafted_answers: dict[str, str],
    ) -> str:
        """Tier 3 Fallback 1: email a 1-Click Apply Packet when a portal blocks automation."""
        subject = f"[JobHunter Action Needed] Manual Apply: {app.company} — {app.role_title}"

        answers_html = "".join(
            f"<li><b>{html.escape(q)}:</b> {html.escape(a)}</li>"
            for q, a in drafted_answers.items()
        )
        apply_url = app.external_url or app.job_url
        cv_link = app.tailored_cv_drive_url or app.tailored_cv_local_path

        body_html = (
            f"<h3>1-Click Manual Apply Packet</h3>"
            f"<p><b>Company:</b> {html.escape(app.company)}<br>"
            f"<b>Role:</b> {html.escape(app.role_title)}<br>"
            f"<b>Platform:</b> {html.escape(app.platform)}<br>"
            f"<b>Blocker:</b> {html.escape(reason)}</p>"
            f"<p><a href='{html.escape(apply_url)}'>Open Application Form</a>"
            + (
                f" &nbsp;|&nbsp; <a href='{html.escape(cv_link)}'>Open Tailored CV PDF</a>"
                if cv_link.startswith("http")
                else ""
            )
            + "</p>"
            + (f"<h4>Pre-Drafted Answers</h4><ul>{answers_html}</ul>" if answers_html else "")
        )
        return self._send_html(subject=subject, body_html=body_html)

    def _send_html(self, *, subject: str, body_html: str) -> str:
        msg = MIMEText(body_html, "html", "utf-8")
        msg["to"] = self.email_to
        msg["from"] = self.email_from
        msg["subject"] = subject
        msg["X-JobHunter-Alert"] = "true"

        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
        sent = (
            self.gmail.users()
            .messages()
            .send(userId="me", body={"raw": raw})
            .execute()
        )
        gmail_id = sent["id"]
        self.repo.record_sent_alert(gmail_message_id=gmail_id, subject=subject)
        logger.info("Sent email alert '%s' (id=%s)", subject, gmail_id)
        return gmail_id
