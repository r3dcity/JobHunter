"""LinkedIn job search URL builder, SDUI + Classic listing scraper, and static pre-filter."""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from playwright.async_api import Page

from jobhunter.apply.rate_limiter import RateLimiter
from jobhunter.config import SearchFilters, SearchProfile

logger = logging.getLogger(__name__)

JOB_ID_RE = re.compile(r"/jobs/view/(\d+)")

ANY_LIST_READY_SELECTOR = (
    "[role='button'][componentkey*='job-card'], "
    "[data-component-type='LazyColumn'], "
    "li[data-occludable-job-id], "
    "div[data-job-id], "
    "div.job-card-container, "
    "li.jobs-search-results__list-item"
)

COLLECT_VISIBLE_CARDS_JS = """
() => {
  const clean = (v) => String(v || '').replace(/\\s+/g, ' ').trim();
  const APPLIED_RE = /^(applied|candidatur[aă]\\s+trimis[aă]|a[tț]i\\s+aplicat)\\b/i;
  const META_NOISE_RE = /^(promoted|promovat|applied|viewed|vizualizat|easy apply|aplicare simpl[aă]|on-site|hybrid|remote|la fa[tț]a locului|hibrid|la distan[tț][aă])\\b/i;

  const results = [];
  const seenKeys = new Set();

  // 1. New LinkedIn SDUI (/jobs/search-results/) cards
  const sduiCards = Array.from(
    document.querySelectorAll(
      '[role="button"][componentkey^="job-card-component-ref-"], [componentkey*="job-card-component-ref-"]'
    )
  );

  // Fallback for SDUI LazyColumn cards without job-card-component-ref prefix
  if (sduiCards.length === 0) {
    const lazyCols = document.querySelectorAll('[data-component-type="LazyColumn"]');
    for (const col of lazyCols) {
      for (const btn of col.querySelectorAll('[role="button"]')) {
        const rect = btn.getBoundingClientRect();
        if (rect.height >= 48 && rect.width >= 180) {
          sduiCards.push(btn);
        }
      }
    }
  }

  sduiCards.forEach((card, idx) => {
    const compKey = card.getAttribute('componentkey') || '';
    const idMatch = compKey.match(/(\\d{7,12})/);
    let jobId = idMatch ? idMatch[1] : '';
    if (!jobId) {
      const link = card.querySelector('a[href*="/jobs/view/"]');
      const hrefMatch = (link?.getAttribute('href') || '').match(/\\/jobs\\/view\\/(\\d+)/);
      if (hrefMatch) jobId = hrefMatch[1];
    }

    const paragraphs = Array.from(card.querySelectorAll('p'))
      .map((p) => {
        const hiddenSpan = p.querySelector('span[aria-hidden="true"]');
        return clean((hiddenSpan || p).innerText || p.textContent);
      })
      .filter(Boolean);

    const rawTitle = (paragraphs[0] || '')
      .replace(/\\s*\\((verified job|job verificat)\\)\\s*$/i, '')
      .trim();
    let company = paragraphs[1] || '';
    let location = (paragraphs[2] || '').split(/\\s*·\\s*/)[0].trim();

    if (META_NOISE_RE.test(company) && paragraphs.length > 2) {
      company = paragraphs[2] || '';
      location = (paragraphs[3] || '').split(/\\s*·\\s*/)[0].trim();
    }

    let alreadyApplied = false;
    for (const el of card.querySelectorAll('p, span, div, time')) {
      const t = clean(el.textContent);
      if (t && t.length <= 60 && APPLIED_RE.test(t)) {
        alreadyApplied = true;
        break;
      }
    }

    const domToken = jobId || `sdui_idx_${idx}_${rawTitle.slice(0, 24)}`;
    if (seenKeys.has(domToken)) return;
    seenKeys.add(domToken);

    card.setAttribute('data-jh-card-token', domToken);
    results.push({
      token: domToken,
      job_id: jobId,
      title: rawTitle,
      company,
      location,
      already_applied: alreadyApplied,
      ui: 'sdui',
    });
  });

  if (results.length > 0) return results;

  // 2. Classic LinkedIn (/jobs/search/) cards
  const classicCards = Array.from(
    document.querySelectorAll(
      'li[data-occludable-job-id], div[data-job-id], div.job-card-container, li.jobs-search-results__list-item'
    )
  );
  classicCards.forEach((card, idx) => {
    let jobId =
      card.getAttribute('data-occludable-job-id') ||
      card.getAttribute('data-job-id') ||
      card.querySelector('[data-job-id]')?.getAttribute('data-job-id') ||
      '';
    const link = card.querySelector('a[href*="/jobs/view/"]');
    if (!jobId && link) {
      const m = (link.getAttribute('href') || '').match(/\\/jobs\\/view\\/(\\d+)/);
      if (m) jobId = m[1];
    }
    if (!jobId || seenKeys.has(jobId)) return;
    seenKeys.add(jobId);

    const titleNode =
      card.querySelector('.job-card-container__link span[aria-hidden="true"]') ||
      card.querySelector('.artdeco-entity-lockup__title span[aria-hidden="true"]') ||
      link ||
      card.querySelector('.artdeco-entity-lockup__title');
    const companyNode =
      card.querySelector('.artdeco-entity-lockup__subtitle') ||
      card.querySelector('.job-card-container__primary-description') ||
      card.querySelector('[class*="subtitle"]');
    const locNode =
      card.querySelector('.artdeco-entity-lockup__caption') ||
      card.querySelector('.job-card-container__metadata-item');

    const clickTarget = link || card;
    clickTarget.setAttribute('data-jh-card-token', jobId);

    let alreadyApplied = false;
    const footerText = clean(card.querySelector('[class*="footer"]')?.textContent);
    if (APPLIED_RE.test(footerText)) alreadyApplied = true;

    results.push({
      token: jobId,
      job_id: jobId,
      title: clean(titleNode?.textContent),
      company: clean(companyNode?.textContent),
      location: clean(locNode?.textContent).split(/\\s*·\\s*/)[0].trim(),
      already_applied: alreadyApplied,
      ui: 'classic',
    });
  });

  return results;
}
"""

