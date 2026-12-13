"""Wuzzuf search and detail scraper."""
import asyncio
import json
import re
from math import ceil
from urllib.parse import quote, urljoin, urlparse

from scrapling.fetchers import FetcherSession

try:
    from .common import (
        HTTP_RETRIES, HTTP_RETRY_DELAY, HTTP_TIMEOUT,
        absolute_url, canonical_url,
        clean_text, deduplicate_jobs, extract_jsonld_jobposting,
        fetch_detail_with_backoff,
        filter_before_details, get_attr, record_rate_limit,
        retry_after_seconds, run_platform_pipeline,
        scraper_data_file, strip_html_tags,
    )
except ImportError:  # direct execution: python scraper/wuzzuf_scraper.py
    from common import (
        HTTP_RETRIES, HTTP_RETRY_DELAY, HTTP_TIMEOUT,
        absolute_url, canonical_url,
        clean_text, deduplicate_jobs, extract_jsonld_jobposting,
        fetch_detail_with_backoff, filter_before_details, get_attr,
        record_rate_limit, retry_after_seconds, run_platform_pipeline,
        scraper_data_file, strip_html_tags,
    )

WUZZUF_PER_PAGE = 15
MAX_WUZZUF_PAGES = 3
WUZZUF_SEARCH_CONCURRENCY = 8
WUZZUF_DETAIL_CONCURRENCY = 20
WUZZUF_BASE = "https://wuzzuf.net"
LOCATION = "Egypt"
KEYWORD = None
OUTPUT_FILE = scraper_data_file("wuzzuf_jobs.json")
SEEN_STATE_FILE = scraper_data_file("wuzzuf_seen_jobs_state.json")

def extract_wuzzuf_embedded_state(response):
    """
    Wuzzuf job pages do NOT embed JSON-LD (confirmed: 0/45 sampled
    pages had a JobPosting script). The DOM itself is also unusable
    for a text-node fallback selector - the server-rendered
    `<div class="css-n7fcne">` job-description container's text IS
    present, but only reliably so on some page variants; the sturdier
    source across page variants is the client-side React state blob
    Wuzzuf inlines for hydration:

        <script> (function(){
            var Wuzzuf = window.Wuzzuf = window.Wuzzuf || {};
            ...
            Wuzzuf.initialStoreState = { ... big JSON ... };
            Wuzzuf.serverRenderedURL = "/jobs/p/<slug>";
            ...
        })(); </script>

    `initialStoreState.entities.job.collection` is a dict of ALL jobs
    referenced on the page (the viewed job PLUS its "Similar Jobs"
    sidebar entries), keyed by job UUID. To identify which entry is
    the job actually being viewed, we use (in order):

      1. `initialStoreState.jobPage.similarJobs` - its only top-level
         key IS the viewed job's own ID (confirmed: the value under
         that key holds the *other* jobs' ids as
         `similar.ids`/`featured.ids`, i.e. the sidebar). This needs
         no URL parsing at all and is robust to page variants (e.g.
         confidential/hidden-title postings) where the visible URL
         or the job's "uri" attribute may not line up with
         `serverRenderedURL` the way a normal listing does.
      2. Fallback: match `serverRenderedURL` against each candidate
         job's own "uri" attribute (works for the common case, but
         was observed to miss on at least one hidden-title/
         confidential job page).
      3. Fallback: if there's exactly one job in the collection at
         all, use it.

    Once found, we read that job's
    `attributes.userContentTranslations.description.en` - already
    plain text (no HTML tags at all), not just HTML-stripped. This
    is the actual quality-of-service description text an applicant
    would read, not page chrome.

    Falls back to `attributes.description` (HTML, run through
    strip_html_tags) if the translation block is missing.

    Returns a dict with any of "title", "description", "company"
    that were found, or None if the state blob isn't present/parseable
    or no matching job entry is found.
    """

    try:
        html_text = response.body.decode("utf-8", "ignore")
    except Exception:
        try:
            html_text = response.text
        except Exception:
            return None

    if not html_text:
        return None

    marker = re.search(
        r"Wuzzuf\.initialStoreState\s*=\s*",
        html_text
    )

    if not marker:
        return None

    decoder = json.JSONDecoder()

    try:
        state, _ = decoder.raw_decode(
            html_text,
            marker.end()
        )
    except Exception:
        return None

    try:
        jobs = state["entities"]["job"]["collection"]
    except Exception:
        return None

    if not jobs:
        return None

    target_attrs = None

    # Method 1: jobPage.similarJobs top-level key = viewed job's ID.
    try:
        similar_jobs_keys = list(
            state.get("jobPage", {})
            .get("similarJobs", {})
            .keys()
        )
    except Exception:
        similar_jobs_keys = []

    for candidate_id in similar_jobs_keys:

        if candidate_id in jobs:
            target_attrs = jobs[candidate_id].get(
                "attributes", {}
            )
            break

    # Method 2: match serverRenderedURL against each job's own "uri".
    if target_attrs is None:

        server_url_match = re.search(
            r'Wuzzuf\.serverRenderedURL\s*=\s*"([^"]+)"',
            html_text
        )

        server_url = (
            server_url_match.group(1)
            if server_url_match
            else ""
        )

        for job_entry in jobs.values():

            attrs = job_entry.get("attributes", {})
            uri = attrs.get("uri", "")

            if (
                uri
                and server_url
                and uri.lstrip("/") in server_url.lstrip("/")
            ):
                target_attrs = attrs
                break

    # Method 3: sole entry in the collection.
    if target_attrs is None and len(jobs) == 1:
        target_attrs = next(iter(jobs.values())).get("attributes", {})

    if target_attrs is None:
        return None

    result = {}

    if target_attrs.get("title"):
        result["title"] = clean_text(target_attrs["title"])

    translated_description = (
        target_attrs.get("userContentTranslations", {})
        .get("description", {})
        .get("en")
    )

    if translated_description:
        result["description"] = clean_text(translated_description)
    elif target_attrs.get("description"):
        result["description"] = strip_html_tags(
            target_attrs["description"]
        )

    return result if result else None


