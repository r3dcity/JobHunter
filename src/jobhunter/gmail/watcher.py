"""Incremental Gmail inbox watcher using historyId to update tracker statuses and alert the user."""

from __future__ import annotations

import base64
import logging
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

from jobhunter.db.repository import Repository
from jobhunter.gmail.classifier import (
    CATEGORY_TO_STATUS,
    EmailCategory,
    EmailClassifier,
)
from jobhunter.gmail.email_alerter import EmailAlerter
from jobhunter.gmail.matcher import match_email_to_application
from jobhunter.google.sheets_sync import GoogleSheetsTracker

logger = logging.getLogger(__name__)

HISTORY_STATE_KEY = "gmail_last_history_id"


def _decode_body(payload: dict[str, Any]) -> str:
    """Recursively extract plain-text (or fallback HTML) body from a Gmail message payload."""
    mime = payload.get("mimeType", "")
    body_data = payload.get("body", {}).get("data")
    if body_data and mime in {"text/plain", "text/html"}:
        return base64.urlsafe_b64decode(body_data).decode("utf-8", errors="replace")

    parts = payload.get("parts") or []
    plain_chunks: list[str] = []
    html_chunks: list[str] = []
    for part in parts:
        p_mime = part.get("mimeType", "")
        text = _decode_body(part)
        if not text:
            continue
        if p_mime == "text/plain":
            plain_chunks.append(text)
        else:
            html_chunks.append(text)

    if plain_chunks:
        return "\n".join(plain_chunks)
    return "\n".join(html_chunks)


def _header(headers: list[dict[str, str]], name: str) -> str:
    target = name.lower()
    for item in headers:
        if item.get("name", "").lower() == target:
            return item.get("value", "")
    return ""


class GmailWatcher:
    """Polls Gmail incrementally, classifies replies, updates Google Sheets, and sends email alerts."""

    def __init__(
        self,
        *,
        gmail_service: Any,
        repo: Repository,
        classifier: EmailClassifier,
        alerter: EmailAlerter,
        sheets_tracker: GoogleSheetsTracker | None = None,
    ) -> None:
        self.gmail = gmail_service
        self.repo = repo
        self.classifier = classifier
        self.alerter = alerter
        self.sheets_tracker = sheets_tracker

    def poll_once(self) -> int:
        """Process new Gmail messages since last historyId. Returns number of processed messages."""
        last_history_id = self.repo.get_state(HISTORY_STATE_KEY)
        if not last_history_id:
            profile = self.gmail.users().getProfile(userId="me").execute()
            current_history = str(profile["historyId"])
            self.repo.set_state(HISTORY_STATE_KEY, current_history)
            logger.info("Initialized Gmail history cursor at %s", current_history)
            return 0

        message_ids: list[str] = []
        latest_history_id = last_history_id
        page_token: str | None = None

        while True:
            resp = (
                self.gmail.users()
                .history()
                .list(
                    userId="me",
                    startHistoryId=last_history_id,
                    historyTypes=["messageAdded"],
                    pageToken=page_token,
                )
                .execute()
            )
            latest_history_id = str(resp.get("historyId", latest_history_id))
            for record in resp.get("history", []):
                for added in record.get("messagesAdded", []):
                    msg = added.get("message", {})
                    if "INBOX" in msg.get("labelIds", []) or not msg.get("labelIds"):
                        message_ids.append(msg["id"])
            page_token = resp.get("nextPageToken")
            if not page_token:
                break

        processed = 0
        for msg_id in dict.fromkeys(message_ids):
            if self._process_message(msg_id):
                processed += 1

        self.repo.set_state(HISTORY_STATE_KEY, latest_history_id)
        return processed

    def _process_message(self, gmail_message_id: str) -> bool:
        if self.repo.email_event_exists(gmail_message_id):
            return False

        msg = (
            self.gmail.users()
            .messages()
            .get(userId="me", id=gmail_message_id, format="full")
            .execute()
        )
        payload = msg.get("payload", {})
        headers = payload.get("headers", [])
        subject = _header(headers, "Subject")
        sender = _header(headers, "From")
        date_raw = _header(headers, "Date")
        is_self_alert = _header(headers, "X-JobHunter-Alert").lower() == "true"

        if is_self_alert or self.repo.is_sent_alert(gmail_message_id, subject):
            return False

        try:
            received_at = parsedate_to_datetime(date_raw) if date_raw else datetime.now(timezone.utc)
            if received_at.tzinfo is None:
                received_at = received_at.replace(tzinfo=timezone.utc)
        except Exception:
            received_at = datetime.now(timezone.utc)

        body_text = _decode_body(payload)
        mail_headers = {
            "list-unsubscribe": _header(headers, "List-Unsubscribe"),
            "precedence": _header(headers, "Precedence"),
            "auto-submitted": _header(headers, "Auto-Submitted"),
        }
        classification = self.classifier.classify(
            sender=sender,
            subject=subject,
            body_text=body_text,
            headers=mail_headers,
        )

        thread_id = msg.get("threadId", gmail_message_id)
        thread_url = f"https://mail.google.com/mail/u/0/#inbox/{thread_id}"

        if classification.category == EmailCategory.IRRELEVANT:
            self.repo.record_email_event(
                gmail_message_id=gmail_message_id,
                gmail_thread_id=thread_id,
                sender=sender,
                subject=subject,
                received_at=received_at,
                classification=classification.category.value,
                summary=classification.summary,
            )
            return True

        recent_apps = self.repo.list_applications(recent_days=90)
        match = match_email_to_application(
            applications=recent_apps,
            sender=sender,
            subject=subject,
            body_text=body_text,
            company_guess=classification.company_guess,
            role_guess=classification.role_guess,
        )

        matched_app = match.application
        new_status = CATEGORY_TO_STATUS.get(classification.category)

        if matched_app and new_status is not None:
            notes = matched_app.notes
            if match.ambiguous_candidates:
                other_roles = ", ".join(a.role_title for a in match.ambiguous_candidates)
                notes = f"Also check roles: {other_roles}".strip()
            if classification.deadline:
                notes = f"Deadline: {classification.deadline}. {notes}".strip()

            updated_app = self.repo.update_application(
                matched_app.application_id,
                status=new_status,
                last_email_at=received_at,
                last_email_summary=classification.summary,
                gmail_thread_url=thread_url,
                notes=notes,
            )
            if self.sheets_tracker is not None:
                self.sheets_tracker.sync_application(updated_app)
            matched_app = updated_app

        alert_sent = False
        if classification.should_alert:
            self.alerter.send_response_alert(
                app=matched_app,
                category=classification.category.value,
                sender=sender,
                original_subject=subject,
                summary=classification.summary,
                deadline=classification.deadline,
                gmail_thread_url=thread_url,
            )
            alert_sent = True

        self.repo.record_email_event(
            gmail_message_id=gmail_message_id,
            gmail_thread_id=thread_id,
            sender=sender,
            subject=subject,
            received_at=received_at,
            classification=classification.category.value,
            summary=classification.summary,
            deadline=classification.deadline,
            application_db_id=matched_app.id if matched_app else None,
            alert_sent=alert_sent,
        )
        return True
