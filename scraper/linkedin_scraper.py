"""LinkedIn guest-search and detail scraper."""
import asyncio
import re
from urllib.parse import quote, urljoin, urlparse

from scrapling.parser import Selector
from curl_cffi.requests import AsyncSession as CurlCffiAsyncSession

try:
    from .common import (
        HTTP_TIMEOUT,
        absolute_url, canonical_url, clean_text, deduplicate_jobs,
        extract_jsonld_jobposting, fetch_detail_with_backoff,
        filter_before_details, get_attr, record_rate_limit,
        retry_after_seconds, run_platform_pipeline,
        scraper_data_file, strip_html_tags,
    )
except ImportError:  # direct execution: python scraper/linkedin_scraper.py
    from common import (
        HTTP_TIMEOUT,
        absolute_url, canonical_url, clean_text, deduplicate_jobs,
        extract_jsonld_jobposting, fetch_detail_with_backoff,
        filter_before_details, get_attr, record_rate_limit,
        retry_after_seconds, run_platform_pipeline,
        scraper_data_file, strip_html_tags,
    )

LINKEDIN_PER_PAGE = 10
MAX_LINKEDIN_PAGES = 3
LINKEDIN_SORT_BY = "DD"
LINKEDIN_TIME_POSTED_RANGE = "r86400"
LINKEDIN_DETAIL_MAX_PER_RUN = 15
LINKEDIN_SEARCH_CONCURRENCY = 3
LINKEDIN_DETAIL_CONCURRENCY = 2
LINKEDIN_DETAIL_PACING = 1.5
LINKEDIN_BASE = "https://www.linkedin.com"
LINKEDIN_GUEST_SEARCH = f"{LINKEDIN_BASE}/jobs-guest/jobs/api/seeMoreJobPostings/search"
LINKEDIN_GUEST_DETAIL = f"{LINKEDIN_BASE}/jobs-guest/jobs/api/jobPosting"
LOCATION = "Egypt"
KEYWORD = None
OUTPUT_FILE = scraper_data_file("linkedin_jobs.json")
SEEN_STATE_FILE = scraper_data_file("linkedin_seen_jobs_state.json")

class _LinkedInResponse:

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
        self.text = raw.text
        self.body = raw.content
        self.headers = getattr(raw, "headers", None)
        self._selector = None

    def css(self, query):

        if self._selector is None:

            self._selector = Selector(
                content=self.text or "",
                url=self.url,
            )

        return self._selector.css(query)


def linkedin_session():
    """
    Single spot that creates LinkedIn's HTTP client. If curl_cffi ever
    needs swapping again, this is the only place to change.
    """

    return CurlCffiAsyncSession()


async def linkedin_get(
    session,
    url,
    retries=0,
    retry_delay=0.5,
    allowed_redirect_hosts=None,
):
    """
    Shared adapter for LinkedIn search + detail requests, used by
    fetch_linkedin_search_page() and fetch_detail_with_backoff() so
    both go through the same client and any future re-test is one spot.
    """

    attempt = 0

    last_exc = None

    while attempt <= retries:

        try:

            if allowed_redirect_hosts is None:
                raw = await session.get(
                    url,
                    impersonate="chrome",
                    timeout=HTTP_TIMEOUT,
                    allow_redirects=True,
                )
            else:
                current_url = url
                for _ in range(6):
                    raw = await session.get(
                        current_url,
                        impersonate="chrome",
                        timeout=HTTP_TIMEOUT,
                        allow_redirects=False,
                    )
                    if raw.status_code not in (301, 302, 303, 307, 308):
                        break
                    location = (getattr(raw, "headers", {}) or {}).get("Location")
                    if not location:
                        break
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
                        or not any(
                        host == allowed or host.endswith("." + allowed)
                        for allowed in allowed_redirect_hosts
                        )
                    ):
                        raise ValueError("LinkedIn detail redirect left the allow-listed host")
                    current_url = target
                else:
                    raise ValueError("Too many LinkedIn detail redirects")

            return _LinkedInResponse(
                raw
            )

        except Exception as exc:

            last_exc = exc

            attempt += 1

            if attempt <= retries:

                await asyncio.sleep(
                    retry_delay
                )

    raise last_exc


