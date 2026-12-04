"""Shared normalization, retry, and output helpers for job-board scrapers."""
import asyncio
import html as html_module
import json
import os
import random
import re
from pathlib import Path
from urllib.parse import urljoin, urlparse

LOCATION = "Egypt"
KEYWORD = None
HTTP_TIMEOUT = 20
HTTP_RETRIES = 2
HTTP_RETRY_DELAY = 1
MAX_429_RETRIES = 3
BACKOFF_429 = 4
MAX_STORED_DESCRIPTION_CHARS = 200_000

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# One in-process signal per platform for an origin rate-limit / refusal hit
# during a run. The legacy LinkedIn/Wuzzuf pipeline is driven by a single
# ``run_platform_pipeline`` call and does not expose HTTP statuses to the
# launcher, so it records the event here; the launcher reads and clears it
# afterwards and turns it into a durable cooldown. Keys are normalized to
# lowercase so a caller may pass "LinkedIn" or "linkedin".
_rate_limit_events = {}


def _rate_limit_key(platform):
    return str(platform or "").strip().lower()


def record_rate_limit(platform, status=None, retry_after=None, reason=""):
    """Remember that ``platform`` hit a rate limit / access refusal.

    ``retry_after`` is an optional server-provided delay in seconds. It is
    advisory: the launcher applies at least its own escalating cooldown so a
    zero/short header can never turn into a tight retry loop.
    """
    key = _rate_limit_key(platform)
    if not key:
        return
    try:
        delay = max(0.0, float(retry_after or 0.0))
    except (TypeError, ValueError):
        delay = 0.0
    _rate_limit_events[key] = {
        "status": status,
        "retry_after": delay,
        "reason": reason
        or ("rate-limited" if status == 429 else "access-refused"),
    }


def peek_rate_limit(platform):
    return _rate_limit_events.get(_rate_limit_key(platform))


def pop_rate_limit(platform):
    return _rate_limit_events.pop(_rate_limit_key(platform), None)


def clear_rate_limit(platform):
    _rate_limit_events.pop(_rate_limit_key(platform), None)


def retry_after_seconds(response):
    """Best-effort numeric ``Retry-After`` (seconds) from a response."""
    headers = getattr(response, "headers", None) or {}
    value = None
    for key in ("retry-after", "Retry-After"):
        try:
            value = headers.get(key)
        except AttributeError:
            value = None
        if value is not None:
            break
    if value is None:
        return 0.0
    try:
        return max(0.0, float(str(value).strip()))
    except (TypeError, ValueError):
        return 0.0


def scraper_data_dir():
    """Directory for scraper snapshots and durable cursor/seen state.

    Defaults to ``database/scraper`` under the project root. That directory
    is already the app's persisted runtime-data mount (``/app/database`` in
    the container), so state survives container recreation instead of
    living beside the code in ``/app/scraper``. Set ``SCRAPER_DATA_DIR`` to
    an absolute path (or a path relative to the project root) to override.
    """
    configured = os.environ.get("SCRAPER_DATA_DIR", "").strip()
    if configured:
        path = Path(configured).expanduser()
        return path if path.is_absolute() else PROJECT_ROOT / path
    return PROJECT_ROOT / "database" / "scraper"


def scraper_data_file(name):
    """Path to one scraper runtime artifact inside :func:`scraper_data_dir`."""
    return scraper_data_dir() / name

def clean_text(value):
    if value is None:
        return ""

    return re.sub(
        r"\s+",
        " ",
        str(value)
    ).strip()


def get_attr(node, name):
    try:
        if hasattr(node, "attrib"):
            value = node.attrib.get(name)

            if value:
                return value
    except Exception:
        pass

    try:
        if hasattr(node, "attrs"):
            value = node.attrs.get(name)

            if value:
                return value
    except Exception:
        pass

    return None


