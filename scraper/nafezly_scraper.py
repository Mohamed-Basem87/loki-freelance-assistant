"""Independent direct scraper for Nafezly projects.

Nafezly's public listing is newest-first at
``https://nafezly.com/projects?page=N``. The detail page embeds a
``JobPosting`` JSON-LD block whose string values contain literal newlines,
so parsing goes through the tolerant JSON-LD reader in
:mod:`scraper.direct_common`.

Identity is the numeric project id (``/project/<id>``); details are
fetched through the listing href because the slug is mutable.
"""
try:
    from .common import get_attr, scraper_data_file, strip_html_tags
    from .direct_common import (
        DirectScraper,
        absolute,
        extract_jsonld_jobposting_tolerant,
        extract_project_id,
        node_text,
    )
except ImportError:  # direct execution: python scraper/nafezly_scraper.py
    from common import get_attr, scraper_data_file, strip_html_tags
    from direct_common import (
        DirectScraper,
        absolute,
        extract_jsonld_jobposting_tolerant,
        extract_project_id,
        node_text,
    )


PLATFORM = "Nafezly"
SOURCE_ID = "nafezly"
BASE_URL = "https://nafezly.com"
LISTING_URL = f"{BASE_URL}/projects"
OUTPUT_FILE = scraper_data_file("nafezly_jobs.json")
STATE_FILE = scraper_data_file("nafezly_seen_jobs_state.json")

MAX_FORWARD_PAGES = 2
MAX_CATCHUP_PAGES = 1
CATCHUP_INTERVAL_SECONDS = 600.0
# Do not backfill projects older than this, even while the catch-up cursor
# is still walking the listing history (see common.is_job_stale).
MAX_JOB_AGE_DAYS = 7.0
MAX_DETAILS_PER_CYCLE = 10
DETAIL_CONCURRENCY = 1
DETAIL_PACING_SECONDS = 1.0
REQUEST_BUDGET_PER_CYCLE = 25
SNAPSHOT_MAX_RECORDS = 1000
MAX_PENDING = 1000

REQUEST_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ar,en;q=0.8",
}

BLOCKED_MARKERS = (
    "cf-browser-verification",
    "attention required! | cloudflare",
    "just a moment...",
)


def build_listing_url(page):
    return f"{LISTING_URL}?page={int(page)}"


def _first(nodes):
    return nodes[0] if nodes else None


def _first_with_text(nodes):
    for node in nodes:
        text = node_text(node)
        if text:
            return text
    return ""


def _text_containing(nodes, needle):
    for node in nodes:
        text = node_text(node)
        if needle in text:
            return text
    return ""


def parse_listing(response):
    cards = []
    for card in response.css(".project-box"):
        anchor = _first(card.css("a[href*='/project/']"))
        href = get_attr(anchor, "href") if anchor is not None else None
        if not href:
            continue
        project_id = extract_project_id(href, base=BASE_URL)
        if not project_id:
            continue
        title = node_text(anchor)
        if not title:
            continue

        company_name = _first_with_text(card.css("a.js-profile-app-gate"))
        company_image = _first(card.css("a.js-profile-app-gate img"))
        if not company_name and company_image is not None:
            company_name = get_attr(company_image, "alt") or ""

        preview_node = _first(card.css("h3"))

        cards.append(
            {
                "id": project_id,
                "title": title,
                "company": company_name,
                "url": f"{BASE_URL}/project/{project_id}",
                "detail_url": absolute(BASE_URL, href),
                "preview": node_text(preview_node),
                "posted": _text_containing(card.css("span"), "منذ"),
            }
        )
    return cards


def parse_detail(card, response):
    structured = extract_jsonld_jobposting_tolerant(response) or {}
    return {
        "title": structured.get("title") or card.get("title") or "",
        # The JSON-LD hiringOrganization is the marketplace itself, not the
        # client who posted the project, so keep the listing's company.
        "company": card.get("company") or "",
        "description": strip_html_tags(structured.get("description") or ""),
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
        max_forward_pages=MAX_FORWARD_PAGES,
        max_catchup_pages=MAX_CATCHUP_PAGES,
        catchup_interval_seconds=CATCHUP_INTERVAL_SECONDS,
        max_job_age_days=MAX_JOB_AGE_DAYS,
        max_details_per_cycle=MAX_DETAILS_PER_CYCLE,
        detail_concurrency=DETAIL_CONCURRENCY,
        detail_pacing=DETAIL_PACING_SECONDS,
        request_budget_per_cycle=REQUEST_BUDGET_PER_CYCLE,
        snapshot_max_records=SNAPSHOT_MAX_RECORDS,
        max_pending=MAX_PENDING,
        request_headers=REQUEST_HEADERS,
        blocked_markers=BLOCKED_MARKERS,
    )


async def run(**kwargs):
    return await build_scraper().run(**kwargs)


if __name__ == "__main__":
    import asyncio

    asyncio.run(run())
