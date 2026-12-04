"""Independent direct scraper for Mostaql projects.

Mostaql's public project listing is newest-first at
``https://mostaql.com/projects?page=N``. This module owns only Mostaql's
URLs and parsers; the bounded discovery/cursor/retry/atomic-write engine
lives in :mod:`scraper.direct_common` and the normalized output schema is
shared through :mod:`scraper.common`.

Identity is the numeric project id (``/project/<id>``). The listing href
also contains a mutable slug, so details are fetched through the listing
href while records store the stable id-only URL.
"""
from datetime import datetime, timezone

try:
    from .common import (
        MAX_JOB_AGE_DAYS,
        get_attr,
        scraper_data_file,
        strip_html_tags,
    )
    from .direct_common import (
        DirectScraper,
        absolute,
        extract_jsonld_jobposting_tolerant,
        extract_project_id,
        node_text,
    )
except ImportError:  # direct execution: python scraper/mostaql_scraper.py
    from common import (
        MAX_JOB_AGE_DAYS,
        get_attr,
        scraper_data_file,
        strip_html_tags,
    )
    from direct_common import (
        DirectScraper,
        absolute,
        extract_jsonld_jobposting_tolerant,
        extract_project_id,
        node_text,
    )


PLATFORM = "Mostaql"
SOURCE_ID = "mostaql"
BASE_URL = "https://mostaql.com"
LISTING_URL = f"{BASE_URL}/projects"
OUTPUT_FILE = scraper_data_file("mostaql_jobs.json")
STATE_FILE = scraper_data_file("mostaql_seen_jobs_state.json")

# Conservative per-cycle bounds. Page 1 is always fetched; a burst can add
# at most one more listing page. Every 10 minutes one older page is
# revisited so a downtime gap is eventually walked back without a
# full-history crawl.
MAX_FORWARD_PAGES = 2
MAX_CATCHUP_PAGES = 1
CATCHUP_INTERVAL_SECONDS = 600.0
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

# Conservative markers for an interstitial/anti-bot page. We never try to
# solve or bypass one: the engine pauses this origin when one appears.
BLOCKED_MARKERS = (
    "cf-browser-verification",
    "attention required! | cloudflare",
    "just a moment...",
)


def build_listing_url(page):
    return f"{LISTING_URL}?page={int(page)}"


def _first(nodes):
    return nodes[0] if nodes else None


def parse_listing(response):
    cards = []
    for card in response.css(".project-row"):
        anchor = _first(card.css("h2 a")) or _first(
            card.css("a[href*='/project/']")
        )
        href = get_attr(anchor, "href") if anchor is not None else None
        if not href:
            continue
        project_id = extract_project_id(href, base=BASE_URL)
        if not project_id:
            continue
        title = node_text(anchor)
        if not title:
            continue

        company_node = _first(card.css("ul.project__meta bdi")) or _first(
            card.css("bdi")
        )
        time_node = _first(card.css("time[datetime]")) or _first(card.css("time"))
        preview_node = _first(card.css("p.project__brief"))

        cards.append(
            {
                "id": project_id,
                "title": title,
                "company": node_text(company_node),
                "url": f"{BASE_URL}/project/{project_id}",
                "detail_url": absolute(BASE_URL, href),
                "preview": node_text(preview_node),
                "posted": (
                    get_attr(time_node, "datetime") or node_text(time_node)
                    if time_node is not None
                    else ""
                ),
            }
        )
    return cards


def _parse_datetime(value):
    text = str(value or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def _original_posted(card, response):
    """Best conservative original-posting timestamp for a Mostaql project.

    ``تاريخ النشر`` on the listing (and in the detail meta row) is bumped
    when a client republishes a project, so it can make a months-old project
    look fresh. The first bid on the project cannot predate the project, so
    the earliest bid timestamp is the closest reliable lower bound: if even
    that is older than the cutoff, the project is confidently stale.
    Unknown dates fall back to the listing value and are kept.
    """
    candidates = []
    listing_moment = _parse_datetime(card.get("posted"))
    if listing_moment is not None:
        candidates.append(listing_moment)
    # Scope strictly to the bids block. A generic ``time`` selector could
    # pick up an unrelated old date and wrongly retire a fresh project, so a
    # missing/changed bids layout simply yields no correction.
    nodes = (
        response.css("ul.bid__meta li.time time[datetime]")
        if response
        else []
    )
    for node in nodes:
        moment = _parse_datetime(get_attr(node, "datetime"))
        if moment is not None:
            candidates.append(moment)
    if not candidates:
        return ""
    return min(candidates).isoformat(sep=" ")


def parse_detail(card, response):
    description = ""
    nodes = response.css(".carda__content")
    if nodes:
        description = strip_html_tags(node_text(nodes[0]))
    if not description:
        structured = extract_jsonld_jobposting_tolerant(response)
        if structured:
            description = structured.get("description") or ""
    parsed = {
        "title": card.get("title") or "",
        "company": card.get("company") or "",
        "description": description,
    }
    original = _original_posted(card, response)
    if original:
        parsed["posted"] = original
    return parsed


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
