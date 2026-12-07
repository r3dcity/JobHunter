"""Two-stage inbound email classifier (fast rule filter + Gemini 3.5 Flash-Lite)."""

from __future__ import annotations

import json
import re
from enum import Enum
from typing import Protocol

from pydantic import BaseModel, Field

from jobhunter.db.models import ApplicationStatus


class StructuredLLM(Protocol):
    def generate_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        response_schema: type[BaseModel],
    ) -> BaseModel: ...


class EmailCategory(str, Enum):
    INTERVIEW = "Interview"
    ASSESSMENT = "Assessment"
    ACTION_REQUIRED = "Action Required"
    OFFER = "Offer"
    REJECTED = "Rejected"
    AUTO_RECEIPT = "Auto-Acknowledgement"
    IRRELEVANT = "Irrelevant"


CATEGORY_TO_STATUS: dict[EmailCategory, ApplicationStatus] = {
    EmailCategory.INTERVIEW: ApplicationStatus.INTERVIEW,
    EmailCategory.ASSESSMENT: ApplicationStatus.ASSESSMENT,
    EmailCategory.ACTION_REQUIRED: ApplicationStatus.ACTION_REQUIRED,
    EmailCategory.OFFER: ApplicationStatus.OFFER,
    EmailCategory.REJECTED: ApplicationStatus.REJECTED,
    EmailCategory.AUTO_RECEIPT: ApplicationStatus.APPLIED_CONFIRMED,
}

HIGH_PRIORITY_CATEGORIES = {
    EmailCategory.INTERVIEW,
    EmailCategory.ASSESSMENT,
    EmailCategory.ACTION_REQUIRED,
    EmailCategory.OFFER,
}

KNOWN_ATS_DOMAINS = (
    "greenhouse-mail.io",
    "greenhouse.io",
    "hire.lever.co",
    "lever.co",
    "myworkday.com",
    "ashbyhq.com",
    "icims.com",
    "smartrecruiters.com",
    "workablemail.com",
    "bamboohr.com",
    "jobvite.com",
    "breezy-mail.com",
    "recruitee.com",
)

LINKEDIN_RECEIPT_RE = re.compile(
    r"(your application was sent to|you applied to|application submitted to)\s+(.+)",
    re.I,
)


class EmailClassification(BaseModel):
    category: EmailCategory
    company_guess: str = ""
    role_guess: str = ""
    summary: str = Field(default="", description="1-2 sentence summary for the tracker & alert.")
    deadline: str = Field(default="", description="Extracted deadline if any, else empty string.")
    should_alert: bool = False


CLASSIFIER_SYSTEM_PROMPT = """You classify incoming emails for a job-application tracker.
Classify the email into one of:
- "Interview": recruiter screen, interview invitation, scheduling link, hiring manager call.
- "Assessment": coding test, HackerRank/Codility/Take-home assignment, questionnaire.
- "Action Required": recruiter asking follow-up questions, missing documents, availability check.
- "Offer": verbal or written job offer, compensation package discussion.
- "Rejected": rejection / not moving forward / position filled.
- "Auto-Acknowledgement": automated "we received your application" confirmation with no action needed.
- "Irrelevant": newsletters, job alerts, marketing, receipts, personal emails unrelated to an application.

Set should_alert=true for Interview, Assessment, Action Required, and Offer.
Extract company_guess, role_guess, deadline (if mentioned), and a concise 1-sentence summary.
"""


class EmailClassifier:
    """3-stage email classifier: regex fast-path -> Laya System-1 CPU triage -> Gemini System-2."""

    def __init__(
        self,
        llm: StructuredLLM,
        alert_on_rejection: bool = False,
        laya_decider: object | None = None,
        laya_auto_confidence: float = 0.78,
    ) -> None:
        self.llm = llm
        self.alert_on_rejection = alert_on_rejection
        self.laya_decider = laya_decider
        self.laya_auto_confidence = laya_auto_confidence

    def classify(self, *, sender: str, subject: str, body_text: str) -> EmailClassification:
        sender_l = sender.lower()
        subject_clean = subject.strip()

        # Fast-path 1: LinkedIn automated application confirmation receipt (zero compute)
        if "linkedin.com" in sender_l:
            match = LINKEDIN_RECEIPT_RE.search(subject_clean)
            if match:
                company = match.group(2).strip(" .!-")
                return EmailClassification(
                    category=EmailCategory.AUTO_RECEIPT,
                    company_guess=company,
                    summary=f"LinkedIn confirmed application sent to {company}.",
                    should_alert=False,
                )
            if any(
                noise in subject_clean.lower()
                for noise in ("jobs for you", "new jobs", "job alert", "people also viewed")
            ):
                return EmailClassification(
                    category=EmailCategory.IRRELEVANT,
                    summary="LinkedIn job alert / digest.",
                    should_alert=False,
                )

        is_ats_sender = any(d in sender_l for d in KNOWN_ATS_DOMAINS)

        # Fast-path 2: Laya System-1 local CPU triage ($0 API cost for Irrelevant / Auto-Receipt / Rejected)
        if self.laya_decider is not None and hasattr(self.laya_decider, "classify_email"):
            laya_res = self.laya_decider.classify_email(
                {
                    "sender": sender,
                    "subject": subject_clean,
                    "body_excerpt": body_text[:2500],
                    "is_known_ats_sender": is_ats_sender,
                }
            )
            if getattr(laya_res, "available", False):
                cat_map = {c.value.lower(): c for c in EmailCategory}
                matched_cat = cat_map.get(str(laya_res.category).strip().lower())
                confident = (
                    getattr(laya_res, "route", "review") == "auto"
                    or float(getattr(laya_res, "confidence", 0.0)) >= self.laya_auto_confidence
                )
                # Handle confident low-priority categories locally with 0 Gemini tokens;
                # escalate high-priority replies (Interview/Assessment/Offer/Action Required)
                # or uncertain emails to Gemini to extract exact deadlines & crisp summaries.
                if (
                    matched_cat is not None
                    and confident
                    and matched_cat not in HIGH_PRIORITY_CATEGORIES
                ):
                    should_alert = (
                        self.alert_on_rejection if matched_cat == EmailCategory.REJECTED else False
                    )
                    return EmailClassification(
                        category=matched_cat,
                        summary=f"[Laya {laya_res.confidence:.0%}] {subject_clean[:120]}",
                        should_alert=should_alert,
                    )

        # Stage 3: Gemini System-2 structured classification + deadline/summary extraction
        payload = {
            "sender": sender,
            "subject": subject_clean,
            "body_excerpt": body_text[:4000],
            "is_known_ats_sender": is_ats_sender,
        }
        result = self.llm.generate_json(
            system_instruction=CLASSIFIER_SYSTEM_PROMPT,
            prompt="Classify this email:\n" + json.dumps(payload, indent=2),
            response_schema=EmailClassification,
        )
        assert isinstance(result, EmailClassification)

        # Enforce consistent alert policy
        if result.category in HIGH_PRIORITY_CATEGORIES:
            result.should_alert = True
        elif result.category == EmailCategory.REJECTED:
            result.should_alert = self.alert_on_rejection
        else:
            result.should_alert = False

        return result
