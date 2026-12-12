"""Independent direct scraper for Upwork job postings.

Upwork's guest search pages are Cloudflare-protected and their robots.txt
disallows /nx/ and /jobs/, so this is a best-effort scraper (not a stable
integration). It uses curl_cffi browser impersonation, keeps a durable
per-URL detail cache, and backs off on consecutive blocked details.

The module exposes `run()` for the unified launcher and writes a normalized
snapshot to database/scraper/upwork_jobs.json.
"""
import asyncio
import json
import os
import random
import re
import time
import urllib.parse
from math import ceil
from urllib.parse import quote

try:
    from curl_cffi.requests import AsyncSession as CurlCffiAsyncSession
except Exception:  # optional dependency at import time
    CurlCffiAsyncSession = None

try:
    from scrapling.parser import Selector
except Exception:
    Selector = None

try:
    from .common import (
        MAX_JOB_AGE_DAYS,
        MAX_STORED_DESCRIPTION_CHARS,
        absolute_url,
        build_output_record,
        canonical_url,
        clean_text,
        extract_jsonld_jobposting,
        filter_fresh_jobs,
        get_attr,
        is_job_stale,
        load_seen_keys,
        parse_posted_age_seconds,
        record_rate_limit,
        report_new_jobs,
        save_seen_keys,
        scraper_data_file,
        strip_html_tags,
        to_output_schema,
    )
    from .direct_common import atomic_write_json, load_json
except ImportError:  # direct execution
    from common import (
        MAX_JOB_AGE_DAYS,
        MAX_STORED_DESCRIPTION_CHARS,
        absolute_url,
        build_output_record,
        canonical_url,
        clean_text,
        extract_jsonld_jobposting,
        filter_fresh_jobs,
        get_attr,
        is_job_stale,
        load_seen_keys,
        parse_posted_age_seconds,
        record_rate_limit,
        report_new_jobs,
        save_seen_keys,
        scraper_data_file,
        strip_html_tags,
        to_output_schema,
    )
    from direct_common import atomic_write_json, load_json


PLATFORM = "Upwork"
SOURCE_ID = "upwork"
OUTPUT_FILE = scraper_data_file("upwork_jobs.json")
STATE_FILE = scraper_data_file("upwork_seen_jobs_state.json")
EMITTED_URLS_FILE = scraper_data_file("upwork_emitted_urls_state.json")

# COMPLIANCE: Upwork's robots.txt disallows /nx/ and /jobs/, and its
# guest pages are Cloudflare-protected. This path is best-effort only;
# prefer Upwork's official API/partner feed where available.
UPWORK_BASE = "https://www.upwork.com"
UPWORK_SEARCH_ENDPOINT = f"{UPWORK_BASE}/nx/search/jobs/"

# Cloudflare fronts Upwork's guest pages. curl_cffi's generic
# impersonate="chrome" profile started getting a 403 "Challenge - Upwork"
# interstitial, while a concrete browser build (chrome136) returned 200.
# The active profile is mutable: when the current one is challenged we
# try the remaining profiles in order. Treat this as a best-effort
# workaround, not a stable Upwork integration.
UPWORK_IMPERSONATIONS = (
    "chrome136",
    "chrome133a",
    "safari184",
)
UPWORK_IMPERSONATION = UPWORK_IMPERSONATIONS[0]

# Upwork's guest search is nominally recency-sorted, but the top card can be an
# older posting that was bumped by client activity (bids/edits). So we fetch a
# small candidate pool, rank the cards by their own "Posted ... ago" label, and
# emit only the single newest one. Emitting one job per poll is what keeps the
# volume (and therefore guard calls) bounded; polling more often only makes the
# emitted job fresher.
UPWORK_CANDIDATE_POOL = 10
UPWORK_PER_PAGE = UPWORK_CANDIDATE_POOL
# One page is the request ceiling. The pool itself is enough to rotate among
# recent jobs; widening this multiplies upstream calls without increasing the
# one-job-per-cycle notification ceiling.
MAX_UPWORK_PAGES = 1
UPWORK_ROTATION_MAX_PAGES = 3
UPWORK_EMIT_PER_CYCLE = 1
# Hard age ceiling for the emitted job. Anything older is dropped at discovery:
# it never reaches the snapshot, so it can never be notified or retried later.
try:
    UPWORK_MAX_AGE_MINUTES = float(os.getenv("UPWORK_MAX_AGE_MINUTES") or 10)
except (TypeError, ValueError):
    UPWORK_MAX_AGE_MINUTES = 10.0
UPWORK_JOB_TYPE = None
UPWORK_SORT_BY = "recency"
UPWORK_DETAIL_MAX_PER_RUN = 15
UPWORK_SEARCH_CONCURRENCY = 2
UPWORK_DETAIL_CONCURRENCY = 2
UPWORK_SEARCH_PACING = 1.0
UPWORK_DETAIL_PACING = 1.5
UPWORK_MAX_BACKOFF_SECONDS = 120
UPWORK_COMPANY_PLACEHOLDER = "N/A"
UPWORK_LOCATION_PLACEHOLDER = "Anywhere"

UPWORK_DETAIL_CACHE_FILE = str(scraper_data_file("upwork_detail_cache.json"))
UPWORK_CACHE_FIELDS = (
    "Title",
    "Company",
    "DatePosted",
    "ClientLocation",
    "Description",
    "DescriptionSource",
    "DetailStatus",
    "DetailFetcher",
)
UPWORK_CACHE_MAX_ENTRIES = 2000
UPWORK_SEEN_MAX_URLS = 20000
UPWORK_CACHE_MAX_AGE_SECONDS = 30 * 24 * 60 * 60
UPWORK_BLOCK_STREAK_LIMIT = 4
UPWORK_BLOCK_COOLDOWN_SECONDS = 10 * 60

# HTTP / rate limit defaults used by the extracted fetch logic
HTTP_TIMEOUT = 20
HTTP_RETRIES = 2
HTTP_RETRY_DELAY = 1
MAX_429_RETRIES = 3
BACKOFF_429 = 4