SCROLL_LIST_STEP_JS = """
(stepPx) => {
  const findScrollable = () => {
    const lazyCols = document.querySelectorAll('[data-component-type="LazyColumn"]');
    for (const col of lazyCols) {
      let cur = col;
      for (let i = 0; i < 7 && cur; i++) {
        const cs = window.getComputedStyle(cur);
        if ((cs.overflowY === 'auto' || cs.overflowY === 'scroll') && cur.scrollHeight > cur.clientHeight + 10) {
          return cur;
        }
        cur = cur.parentElement;
      }
    }
    const legacy = document.querySelector('.scaffold-layout__list > div, .jobs-search-results-list');
    if (legacy && legacy.scrollHeight > legacy.clientHeight + 10) return legacy;
    return null;
  };

  const container = findScrollable();
  if (!container) {
    window.scrollBy(0, stepPx);
    return { found: false, atBottom: (window.innerHeight + window.scrollY) >= document.body.scrollHeight - 20 };
  }
  const prev = container.scrollTop;
  container.scrollTop = Math.min(container.scrollTop + stepPx, container.scrollHeight);
  const atBottom = container.scrollTop + container.clientHeight >= container.scrollHeight - 15 || container.scrollTop === prev;
  return { found: true, atBottom };
}
"""

RESET_LIST_SCROLL_JS = """
() => {
  const lazyCols = document.querySelectorAll('[data-component-type="LazyColumn"]');
  for (const col of lazyCols) {
    let cur = col;
    for (let i = 0; i < 7 && cur; i++) {
      const cs = window.getComputedStyle(cur);
      if ((cs.overflowY === 'auto' || cs.overflowY === 'scroll') && cur.scrollHeight > cur.clientHeight + 10) {
        cur.scrollTop = 0;
        return;
      }
      cur = cur.parentElement;
    }
  }
  const legacy = document.querySelector('.scaffold-layout__list > div, .jobs-search-results-list');
  if (legacy) legacy.scrollTop = 0;
}
"""

EXPAND_DESCRIPTION_JS = """
() => {
  const expandCandidates = document.querySelectorAll(
    '[data-testid="expandable-text-box"] button, ' +
    'button.jobs-description__footer-button, ' +
    'button[aria-label*="more" i], ' +
    'button[aria-label*="mai mult" i]'
  );
  for (const btn of expandCandidates) {
    const txt = (btn.textContent || '').trim().toLowerCase();
    if (
      txt.includes('more') ||
      txt.includes('mai mult') ||
      btn.closest('[data-testid="expandable-text-box"]')
    ) {
      try { btn.click(); } catch {}
    }
  }
}
"""

