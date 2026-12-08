"""Application settings and YAML configuration loaders."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class SearchProfile(BaseModel):
    name: str
    keywords: str
    location: str = ""
    remote_only: bool = False
    easy_apply_only: bool = False
    posted_within_seconds: int = 86400
    max_pages: int = 3
    enabled: bool = True
    sources: list[str] = Field(default_factory=list)


class SearchFilters(BaseModel):
    min_fit_score: int = 70
    company_blacklist: list[str] = Field(default_factory=list)
    title_exclude_keywords: list[str] = Field(default_factory=list)
    description_exclude_keywords: list[str] = Field(default_factory=list)


class SearchConfig(BaseModel):
    profiles: list[SearchProfile] = Field(default_factory=list)
    filters: SearchFilters = Field(default_factory=SearchFilters)
    ats_company_slugs: dict[str, list[str]] = Field(default_factory=dict)


class CandidatePersonal(BaseModel):
    first_name: str = ""
    last_name: str = ""
    full_name: str = ""
    email: str = ""
    phone: str = ""
    city: str = ""
    state: str = ""
    country: str = ""
    postal_code: str = ""
    linkedin_url: str = ""
    github_url: str = ""
    portfolio_url: str = ""


class CandidateWorkAuth(BaseModel):
    authorized_to_work: bool = True
    requires_sponsorship: bool = False
    authorized_countries: list[str] = Field(default_factory=list)


class CandidatePreferences(BaseModel):
    desired_salary_usd: int = 0
    minimum_salary_usd: int = 0
    notice_period_days: int = 14
    earliest_start_date: str = "2 weeks"
    willing_to_relocate: bool = False
    remote_preferred: bool = True
    total_years_experience: int = 0


class CandidateKB(BaseModel):
    personal: CandidatePersonal = Field(default_factory=CandidatePersonal)
    work_authorization: CandidateWorkAuth = Field(default_factory=CandidateWorkAuth)
    preferences: CandidatePreferences = Field(default_factory=CandidatePreferences)
    spoken_languages: list[str] = Field(default_factory=lambda: ["English"])
    approved_skills: list[str] = Field(default_factory=list)
    standard_answers: dict[str, str] = Field(default_factory=dict)

    def lookup_standard_answer(self, question_text: str) -> str | None:
        """Return a deterministic answer if any key matches the question substring."""
        q_lower = question_text.strip().lower()
        for pattern, answer in self.standard_answers.items():
            if pattern.lower() in q_lower:
                return answer
        return None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Gemini API
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_thinking_level: str = "minimal"

    # Google Drive / Sheets / Gmail
    google_credentials_path: Path = Path("secrets/credentials.json")
    google_token_path: Path = Path("secrets/token.json")
    google_master_cv_file_id: str = ""
    google_tailored_cv_folder_id: str = ""
    google_sheet_id: str = ""
    google_sheet_tab_name: str = "Applications"

    # Email Alerts
    alert_email_to: str = ""
    alert_email_from: str = ""
    alert_on_rejection: bool = False

    # Developer Experience & Matching
    developer_years_experience: float | None = None
    experience_tolerance_years: float = 2.0
    experience_max_over_years: float | None = None
    experience_max_under_years: float | None = None
    experience_allow_unspecified: bool = True

    # Multi-Source Scraping & Universal UI
    enabled_sources: str = (
        "linkedin,ats_direct,devjob,ejobs,bestjobs,nofluffjobs,"
        "justjoinit,remoteok,weworkremotely,indeed"
    )
    vision_fallback_enabled: bool = True
    max_vision_calls_per_app: int = 3

    # Application Engine
    dry_run: bool = True
    adapt_cv: bool = True
    daily_application_cap: int = 15
    min_fit_score: int = 70
    min_action_delay_sec: float = 0.9
    max_action_delay_sec: float = 2.2
    min_between_apps_sec: int = 12
    max_between_apps_sec: int = 25
    browser_user_data_dir: Path = Path("data/browser_profile")
    headless: bool = False

    # Storage & Scheduler
    database_url: str = "sqlite:///data/jobhunter.db"
    data_dir: Path = Path("data")
    search_profiles_path: Path = Path("config/search_profiles.yaml")
    candidate_kb_path: Path = Path("config/candidate_kb.yaml")
    gmail_poll_interval_minutes: int = 5
    apply_interval_minutes: int = 30

    # Live Web Dashboard
    dashboard_enabled: bool = True
    dashboard_host: str = "0.0.0.0"
    dashboard_port: int = 8765

    # ML Fit Engine & Laya (Convai Innovations)
    fit_engine: str = "hybrid_laya"
    laya_model: str = "multilingual"
    laya_device: str = "cpu"
    laya_gmail_enabled: bool = True
    laya_escalate_to_gemini: bool = True
    laya_escalation_margin: int = 5

    # Local Ollama LLM (default) — set LLM_PROVIDER=gemini or hybrid to use Gemini API
    llm_provider: str = "ollama"  # ollama | hybrid | gemini
    local_llm_base_url: str = "http://host.docker.internal:11434"
    local_llm_model: str = "qwen3.5:35b"
    local_llm_api_key: str = "ollama"
    local_llm_timeout_sec: float = 120.0
    local_llm_think: bool = False

    def effective_years_experience(self, kb: CandidateKB) -> float:
        """Return .env DEVELOPER_YEARS_EXPERIENCE when configured, else candidate_kb value."""
        if self.developer_years_experience is not None:
            return float(self.developer_years_experience)
        return float(kb.preferences.total_years_experience)

    def effective_max_over_years(self) -> float:
        if self.experience_max_over_years is not None:
            return float(self.experience_max_over_years)
        return float(self.experience_tolerance_years)

    def effective_max_under_years(self) -> float:
        if self.experience_max_under_years is not None:
            return float(self.experience_max_under_years)
        return float(self.experience_tolerance_years)

    @property
    def parsed_enabled_sources(self) -> list[str]:
        return [
            s.strip().lower()
            for s in self.enabled_sources.split(",")
            if s.strip()
        ]

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "master_cv").mkdir(parents=True, exist_ok=True)
        (self.data_dir / "tailored_cvs").mkdir(parents=True, exist_ok=True)
        (self.data_dir / "screenshots").mkdir(parents=True, exist_ok=True)
        self.browser_user_data_dir.mkdir(parents=True, exist_ok=True)


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data if isinstance(data, dict) else {}


def load_search_config(path: Path) -> SearchConfig:
    return SearchConfig.model_validate(_load_yaml(path))


def load_candidate_kb(path: Path) -> CandidateKB:
    return CandidateKB.model_validate(_load_yaml(path))