def build_linkedin_search_url(
    keyword=None,
    location="Egypt",
    start=0
):

    params = []

    if keyword:

        params.append(
            f"keywords={quote(keyword)}"
        )

    if location:

        params.append(
            f"location={quote(location)}"
        )

    # NEWEST FIRST: LinkedIn's guest seeMoreJobPostings/search endpoint
    # (which LINKEDIN_GUEST_SEARCH points at) honors both of these -
    # confirmed against LinkedIn's own jobs/search UI query params and
    # multiple independent guest-API scrapers built on this exact
    # endpoint. Without them the endpoint defaults to "R" (relevance),
    # which is a stable ranking unrelated to posting time - the same
    # failure mode described for Wuzzuf, but here it's a documented,
    # verifiable fix rather than a guess.
    params.append(
        f"sortBy={LINKEDIN_SORT_BY}"
    )

    params.append(
        f"f_TPR={LINKEDIN_TIME_POSTED_RANGE}"
    )

    params.append(
        f"start={start}"
    )

    return (
        f"{LINKEDIN_GUEST_SEARCH}"
        f"?{'&'.join(params)}"
    )


def extract_linkedin_jobs(
    response
):

    # Guest endpoint returns job-card <li>s.
    cards = (
        response.css(
            "li"
        )
    )

    jobs = []

    for card in cards:

        # ----------------------------------------------------
        # TITLE
        # ----------------------------------------------------

        title_nodes = (
            card.css(
                "[class*='_title']"
            )
            or card.css(
                ".base-search-card__title"
            )
        )

        title = ""

        if title_nodes:

            title = clean_text(
                title_nodes[0].text
            )

        # ----------------------------------------------------
        # URL
        # ----------------------------------------------------

        link = ""

        link_nodes = (
            card.css(
                "a[href*='/jobs/view/']"
            )
            or card.css(
                "a[class*='_full-link']"
            )
        )

        if link_nodes:

            href = get_attr(
                link_nodes[0],
                "href"
            )

            if href:

                link = canonical_url(
                    absolute_url(
                        LINKEDIN_BASE,
                        href
                    )
                )

        if not link:
            continue

        # ----------------------------------------------------
        # COMPANY
        # ----------------------------------------------------

        company_nodes = (
            card.css(
                "[class*='_subtitle']"
            )
            or card.css(
                ".base-search-card__subtitle"
            )
        )

        company = "N/A"

        if company_nodes:

            company = clean_text(
                company_nodes[0].text
            )

        # ----------------------------------------------------
        # LOCATION
        # ----------------------------------------------------

        location_nodes = (
            card.css(
                "[class*='_location']"
            )
            or card.css(
                ".job-search-card__location"
            )
        )

        location = LOCATION

        if location_nodes:

            location = clean_text(
                location_nodes[0].text
            )

        # ----------------------------------------------------
        # DATE
        # ----------------------------------------------------

        date_nodes = (
            card.css(
                "time"
            )
            or card.css(
                "[class*='listdate']"
            )
        )

        posted = "N/A"

        if date_nodes:

            posted = clean_text(
                date_nodes[0].text
            )

        # ----------------------------------------------------
        # JOB ID
        # ----------------------------------------------------

        job_id = extract_linkedin_job_id(
            link
        )

        jobs.append({

            "Platform":
                "LinkedIn",

            "Title":
                title or "N/A",

            "Company":
                company or "N/A",

            "Location":
                location or LOCATION,

            "Posted":
                posted,

            "Link":
                link,

            "JobID":
                job_id,

            "CardText":
                clean_text(card.text),
        })

    return jobs


def extract_linkedin_job_id(
    url
):

    if not url:
        return ""

    match = re.search(
        r"-(\d+)(?:/)?$",
        url
    )

    if match:
        return match.group(1)

    # Some URLs may end in an ID without a hyphen.
    match = re.search(
        r"/(\d+)$",
        url
    )

    if match:
        return match.group(1)

    return ""


