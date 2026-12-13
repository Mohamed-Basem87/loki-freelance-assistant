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
import math
from urllib.parse import urlparse

from app.domain.telegram_links import classify_job_url

DEFAULT_MAX_ATTEMPTS = 5
DEFAULT_TIMEOUT_SECONDS = 25.0
DEFAULT_CONCURRENCY = 4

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
    except ValueError as exc:
        raise ValueError(f"{name} must be a positive integer") from exc
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _positive_float_env(name, default):
    raw = (os.getenv(name, "") or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a finite positive number") from exc
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a finite positive number")
    return value


def _max_attempts():
    return _positive_int_env("RTJOBS_DETAIL_MAX_ATTEMPTS", DEFAULT_MAX_ATTEMPTS)


def detail_concurrency():
    return _positive_int_env("RTJOBS_DETAIL_CONCURRENCY", DEFAULT_CONCURRENCY)


def validate_config():
    """Fail at composition time instead of silently masking bad RTJobs settings."""
    _max_attempts()
    _timeout_seconds()
    detail_concurrency()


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
            detail_concurrency()
        )
        _semaphore_loop = loop
    return _semaphore


def _validate_detail_url(url, origin):
    if classify_job_url(url) != origin:
        raise ValueError(f"Refusing non-allow-listed {origin} detail URL")
    parsed = urlparse(url)
    if parsed.username or parsed.password:
        raise ValueError("Refusing detail URLs containing user information")
    return parsed.hostname.lower().rstrip(".")


def reset_state():
    """Drop the loop-bound semaphore (test/ops helper)."""
    global _semaphore, _semaphore_loop
    _semaphore = None
    _semaphore_loop = None


def _linkedin_job_id(url):
    path = urlparse(url or "").path
    match = re.search(r"/jobs/view/(?:[^/?#]*-)?(\d+)(?:/|$)", path)
    return match.group(1) if match else ""


async def _fetch_linkedin_detail(job, url):
    from scraper.linkedin_scraper import fetch_linkedin_detail, linkedin_session

    detail_job = dict(job)
    detail_job["Link"] = url
    detail_job["JobID"] = _linkedin_job_id(url)

    async with linkedin_session() as session:
        return await fetch_linkedin_detail(
            detail_job,
            session,
            _get_semaphore(),
            allowed_redirect_hosts=("linkedin.com",),
        )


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
        follow_redirects=False,
    ) as session:
        return await fetch_wuzzuf_detail(
            detail_job,
            session,
            _get_semaphore(),
            allowed_redirect_hosts=("wuzzuf.net",),
        )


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


async def enrich_job_detail(job, *, identity_source, job_id, attempt_store):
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
    _validate_detail_url(url, origin)

    max_attempts = _max_attempts()
    prior_attempts = await attempt_store.get_rtjobs_detail_attempt(identity_source, job_id)
    if prior_attempts >= max_attempts:
        print(
            f"[RTJOBS] Detail page already failed {prior_attempts} time(s); "
            f"processing title-only: {url}"
        )
        return job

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
        await attempt_store.clear_rtjobs_detail_attempt(identity_source, job_id)
        job["description"] = description
        title = str(job.get("title") or parsed.get("Title") or "").strip()
        job["raw_text"] = f"{title}\n\n{description}" if title else description
        if not job.get("company") and parsed.get("Company"):
            job["company"] = parsed["Company"]
        return job

    attempts = await attempt_store.increment_rtjobs_detail_attempt(identity_source, job_id)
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