EXTRACT_DETAIL_PANE_JS = """
() => {
  const clean = (v) => String(v || '').replace(/\\s+/g, ' ').trim();
  const url = new URL(window.location.href);
  let jobId = url.searchParams.get('currentJobId') || '';
  const pathMatch = url.pathname.match(/\\/jobs\\/view\\/(\\d+)/);
  if (!jobId && pathMatch) jobId = pathMatch[1];

  // Locate SDUI detail title link matching currentJobId (or first detail link)
  const detailLinks = Array.from(document.querySelectorAll('main a[href*="/jobs/view/"]'));
  let detailLink = detailLinks.find((a) => {
    const m = (a.getAttribute('href') || '').match(/\\/jobs\\/view\\/(\\d+)/);
    return jobId && m && m[1] === jobId;
  }) || detailLinks[0] || null;

  if (!jobId && detailLink) {
    const m = (detailLink.getAttribute('href') || '').match(/\\/jobs\\/view\\/(\\d+)/);
    if (m) jobId = m[1];
  }

  // 1. Title
  let title = '';
  const classicTitle = document.querySelector(
    'h1.job-details-jobs-unified-top-card__job-title, ' +
    '.job-details-jobs-unified-top-card__job-title h1, ' +
    '.jobs-unified-top-card__job-title, ' +
    'h1.t-24'
  );
  if (classicTitle) title = clean(classicTitle.innerText || classicTitle.textContent);
  if (!title && detailLink) title = clean(detailLink.innerText || detailLink.textContent);
  if (!title) {
    const mainH1 = document.querySelector('main h1');
    if (mainH1) title = clean(mainH1.innerText || mainH1.textContent);
  }
  title = title.replace(/\\s*\\((verified job|job verificat)\\)\\s*$/i, '').trim();

  // Locate SDUI detail header block (ancestor around detailLink with >= 3 <p> children)
  let sduiHeader = null;
  let cur = detailLink;
  for (let d = 0; cur && d < 8; d++) {
    const ps = Array.from(cur.querySelectorAll('p')).filter((p) => clean(p.innerText));
    if (ps.length >= 3) {
      sduiHeader = cur;
      break;
    }
    cur = cur.parentElement;
  }
  const headerPs = sduiHeader
    ? Array.from(sduiHeader.querySelectorAll('p')).map((p) => clean(p.innerText)).filter(Boolean)
    : [];

  // 2. Company
  let company = '';
  const classicCompany = document.querySelector(
    'div.job-details-jobs-unified-top-card__company-name a, ' +
    'div.job-details-jobs-unified-top-card__company-name, ' +
    'a.job-details-jobs-unified-top-card__company-name, ' +
    '.jobs-unified-top-card__company-name'
  );
  if (classicCompany) company = clean(classicCompany.innerText || classicCompany.textContent);
  if (!company) {
    const compLinks = Array.from(document.querySelectorAll('main a[href*="/company/"], main a[href*="/school/"]'));
    for (const a of compLinks) {
      const t = clean(a.innerText || a.textContent);
      if (t && t.length >= 2 && t.length <= 100) {
        company = t;
        break;
      }
    }
  }
  if (!company && headerPs.length >= 2) {
    company = headerPs[0] === title ? headerPs[1] : headerPs[0];
  }
  if (!company) {
    const logoImg = document.querySelector('main img[alt*="logo" i]');
    const alt = logoImg?.getAttribute('alt') || '';
    const m = alt.match(/logo\\s+for,?\\s*(.+?)\\.?$/i);
    if (m) company = clean(m[1]);
  }

  // 3. Location
  let location = '';
  const classicLoc = document.querySelector(
    'div.job-details-jobs-unified-top-card__primary-description-container, ' +
    '.job-details-jobs-unified-top-card__tertiary-description-container'
  );
  if (classicLoc) location = clean(classicLoc.innerText).split('·')[0].trim();
  if (!location && headerPs.length >= 3) {
    location = headerPs[2].split('·')[0].trim();
  }

  // 4. Job Description
  let description = '';
  const classicDesc = document.querySelector(
    '#job-details, div.jobs-description__content, article.jobs-description__container, [class*="jobs-box__html-content"]'
  );
  if (classicDesc) description = (classicDesc.innerText || classicDesc.textContent || '').trim();

  if (!description || description.length < 80) {
    const expandable = Array.from(document.querySelectorAll('[data-testid="expandable-text-box"]'))
      .map((el) => (el.innerText || el.textContent || '').trim())
      .sort((a, b) => b.length - a.length)[0];
    if (expandable && expandable.length >= 80) description = expandable;
  }

  if (!description || description.length < 80) {
    const ABOUT_RE = /^(about the job|despre job|despre locul de munc[aă]|job description|descrierea postului)$/i;
    const headings = Array.from(document.querySelectorAll('main h2, main h3'));
    const aboutH = headings.find((h) => ABOUT_RE.test(clean(h.innerText)));
    if (aboutH) {
      const sec = aboutH.closest('section, div')?.parentElement || aboutH.parentElement;
      if (sec) {
        const txt = (sec.innerText || sec.textContent || '').trim();
        if (txt.length > description.length) description = txt;
      }
    }
  }

  if (!description || description.length < 80) {
    const candidates = Array.from(document.querySelectorAll('main p, main div'))
      .filter((el) => el.children.length <= 15)
      .map((el) => (el.innerText || '').trim())
      .filter((t) => t.length >= 160)
      .sort((a, b) => b.length - a.length);
    if (candidates.length > 0) description = candidates[0];
  }

  // 5. Easy Apply vs External Apply detection (English + Romanian + SDUI)
  const EASY_RE = /(easy apply|aplicare simpl[aă]|candidatur[aă] simpl[aă]|linkedin apply)/i;
  let isEasyApply = Boolean(document.querySelector('a[href*="openSDUIApplyFlow=true"]'));
  if (!isEasyApply) {
    const actionEls = document.querySelectorAll('main button, main a');
    for (const el of actionEls) {
      if (el.getAttribute('role') === 'radio') continue;
      if ((el.className || '').includes('artdeco-pill')) continue;
      const label = `${el.getAttribute('aria-label') || ''} ${el.textContent || ''}`;
      if (EASY_RE.test(label)) {
        isEasyApply = true;
        break;
      }
    }
  }

  return { job_id: jobId, title, company, location, description, is_easy_apply: isEasyApply };
}
"""