def strip_html_tags(value):

    if not value:
        return ""

    text = str(value)

    # Unescape HTML entities FIRST, before any tag-stripping. Some
    # sources (confirmed: LinkedIn's own JSON-LD JobPosting.description
    # field) double-encode - the tags themselves are entity-escaped
    # ("&lt;ul&gt;&lt;li&gt;..." rather than "<ul><li>..."). Stripping
    # tags before unescaping finds nothing to strip (there's no literal
    # "<" yet), and then unescaping afterward resurrects those entities
    # into real, now-unstripped tags - so raw "<ul><li><strong>" markup
    # was reaching stored descriptions. Unescaping first guarantees any
    # entity-encoded tags become real tags in time to be stripped below.
    text = html_module.unescape(text)

    # Remove script/style/noscript blocks WHOLESALE (tag + inner
    # content) before generic tag-stripping below. Otherwise, on a
    # whole-page fallback, the tag-only strip below turns
    # "<style>.foo{color:red}</style>" into ".foo{color:red}" -
    # CSS/JS text leaks straight into the stored description instead
    # of being removed. This showed up in production as CSS rules
    # appearing inside a job's description text.
    text = re.sub(
        r"<(script|style|noscript)\b[^>]*>.*?</\1>",
        " ",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )

    text = re.sub(
        r"<[^>]+>",
        " ",
        text
    )

    return clean_text(text)


def extract_jsonld_jobposting(response):
    """
    Look for a schema.org JobPosting embedded as JSON-LD
    (<script type="application/ld+json">). Job boards embed this for
    Google for Jobs, and it gives a clean title/description/company
    with none of the surrounding nav/footer/ad text that dumping the
    whole page carries.

    Returns a dict with any of "title", "description", "company"
    that were found, or None if no JobPosting JSON-LD is present.
    """

    try:
        script_nodes = response.css(
            "script[type='application/ld+json']"
        )
    except Exception:
        return None

    if not script_nodes:
        return None

    for node in script_nodes:

        try:
            raw = node.text
        except Exception:
            continue

        if not raw:
            continue

        try:
            data = json.loads(raw)
        except Exception:
            continue

        candidates = (
            data if isinstance(data, list) else [data]
        )

        # Some sites nest everything under "@graph".
        expanded = []

        for item in candidates:

            if isinstance(item, dict) and "@graph" in item:
                expanded.extend(item["@graph"])
            else:
                expanded.append(item)

        for item in expanded:

            if not isinstance(item, dict):
                continue

            item_type = item.get("@type", "")

            is_job = (
                "JobPosting" in item_type
                if isinstance(item_type, list)
                else item_type == "JobPosting"
            )

            if not is_job:
                continue

            result = {}

            if item.get("title"):
                result["title"] = clean_text(item["title"])

            if item.get("description"):
                result["description"] = strip_html_tags(
                    item["description"]
                )

            org = item.get("hiringOrganization")

            if isinstance(org, dict) and org.get("name"):
                result["company"] = clean_text(org["name"])

            if result:
                return result

    return None


def canonical_url(url):
    """
    Remove tracking parameters and fragments.
    """

    if not url:
        return ""

    try:

        parsed = urlparse(url)

        if not parsed.scheme:
            return ""

        if not parsed.netloc:
            return ""

        return (
            f"{parsed.scheme}://"
            f"{parsed.netloc}"
            f"{parsed.path.rstrip('/')}"
        )

    except Exception:

        return ""


def absolute_url(base, href):

    if not href:
        return ""

    return urljoin(
        base,
        href
    )


def job_passes_existing_filter(job):
    """
    ========================================================
    PUT YOUR EXISTING FILTRATION LOGIC HERE.
    ========================================================

    IMPORTANT:

    This function runs BEFORE expensive detail crawling.

    That means:
        5,000 discovered jobs
             ↓
        your filtering
             ↓
        perhaps 100 relevant jobs
             ↓
        ONLY those 100 get detail requests

    For now it returns True so the script works immediately.

    Replace the body with your actual filtration logic.

    Example:

        title = job["Title"].lower()
        text = job.get("CardText", "").lower()

        return (
            "data analyst" in title
            or "power bi" in text
        )
    """

    return True


