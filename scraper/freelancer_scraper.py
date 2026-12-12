"""Independent direct scraper for Freelancer projects (official public API).

Freelancer exposes a documented public JSON API for active projects:

``https://www.freelancer.com/api/projects/0.1/projects/active/``

with ``limit``/``offset`` paging, ``sort=time_updated`` and
``full_description=true``. The listing response already carries the full
project description, so this platform makes no per-project detail
requests; all other mechanics (cursor, budgets, retries, atomic writes)
come from :mod:`scraper.direct_common`.

Identity is Freelancer's numeric project id; the public record URL is
built from ``seo_url`` exactly as the API returns it.
"""
import os

try:
    from .common import (
        MAX_JOB_AGE_DAYS,
        clean_text,
        scraper_data_file,
        strip_html_tags,
    )
    from .direct_common import DirectScraper
except ImportError:  # direct execution: python scraper/freelancer_scraper.py
    from common import (
        MAX_JOB_AGE_DAYS,
        clean_text,
        scraper_data_file,
        strip_html_tags,
    )
    from direct_common import DirectScraper


def _env_float(name, default):
    try:
        return float(os.getenv(name) or default)
    except (TypeError, ValueError):
        return float(default)


PLATFORM = "Freelancer"
SOURCE_ID = "freelancer"
BASE_URL = "https://www.freelancer.com"
API_URL = f"{BASE_URL}/api/projects/0.1/projects/active/"
OUTPUT_FILE = scraper_data_file("freelancer_jobs.json")
STATE_FILE = scraper_data_file("freelancer_seen_jobs_state.json")

# Discovery is deliberately capacity-limited: one request per poll, and only
# the single newest card is emitted, so the launcher's 360s interval turns that
# into ~240 discovered jobs/day. The page carries a small candidate pool
# instead of one card because ``sort=time_updated`` surfaces bid-bumped old
# projects: ranking the pool by each project's own ``submitdate`` lets us pick
# the genuinely newest one, and the 10-minute ceiling drops the rest.
PER_PAGE = 10
MAX_FORWARD_PAGES = 1
MAX_CATCHUP_PAGES = 0
CATCHUP_INTERVAL_SECONDS = 600.0
# Hard recency ceiling for the emitted project. Anything older, or with an
# unparseable ``submitdate``, is dropped at discovery and marked seen, so a
# bid-bumped project can never be notified hours later or retried.
MAX_AGE_MINUTES = _env_float("FREELANCER_MAX_AGE_MINUTES", 10.0)
DROP_UNKNOWN_POSTED = True
EMIT_PER_CYCLE = 1
# Descriptions are inline, so a detail "fetch" costs no HTTP request.
MAX_DETAILS_PER_CYCLE = 100
DETAIL_CONCURRENCY = 1
REQUEST_BUDGET_PER_CYCLE = 10
SNAPSHOT_MAX_RECORDS = 1000
MAX_PENDING = 1000

REQUEST_HEADERS = {
    "Accept": "application/json",
    "Accept-Language": "en;q=0.9",
}


def build_listing_url(page):
    offset = (max(1, int(page)) - 1) * PER_PAGE
    return (
        f"{API_URL}?limit={PER_PAGE}&offset={offset}"
        "&full_description=true&sort=time_updated"
    )


def _project_url(seo_url):
    value = clean_text(seo_url)
    if not value:
        return ""
    if value.startswith("http://") or value.startswith("https://"):
        return value
    return f"{BASE_URL}/projects/{value.lstrip('/')}"


def parse_listing(response):
    data = response.json()
    result = data.get("result") if isinstance(data, dict) else None
    projects = (result or {}).get("projects") if isinstance(result, dict) else None
    cards = []
    for project in projects or ():
        if not isinstance(project, dict):
            continue
        project_id = project.get("id")
        project_id = str(project_id or "").strip()
        if not project_id:
            continue
        url = _project_url(project.get("seo_url"))
        if not url:
            continue
        title = clean_text(project.get("title") or "")
        description = strip_html_tags(
            project.get("description")
            or project.get("preview_description")
            or ""
        )
        cards.append(
            {
                "id": project_id,
                "title": title,
                "company": "",
                "url": url,
                "detail_url": url,
                "preview": clean_text(project.get("preview_description") or ""),
                "description": description,
                "posted": project.get("submitdate"),
                "bid_count": (project.get("bid_stats") or {}).get("bid_count"),
                "budget": project.get("budget") or {},
            }
        )
    return cards


def parse_detail(card, response):
    return {
        "title": card.get("title") or "",
        "company": card.get("company") or "",
        "description": card.get("description") or "",
    }


def build_scraper():
    return DirectScraper(
        platform=PLATFORM,
        source_id=SOURCE_ID,
        output_file=OUTPUT_FILE,
        state_file=STATE_FILE,
        listing_url=build_listing_url,
        parse_listing=parse_listing,
        parse_detail=parse_detail,
        inline_details=True,
        max_forward_pages=MAX_FORWARD_PAGES,
        max_catchup_pages=MAX_CATCHUP_PAGES,
        catchup_interval_seconds=CATCHUP_INTERVAL_SECONDS,
        max_job_age_days=MAX_JOB_AGE_DAYS,
        max_age_minutes=MAX_AGE_MINUTES,
        drop_unknown_posted=DROP_UNKNOWN_POSTED,
        emit_per_cycle=EMIT_PER_CYCLE,
        max_details_per_cycle=MAX_DETAILS_PER_CYCLE,
        detail_concurrency=DETAIL_CONCURRENCY,
        request_budget_per_cycle=REQUEST_BUDGET_PER_CYCLE,
        snapshot_max_records=SNAPSHOT_MAX_RECORDS,
        max_pending=MAX_PENDING,
        request_headers=REQUEST_HEADERS,
    )


async def run(**kwargs):
    return await build_scraper().run(**kwargs)


if __name__ == "__main__":
    import asyncio

    asyncio.run(run())