@dataclass
class ScrapedJob:
    linkedin_job_id: str
    company: str
    role_title: str
    location: str
    job_url: str
    job_description: str
    is_easy_apply: bool


def build_linkedin_search_url(profile: SearchProfile, start: int = 0) -> str:
    params: dict[str, str] = {
        "keywords": profile.keywords,
        "sortBy": "DD",  # Most recent first
    }
    if start > 0:
        params["start"] = str(start)
    if profile.location:
        params["location"] = profile.location
    if profile.remote_only:
        params["f_WT"] = "2"
    if profile.easy_apply_only:
        params["f_AL"] = "true"
    if profile.posted_within_seconds > 0:
        params["f_TPR"] = f"r{profile.posted_within_seconds}"
    return f"https://www.linkedin.com/jobs/search/?{urlencode(params)}"


def passes_static_filters(job: ScrapedJob, filters: SearchFilters) -> tuple[bool, str]:
    """Quick zero-cost exclusion check before spending Gemini tokens."""
    company_l = job.company.lower()
    title_l = job.role_title.lower()
    desc_l = job.job_description.lower()

    for blocked in filters.company_blacklist:
        if blocked.lower() in company_l:
            return False, f"Company blacklisted: {blocked}"
    for kw in filters.title_exclude_keywords:
        if kw.lower() in title_l:
            return False, f"Title excluded keyword: {kw}"
    for kw in filters.description_exclude_keywords:
        if kw.lower() in desc_l:
            return False, f"Description excluded keyword: {kw}"
    return True, ""


async def _wait_for_detail_update(page: Page, expected_job_id: str) -> None:
    for _ in range(16):
        if expected_job_id and f"currentJobId={expected_job_id}" in page.url:
            await asyncio.sleep(0.5)
            return
        if expected_job_id:
            has_link = await page.locator(f"main a[href*='/jobs/view/{expected_job_id}']").count()
            if has_link > 0:
                await asyncio.sleep(0.4)
                return
        await asyncio.sleep(0.35)


