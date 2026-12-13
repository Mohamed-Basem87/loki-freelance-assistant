"""Inline detail-page enrichment for RTJobs Telegram jobs.

An RTJobs post carries only a title, company and a hidden marketplace
link -- no description. LinkedIn/Wuzzuf detail pages do carry one, so
this service fetches it before classification.

The page parsers are the SAME functions the direct LinkedIn/Wuzzuf
scrapers use (``scraper.linkedin_scraper`` / ``scraper.wuzzuf_scraper``),
lazy-imported inside the fetch call so scrapling/curl_cffi is never
imported at application startup.

A blocked, rate-limited or timed-out page is not a job description: no
description is fabricated. Instead the message is held for a bounded
number of attempts (``DetailEnrichmentPendingError`` keeps the Telegram
watermark where it is) and only then processed title-only, so one
permanently unavailable page can never stall a sector channel forever.
"""
import asyncio
import os
import re
from collections import OrderedDict

DEFAULT_MAX_ATTEMPTS = 5
DEFAULT_TIMEOUT_SECONDS = 25.0
DEFAULT_CONCURRENCY = 4

# Bound the in-memory attempt bookkeeping. Entries are dropped on a
# successful fetch; a title-only fallback stays at the cap so later
# retries do not re-fetch a page that is already known to be blocked.
_MAX_TRACKED_JOBS = 5000

# (identity_source, job_id) -> consecutive failed fetch attempts.
_attempts = OrderedDict()
_semaphore = None
_semaphore_loop = None


class DetailEnrichmentPendingError(RuntimeError):
    """Raised when a detail page must be retried before the job is processed."""


def _positive_int_env(name, default):
    raw = (os.getenv(name, "") or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _positive_float_env(name, default):
    raw = (os.getenv(name, "") or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _max_attempts():
    return _positive_int_env("RTJOBS_DETAIL_MAX_ATTEMPTS", DEFAULT_MAX_ATTEMPTS)


def _timeout_seconds():
    return _positive_float_env(
        "RTJOBS_DETAIL_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS
    )


def _get_semaphore():
    """One process-wide fetch bound, re-created if the loop changes.

    ``asyncio.Semaphore`` binds to the running loop on first contention;
    recreating on a loop change keeps tests (and a fresh event loop after
    a reconnect) from reusing a semaphore attached to a dead loop.
    """
    global _semaphore, _semaphore_loop
    loop = asyncio.get_running_loop()
    if _semaphore is None or _semaphore_loop is not loop:
        _semaphore = asyncio.Semaphore(
            _positive_int_env("RTJOBS_DETAIL_CONCURRENCY", DEFAULT_CONCURRENCY)
        )
        _semaphore_loop = loop
    return _semaphore


def _job_key(identity_source, job_id):
    return (str(identity_source), str(job_id))


def _record_attempt(key):
    count = _attempts.pop(key, 0) + 1
    _attempts[key] = count
    while len(_attempts) > _MAX_TRACKED_JOBS:
        _attempts.popitem(last=False)
    return count


def _clear_attempts(key):
    _attempts.pop(key, None)


def reset_state():
    """Drop in-memory attempt state (test/ops helper)."""
    global _semaphore, _semaphore_loop
    _attempts.clear()
    _semaphore = None
    _semaphore_loop = None


def _linkedin_job_id(url):
    match = re.search(r"/jobs/view/(\d+)", url or "")
    return match.group(1) if match else ""


async def _fetch_linkedin_detail(job, url):
    from scraper.linkedin_scraper import fetch_linkedin_detail, linkedin_session

    detail_job = dict(job)
    detail_job["Link"] = url
    detail_job["JobID"] = _linkedin_job_id(url)

    async with linkedin_session() as session:
        return await fetch_linkedin_detail(detail_job, session, _get_semaphore())


async def _fetch_wuzzuf_detail(job, url):
    from scrapling.fetchers import FetcherSession

    from scraper.common import HTTP_RETRIES, HTTP_RETRY_DELAY, HTTP_TIMEOUT
    from scraper.wuzzuf_scraper import fetch_wuzzuf_detail

    detail_job = dict(job)
    detail_job["Link"] = url

    async with FetcherSession(
        impersonate="chrome",
        timeout=HTTP_TIMEOUT,
        retries=HTTP_RETRIES,
        retry_delay=HTTP_RETRY_DELAY,
        follow_redirects="safe",
    ) as session:
        return await fetch_wuzzuf_detail(detail_job, session, _get_semaphore())


async def _fetch_detail_page(job, url, origin):
    """Fetch + parse one detail page using the existing scraper helpers."""
    if origin == "linkedin":
        return await _fetch_linkedin_detail(job, url)
    if origin == "wuzzuf":
        return await _fetch_wuzzuf_detail(job, url)
    return None


def _description_from(parsed):
    if not parsed:
        return ""
    if parsed.get("DetailBlocked") or parsed.get("DetailError"):
        return ""
    return str(parsed.get("Description") or "").strip()


async def enrich_job_detail(job, *, identity_source, job_id):
    """Fill ``job["description"]`` from the RTJobs hidden link's page.

    Returns the job on success or after the attempt cap. Raises
    ``DetailEnrichmentPendingError`` while a transient page failure should
    still be retried; the caller must not create a durable row or advance
    the Telegram watermark in that case.
    """
    url = str(job.get("url") or "").strip()
    origin = str(job.get("source") or "").strip().lower()
    if origin not in ("linkedin", "wuzzuf") or not url:
        return job

    key = _job_key(identity_source, job_id)
    error = ""
    parsed = None

    try:
        parsed = await asyncio.wait_for(
            _fetch_detail_page(job, url, origin),
            timeout=_timeout_seconds(),
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"

    description = _description_from(parsed)
    if description:
        _clear_attempts(key)
        job["description"] = description
        title = str(job.get("title") or parsed.get("Title") or "").strip()
        job["raw_text"] = f"{title}\n\n{description}" if title else description
        if not job.get("company") and parsed.get("Company"):
            job["company"] = parsed["Company"]
        return job

    attempts = _record_attempt(key)
    max_attempts = _max_attempts()
    if attempts < max_attempts:
        detail = f" ({error})" if error else ""
        raise DetailEnrichmentPendingError(
            f"RTJobs detail page for {url} failed on attempt "
            f"{attempts}/{max_attempts}{detail}; holding the message for retry."
        )

    print(
        f"[RTJOBS] Detail page unavailable after {attempts} attempt(s); "
        f"processing title-only: {url}"
        + (f" ({error})" if error else "")
    )
    return job