def build_wuzzuf_search_url(
    keyword=None,
    start=0
):

    # NOTE ON "NEWEST FIRST" FOR WUZZUF:
    # Unlike LinkedIn's guest API (documented sortBy/f_TPR params),
    # wuzzuf.net/search/jobs/ does not expose a public, documented
    # "sort by date" query parameter. Checked wuzzuf.net directly plus
    # every third-party Wuzzuf scraper's documented inputs; none
    # reference a URL-level sort/date param - their "recent" filters
    # are implemented by scraping normally and filtering client-side
    # on the posted date, not via a query string. Adding a made-up
    # param here (e.g. "sort=date") would silently be ignored by the
    # server, which is exactly the failure mode this fix needs to
    # avoid. See scrape_wuzzuf() / the Posted-field extraction below
    # for the actual fix: instrumenting the real posted date per job
    # so staleness can be measured, plus persistent seen-job tracking
    # across polls so "new" is computed from history, not from
    # assuming the page order changes.

    params = []

    if keyword:

        params.append(
            f"q={quote(keyword)}"
        )

    if start > 0:

        params.append(
            f"start={start}"
        )

    query = "&".join(
        params
    )

    if query:

        return (
            f"{WUZZUF_BASE}/search/jobs/"
            f"?{query}"
        )

    return (
        f"{WUZZUF_BASE}/search/jobs/"
    )


def extract_wuzzuf_total(
    response
):

    try:

        body = response.body.decode(
            "utf-8",
            "ignore"
        )

    except Exception:

        return None

    patterns = [
        r"Showing\s+\d+\s*-\s*\d+\s+of\s+([\d,]+)",
        r"showing\s+\d+\s*-\s*\d+\s+of\s+([\d,]+)",
    ]

    for pattern in patterns:

        match = re.search(
            pattern,
            body,
            re.I
        )

        if match:

            try:

                return int(
                    match.group(1)
                    .replace(
                        ",",
                        ""
                    )
                )

            except Exception:

                pass

    return None