async def _fetch_standalone_job_detail(page: Page, job_id: str) -> dict[str, Any]:
    """Fallback: open /jobs/view/<id>/ in a temporary tab if the split-pane JD didn't load."""
    detail_tab = await page.context.new_page()
    try:
        url = f"https://www.linkedin.com/jobs/view/{job_id}/"
        await detail_tab.goto(url, wait_until="domcontentloaded", timeout=25000)
        await asyncio.sleep(2.0)
        await detail_tab.evaluate(EXPAND_DESCRIPTION_JS)
        await asyncio.sleep(0.4)
        data: dict[str, Any] = await detail_tab.evaluate(EXTRACT_DETAIL_PANE_JS)
        return data
    except Exception as exc:
        logger.debug("Standalone detail fallback failed for %s: %s", job_id, exc)
        return {}
    finally:
        await detail_tab.close()


async def _click_next_results_page(page: Page, next_page_num: int) -> bool:
    """Advance to the next search results page inside LinkedIn's SPA (preserving filters)."""
    selectors = [
        "[data-testid='pagination-controls-next-button-visible']",
        "[data-testid^='pagination-controls-next-button']:not([data-testid$='hidden'])",
        f"[data-testid='pagination-indicator-{next_page_num}'] button",
        f"[data-testid='pagination-indicator-{next_page_num}']",
        ".jobs-search-pagination button[aria-label*='next' i]",
        ".jobs-search-pagination button[aria-label*='urm' i]",
        f"button[aria-label='Page {next_page_num}']",
        f"button[aria-label='Pagina {next_page_num}']",
    ]
    for sel in selectors:
        loc = page.locator(sel).first
        try:
            if await loc.count() > 0 and await loc.is_visible():
                await loc.scroll_into_view_if_needed()
                await loc.click()
                return True
        except Exception:
            continue
    return False


