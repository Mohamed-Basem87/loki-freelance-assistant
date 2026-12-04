"""Independent direct scraper for Kafiil projects.

Kafiil's public listing is newest-first at
``https://kafiil.com/projects?page=N``. Only Kafiil-specific URLs and
parsers live here; discovery cursors, request budgets, retries and atomic
snapshot writes are shared from :mod:`scraper.direct_common`.

Identity is the numeric project id (``/project/<id>``); details are
fetched through the listing href because the slug is mutable.
"""
try:
    from .common import get_attr, scraper_data_file, strip_html_tags
    from .direct_common import (
        DirectScraper,
        absolute,
        extract_project_id,
        node_text,
    )
except ImportError:  # direct execution: python scraper/kafiil_scraper.py
    from common import get_attr, scraper_data_file, strip_html_tags
    from direct_common import (
        DirectScraper,
        absolute,
        extract_project_id,
        node_text,
    )


PLATFORM = "Kafiil"
SOURCE_ID = "kafiil"
BASE_URL = "https://kafiil.com"
LISTING_URL = f"{BASE_URL}/projects"
OUTPUT_FILE = scraper_data_file("kafiil_jobs.json")
STATE_FILE = scraper_data_file("kafiil_seen_jobs_state.json")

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


def _title_from_anchor(anchor):
    """Kafiil renders the status tag inside the title anchor."""
    if anchor is None:
        return ""
    title = node_text(anchor)
    for tag in anchor.css("span.tag"):
        tag_text = node_text(tag)
        if tag_text and title.startswith(tag_text):
            title = title[len(tag_text) :].strip()
    return title


def _text_containing(nodes, needle):
    for node in nodes:
        text = node_text(node)
        if needle in text:
            return text
    return ""


def parse_listing(response):
    cards = []
    for card in response.css(".project-box"):
        anchor = _first(card.css("a.name")) or _first(
            card.css("a[href*='/project/']")
        )
        href = get_attr(anchor, "href") if anchor is not None else None
        if not href:
            continue
        project_id = extract_project_id(href, base=BASE_URL)
        if not project_id:
            continue
        title = _title_from_anchor(anchor)
        if not title:
            continue

        company_node = _first(card.css("a.text.user")) or _first(
            card.css(".down a.user")
        )
        price_node = _first(card.css("p.price"))
        preview_node = _first(card.css("p.info-content"))

        cards.append(
            {
                "id": project_id,
                "title": title,
                "company": node_text(company_node),
                "url": f"{BASE_URL}/project/{project_id}",
                "detail_url": absolute(BASE_URL, href),
                "preview": node_text(preview_node),
                "price": node_text(price_node),
                "posted": _text_containing(card.css(".down span.text"), "منذ"),
            }
        )
    return cards


def parse_detail(card, response):
    description = ""
    for block in response.css("div.block"):
        heading_node = _first(block.css(".block-head .title")) or _first(
            block.css(".block-head")
        )
        heading = node_text(heading_node)
        if "تفاصيل المشروع" not in heading:
            continue
        body_node = _first(block.css("div.has-padding")) or _first(
            block.css("div.has-padding p")
        )
        if body_node is not None:
            description = strip_html_tags(node_text(body_node))
        break
    return {
        "title": card.get("title") or "",
        "company": card.get("company") or "",
        "description": description,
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