def extract_wuzzuf_jobs(
    response
):

    cards = response.css(
        "div.css-pkv5jc"
    )

    jobs = []

    for card in cards:

        # ----------------------------------------------------
        # TITLE
        # ----------------------------------------------------

        title_nodes = (
            card.css("h2 a")
            or card.css("h2")
        )

        title = ""

        if title_nodes:

            title = clean_text(
                title_nodes[0].text
            )

        if not title:
            continue

        # ----------------------------------------------------
        # LINK
        # ----------------------------------------------------

        link = ""

        if title_nodes:

            href = get_attr(
                title_nodes[0],
                "href"
            )

            if href:

                link = canonical_url(
                    absolute_url(
                        WUZZUF_BASE,
                        href
                    )
                )

        if not link:

            for node in card.css(
                "a[href]"
            ):

                href = get_attr(
                    node,
                    "href"
                )

                if not href:
                    continue

                full = absolute_url(
                    WUZZUF_BASE,
                    href
                )

                if (
                    "/jobs/"
                    in full
                    or "/internship/"
                    in full
                ):

                    link = canonical_url(
                        full
                    )

                    break

        if not link:
            continue

        # ----------------------------------------------------
        # COMPANY
        # ----------------------------------------------------

        company_nodes = card.css(
            "a.css-17s97q8, "
            "span.css-17s97q8, "
            "div.css-d7j1kk a, "
            "a.css-o171kl"
        )

        company = "N/A"

        if company_nodes:

            company = clean_text(
                company_nodes[0].text
            )

        # ----------------------------------------------------
        # CARD TEXT
        # ----------------------------------------------------

        card_text = clean_text(
            card.text
        )

        # ----------------------------------------------------
        # POSTED DATE (diagnostic - was previously not captured
        # for Wuzzuf at all, even though the site shows a relative
        # "posted X days/hours ago" label on every card). Parsed
        # from card_text via regex rather than a hashed CSS class,
        # since Wuzzuf's build-generated class names (e.g.
        # "css-pkv5jc") change across frontend deploys and a wrong
        # guess would just silently fall back to "N/A" - same as
        # today, no regression, but a real fix when it matches.
        # This lets you empirically confirm/refute the "stale top
        # list" theory across successive polls instead of guessing.
        # ----------------------------------------------------

        posted_match = re.search(
            r"\b(\d+|a|an)\s+"
            r"(minute|hour|day|week|month)s?\s+ago\b",
            card_text,
            re.I
        )

        posted = (
            clean_text(posted_match.group(0))
            if posted_match
            else "N/A"
        )

        jobs.append({

            "Platform":
                "Wuzzuf",

            "Title":
                title,

            "Company":
                company or "N/A",

            "Location":
                LOCATION,

            "Link":
                link,

            "Posted":
                posted,

            "CardText":
                card_text,
        })

    return jobs


async def fetch_wuzzuf_page(
    session,
    start
):

    url = build_wuzzuf_search_url(
        keyword=KEYWORD,
        start=start
    )

    try:

        response = await session.get(
            url
        )

        if response.status in (401, 403, 429):
            record_rate_limit(
                "Wuzzuf", response.status,
                retry_after_seconds(response),
                f"HTTP {response.status} on search",
            )
            return {
                "start": start,
                "url": response.url,
                "status": response.status,
                "jobs": [],
                "total": None,
            }

        return {
            "start":
                start,

            "url":
                response.url,

            "status":
                response.status,

            "jobs":
                extract_wuzzuf_jobs(
                    response
                ),

            "total":
                extract_wuzzuf_total(
                    response
                ),
        }

    except Exception as exc:

        return {
            "start":
                start,

            "url":
                url,

            "status":
                None,

            "jobs":
                [],

            "total":
                None,

            "error":
                (
                    f"{type(exc).__name__}: "
                    f"{exc}"
                ),
        }