async def iter_profile_jobs(
    page: Page,
    profile: SearchProfile,
    rate_limiter: RateLimiter,
    screenshot_dir: Path | str | None = None,
    skip_job_ids: set[str] | None = None,
):
    """Yield ScrapedJob items one-by-one across SDUI (/jobs/search-results/) and Classic UI."""
    discovered_ids: set[str] = set()
    known_ids = skip_job_ids or set()

    url = build_linkedin_search_url(profile, start=0)
    logger.info("Opening LinkedIn search '%s' (%s)", profile.name, url)
    await page.goto(url, wait_until="domcontentloaded", timeout=30000)

    for page_idx in range(profile.max_pages):
        page_num = page_idx + 1
        try:
            await page.wait_for_selector(ANY_LIST_READY_SELECTOR, timeout=15000)
        except Exception:
            pass
        await rate_limiter.human_pause()

        if any(m in page.url.lower() for m in ("/checkpoint", "/login", "authwall")):
            rate_limiter.trip(f"LinkedIn redirected to auth/checkpoint: {page.url}")
            break

        await page.evaluate(RESET_LIST_SCROLL_JS)
        await asyncio.sleep(0.5)

        seen_tokens_on_page: set[str] = set()
        cards_seen_on_page = 0

        # Scroll incrementally through LazyColumn / list so virtualized cards stay mounted when clicked
        for scroll_step in range(10):
            visible_cards: list[dict[str, Any]] = await page.evaluate(COLLECT_VISIBLE_CARDS_JS)

            for card_info in visible_cards:
                token = card_info["token"]
                if token in seen_tokens_on_page:
                    continue
                seen_tokens_on_page.add(token)
                cards_seen_on_page += 1

                pre_job_id = card_info.get("job_id") or ""
                if card_info.get("already_applied"):
                    logger.info(
                        "Skipping %s (%s): LinkedIn badge shows already applied.",
                        card_info.get("company") or pre_job_id,
                        card_info.get("title") or "role",
                    )
                    continue

                if pre_job_id and (pre_job_id in discovered_ids or pre_job_id in known_ids):
                    logger.debug("Skipping already-known job ID %s", pre_job_id)
                    continue

                card_loc = page.locator(f"[data-jh-card-token='{token}']").first
                if await card_loc.count() == 0:
                    continue

                try:
                    await card_loc.scroll_into_view_if_needed(timeout=5000)
                    await card_loc.click(timeout=5000)
                    await _wait_for_detail_update(page, pre_job_id)
                    await page.evaluate(EXPAND_DESCRIPTION_JS)
                    await asyncio.sleep(0.4)

                    detail: dict[str, Any] = await page.evaluate(EXTRACT_DETAIL_PANE_JS)
                    job_id = pre_job_id or detail.get("job_id") or ""
                    if not job_id or job_id in discovered_ids or job_id in known_ids:
                        continue

                    title = detail.get("title") or card_info.get("title") or ""
                    company = detail.get("company") or card_info.get("company") or ""
                    location = detail.get("location") or card_info.get("location") or ""
                    description = detail.get("description") or ""
                    is_easy = bool(detail.get("is_easy_apply"))

                    if len(description) < 80 or not title or not company:
                        fallback = await _fetch_standalone_job_detail(page, job_id)
                        title = title or fallback.get("title") or ""
                        company = company or fallback.get("company") or ""
                        location = location or fallback.get("location") or ""
                        if len(fallback.get("description") or "") > len(description):
                            description = fallback["description"]
                        is_easy = is_easy or bool(fallback.get("is_easy_apply"))

                    if not title or not company:
                        logger.debug(
                            "Skipping job %s: missing title/company after fallback (title=%r, company=%r)",
                            job_id,
                            title,
                            company,
                        )
                        continue

                    discovered_ids.add(job_id)
                    job = ScrapedJob(
                        linkedin_job_id=job_id,
                        company=company,
                        role_title=title,
                        location=location,
                        job_url=f"https://www.linkedin.com/jobs/view/{job_id}/",
                        job_description=description,
                        is_easy_apply=is_easy,
                    )
                    logger.info(
                        "Discovered job %s: %s — %s (easy_apply=%s, jd_chars=%d)",
                        job_id,
                        company,
                        title,
                        is_easy,
                        len(description),
                    )
                    yield job
                    await asyncio.sleep(0.8)
                    if "/jobs/search" not in page.url:
                        logger.info(
                            "Search page navigated away (%s); restoring '%s' page %d...",
                            page.url,
                            profile.name,
                            page_num,
                        )
                        await page.goto(
                            build_linkedin_search_url(profile, start=page_idx * 25),
                            wait_until="domcontentloaded",
                            timeout=30000,
                        )
                        try:
                            await page.wait_for_selector(ANY_LIST_READY_SELECTOR, timeout=15000)
                        except Exception:
                            pass
                        break
                except Exception as exc:
                    logger.warning("Skipping card token=%s due to extraction error: %s", token, exc)
                    continue

            scroll_state: dict[str, Any] = await page.evaluate(SCROLL_LIST_STEP_JS, 520)
            await asyncio.sleep(0.6)
            if scroll_state.get("atBottom") and scroll_step >= 1:
                bottom_cards: list[dict[str, Any]] = await page.evaluate(COLLECT_VISIBLE_CARDS_JS)
                if all(c["token"] in seen_tokens_on_page for c in bottom_cards):
                    break

        logger.info(
            "Processed %d card(s) on '%s' page %d (unique new jobs yielded: %d)",
            cards_seen_on_page,
            profile.name,
            page_num,
            len(discovered_ids),
        )

        if cards_seen_on_page == 0:
            title_txt = await page.title()
            logger.warning(
                "0 job cards found on '%s' page %d (url=%s, title=%s).",
                profile.name,
                page_num,
                page.url,
                title_txt,
            )
            if screenshot_dir is not None:
                try:
                    safe_name = re.sub(r"[^A-Za-z0-9]+", "_", profile.name).strip("_")[:30]
                    shot_path = Path(screenshot_dir) / f"debug_zero_cards_{safe_name}_p{page_num}.png"
                    await page.screenshot(path=str(shot_path), full_page=False)
                    logger.warning("Saved debug screenshot to %s", shot_path)
                except Exception:
                    pass
            break

        if page_num < profile.max_pages:
            advanced = await _click_next_results_page(page, page_num + 1)
            if not advanced:
                logger.info("No further pagination button after page %d on '%s'.", page_num, profile.name)
                break
            logger.info("Advancing '%s' to page %d...", profile.name, page_num + 1)


async def scrape_profile_jobs(
    page: Page,
    profile: SearchProfile,
    rate_limiter: RateLimiter,
    screenshot_dir: Path | str | None = None,
    skip_job_ids: set[str] | None = None,
) -> list[ScrapedJob]:
    """Collect all scraped jobs for a search profile into a list."""
    return [
        job
        async for job in iter_profile_jobs(
            page,
            profile,
            rate_limiter,
            screenshot_dir=screenshot_dir,
            skip_job_ids=skip_job_ids,
        )
    ]
