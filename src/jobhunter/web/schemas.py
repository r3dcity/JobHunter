"""Pydantic schemas for JobHunter live telemetry and read-only dashboard API."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

EnginePhase = Literal[
    "idle",
    "starting",
    "syncing_cv",
    "searching",
    "filtering",
    "tailoring_cv",
    "applying",
    "cooling_down",
    "polling_gmail",
    "cap_reached",
    "error",
]

CountdownKind = Literal["cooldown", "next_apply_cycle", "next_gmail_poll", "none"]
ActionLevel = Literal["info", "success", "warning", "error"]


class CountdownState(BaseModel):
    kind: CountdownKind = "none"
    label: str = "Standby"
    target_at: datetime | None = None
    total_seconds: int = 0


class CurrentJobInfo(BaseModel):
    application_id: str = ""
    linkedin_job_id: str = ""
    company: str = ""
    role_title: str = ""
    location: str = ""
    platform: str = ""
    fit_score: int = 0


class LiveActionEvent(BaseModel):
    id: int
    timestamp: datetime
    level: ActionLevel = "info"
    phase: EnginePhase = "idle"
    message: str
    company: str = ""
    role_title: str = ""
    linkedin_job_id: str = ""
    application_id: str = ""


class EngineStatusSnapshot(BaseModel):
    phase: EnginePhase = "idle"
    is_running: bool = False
    dry_run: bool = True
    adapt_cv: bool = True
    daily_cap: int = 15
    applied_today: int = 0
    current_profile: str = ""
    current_job: CurrentJobInfo | None = None
    current_action: str = "Waiting for next scheduled cycle"
    countdown: CountdownState = Field(default_factory=CountdownState)
    next_apply_at: datetime | None = None
    next_gmail_poll_at: datetime | None = None
    last_error: str = ""
    updated_at: datetime


class ApplicationOut(BaseModel):
    id: int
    application_id: str
    linkedin_job_id: str
    source: str = "linkedin"
    required_yoe_min: float | None = None
    required_yoe_max: float | None = None
    company: str
    role_title: str
    location: str
    platform: str
    job_url: str
    external_url: str
    fit_score: int
    fit_reasoning: str
    status: str
    applied_at: datetime | None
    tailored_cv_drive_url: str
    last_email_at: datetime | None
    last_email_summary: str
    gmail_thread_url: str
    notes: str
    created_at: datetime
    updated_at: datetime


class DashboardStats(BaseModel):
    total: int = 0
    applied_today: int = 0
    by_status: dict[str, int] = Field(default_factory=dict)
    by_platform: dict[str, int] = Field(default_factory=dict)


class DashboardPayload(BaseModel):
    status: EngineStatusSnapshot
    stats: DashboardStats
    recent_actions: list[LiveActionEvent] = Field(default_factory=list)
    applications: list[ApplicationOut] = Field(default_factory=list)
    total_applications: int = 0