async def scrape_wuzzuf():

    print("\n" + "=" * 70)
    print("WUZZUF SEARCH")
    print("=" * 70)

    all_jobs = []

    seen_urls = set()

    async with FetcherSession(
        impersonate="chrome",
        timeout=HTTP_TIMEOUT,
        retries=HTTP_RETRIES,
        retry_delay=HTTP_RETRY_DELAY,
        follow_redirects="safe",
    ) as session:

        # ----------------------------------------------------
        # FIRST PAGE
        # ----------------------------------------------------

        first = await fetch_wuzzuf_page(
            session,
            0
        )

        total = first.get(
            "total"
        )

        print(
            f"[Wuzzuf] Page 1 | "
            f"jobs={len(first['jobs'])}"
        )

        if total:

            print(
                f"[Wuzzuf] Reported total: "
                f"{total}"
            )

        # Add first page.

        for job in first["jobs"]:

            link = job["Link"]

            if link in seen_urls:
                continue

            seen_urls.add(link)

            all_jobs.append(
                job
            )

        # ----------------------------------------------------
        # DETERMINE TOTAL PAGES
        # ----------------------------------------------------

        if total:

            total_pages = ceil(
                total /
                WUZZUF_PER_PAGE
            )

        else:

            total_pages = (
                MAX_WUZZUF_PAGES
                or 1
            )

        if (
            MAX_WUZZUF_PAGES
            is not None
        ):

            total_pages = min(
                total_pages,
                MAX_WUZZUF_PAGES
            )

        print(
            f"[Wuzzuf] Pages planned: "
            f"{total_pages}"
        )

        # ----------------------------------------------------
        # REMAINING PAGES IN PARALLEL
        # ----------------------------------------------------

        if total_pages > 1:

            semaphore = asyncio.Semaphore(
                WUZZUF_SEARCH_CONCURRENCY
            )

            async def worker(start):

                async with semaphore:

                    return await fetch_wuzzuf_page(
                        session,
                        start
                    )

            tasks = [
                asyncio.create_task(
                    worker(start)
                )
                for start in range(
                    1,
                    total_pages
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
                        "[Wuzzuf] "
                        f"Page worker failed: "
                        f"{result}"
                    )

                    continue

                start = result[
                    "start"
                ]

                page_jobs = result[
                    "jobs"
                ]

                new_count = 0

                for job in page_jobs:

                    link = job["Link"]

                    if link in seen_urls:
                        continue

                    seen_urls.add(link)

                    all_jobs.append(
                        job
                    )

                    new_count += 1

                print(
                    f"[Wuzzuf] "
                    f"start={start} | "
                    f"jobs={len(page_jobs)} | "
                    f"new={new_count}"
                )

    print(
        f"\n[Wuzzuf] FINAL UNIQUE: "
        f"{len(all_jobs)}"
    )

    return all_jobs


def parse_wuzzuf_detail(
    job,
    response
):

    try:

        # ----------------------------------------------------
        # STRUCTURED EXTRACTION ONLY - NO WHOLE-PAGE FALLBACK
        # ----------------------------------------------------
        # 1) JSON-LD JobPosting - clean and standard, but confirmed
        #    ABSENT on every sampled Wuzzuf page (0/45). Kept first
        #    in case Wuzzuf adds it later.
        # 2) The embedded React hydration state
        #    (Wuzzuf.initialStoreState) - confirmed PRESENT and the
        #    actual source of the visible job description on every
        #    sampled page. This is the real fix: the description text
        #    genuinely isn't in the server-rendered DOM or in any
        #    JSON-LD, only in this inline script's JSON blob.
        #
        # There is intentionally NO third tier that dumps the raw
        # page as a description. That fallback previously let CSS,
        # JS, nav chrome, and unrelated page content (up to hundreds
        # of KB) become a job's "Description" whenever both
        # structured extractions above missed - which fed 60k-70k
        # token payloads into the downstream LLM/guard pipeline and
        # caused Groq 413s. A failed extraction is not a job
        # description, degraded or otherwise: it's not data, so we
        # do not fabricate a substitute for it. If both structured
        # extractions fail, record it as a clean failure instead.

        structured = extract_jsonld_jobposting(
            response
        )

        if not structured or not structured.get("description"):
            structured = extract_wuzzuf_embedded_state(
                response
            )

        if structured and structured.get("description"):

            job["Description"] = structured["description"]

            if structured.get("title"):
                job["Title"] = structured["title"]

            if structured.get("company"):
                job["Company"] = structured["company"]

        else:

            job["Description"] = ""
            job["DetailError"] = (
                "Wuzzuf description extraction failed: no "
                "JSON-LD JobPosting and no usable "
                "initialStoreState job entry found. Refusing to "
                "fall back to the raw page as a description."
            )

        job["DetailStatus"] = (
            response.status
        )
        job["DetailFetcher"] = (
            "HTTP"
        )

    except Exception as exc:

        job["Description"] = ""
        job["DetailError"] = (
            f"{type(exc).__name__}: "
            f"{exc}"
        )

    return job


async def _request_detail(session, url, allowed_redirect_hosts=None):
    current_url = url
    for _ in range(6):
        response = await session.get(current_url, follow_redirects=False)
        if response.status not in (301, 302, 303, 307, 308):
            return response
        location = (getattr(response, "headers", {}) or {}).get("Location")
        if not location:
            return response
        target = urljoin(current_url, location)
        target_parts = urlparse(target)
        host = (target_parts.hostname or "").lower().rstrip(".")
        try:
            port = target_parts.port
        except ValueError:
            port = -1
        if (
            target_parts.scheme.lower() not in ("http", "https")
            or "@" in target_parts.netloc
            or (
                urlparse(current_url).scheme.lower() == "https"
                and target_parts.scheme.lower() == "http"
            )
            or port not in (None, 80 if target_parts.scheme.lower() == "http" else 443)
            or allowed_redirect_hosts is None
            or not any(
                host == allowed or host.endswith("." + allowed)
                for allowed in allowed_redirect_hosts
            )
        ):
            raise ValueError("Wuzzuf detail redirect left the allow-listed host")
        current_url = target
    raise ValueError("Too many Wuzzuf detail redirects")


async def fetch_wuzzuf_detail(job, session, semaphore, allowed_redirect_hosts=None):
    async def request(session, url):
        return await _request_detail(session, url, allowed_redirect_hosts)

    response, error = await fetch_detail_with_backoff(
        session, job["Link"], "Wuzzuf", semaphore, request
    )
    if response is None:
        job["DetailError"] = error or "Unknown detail error"
        job["Description"] = ""
        return job
    return parse_wuzzuf_detail(job, response)


async def scrape_wuzzuf_details(jobs):
    if not jobs:
        return []
    semaphore = asyncio.Semaphore(WUZZUF_DETAIL_CONCURRENCY)
    async with FetcherSession(
        impersonate="chrome", timeout=HTTP_TIMEOUT, retries=HTTP_RETRIES,
        retry_delay=HTTP_RETRY_DELAY, follow_redirects="safe",
    ) as session:
        tasks = [
            asyncio.create_task(
                fetch_wuzzuf_detail(
                    job,
                    session,
                    semaphore,
                    allowed_redirect_hosts=("wuzzuf.net",),
                )
            )
            for job in jobs
        ]
        results = []
        for task in asyncio.as_completed(tasks):
            results.append(await task)
            if len(results) % 25 == 0 or len(results) == len(jobs):
                success_count = sum(not job.get("DetailError") for job in results)
                print(f"[Wuzzuf Detail] {len(results)}/{len(jobs)} | OK={success_count}")
        return results


async def run():
    return await run_platform_pipeline(
        "Wuzzuf", scrape_wuzzuf, scrape_wuzzuf_details,
        OUTPUT_FILE, SEEN_STATE_FILE,
    )


if __name__ == "__main__":
    asyncio.run(run())