def filter_before_details(jobs):

    print("\n" + "=" * 70)
    print("PRE-DETAIL FILTRATION")
    print("=" * 70)

    filtered = []

    rejected = 0

    for job in jobs:

        try:

            accepted = (
                job_passes_existing_filter(
                    job
                )
            )

        except Exception as exc:

            print(
                f"[Filter ERROR] "
                f"{job.get('Title', '')}: "
                f"{type(exc).__name__}: "
                f"{exc}"
            )

            accepted = False

        if accepted:

            filtered.append(
                job
            )

        else:

            rejected += 1

    print(
        f"Input jobs:     {len(jobs)}"
    )

    print(
        f"Passed filter:  {len(filtered)}"
    )

    print(
        f"Rejected:       {rejected}"
    )

    return filtered


def deduplicate_jobs(
    jobs
):

    unique = []

    seen = set()

    for job in jobs:

        platform = job.get(
            "Platform",
            ""
        )

        link = canonical_url(
            job.get(
                "Link",
                ""
            )
        )

        if not link:
            continue

        key = (
            platform,
            link
        )

        if key in seen:
            continue

        seen.add(key)

        job["Link"] = link

        unique.append(
            job
        )

    return unique


def load_seen_keys(filename):

    try:

        with open(
            filename,
            "r",
            encoding="utf-8"
        ) as file:

            return set(
                json.load(file)
            )

    except (FileNotFoundError, json.JSONDecodeError):

        return set()


def save_seen_keys(keys, filename):

    with open(
        filename,
        "w",
        encoding="utf-8"
    ) as file:

        json.dump(
            sorted(keys),
            file,
            ensure_ascii=False,
            indent=2
        )


def report_new_jobs(jobs, seen_keys):
    """
    Compares this run's (Platform, Link) pairs against seen_keys.
    Returns (new_count, updated_seen_keys). Does not mutate `jobs`.
    """

    current_keys = {
        f"{job.get('Platform', '')}|{job.get('Link', '')}"
        for job in jobs
        if job.get("Link")
    }

    new_keys = current_keys - seen_keys

    print(
        f"[Cross-run tracking] "
        f"New vs. previous polls: "
        f"{len(new_keys)}/{len(current_keys)}"
    )

    return len(new_keys), seen_keys | current_keys


def build_output_record(job):

    title = clean_text(
        job.get("Title", "")
    )

    # Belt & braces: strip tags here too, so the emitted schema is
    # guaranteed clean text regardless of what any detail parser put
    # into the internal "Description" field.
    description = strip_html_tags(
        job.get("Description", "")
    )[:MAX_STORED_DESCRIPTION_CHARS]

    company = clean_text(
        job.get("Company", "")
    )

    if title and description:
        raw_text = f"{title}\n\n{description}"
    else:
        raw_text = title or description

    return {
        "title": title,
        "description": description,
        "raw_text": raw_text,
        "source": job.get("Platform", ""),
        "url": job.get("Link", ""),
        "company": company,
    }


def to_output_schema(jobs):

    # Skip jobs whose detail fetch hit a login-wall/blocked response
    # (DetailBlocked) or failed outright for any other reason
    # (DetailError -- HTTP failure, parse failure, missing job id,
    # or Wuzzuf structured-description extraction failing). Both
    # cases leave Description == "". Emitting either with an empty
    # description would let the app permanently commit a bad,
    # empty-description classification for that URL -- once
    # process_job() records a terminal decision for a job_uuid, a
    # later run that succeeds for the same URL will never be
    # reprocessed. Leaving these out of this run's snapshot instead
    # means they are simply retried on the next scrape, with no
    # wrong data ever recorded in between.
    def _is_failed_detail(job):
        return bool(job.get("DetailBlocked") or job.get("DetailError"))

    skipped = sum(1 for job in jobs if _is_failed_detail(job))

    if skipped:
        print(
            f"[Output] Skipping {skipped} failed/blocked detail fetch(es) "
            f"this run; they will be retried on the next scrape."
        )

    return [
        build_output_record(job)
        for job in jobs
        if not _is_failed_detail(job)
    ]