# Runtime options (kept module-local so the launcher can still run us).
RUN_OPTIONS = {
    "max_upwork_pages": MAX_UPWORK_PAGES,
    "upwork_detail_budget": UPWORK_DETAIL_MAX_PER_RUN,
    "upwork_snapshot_limit": UPWORK_DETAIL_MAX_PER_RUN,
}
DISCOVERY_ALERTS = []

KEYWORD = ""


def _looks_like_discovery_block(error):
    lowered = (error or "").lower()
    return any(
        token in lowered
        for token in ("401", "403", "999", "blocked", "challenge", "cloudflare")
    )

def load_upwork_detail_cache(filename=UPWORK_DETAIL_CACHE_FILE):
    """Load the per-URL Upwork detail cache, tolerating absence/corruption."""
    entries, cooldown_until = None, 0
    try:
        with open(filename, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
        if isinstance(raw, dict):
            entries = raw.get("entries")
            cooldown_until = raw.get("cooldown_until") or 0
    except (OSError, ValueError):
        entries, cooldown_until = None, 0

    now = time.time()
    pruned = {}
    for url, entry in (entries or {}).items():
        if not isinstance(entry, dict):
            continue
        fetched_at = entry.get("fetched_at") or 0
        if not entry.get("DetailStatus"):
            # Card-only entries written by older builds (or a partial
            # write) never had a detail fetch; drop them so the job is
            # enriched on a later run instead of being served forever.
            continue
        if now - fetched_at > UPWORK_CACHE_MAX_AGE_SECONDS:
            continue
        pruned[url] = entry

    if len(pruned) > UPWORK_CACHE_MAX_ENTRIES:
        newest = sorted(
            pruned.items(),
            key=lambda item: item[1].get("fetched_at") or 0,
            reverse=True,
        )
        pruned = dict(newest[:UPWORK_CACHE_MAX_ENTRIES])

    return {
        "entries": pruned,
        "cooldown_until": float(cooldown_until or 0),
    }


def save_upwork_detail_cache(cache, filename=UPWORK_DETAIL_CACHE_FILE):
    atomic_write_json(
        filename,
        {
            "entries": cache.get("entries") or {},
            "cooldown_until": cache.get("cooldown_until") or 0,
        },
    )


def _apply_cached_upwork_detail(job, cache):
    """Overlay a cached detail enrichment onto a search-card job.

    Returns True when the job was fully served from cache (no detail
    request needed).
    """
    entry = (cache.get("entries") or {}).get(job.get("Link") or "")
    if not entry:
        return False
    # Older cache entries contain metadata only. Treat them as misses so a
    # fresh detail fetch can restore the description instead of silently
    # downgrading the current search-card record.
    if not entry.get("Description") or entry.get("DescriptionSource") not in {
        "detail_jsonld",
        "detail_dom",
    }:
        return False
    for field in UPWORK_CACHE_FIELDS:
        value = entry.get(field)
        if value:
            job[field] = value
    job.pop("DetailBlocked", None)
    job.pop("DetailError", None)
    job.pop("DetailNote", None)
    return True


def _remember_upwork_detail(job, cache):
    """Persist a successful detail enrichment for future runs.

    Only jobs with a parsed detail description are cached. A status code
    alone does not prove extraction succeeded, and card-only descriptions
    must remain eligible for detail enrichment on a later run.
    """
    if job.get("DetailBlocked") or job.get("DetailError"):
        return False
    if not job.get("DetailStatus"):
        return False
    if not job.get("Description") or job.get("DescriptionSource") not in {
        "detail_jsonld",
        "detail_dom",
    }:
        # An HTTP 200 with no recognized description is not a successful
        # enrichment; retry it on a later cycle.
        return False
    url = job.get("Link") or ""
    if not url:
        return False
    entry = {
        field: job[field]
        for field in UPWORK_CACHE_FIELDS
        if job.get(field)
    }
    entry["fetched_at"] = time.time()
    cache.setdefault("entries", {})[url] = entry
    return True


# Markers that indicate a bot challenge / block page rather than real
# content. Deliberately does NOT include the bare word "captcha":
# Upwork's normal search page embeds googleRecaptchaEnterpriseSiteKey
# in its Nuxt config, and matching that word marked every real page as
# a challenge.
UPWORK_CHALLENGE_MARKERS = (
    "just a moment",
    "cf-chl",
    "challenge - upwork",
    "enable javascript and cookies",
    "verify you are human",
    "checking your browser",
    "unusual traffic",
    "access denied",
    "attention required",
)

# Detail-specific login-wall markers. Applied only to detail responses,
# never to search pages (whose nav always mentions logging in).
UPWORK_DETAIL_BLOCK_MARKERS = (
    "sign in to view",
    "log in to view",
    "join upwork to see",
    "sign up to view",
    "login required",
    "authwall",
    "this job is no longer available",
    "this job has been closed",
)


class _UpworkResponse:
    """
    curl_cffi response wrapper with the same surface scrapling's
    Response object gives the extractors.

    Text is decoded explicitly as UTF-8: curl_cffi otherwise falls back
    to ISO-8859-1 on some responses, turning Upwork's en-dashes and
    bullets into mojibake before extraction even sees them.
    """

    __slots__ = (
        "status",
        "url",
        "text",
        "body",
        "headers",
        "_selector",
    )

    def __init__(self, raw):
        self.status = raw.status_code
        self.url = str(raw.url)
        self.body = raw.content or b""
        self.headers = raw.headers
        self._selector = None
        try:
            self.text = self.body.decode("utf-8", "replace")
        except Exception:
            try:
                self.text = raw.text or ""
            except Exception:
                self.text = ""

    def css(self, query):
        if self._selector is None:
            self._selector = Selector(
                content=self.text or "",
                url=self.url,
            )
        return self._selector.css(query)

    @property
    def looks_challenged(self):
        lower = (self.text or "").lower()
        return any(marker in lower for marker in UPWORK_CHALLENGE_MARKERS)


def upwork_session():
    """Single spot that creates Upwork's HTTP client."""

    return CurlCffiAsyncSession()


def _first_text(nodes):

    if not nodes:
        return ""

    return clean_text(
        nodes[0].get_all_text()
    )


def _parse_retry_after(value):
    """Return a sane number of seconds from a Retry-After header."""

    if value is None:
        return None

    try:
        seconds = float(
            str(value).strip()
        )
    except (TypeError, ValueError):
        return None

    if seconds < 0:
        return None

    return min(
        seconds,
        UPWORK_MAX_BACKOFF_SECONDS
    )


async def fetch_upwork(
    session,
    url,
    semaphore,
    pacing=0.0,
    abort=None,
):
    """
    Fetch one Upwork URL with the same guardrails as the other sources.

    A 429/503 is retried with exponential backoff + jitter (honouring
    Retry-After when present). A Cloudflare challenge, 401, 403 or 999
    is terminal for this request *after* trying the next pinned browser
    profile: Upwork's bot protection rejects some curl_cffi fingerprints
    while accepting others. The profile that succeeds is remembered for
    the rest of the process so later requests do not re-probe.
    """

    global UPWORK_IMPERSONATION

    async with semaphore:

        if abort is not None and abort.get("flag"):
            return None, "detail fetch skipped after block streak"

        if pacing:

            await asyncio.sleep(
                pacing
            )

        retry_429 = 0
        tried_impersonations = []

        while True:

            if abort is not None and abort.get("flag"):
                return None, "detail fetch skipped after block streak"

            impersonation = UPWORK_IMPERSONATION

            try:

                raw = await session.get(
                    url,
                    impersonate=impersonation,
                    timeout=HTTP_TIMEOUT,
                    allow_redirects=True,
                )

            except Exception as exc:

                return (
                    None,
                    f"{type(exc).__name__}: {exc}"
                )

            response = _UpworkResponse(
                raw
            )

            if (
                response.status == 200
                and
                not response.looks_challenged
            ):

                UPWORK_IMPERSONATION = impersonation

                return (
                    response,
                    None
                )

            blocked_reason = None

            if (
                response.status == 200
                and
                response.looks_challenged
            ):

                blocked_reason = (
                    "HTTP 200 but Cloudflare/bot-challenge page"
                )

            elif response.status in (401, 403, 999):

                blocked_reason = (
                    f"HTTP {response.status} (blocked/login-walled)"
                )

            if blocked_reason:

                tried_impersonations.append(
                    impersonation
                )

                replacement = next(
                    (
                        candidate
                        for candidate in UPWORK_IMPERSONATIONS
                        if candidate not in tried_impersonations
                    ),
                    None,
                )

                if replacement:

                    print(
                        f"[Upwork] {blocked_reason} with "
                        f"impersonate={impersonation}; "
                        f"retrying as {replacement}"
                    )

                    UPWORK_IMPERSONATION = replacement

                    continue

                return (
                    None,
                    f"{blocked_reason} for all profiles "
                    f"({', '.join(tried_impersonations)})"
                )

            if response.status in (429, 503):

                if retry_429 >= MAX_429_RETRIES:

                    return (
                        None,
                        f"HTTP {response.status} after "
                        f"{MAX_429_RETRIES} retries"
                    )

                retry_429 += 1

                wait_time = _parse_retry_after(
                    response.headers.get("Retry-After")
                    if response.headers
                    else None
                )

                if wait_time is None:

                    wait_time = (
                        BACKOFF_429
                        * (2 ** (retry_429 - 1))
                        + random.uniform(0, 1)
                    )

                wait_time = min(
                    wait_time,
                    UPWORK_MAX_BACKOFF_SECONDS
                )

                print(
                    f"[Upwork] {response.status} -> waiting "
                    f"{wait_time:.1f}s "
                    f"(retry {retry_429}/{MAX_429_RETRIES})"
                )

                await asyncio.sleep(
                    wait_time
                )

                continue

            return (
                None,
                f"HTTP {response.status}"
            )


def build_upwork_search_url(
    keyword=None,
    page=1,
    per_page=UPWORK_PER_PAGE,
    job_type=UPWORK_JOB_TYPE,
):
    """
    Build a guest search URL.

    No location filter is applied: the caller asked for all jobs, and
    Upwork's guest search already returns a global result set. Its
    page size is capped at 50 even though the query accepts larger
    numbers (larger values silently fall back to 10).
    """

    try:
        per_page = int(per_page)
    except (TypeError, ValueError):
        per_page = UPWORK_PER_PAGE

    per_page = max(
        1,
        min(per_page, UPWORK_PER_PAGE)
    )

    params = []

    if keyword:

        params.append(
            f"q={quote(str(keyword))}"
        )

    params.append(
        f"sort={UPWORK_SORT_BY}"
    )

    job_type = (
        str(job_type).strip().lower()
        if job_type
        else ""
    )

    if job_type == "hourly":

        params.append("t=0")

    elif job_type == "fixed":

        params.append("t=1")

    params.append(
        f"per_page={per_page}"
    )

    if page > 1:

        params.append(
            f"page={int(page)}"
        )

    return (
        f"{UPWORK_SEARCH_ENDPOINT}"
        f"?{'&'.join(params)}"
    )


def extract_upwork_job_id(url):
    """
    Extract the URL id from ..._~022120881892029947726.

    The card's data-ev-job-uid is a different tracking id, so it is
    kept separately as CardUID and never used as JobID.
    """

    if not url:
        return ""

    match = re.search(
        r"~(\d+)",
        url,
    )

    if match:
        return match.group(1)

    return ""


def extract_upwork_total(response):

    try:
        text = response.text or ""
    except Exception:
        return None

    match = re.search(
        r"([\d,]+)\s+jobs?\s+found",
        text,
        re.I,
    )

    if match:

        try:
            return int(
                match.group(1).replace(",", "")
            )
        except (TypeError, ValueError):
            pass

    return None


def extract_upwork_next_url(response):

    nodes = (
        response.css(
            "link[rel='next']"
        )
        or response.css(
            "a[rel='next']"
        )
    )

    if not nodes:
        return ""

    href = get_attr(
        nodes[0],
        "href"
    )

    if not href:
        return ""

    return absolute_url(
        UPWORK_BASE,
        href
    )


def extract_upwork_jobs(response):
    """
    Extract one page of Upwork job cards.

    The card description is a structured field of the result card, not
    a raw page dump: Upwork puts the full posting text in
    p.body-medium. Confirmed on 50/50 sampled cards (many 1,500-8,000+
    chars, ending on a complete sentence), so it is safe to store as
    the job description even when a detail fetch is unavailable.
    CardText is kept as a diagnostic only.
    """

    cards = response.css(
        "article.job-tile"
    )

    jobs = []

    for card in cards:

        # ----------------------------------------------------
        # TITLE + LINK
        # ----------------------------------------------------

        title_nodes = (
            card.css(
                "[data-test='job-tile-title-link']"
            )
            or card.css(
                "h2.job-tile-title a"
            )
            or card.css(
                "h2 a[href*='/jobs/']"
            )
        )

        title = _first_text(
            title_nodes
        )

        if not title:
            continue

        link = ""

        if title_nodes:

            href = get_attr(
                title_nodes[0],
                "href",
            )

            if href:

                link = canonical_url(
                    absolute_url(
                        UPWORK_BASE,
                        href,
                    )
                )

        if not link:

            for node in card.css(
                "a[href*='/jobs/']"
            ):

                href = get_attr(
                    node,
                    "href"
                )

                if href:

                    link = canonical_url(
                        absolute_url(
                            UPWORK_BASE,
                            href,
                        )
                    )

                    break

        if not link:
            continue

        # ----------------------------------------------------
        # POSTED / TYPE / EXPERIENCE / BUDGET
        # ----------------------------------------------------

        posted = _first_text(
            card.css(
                "[data-test='job-pubilshed-date'], "
                "[data-test='job-published-date']"
            )
        ) or "N/A"

        job_type_raw = _first_text(
            card.css(
                "[data-test='job-type-label']"
            )
        )

        experience = _first_text(
            card.css(
                "[data-test='experience-level']"
            )
        )

        # Hourly cards put the rate range inside the job-type label
        # ("Hourly: $12.00 - $28.00") and have no separate budget node.
        # Fixed-price cards keep "Fixed price" there and put the budget
        # in [data-test='is-fixed-price']. Normalise both so JobType is
        # just "Hourly"/"Fixed price" and Budget is the actual money.
        job_type = job_type_raw

        hourly_budget = ""

        lowered_type = job_type_raw.lower()

        if lowered_type.startswith("hourly"):

            job_type = "Hourly"

            _, _, hourly_budget = job_type_raw.partition(":")

            hourly_budget = clean_text(
                hourly_budget
            )

        elif lowered_type.startswith("fixed"):

            job_type = "Fixed price"

        budget = (
            _first_text(
                card.css(
                    "[data-test='is-fixed-price']"
                )
            )
            or hourly_budget
        )

        if (
            budget
            and
            job_type == "Hourly"
            and
            "/hr" not in budget.lower()
        ):

            budget = f"{budget}/hr"

        # The third info item on hourly cards is "Est. time: ...", not
        # a budget. Keep it separately for diagnostics.
        duration = ""

        for item in card.css(
            "ul.job-tile-info-list li"
        ):

            text = clean_text(
                item.get_all_text()
            )

            if text.lower().startswith("est. time"):

                duration = text

                break

        # ----------------------------------------------------
        # DESCRIPTION (structured card field)
        # ----------------------------------------------------

        description_nodes = (
            card.css(
                "div.air3-line-clamp p.body-medium"
            )
            or card.css(
                "p.body-medium"
            )
        )

        description = strip_html_tags(
            _first_text(description_nodes)
        )

        # ----------------------------------------------------
        # SKILLS
        # ----------------------------------------------------

        skills = []

        seen_skills = set()

        for node in card.css(
            "button.air3-token, [data-test='token']"
        ):

            skill = clean_text(
                node.get_all_text()
            )

            if (
                skill
                and
                skill not in seen_skills
            ):

                seen_skills.add(
                    skill
                )

                skills.append(
                    skill
                )

        # ----------------------------------------------------
        # CARD TEXT (diagnostic only - never a description)
        # ----------------------------------------------------

        card_text = clean_text(
            card.get_all_text()
        )

        jobs.append({

            "Platform":
                "Upwork",

            "Title":
                title,

            # Guest search does not expose the client name/country.
            "Company":
                UPWORK_COMPANY_PLACEHOLDER,

            "Location":
                UPWORK_LOCATION_PLACEHOLDER,

            "Posted":
                posted,

            "Link":
                link,

            "JobID":
                extract_upwork_job_id(link),

            "CardUID":
                get_attr(card, "data-ev-job-uid") or "",

            "JobType":
                job_type,

            "ExperienceLevel":
                experience,

            "Budget":
                budget,

            "Duration":
                duration,

            "Skills":
                skills,

            "Description":
                description,

            "DescriptionSource":
                "search_card" if description else "",

            "CardText":
                card_text,
        })

    return jobs


async def fetch_upwork_search_page(
    session,
    semaphore,
    page,
    keyword,
    per_page,
    job_type,
):

    url = build_upwork_search_url(
        keyword=keyword,
        page=page,
        per_page=per_page,
        job_type=job_type,
    )

    response, error = await fetch_upwork(
        session,
        url,
        semaphore,
        pacing=UPWORK_SEARCH_PACING,
    )

    if response is None:

        return {
            "page": page,
            "url": url,
            "status": None,
            "error": error,
            "jobs": [],
            "total": None,
            "next": "",
        }

    return {
        "page": page,
        "url": response.url,
        "status": response.status,
        "error": None,
        "jobs": extract_upwork_jobs(response),
        "total": extract_upwork_total(response),
        "next": extract_upwork_next_url(response),
    }


async def scrape_upwork(*, exclude_urls=(), now=None):

    print("\n" + "=" * 70)
    print("UPWORK SEARCH")
    print("=" * 70)

    all_jobs = []

    seen_urls = set()

    seen_signatures = set()

    page_results = []

    async with upwork_session() as session:

        semaphore = asyncio.Semaphore(
            UPWORK_SEARCH_CONCURRENCY
        )

        first = await fetch_upwork_search_page(
            session,
            semaphore,
            page=1,
            keyword=KEYWORD,
            per_page=UPWORK_PER_PAGE,
            job_type=UPWORK_JOB_TYPE,
        )

        page_results.append(
            first
        )

        print(
            f"[Upwork] Page 1 | "
            f"jobs={len(first['jobs'])} | "
            f"status={first['status']}"
        )

        if first["error"]:

            print(
                f"[Upwork] Page 1 failed: "
                f"{first['error']}"
            )

            DISCOVERY_ALERTS.append(
                "upwork discovery "
                f"{'blocked' if _looks_like_discovery_block(first['error']) else 'failed'}: "
                f"{first['error']}"
            )

        total = first["total"]

        # If the top page is entirely made of previously emitted, still-fresh
        # jobs, probe a small number of following pages so the selector can
        # rotate to unseen work. This path is conditional, keeping the normal
        # poll at one search request.
        if not first["error"] and exclude_urls:
            first_fresh, first_stats = select_fresh_upwork_jobs(
                first["jobs"], now=now, exclude_urls=exclude_urls, limit=1
            )
            if (
                not first_fresh
                and len(first["jobs"]) >= UPWORK_PER_PAGE
                and (
                    first_stats["known_skipped"]
                    or first_stats["stale_dropped"]
                    or first_stats["unknown_posted"]
                )
            ):
                for page in range(2, UPWORK_ROTATION_MAX_PAGES + 1):
                    result = await fetch_upwork_search_page(
                        session,
                        semaphore,
                        page=page,
                        keyword=KEYWORD,
                        per_page=UPWORK_PER_PAGE,
                        job_type=UPWORK_JOB_TYPE,
                    )
                    page_results.append(result)
                    page_fresh, _page_stats = select_fresh_upwork_jobs(
                        result["jobs"], now=now, exclude_urls=exclude_urls, limit=1
                    )
                    if page_fresh or result["error"] or not result["jobs"]:
                        break

        if total:

            print(
                f"[Upwork] Reported total: "
                f"{total}"
            )

        print(
            "[Upwork] Note: guest search has no date-posted filter; "
            "sort=recency is the only temporal control."
        )

        # ----------------------------------------------------
        # PAGE COUNT
        # ----------------------------------------------------

        if total:

            pages_planned = ceil(
                total / max(1, int(UPWORK_PER_PAGE))
            )

        else:

            pages_planned = (
                (RUN_OPTIONS.get("max_upwork_pages") or MAX_UPWORK_PAGES)
                or 1
            )

        max_upwork_pages = RUN_OPTIONS.get(
            "max_upwork_pages",
            MAX_UPWORK_PAGES,
        )

        if max_upwork_pages is not None:

            pages_planned = min(
                pages_planned,
                max_upwork_pages
            )

        if (
            not first["next"]
            and
            not total
        ):

            pages_planned = 1

        pages_planned = max(
            1,
            pages_planned
        )

        print(
            f"[Upwork] Pages planned: "
            f"{pages_planned}"
        )

        if first["next"] and total:

            implied = ceil(
                total / max(1, int(UPWORK_PER_PAGE))
            )

            if pages_planned < implied:

                print(
                    f"[Upwork] Capped at max_pages="
                    f"{pages_planned} of "
                    f"{implied} implied pages."
                )

        # ----------------------------------------------------
        # REMAINING PAGES IN PARALLEL (small, gated pool)
        # ----------------------------------------------------

        if pages_planned > 1:

            tasks = [
                asyncio.create_task(
                    fetch_upwork_search_page(
                        session,
                        semaphore,
                        page=page,
                        keyword=KEYWORD,
                        per_page=UPWORK_PER_PAGE,
                        job_type=UPWORK_JOB_TYPE,
                    )
                )
                for page in range(
                    2,
                    pages_planned + 1
                )
            ]

            results = await asyncio.gather(
                *tasks,
                return_exceptions=True
            )

            for result in results:

                if isinstance(
                    result,
                    Exception
                ):

                    print(
                        "[Upwork] "
                        f"Page worker failed: "
                        f"{result}"
                    )

                    continue

                page_results.append(
                    result
                )

    # --------------------------------------------------------
    # AGGREGATE (preserve page order, dedupe by link)
    # --------------------------------------------------------

    for result in page_results:

        page = result["page"]

        jobs = result["jobs"]

        if result["error"]:

            print(
                f"[Upwork] Page {page} failed: "
                f"{result['error']}"
            )

            if _looks_like_discovery_block(result["error"]):
                record_rate_limit(
                    SOURCE_ID,
                    reason=f"upwork discovery blocked: {result['error']}",
                )

            continue

        signature = tuple(
            sorted(
                job["Link"]
                for job in jobs
                if job.get("Link")
            )
        )

        if (
            signature
            and
            signature in seen_signatures
        ):

            print(
                f"[Upwork] Page {page} repeated; "
                "skipping."
            )

            continue

        seen_signatures.add(
            signature
        )

        new_count = 0

        for job in jobs:

            link = job["Link"]

            if link in seen_urls:
                continue

            seen_urls.add(
                link
            )

            all_jobs.append(
                job
            )

            new_count += 1

        if page != 1:

            print(
                f"[Upwork] Page {page} | "
                f"jobs={len(jobs)} | "
                f"new={new_count} | "
                f"status={result['status']}"
            )

    print(
        f"\n[Upwork] FINAL UNIQUE: "
        f"{len(all_jobs)}"
    )

    return all_jobs


# ============================================================
# UPWORK DETAIL EXTRACTION
# ============================================================

def _keep_card_description(job, note):

    if job.get("Description"):

        job["DescriptionSource"] = "search_card"

        job["DetailNote"] = note

    else:

        job["DetailError"] = note


def handle_upwork_detail_failure(job, error):

    job["DetailStatus"] = None

    job["DetailFetcher"] = "HTTP"

    lowered = (error or "").lower()

    if (
        "403" in lowered
        or "401" in lowered
        or "999" in lowered
        or "blocked" in lowered
        or "login" in lowered
        or "challenge" in lowered
    ):

        job["DetailBlocked"] = True

        _keep_card_description(
            job,
            f"Detail fetch blocked ({error}); "
            "keeping the full list-card description."
        )

    else:

        _keep_card_description(
            job,
            f"Detail fetch failed ({error}); "
            "keeping the full list-card description."
        )

    return job


def parse_upwork_detail(
    job,
    response
):
    """
    Structured detail extraction only.

    Tier 1: JobPosting JSON-LD.
    Tier 2: known Upwork description containers.
    No tier 3: the raw page is never used as a description.

    Detail pages are intermittently accessible to guests (confirmed
    4/5 HTTP 200 in live sampling, with the rest 403), so a blocked
    detail keeps the full list-card description instead of failing the
    whole job.
    """

    try:

        description = ""

        source = ""

        structured = extract_jsonld_jobposting(
            response
        )

        if (
            structured
            and
            structured.get("description")
        ):

            description = structured["description"]

            source = "detail_jsonld"

            if structured.get("title"):
                job["Title"] = structured["title"]

            # Upwork's JobPosting always names Upwork itself as the
            # hiringOrganization, not the real client. Never copy that
            # into Company; leave the list-card placeholder alone.
            company = structured.get("company") or ""

            if (
                company
                and
                company.strip().lower() != "upwork"
            ):

                job["Company"] = company

            if structured.get("datePosted"):

                job["DatePosted"] = structured["datePosted"]

        else:

            nodes = response.css(
                "[data-test='Description'], "
                "[data-test='job-description'], "
                ".job-description, "
                "section[class*='job-description']"
            )

            if nodes:

                description = strip_html_tags(
                    nodes[0].get_all_text()
                )

                if description:
                    source = "detail_dom"

        # ----------------------------------------------------
        # CLIENT LOCATION
        # ----------------------------------------------------
        # Only the detail page exposes it; the search card does not.
        # Recorded as its own diagnostic rather than overwriting the
        # card's placeholder Location.

        location_nodes = (
            response.css(
                "[data-qa='client-location'] strong"
            )
            or response.css(
                "[data-qa='client-location']"
            )
        )

        if location_nodes:

            client_location = _first_text(
                location_nodes
            )

            # The bare <li> also contains the client's local time
            # ("United States 9:08 AM"); drop that trailing clock.
            client_location = re.sub(
                r"\s+\d{1,2}:\d{2}\s*(AM|PM)\s*$",
                "",
                client_location,
                flags=re.IGNORECASE,
            ).strip()

            if client_location:
                job["ClientLocation"] = client_location

        job["DetailStatus"] = response.status

        job["DetailFetcher"] = "HTTP"

        if description:

            job["Description"] = description

            job["DescriptionSource"] = source

            job.pop("DetailBlocked", None)
            job.pop("DetailError", None)
            job.pop("DetailNote", None)

            return job

        lower = (response.text or "").lower()

        blocked = any(
            marker in lower
            for marker in UPWORK_DETAIL_BLOCK_MARKERS
        )

        if blocked:

            job["DetailBlocked"] = True

            _keep_card_description(
                job,
                "Detail page is login-walled/blocked for guests; "
                "keeping the full list-card description."
            )

        else:

            _keep_card_description(
                job,
                "Detail extraction found no structured description; "
                "keeping the full list-card description."
            )

        return job

    except Exception as exc:

        _keep_card_description(
            job,
            f"Detail parse error ({type(exc).__name__}: {exc}); "
            "keeping the full list-card description."
        )

        return job



def _record_key(record):
    url = canonical_url(record.get("Link") or record.get("url") or "")
    if url:
        return ("url", url)
    title = clean_text(record.get("Title") or record.get("title") or "")
    company = clean_text(record.get("Company") or record.get("company") or "")
    desc = clean_text(record.get("Description") or record.get("description") or "")
    if title or company or desc:
        return ("fallback", title.lower(), company.lower(), desc[:200].lower())
    return None


def _load_snapshot(path):
    data = load_json(path, [])
    return data if isinstance(data, list) else []


def _merge_snapshot(existing, fresh, platform=PLATFORM):
    merged = []
    seen = set()
    for record in fresh:
        if not isinstance(record, dict):
            continue
        key = _record_key(record)
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        merged.append(record)
    for record in existing:
        if not isinstance(record, dict):
            continue
        source = str(record.get("Source") or record.get("source") or "").strip().lower()
        if source and source != platform.lower():
            # standalone upwork snapshot should only hold upwork; ignore others
            continue
        key = _record_key(record)
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        merged.append(record)
    return merged


def select_fresh_upwork_jobs(
    jobs,
    *,
    now=None,
    max_age_minutes=None,
    limit=None,
    exclude_urls=None,
):
    """Rank cards by their own posted age and return the newest unseen few.

    Upwork's card label ("Posted 20 minutes ago") is the only temporal signal
    on the guest search page. Cards older than ``max_age_minutes`` are dropped,
    and so are cards whose label cannot be parsed: treating an unknown age as
    "fresh" is exactly how day-old postings used to leak into notifications.

    ``exclude_urls`` holds jobs this scraper has already emitted (the existing
    snapshot). With a 10-minute window and a 2-minute poll, the newest card
    stays the newest for several polls; without excluding it we would re-emit
    the same job every poll and the next-newest fresh job would never be
    picked. Excluding known URLs makes each poll advance to the newest job it
    has not emitted yet.
    """
    max_age_seconds = (
        UPWORK_MAX_AGE_MINUTES if max_age_minutes is None else float(max_age_minutes)
    ) * 60.0
    limit = UPWORK_EMIT_PER_CYCLE if limit is None else max(0, int(limit))
    now_value = float(now() if callable(now) else (time.time() if now is None else now))
    excluded = {
        canonical_url(url) for url in (exclude_urls or ()) if url
    }
    excluded.discard("")

    ranked = []
    stale = 0
    unknown = 0
    known = 0
    for job in jobs or ():
        if not isinstance(job, dict):
            continue
        age = parse_posted_age_seconds(
            job.get("Posted") or job.get("posted"),
            now=now_value,
        )
        if age is None:
            unknown += 1
            continue
        if max_age_seconds > 0 and age > max_age_seconds:
            stale += 1
            continue
        if excluded:
            link = canonical_url(job.get("Link") or job.get("url") or "")
            if link and link in excluded:
                known += 1
                continue
        ranked.append((age, job))

    ranked.sort(key=lambda item: item[0])
    emitted = [job for _age, job in ranked[:limit]]
    stats = {
        "candidates": len(jobs or ()),
        "fresh": len(ranked) + known,
        "unseen_fresh": len(ranked),
        "known_skipped": known,
        "stale_dropped": stale,
        "unknown_posted": unknown,
        "emitted": len(emitted),
        "oldest_emitted_seconds": round(ranked[0][0], 1) if emitted else None,
    }
    return emitted, stats


async def run(*, now=None, **kwargs):
    """Run one Upwork scrape cycle and write database/scraper/upwork_jobs.json."""
    started = time.time()
    DISCOVERY_ALERTS.clear()
    existing = _load_snapshot(str(OUTPUT_FILE))
    seen_state = load_json(str(EMITTED_URLS_FILE), {})
    durable_seen = seen_state.get("urls", []) if isinstance(seen_state, dict) else []
    known_urls = {
        record.get("Link") or record.get("url") or ""
        for record in existing
        if isinstance(record, dict)
    }
    known_urls.update(url for url in durable_seen if isinstance(url, str))
    try:
        jobs = await scrape_upwork(exclude_urls=known_urls, now=now)
    except Exception as exc:
        record_rate_limit(SOURCE_ID, reason=f"upwork scrape failed: {exc}")
        print(f"[Upwork] scrape failed: {type(exc).__name__}: {exc}")
        raise

    # Freshness gate: keep only the newest card(s) that are genuinely recent,
    # then enrich just those. Applying this before detail enrichment avoids
    # fetching detail pages for cards that will be dropped anyway. Jobs already
    # in the snapshot are skipped so each poll advances to the next-newest
    # unseen card instead of re-emitting the same top card for ten minutes.
    cycle_now = float(now() if callable(now) else (time.time() if now is None else now))
    jobs, freshness = select_fresh_upwork_jobs(
        jobs, now=now, exclude_urls=known_urls
    )
    for job in jobs:
        age = parse_posted_age_seconds(job.get("Posted") or job.get("posted"), now=cycle_now)
        if age is not None:
            job["_freshness_posted_at"] = cycle_now - age
    discovered_cards = freshness["candidates"]
    print(f"[Upwork] freshness {json.dumps(freshness, ensure_ascii=False)}")
    if freshness["unknown_posted"]:
        print(
            f"[Upwork] {freshness['unknown_posted']} card(s) had an unparseable "
            "posted label and were dropped"
        )
    if freshness["candidates"] and not jobs and not freshness["known_skipped"]:
        # Silent starvation is worse than a visible alert: if this fires
        # repeatedly, the card selector or the posted label changed and the
        # freshness gate is dropping everything. A cycle where every fresh
        # card was already emitted is normal silence, not a fault.
        DISCOVERY_ALERTS.append(
            "upwork freshness gate emitted 0 jobs from "
            f"{freshness['candidates']} candidate(s) "
            f"(stale={freshness['stale_dropped']}, "
            f"unknown={freshness['unknown_posted']})"
        )

    # Detail enrichment (uses the existing cache/cooldown logic).
    if jobs:
        jobs = await scrape_upwork_details(jobs)

    # Filter/dedupe/output.
    # Relative labels are frozen at discovery, but the age limit applies at
    # output time too. Enrichment can take long enough for a selected card to
    # cross the hard window.
    output_now = float(now() if callable(now) else (time.time() if now is None else now))
    jobs = [
        job for job in jobs
        if UPWORK_MAX_AGE_MINUTES <= 0
        or (
            job.get("_freshness_posted_at") is not None
            and output_now - float(job["_freshness_posted_at"])
            <= UPWORK_MAX_AGE_MINUTES * 60
        )
    ]
    fresh, stale_dropped = filter_fresh_jobs(
        jobs, now=output_now, max_age_days=MAX_JOB_AGE_DAYS
    )
    # Deduplicate by link.
    deduped = []
    seen = set()
    for job in fresh:
        if not isinstance(job, dict):
            continue
        key = canonical_url(job.get("Link", ""))
        if not key or key in seen:
            continue
        seen.add(key)
        job["Link"] = key
        deduped.append(job)

    # The shared output helper suppresses blocked/failed detail records to
    # avoid empty descriptions becoming terminal app decisions. Upwork has a
    # usable card description in this case, so clear only the failure markers
    # on an output copy and retain the internal diagnostics for this run.
    output_jobs = []
    for job in deduped:
        if (
            job.get("DescriptionSource") == "search_card"
            and clean_text(job.get("Description"))
        ):
            job = dict(job)
            job.pop("DetailBlocked", None)
            job.pop("DetailError", None)
        output_jobs.append(job)
    output = to_output_schema(output_jobs)
    merged = _merge_snapshot(existing, output, platform=PLATFORM)
    atomic_write_json(str(OUTPUT_FILE), merged)
    if output:
        known_urls.update(record.get("url", "") for record in output)
        known_urls.discard("")
        atomic_write_json(
            str(EMITTED_URLS_FILE),
            {"urls": sorted(known_urls)[-UPWORK_SEEN_MAX_URLS:]},
        )

    # Seen-state is diagnostic only.
    try:
        seen_keys = load_seen_keys(str(STATE_FILE))
        # report_new_jobs expects schema-shaped jobs
        from .common import report_new_jobs as _report_new_jobs
    except Exception:
        try:
            from common import report_new_jobs as _report_new_jobs
        except Exception:
            _report_new_jobs = None
    if _report_new_jobs:
        try:
            new_count, updated = _report_new_jobs(output, seen_keys)
            save_seen_keys(updated, str(STATE_FILE))
        except Exception:
            new_count = 0
    else:
        new_count = 0

    result = {
        "platform": PLATFORM,
        "source_id": SOURCE_ID,
        "discovered": discovered_cards,
        "emitted": len(jobs),
        "fresh": len(fresh),
        "freshness": freshness,
        "output": len(output),
        "snapshot_total": len(merged),
        "new_since_last_run": new_count,
        "alerts": list(DISCOVERY_ALERTS),
        "duration_seconds": round(time.time() - started, 2),
    }
    print(f"[Upwork] cycle_end {json.dumps(result, ensure_ascii=False)}")
    if DISCOVERY_ALERTS:
        for alert in DISCOVERY_ALERTS:
            print(f"[ALERT] {alert}")
    return result


async def scrape_upwork_details(jobs):
    """Enrich newest Upwork jobs with detail-page data (cached/budgeted)."""
    upwork_jobs = [j for j in jobs if str(j.get("Platform") or "") == "Upwork"]
    if not upwork_jobs:
        return jobs

    upwork_snapshot_limit = RUN_OPTIONS.get(
        "upwork_snapshot_limit", UPWORK_DETAIL_MAX_PER_RUN
    )
    if len(upwork_jobs) > upwork_snapshot_limit:
        print(
            f"[Upwork] Capping snapshot to newest {upwork_snapshot_limit} of {len(upwork_jobs)} discovered jobs."
        )
        upwork_jobs = upwork_jobs[:upwork_snapshot_limit]

    cache = load_upwork_detail_cache()
    targets = []
    for job in upwork_jobs:
        if not _apply_cached_upwork_detail(job, cache):
            targets.append(job)
    cache_hits = len(upwork_jobs) - len(targets)

    cooldown_remaining = max(0.0, float(cache.get("cooldown_until") or 0) - time.time())
    detail_budget = max(0, int(RUN_OPTIONS.get("upwork_detail_budget", UPWORK_DETAIL_MAX_PER_RUN)))
    skipped_due_budget = max(0, len(targets) - detail_budget)
    targets = targets[:detail_budget]

    if cooldown_remaining > 0:
        print(
            f"[Upwork] detail cooldown active for {cooldown_remaining:.0f}s more; "
            f"skipping {len(targets)} detail fetch(es)"
        )
        targets = []
    else:
        print(
            f"[Upwork] detail cache hits {cache_hits}/{len(upwork_jobs)}; "
            f"fetching {len(targets)} new detail page(s) "
            f"(budget={detail_budget}, deferred={skipped_due_budget})"
        )

    abort = {"flag": False}
    blocked_streak = {"count": 0}
    scraped = {}

    if targets:
        semaphore = asyncio.Semaphore(UPWORK_DETAIL_CONCURRENCY)
        async with upwork_session() as session:
            tasks = [
                asyncio.create_task(detail_worker(session, job, semaphore, abort=abort))
                for job in targets
            ]
            processed = 0
            for future in asyncio.as_completed(tasks):
                result = await future
                scraped[result.get("Link") or ""] = result

                ok = not (result.get("DetailBlocked") or result.get("DetailError"))
                if ok:
                    blocked_streak["count"] = 0
                else:
                    blocked_streak["count"] += 1
                    if blocked_streak["count"] >= UPWORK_BLOCK_STREAK_LIMIT and not abort["flag"]:
                        abort["flag"] = True
                        cache["cooldown_until"] = time.time() + UPWORK_BLOCK_COOLDOWN_SECONDS
                        print(
                            f"[Upwork Detail] {blocked_streak['count']} consecutive blocked/failed details; "
                            f"pausing detail enrichment for {UPWORK_BLOCK_COOLDOWN_SECONDS}s."
                        )

                processed += 1
                if processed % 5 == 0 or processed == len(targets):
                    successful = sum(
                        1 for item in scraped.values()
                        if not (item.get("DetailBlocked") or item.get("DetailError"))
                    )
                    print(f"[Upwork Detail] {processed}/{len(targets)} processed, {successful} usable")

        # merge enriched back into upwork_jobs list by identity
        for i, job in enumerate(upwork_jobs):
            link = canonical_url(job.get("Link", ""))
            if link in scraped:
                upwork_jobs[i] = scraped[link]

    # Persist cache (including any new successful details).
    for job in upwork_jobs:
        _remember_upwork_detail(job, cache)

    if abort.get("flag") and not cache.get("cooldown_until"):
        cache["cooldown_until"] = time.time() + UPWORK_BLOCK_COOLDOWN_SECONDS
    save_upwork_detail_cache(cache)

    # Rebuild original jobs list with updated upwork jobs (preserve non-upwork if any)
    out = []
    replaced = list(upwork_jobs)
    idx = 0
    for job in jobs:
        if str(job.get("Platform") or "") == "Upwork":
            if idx < len(replaced):
                out.append(replaced[idx])
                idx += 1
            else:
                out.append(job)
        else:
            out.append(job)
    return out


async def detail_worker(session, job, semaphore, abort=None):
    # Same guard as old monolith: once a block streak is detected, skip
    # remaining detail fetches and keep card data.
    if abort is not None and abort.get("flag"):
        return job

    url = job.get("Link") or job.get("url") or ""
    response, error = await fetch_upwork(
        session,
        url,
        semaphore,
        pacing=UPWORK_DETAIL_PACING,
        abort=abort,
    )

    if response is None:
        return handle_upwork_detail_failure(job, error)

    return parse_upwork_detail(job, response)


if __name__ == "__main__":
    asyncio.run(run())

