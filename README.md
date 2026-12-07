# JobHunter

Automated LinkedIn & External ATS job application engine powered by **Gemini `gemini-3.5-flash-lite`**, **Playwright**, **Google Drive (`.docx` Master CV)**, **Google Sheets (single live tracker)**, and **Gmail (response tracking + real-time email alerts)**.

## Architecture Highlights

1. **Master `.docx` CV Sync & Tailoring:** Downloads your `.docx` Master CV from Google Drive (re-parsing only when its revision changes), tailors Summary, Skills, and Experience bullets in-place with `gemini-3.5-flash-lite` while preserving document styling, verifies zero hallucinated dates/sections, converts to PDF via LibreOffice headless, and uploads the submitted PDF to Drive.
2. **Single Live Google Sheet Tracker:** Appends new applications and updates statuses (`Applied`, `Applied (Confirmed)`, `Assessment`, `Interview`, `Action Required`, `Offer`, `Rejected`, `Action Needed - Manual Apply`) in place without creating backup files.
3. **LinkedIn Easy Apply + 3-Tier Adaptive External ATS Engine:**
   - **Easy Apply:** Handles multi-step LinkedIn modals.
   - **Tier 1 (Deterministic Adapters):** Fast zero-LLM prefill for Greenhouse, Lever, Ashby, Workable, and SmartRecruiters.
   - **Tier 2 (Gemini Adaptive DOM Agent):** Inspects unknown external application forms and maps fields using `config/candidate_kb.yaml` + your CV.
   - **Tier 3 (1-Click Manual Apply Packet Fallback):** When a portal presents a CAPTCHA or mandatory account/OTP wall (e.g. Workday), stops safely without attempting bypass, logs `Action Needed - Manual Apply` in Google Sheets, and emails you a ready-to-submit packet with the link, tailored PDF, and pre-drafted answers.
4. **Gmail Watcher & Loop-Safe Email Alerts:** Uses incremental `historyId` polling to classify recruiter/ATS replies, match them to the right row in Google Sheets, and email you immediately on interviews, assessments, offers, or follow-up questions.

## Quickstart

```bash
# 1. Install dependencies & Playwright browser
pip install -e ".[dev]"
playwright install chromium

# 2. Configure environment & candidate profile
cp .env.example .env
# Edit .env, config/search_profiles.yaml, and config/candidate_kb.yaml

# 3. Authorize Google Drive, Sheets, and Gmail
jobhunter auth-google

# 4. Log in to LinkedIn once in the persistent browser profile
jobhunter login-linkedin

# 5. Validate with DRY_RUN=true before enabling live submissions
jobhunter apply-once --dry-run

# 6. Poll Gmail once or run the continuous daemon
jobhunter poll-gmail
jobhunter run-daemon
```