async def fetch_linkedin_search_page(
    session,
    start
):

    url = build_linkedin_search_url(
        keyword=KEYWORD,
        location=LOCATION,
        start=start
    )

    try:

        response = await linkedin_get(
            session,
            url,
            retries=1,
            retry_delay=0.5,
        )

        if response.status in (401, 403, 429):
            record_rate_limit(
                "LinkedIn", response.status,
                retry_after_seconds(response),
                f"HTTP {response.status} on search",
            )
            return {
                "start": start,
                "url": response.url,
                "status": response.status,
                "jobs": [],
            }

        return {
            "start":
                start,

            "url":
                response.url,

            "status":
                response.status,

            "jobs":
                extract_linkedin_jobs(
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

            "error":
                (
                    f"{type(exc).__name__}: "
                    f"{exc}"
                ),
        }


async def scrape_linkedin():

    print("\n" + "=" * 70)
    print("LINKEDIN SEARCH")
    print("=" * 70)

    all_jobs = []

    seen_urls = set()

    seen_signatures = set()

    async with linkedin_session() as session:

        start = 0

        page_number = 1

        while True:

            if (
                MAX_LINKEDIN_PAGES
                is not None
                and
                page_number >
                MAX_LINKEDIN_PAGES
            ):

                print(
                    "[LinkedIn] "
                    f"Reached max_pages="
                    f"{MAX_LINKEDIN_PAGES}"
                )

                break

            result = (
                await fetch_linkedin_search_page(
                    session,
                    start
                )
            )

            jobs = result[
                "jobs"
            ]

            print(
                f"[LinkedIn] "
                f"Page {page_number} "
                f"| start={start} "
                f"| jobs={len(jobs)}"
            )

            if not jobs:

                print(
                    "[LinkedIn] "
                    "No jobs returned."
                )

                break

            # ------------------------------------------------
            # PAGE DUPLICATION DETECTION
            # ------------------------------------------------

            signature = tuple(
                sorted(
                    job["Link"]
                    for job in jobs
                    if job.get("Link")
                )
            )

            if (
                signature
                in seen_signatures
            ):

                print(
                    "[LinkedIn] "
                    "Repeated page detected."
                )

                break

            seen_signatures.add(
                signature
            )

            # ------------------------------------------------
            # ADD JOBS
            # ------------------------------------------------

            new_count = 0

            for job in jobs:

                link = job["Link"]

                if link in seen_urls:
                    continue

                seen_urls.add(link)

                all_jobs.append(
                    job
                )

                new_count += 1

            print(
                f"[LinkedIn] "
                f"New={new_count} "
                f"| Total={len(all_jobs)}"
            )

            # ------------------------------------------------
            # LAST PAGE
            # ------------------------------------------------

            if len(jobs) < LINKEDIN_PER_PAGE:

                print(
                    "[LinkedIn] "
                    "Short page detected."
                )

                break

            # Guest endpoint uses 10-job offsets.
            start += LINKEDIN_PER_PAGE
            page_number += 1

            # Do not hammer LinkedIn.
            await asyncio.sleep(
                0.5
            )

    print(
        f"\n[LinkedIn] "
        f"FINAL UNIQUE: "
        f"{len(all_jobs)}"
    )

    return all_jobs


def linkedin_detail_url(
    job_id
):

    return (
        f"{LINKEDIN_GUEST_DETAIL}"
        f"/{job_id}"
    )


def parse_linkedin_detail(
    job,
    response
):

    try:

        # ----------------------------------------------------
        # DESCRIPTION
        # ----------------------------------------------------

        description_nodes = (
            response.css(
                "[class*='description'] "
                "> section > div"
            )
            or response.css(
                ".show-more-less-html__markup"
            )
            or response.css(
                ".description__text"
            )
            # NOTE: a "loosest" fallback selector
            # (any [class*='description'] container) was tried here
            # and REVERTED. It matched unrelated elements whose class
            # merely happened to contain the word "description" (seen
            # in production as one-line ad-copy snippets and literal
            # "-" placeholders instead of real job descriptions), and
            # because it's part of this `or` chain it short-circuited
            # BEFORE the JSON-LD fallback below could run - so it was
            # actively worse than leaving `description_nodes` empty
            # and falling through. Do not re-add a selector here
            # without verifying against a real captured page first.
        )

        description = ""

        if description_nodes:

            # NOTE: was `clean_text(description_nodes[0].text)`.
            # `.text` on a scrapling Selector node only returns that
            # node's own DIRECT text, not descendant text - and this
            # markup nests the actual content inside child <p>/<li>/
            # <strong> tags with no direct text on the matched div
            # itself. That made `.text` come back as pure whitespace
            # (confirmed against real captured pages: 11-30 chars of
            # blank space) even though the real content - thousands
            # of characters - was sitting one level deeper. This was
            # silently producing empty descriptions on jobs whose
            # page/selectors were otherwise working correctly.
            # `.get_all_text()` walks descendants and got the real
            # content (3,010 / 5,149 chars on the two confirmed
            # cases). strip_html_tags() (not just clean_text()) as a
            # safety net in case any markup slips into the joined text.
            description = strip_html_tags(
                description_nodes[0].get_all_text()
            )

        # ----------------------------------------------------
        # CRITERIA
        # ----------------------------------------------------

        criteria = []

        criteria_nodes = (
            response.css(
                "[class*='_job-criteria-list']"
            )
            or response.css(
                ".description__job-criteria-item"
            )
        )

        for node in criteria_nodes:

            # Same `.text`-only-grabs-direct-children issue as the
            # description above - these criteria items nest their
            # actual label/value text inside child spans, so `.text`
            # returned blank for every item on the same sampled pages.
            text = clean_text(
                node.get_all_text()
            )

            if text:

                criteria.append(
                    text
                )

        # ----------------------------------------------------
        # FULL TEXT FALLBACK
        # ----------------------------------------------------

        full_text = ""

        try:

            full_text = clean_text(
                response.text
            )

        except Exception:

            pass

        # If the known selectors didn't turn up a description (page
        # layout variant, A/B test, etc.), fall back to any embedded
        # JobPosting JSON-LD rather than leaving it empty.

        if not description:

            structured = extract_jsonld_jobposting(
                response
            )

            if structured and structured.get("description"):
                description = structured["description"]

        # ----------------------------------------------------
        # LOGIN-WALL / BLOCKED-RESPONSE DETECTION
        # ----------------------------------------------------
        # A confirmed source of empty LinkedIn descriptions in
        # production: the archived rows had desc_len=0 even though a
        # live re-fetch of the same client/IP/impersonation returned
        # a fully populated page. The description selectors and the
        # JSON-LD fallback above are correct for a normal guest page -
        # they just have nothing to select on an authwall/consent/
        # redirect variant. Flag that case explicitly instead of
        # silently recording description="", so downstream tooling
        # can tell "genuinely no description" apart from "blocked
        # response, worth retrying on a later run" and can choose not
        # to mark the job as seen.

        looks_blocked = (
            not description
            and (
                "authwall" in full_text.lower()
                or "join now to see" in full_text.lower()
                or "sign in to view" in full_text.lower()
                or len(full_text) < 500
            )
        )

        if looks_blocked:

            print(
                "[LinkedIn] Empty description looks like a "
                "login-wall/blocked response, not a real empty "
                f"posting: {job.get('Link', '')}"
            )

        job["Description"] = (
            description
        )

        job["JobCriteria"] = (
            criteria
        )

        job["FullText"] = (
            full_text
        )

        job["DetailBlocked"] = (
            looks_blocked
        )

        job["DetailStatus"] = (
            response.status
        )

        job["DetailFetcher"] = (
            "HTTP"
        )

    except Exception as exc:

        job["Description"] = ""

        job["JobCriteria"] = []

        job["DetailError"] = (
            f"{type(exc).__name__}: "
            f"{exc}"
        )

    return job


async def _request_detail(session, url, allowed_redirect_hosts=None):
    return await linkedin_get(
        session, url, allowed_redirect_hosts=allowed_redirect_hosts
    )


async def fetch_linkedin_detail(job, session, semaphore, allowed_redirect_hosts=None):
    job_id = job.get("JobID") or extract_linkedin_job_id(job.get("Link", ""))
    if not job_id:
        job["DetailError"] = "Could not determine LinkedIn job ID"
        job["Description"] = ""
        return job
    job["JobID"] = job_id
    async def request(session, url):
        return await _request_detail(session, url, allowed_redirect_hosts)

    response, error = await fetch_detail_with_backoff(
        session, linkedin_detail_url(job_id), "LinkedIn", semaphore,
        request, pacing=LINKEDIN_DETAIL_PACING,
    )
    if response is None:
        job["DetailError"] = error or "Unknown detail error"
        job["Description"] = ""
        return job
    return parse_linkedin_detail(job, response)


async def scrape_linkedin_details(jobs):
    jobs = jobs[:LINKEDIN_DETAIL_MAX_PER_RUN]
    if not jobs:
        return []
    if len(jobs) < LINKEDIN_DETAIL_MAX_PER_RUN:
        print(f"[LinkedIn] Detail-crawling {len(jobs)} discovered jobs.")
    semaphore = asyncio.Semaphore(LINKEDIN_DETAIL_CONCURRENCY)
    async with linkedin_session() as session:
        tasks = [asyncio.create_task(fetch_linkedin_detail(job, session, semaphore)) for job in jobs]
        results = []
        for task in asyncio.as_completed(tasks):
            results.append(await task)
            if len(results) % 10 == 0 or len(results) == len(jobs):
                success_count = sum(not job.get("DetailError") and not job.get("DetailBlocked") for job in results)
                print(f"[LinkedIn Detail] {len(results)}/{len(jobs)} | OK={success_count}")
        return results


async def run():
    return await run_platform_pipeline(
        "LinkedIn", scrape_linkedin, scrape_linkedin_details,
        OUTPUT_FILE, SEEN_STATE_FILE,
    )


if __name__ == "__main__":
    asyncio.run(run())