def save_results(
    jobs,
    filename,
):

    with open(
        filename,
        "w",
        encoding="utf-8"
    ) as file:

        json.dump(
            jobs,
            file,
            ensure_ascii=False,
            indent=2
        )

    print(
        f"\nSaved {len(jobs)} "
        f"jobs to {filename}"
    )


async def fetch_detail_with_backoff(session, url, platform, semaphore, request, *, pacing=0):
    """Fetch one detail page with serialized pacing and bounded 429 retries."""
    async with semaphore:
        if pacing:
            await asyncio.sleep(pacing)
        retries = 0
        while True:
            try:
                response = await request(session, url)
            except Exception as exc:
                return None, f"{type(exc).__name__}: {exc}"
            status = response.status
            if status == 200:
                return response, None
            if status in (401, 403):
                record_rate_limit(
                    platform, status, retry_after_seconds(response),
                    f"HTTP {status} on detail fetch",
                )
                return None, f"HTTP {status}"
            if status != 429:
                return None, f"HTTP {status}"
            if retries >= MAX_429_RETRIES:
                record_rate_limit(
                    platform, 429, retry_after_seconds(response),
                    "HTTP 429 after retries",
                )
                return None, "HTTP 429 after retries"
            retries += 1
            wait_time = BACKOFF_429 * (2 ** (retries - 1)) + random.uniform(0, 1)
            print(f"[{platform}] 429 → waiting {wait_time:.1f}s")
            await asyncio.sleep(wait_time)


def _merge_output_snapshot(filename, records, limit=1000):
    """Merge new records into the existing snapshot, newest first.

    The legacy pipeline used to overwrite the whole snapshot every run. That
    meant a run where some detail fetches failed (or a 429 blocked discovery)
    silently dropped still-valid records, and the app never saw them again.
    Merging keeps the last good record for a URL until a later run replaces
    it, matching how the direct scrapers persist their snapshots.
    """
    try:
        with open(filename, "r", encoding="utf-8") as file:
            existing = json.load(file)
    except (FileNotFoundError, json.JSONDecodeError):
        existing = []
    if not isinstance(existing, list):
        existing = []
    new_records = [record for record in records if isinstance(record, dict)]
    new_urls = {record.get("url") for record in new_records if record.get("url")}
    merged = list(new_records)
    merged.extend(
        record
        for record in existing
        if isinstance(record, dict) and record.get("url") not in new_urls
    )
    if limit and limit > 0:
        merged = merged[:limit]
    return merged


async def run_platform_pipeline(platform, discover, fetch_details, output_file, seen_file):
    """Run one platform independently and write its own normalized snapshot."""
    loop = asyncio.get_running_loop()
    started = loop.time()
    print(f"\n{'=' * 70}\n{platform.upper()} SCRAPER\n{'=' * 70}")
    discovered = deduplicate_jobs(await discover())
    print(f"[{platform}] Discovered unique: {len(discovered)}")

    # A rate-limited discovery request is not "zero jobs": it must not be
    # allowed to erase the previous snapshot or advance the seen set.
    blocked = peek_rate_limit(platform)
    if blocked is not None:
        print(
            f"[{platform}] Origin rate-limited/refused "
            f"({blocked.get('reason')}); keeping the last good snapshot "
            "and retrying after the cooldown."
        )
        return []

    seen_keys = load_seen_keys(seen_file)
    _, updated_seen_keys = report_new_jobs(discovered, seen_keys)
    filtered = filter_before_details(discovered)
    detailed = deduplicate_jobs(await fetch_details(filtered))

    blocked = peek_rate_limit(platform)
    if blocked is not None:
        print(
            f"[{platform}] Origin rate-limited/refused during detail fetch "
            f"({blocked.get('reason')}); keeping the last good snapshot."
        )
        return []

    output_records = to_output_schema(detailed)
    if output_records:
        merged = _merge_output_snapshot(output_file, output_records)
        save_results(merged, output_file)
    else:
        print(
            f"[{platform}] No successful records this run; "
            "keeping the existing snapshot."
        )
    save_seen_keys(updated_seen_keys, seen_file)
    clear_rate_limit(platform)
    print(f"[{platform}] Finished in {loop.time() - started:.1f}s")
    return output_records
