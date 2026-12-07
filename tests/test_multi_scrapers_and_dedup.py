"""Tests for multi-source job parsers, cross-site deduplication, and SQLite auto-migration."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from jobhunter.db.models import ApplicationStatus
from jobhunter.db.repository import Repository, compute_dedup_fingerprint
from jobhunter.scrapers.ats_feeds import (
    extract_ats_slugs_from_html,
    parse_ashby_payload,
    parse_greenhouse_payload,
    parse_lever_payload,
    parse_workable_payload,
)
from jobhunter.scrapers.base import DiscoveredJob
from jobhunter.scrapers.cee_boards import (
    parse_devjob_payload,
    parse_justjoinit_payload,
    parse_nofluffjobs_payload,
    parse_ro_board_html,
)
from jobhunter.scrapers.global_boards import parse_remoteok_payload, parse_wwr_rss
from jobhunter.scrapers.orchestrator import deduplicate_discovered_jobs


def test_direct_ats_parsers_and_slug_extraction() -> None:
    html = """
    <a href="https://boards.greenhouse.io/stripe/jobs/123">Stripe</a>
    <a href="https://jobs.lever.co/netlify/abc">Netlify</a>
    <a href="https://jobs.ashbyhq.com/linear/xyz">Linear</a>
    <a href="https://apply.workable.com/acme-ro/j/999/">Acme</a>
    """
    slugs = extract_ats_slugs_from_html(html)
    assert "stripe" in slugs["greenhouse"]
    assert "netlify" in slugs["lever"]
    assert "linear" in slugs["ashby"]
    assert "acme-ro" in slugs["workable"]

    gh = parse_greenhouse_payload(
        "stripe",
        {
            "jobs": [
                {
                    "id": 101,
                    "title": "Java Backend Developer",
                    "absolute_url": "https://boards.greenhouse.io/stripe/jobs/101",
                    "location": {"name": "Remote - Europe"},
                    "content": "<p>Build Java microservices.</p>",
                }
            ]
        },
    )
    assert len(gh) == 1 and gh[0].source == "greenhouse" and gh[0].priority == 100

    lv = parse_lever_payload(
        "netlify",
        [
            {
                "id": "abc",
                "text": "Backend Engineer",
                "hostedUrl": "https://jobs.lever.co/netlify/abc",
                "applyUrl": "https://jobs.lever.co/netlify/abc/apply",
                "categories": {"location": "Remote"},
                "descriptionPlain": "Python & Go APIs",
            }
        ],
    )
    assert len(lv) == 1 and lv[0].apply_url.endswith("/apply")

    ash = parse_ashby_payload(
        "linear",
        {
            "jobs": [
                {
                    "id": "x1",
                    "title": "AI Automation Engineer",
                    "jobUrl": "https://jobs.ashbyhq.com/linear/x1",
                    "isRemote": True,
                    "descriptionPlain": "Automate workflows with Python.",
                }
            ]
        },
    )
    assert len(ash) == 1 and "Remote" in ash[0].location

    wk = parse_workable_payload(
        "acme-ro",
        {
            "results": [
                {
                    "shortcode": "AB12",
                    "title": "Java Developer",
                    "location": {"city": "Bucharest", "country": "Romania"},
                    "remote": True,
                }
            ]
        },
    )
    assert len(wk) == 1 and "Bucharest" in wk[0].location


def test_cee_and_global_board_parsers() -> None:
    dj = parse_devjob_payload(
        [
            {
                "id": "42",
                "name": "Java Backend Developer",
                "company": "Bitdefender",
                "jobUrl": "bitdefender-java-42",
                "city": "Bucharest",
                "workplace": "remote",
                "expLevel": "Mid",
                "technologies": ["Java", "Spring Boot"],
            }
        ]
    )
    assert len(dj) == 1 and dj[0].stated_seniority == "Mid" and "Java" in dj[0].job_description

    nfj = parse_nofluffjobs_payload(
        {
            "postings": [
                {
                    "id": "nf1",
                    "title": "Python Automation Engineer",
                    "name": "CloudCorp",
                    "url": "python-automation-nf1",
                    "location": {"fullyRemote": True, "places": [{"city": "Remote"}]},
                    "seniority": ["Junior", "Mid"],
                    "tiles": {"values": [{"value": "Python"}, {"value": "FastAPI"}]},
                }
            ]
        }
    )
    assert len(nfj) == 1 and "Junior" in nfj[0].stated_seniority

    jji = parse_justjoinit_payload(
        [
            {
                "slug": "acme-java-dev",
                "title": "Java Developer",
                "companyName": "Acme EU",
                "city": "Warsaw",
                "workplaceType": "remote",
                "experienceLevel": "mid",
                "requiredSkills": [{"name": "Java"}, {"name": "PostgreSQL"}],
            }
        ]
    )
    assert len(jji) == 1 and jji[0].source == "justjoinit"

    ej_html = """
    <article>
      <a href="/user/locuri-de-munca/java-backend-developer/1234567">Java Backend Developer</a>
      <span class="company-name">Endava Romania</span>
    </article>
    """
    ej = parse_ro_board_html("ejobs", "https://www.ejobs.ro", ej_html)
    assert len(ej) == 1 and ej[0].source_job_id == "1234567" and ej[0].company == "Endava Romania"

    rok = parse_remoteok_payload(
        [
            {"legal": "header"},
            {
                "id": "999",
                "company": "RemoteCo",
                "position": "Backend Python Developer",
                "url": "https://remoteok.com/remote-jobs/999",
                "apply_url": "https://boards.greenhouse.io/remoteco/jobs/1",
                "tags": ["python", "fastapi"],
                "description": "<p>Build APIs</p>",
            },
        ]
    )
    assert len(rok) == 1 and "greenhouse.io" in rok[0].apply_url

    wwr = parse_wwr_rss(
        """<rss><channel><item>
        <title>Stripe: Backend Java Engineer</title>
        <link>https://weworkremotely.com/remote-jobs/stripe-java</link>
        <description>&lt;p&gt;Remote EU&lt;/p&gt;</description>
        <region>Europe</region>
        </item></channel></rss>"""
    )
    assert len(wwr) == 1 and wwr[0].company == "Stripe" and wwr[0].role_title == "Backend Java Engineer"


def test_cross_source_deduplication_prefers_direct_ats() -> None:
    indeed_job = DiscoveredJob(
        source="indeed",
        source_job_id="ind1",
        company="Stripe Inc.",
        role_title="Java Backend Developer",
        location="Remote",
        job_url="https://ro.indeed.com/viewjob?jk=ind1",
    )
    linkedin_job = DiscoveredJob(
        source="linkedin",
        source_job_id="399999",
        company="Stripe",
        role_title="Java Backend Developer",
        location="European Union",
        job_url="https://www.linkedin.com/jobs/view/399999/",
    )
    greenhouse_job = DiscoveredJob(
        source="greenhouse",
        source_job_id="stripe_55",
        company="Stripe SRL",
        role_title="Java Backend Developer",
        location="Remote - EU",
        job_url="https://boards.greenhouse.io/stripe/jobs/55",
    )

    assert indeed_job.dedup_fingerprint == linkedin_job.dedup_fingerprint == greenhouse_job.dedup_fingerprint
    deduped = deduplicate_discovered_jobs([indeed_job, linkedin_job, greenhouse_job])
    assert len(deduped) == 1
    assert deduped[0].source == "greenhouse"


def test_sqlite_auto_migration_on_legacy_v01_db(tmp_path: Path) -> None:
    db_file = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute(
        """
        CREATE TABLE applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            application_id VARCHAR(128) UNIQUE,
            linkedin_job_id VARCHAR(64) UNIQUE,
            company VARCHAR(256),
            role_title VARCHAR(256),
            location VARCHAR(256),
            platform VARCHAR(128),
            job_url TEXT,
            external_url TEXT,
            job_description TEXT,
            fit_score INTEGER,
            fit_reasoning TEXT,
            status VARCHAR(64),
            applied_at DATETIME,
            tailored_cv_local_path TEXT,
            tailored_cv_drive_url TEXT,
            last_email_at DATETIME,
            last_email_summary TEXT,
            gmail_thread_url TEXT,
            notes TEXT,
            sheet_row_index INTEGER,
            created_at DATETIME,
            updated_at DATETIME
        )
        """
    )
    conn.execute(
        """
        INSERT INTO applications (
            application_id, linkedin_job_id, company, role_title, location, platform,
            job_url, external_url, job_description, fit_score, fit_reasoning, status,
            tailored_cv_local_path, tailored_cv_drive_url, last_email_summary, gmail_thread_url, notes
        ) VALUES (
            'li-12345', '12345', 'Acme', 'Backend Dev', 'Bucharest', 'LinkedIn Easy Apply',
            'https://linkedin.com/jobs/view/12345', '', '', 85, 'Good fit', 'APPLIED',
            '', '', '', '', ''
        )
        """
    )
    conn.commit()
    conn.close()

    repo = Repository(f"sqlite:///{db_file.as_posix()}")
    migrated = repo.get_application_by_app_id("li-12345")
    assert migrated is not None
    assert migrated.source == "linkedin"
    assert migrated.source_job_id == "12345"

    # Insert a non-LinkedIn job and verify duplicate lookup by cross-site fingerprint
    gh_app = repo.upsert_application(
        source="greenhouse",
        source_job_id="stripe_77",
        company="Stripe",
        role_title="Java Engineer",
        job_url="https://boards.greenhouse.io/stripe/jobs/77",
        required_yoe_min=2.0,
        required_yoe_max=4.0,
        status=ApplicationStatus.APPLIED,
    )
    assert gh_app.application_id == "gh-stripe_77"
    fp = compute_dedup_fingerprint("Stripe Inc.", "Java Engineer")
    found = repo.find_duplicate_application(
        source="indeed", source_job_id="ind_999", dedup_fingerprint=fp
    )
    assert found is not None and found.application_id == "gh-stripe_77"
