"""Tests for Gmail classification, application matching, loop prevention, and status updates."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from jobhunter.db.models import ApplicationStatus
from jobhunter.db.repository import Repository
from jobhunter.gmail.classifier import EmailCategory, EmailClassification, EmailClassifier
from jobhunter.gmail.email_alerter import EmailAlerter
from jobhunter.gmail.matcher import match_email_to_application
from jobhunter.gmail.watcher import GmailWatcher


class FakeClassifierLLM:
    def __init__(self, response: EmailClassification) -> None:
        self.response = response
        self.calls = 0

    def generate_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        response_schema: type[BaseModel],
    ) -> BaseModel:
        self.calls += 1
        return self.response


class _FakeExec:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def execute(self) -> dict[str, Any]:
        return self._payload


class FakeGmailService:
    def __init__(self, messages: dict[str, dict[str, Any]], history_id: str = "200") -> None:
        self._messages = messages
        self._history_id = history_id
        self.sent_payloads: list[dict[str, Any]] = []

    def users(self) -> FakeGmailService:
        return self

    def getProfile(self, userId: str) -> _FakeExec:
        return _FakeExec({"historyId": self._history_id})

    def history(self) -> FakeGmailService:
        return self

    def list(self, **kwargs: Any) -> _FakeExec:
        added = [
            {"message": {"id": mid, "labelIds": ["INBOX"]}} for mid in self._messages.keys()
        ]
        return _FakeExec({"historyId": str(int(self._history_id) + 1), "history": [{"messagesAdded": added}]})

    def messages(self) -> FakeGmailService:
        return self

    def get(self, userId: str, id: str, format: str = "full") -> _FakeExec:
        return _FakeExec(self._messages[id])

    def send(self, userId: str, body: dict[str, Any]) -> _FakeExec:
        self.sent_payloads.append(body)
        return _FakeExec({"id": f"sent_{len(self.sent_payloads)}"})


def _make_raw_msg(
    msg_id: str,
    sender: str,
    subject: str,
    body: str,
    extra_headers: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    encoded = base64.urlsafe_b64encode(body.encode("utf-8")).decode("ascii")
    headers = [
        {"name": "From", "value": sender},
        {"name": "Subject", "value": subject},
        {"name": "Date", "value": "Mon, 07 Dec 2026 10:00:00 +0000"},
    ]
    if extra_headers:
        headers.extend(extra_headers)
    return {
        "id": msg_id,
        "threadId": f"thread_{msg_id}",
        "payload": {
            "mimeType": "text/plain",
            "headers": headers,
            "body": {"data": encoded},
        },
    }


def test_linkedin_receipt_bypasses_llm() -> None:
    llm = FakeClassifierLLM(
        EmailClassification(category=EmailCategory.IRRELEVANT, summary="unused")
    )
    classifier = EmailClassifier(llm=llm)
    res = classifier.classify(
        sender="LinkedIn <jobs-noreply@linkedin.com>",
        subject="Your application was sent to Stripe",
        body_text="Good luck!",
    )
    assert res.category == EmailCategory.AUTO_RECEIPT
    assert res.company_guess == "Stripe"
    assert res.should_alert is False
    assert llm.calls == 0


def test_matcher_identifies_company_and_role(tmp_path: Path) -> None:
    repo = Repository(f"sqlite:///{tmp_path / 'test.db'}")
    app1 = repo.upsert_application(
        linkedin_job_id="101",
        company="Stripe",
        role_title="Backend Engineer",
        job_url="https://linkedin.com/jobs/view/101",
    )
    repo.upsert_application(
        linkedin_job_id="102",
        company="Airbnb",
        role_title="Frontend Engineer",
        job_url="https://linkedin.com/jobs/view/102",
    )

    match = match_email_to_application(
        applications=repo.list_applications(),
        sender="recruiting@stripe.com",
        subject="Interview invitation for Backend Engineer",
        body_text="We would love to chat about the Backend Engineer role.",
        company_guess="Stripe",
        role_guess="Backend Engineer",
    )
    assert match.application is not None
    assert match.application.application_id == app1.application_id


def test_gmail_watcher_updates_status_alerts_and_prevents_self_loops(tmp_path: Path) -> None:
    repo = Repository(f"sqlite:///{tmp_path / 'watcher.db'}")
    repo.set_state("gmail_last_history_id", "100")
    app = repo.upsert_application(
        linkedin_job_id="555",
        company="Acme Corp",
        role_title="Python Engineer",
        job_url="https://linkedin.com/jobs/view/555",
        status=ApplicationStatus.APPLIED,
    )

    messages = {
        "m1": _make_raw_msg(
            "m1",
            "recruiter@acmecorp.com",
            "Next steps: Technical Interview at Acme Corp",
            "Hi, we'd love to schedule a 30-min interview.",
        ),
        "m2": _make_raw_msg(
            "m2",
            "me@gmail.com",
            "[JobHunter Alert] Interview: Acme Corp — Python Engineer",
            "Self alert should be ignored.",
            extra_headers=[{"name": "X-JobHunter-Alert", "value": "true"}],
        ),
    }
    fake_gmail = FakeGmailService(messages=messages)
    llm = FakeClassifierLLM(
        EmailClassification(
            category=EmailCategory.INTERVIEW,
            company_guess="Acme Corp",
            role_guess="Python Engineer",
            summary="Recruiter invited you for a 30-min technical interview.",
            should_alert=True,
        )
    )
    alerter = EmailAlerter(gmail_service=fake_gmail, repo=repo, email_to="me@gmail.com")
    watcher = GmailWatcher(
        gmail_service=fake_gmail,
        repo=repo,
        classifier=EmailClassifier(llm=llm),
        alerter=alerter,
    )

    processed = watcher.poll_once()
    assert processed == 1  # m2 self-alert skipped
    assert len(fake_gmail.sent_payloads) == 1

    refreshed = repo.get_application_by_app_id(app.application_id)
    assert refreshed is not None
    assert refreshed.status == ApplicationStatus.INTERVIEW
    assert "30-min technical interview" in refreshed.last_email_summary
