"""Shared normalization, retry, and output helpers for job-board scrapers."""
import asyncio
import html as html_module
import json
import math
import os
import random
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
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


# ---------------------------------------------------------------------------
# Freshness / maximum job age
# ---------------------------------------------------------------------------
# Every marketplace exposes a human-readable "posted" value on its listing
# cards (ISO date, epoch seconds, or a relative "X ago" / "منذ X" string).
# The snapshots deliberately keep only the normalized record (see
# build_output_record), so the database has no posted date to filter on later.
# The only place to enforce freshness is at discovery, before a stale listing
# is turned into a job record.
#
# Default: 2 days. Aggressive backfill (especially the direct scrapers'
# catch-up cursor) otherwise walks the entire listing history and delivers
# days/months-old projects. Unknown/unparseable dates are ALWAYS kept -- a
# parsing miss must never silently drop a real job. Override with the
# ``MAX_JOB_AGE_DAYS`` environment variable when a different window is
# needed; every direct platform shares this value.
def _env_float(name, default):
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    # ``float`` happily parses "nan"/"inf"/"-inf"/"Infinity". Those are not
    # meaningful ages and would silently disable the freshness cutoff, since
    # every comparison against nan/inf evaluates to False. Fall back to the
    # default instead; use a non-positive value to intentionally disable it.
    if not math.isfinite(value):
        return default
    return value


MAX_JOB_AGE_DAYS = _env_float("MAX_JOB_AGE_DAYS", 2.0)

_SECONDS_PER_UNIT = {
    "second": 1,
    "minute": 60,
    "hour": 60 * 60,
    "day": 24 * 60 * 60,
    "week": 7 * 24 * 60 * 60,
    # Relative marketplace labels round calendar months/years; 30/365 keep
    # the cutoff conservative for an unchanged label.
    "month": 30 * 24 * 60 * 60,
    "year": 365 * 24 * 60 * 60,
}

_ENGLISH_UNIT_ALIASES = {
    "sec": "second",
    "secs": "second",
    "seconds": "second",
    "min": "minute",
    "mins": "minute",
    "minutes": "minute",
    "hrs": "hour",
    "hr": "hour",
    "hours": "hour",
    "days": "day",
    "weeks": "week",
    "months": "month",
    "years": "year",
}

_ENGLISH_RELATIVE = re.compile(
    r"(?P<count>\d+(?:[.,]\d+)?|an?|one)\s*"
    r"(?P<unit>second|sec|minute|min|hour|hr|day|week|month|year)s?\s*"
    r"(?:ago|old)?",
    re.IGNORECASE,
)

# Marketplace wrappers around a relative date ("Posted 20 minutes ago",
# "Reposted 2 hours ago"). Stripped before matching so the label is parseable.
_POSTED_LABEL_PREFIX = re.compile(
    r"^(?:posted|published|reposted|added|created|updated|listed)\b[\s:]*(?:on\s+)?",
    re.IGNORECASE,
)

# Labels that mean "just now" rather than a count/unit pair.
_ZERO_AGE_LABELS = {
    "now",
    "just now",
    "today just now",
    "moments ago",
    "moment ago",
    "a moment ago",
    "few moments ago",
    "seconds ago",
}

# Arabic relative labels ("منذ ٣ أيام", "منذ يومين", "منذ ساعة"). Longest /
# plural forms first so the substring match picks the right unit.
_ARABIC_UNITS = (
    ("ثوان", "second"),
    ("ثانية", "second"),
    ("دقائق", "minute"),
    ("دقيقة", "minute"),
    ("ساعات", "hour"),
    ("ساعة", "hour"),
    ("أسابيع", "week"),
    ("اسبوع", "week"),
    ("أسبوع", "week"),
    ("أيام", "day"),
    ("ايام", "day"),
    ("يوم", "day"),
    ("أشهر", "month"),
    ("اشهر", "month"),
    ("شهور", "month"),
    ("شهر", "month"),
    ("سنوات", "year"),
    ("سنين", "year"),
    ("سنة", "year"),
    ("عام", "year"),
)

_ARABIC_DUAL_UNITS = (
    ("ثانيتين", "second", 2),
    ("دقيقتين", "minute", 2),
    ("ساعتين", "hour", 2),
    ("يومين", "day", 2),
    ("أسبوعين", "week", 2),
    ("اسبوعين", "week", 2),
    ("شهرين", "month", 2),
    ("سنتين", "year", 2),
    ("عامين", "year", 2),
)

_ARABIC_NUMBER_WORDS = {
    "واحد": 1,
    "واحدة": 1,
    "واحده": 1,
    "اثنان": 2,
    "اثنين": 2,
    "اثنتان": 2,
    "اثنتين": 2,
    "ثلاث": 3,
    "ثلاثة": 3,
    "ثلاثه": 3,
    "أربع": 4,
    "اربعة": 4,
    "أربعة": 4,
    "خمس": 5,
    "خمسة": 5,
    "خمسه": 5,
    "ست": 6,
    "ستة": 6,
    "سته": 6,
    "سبع": 7,
    "سبعة": 7,
    "سبعه": 7,
    "ثمان": 8,
    "ثمانية": 8,
    "ثمانيه": 8,
    "تسع": 9,
    "تسعة": 9,
    "تسعه": 9,
    "عشر": 10,
    "عشرة": 10,
    "عشره": 10,
}

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def _normalize_arabic_digits(text):
    return text.translate(_ARABIC_DIGITS)


def _relative_seconds(text, now):
    """Parse an English relative label; return age seconds or None."""
    match = _ENGLISH_RELATIVE.fullmatch(text.strip())
    if not match:
        return None
    raw = match.group("count").lower()
    if raw in ("a", "an", "one"):
        count = 1.0
    else:
        count = float(raw.replace(",", "."))
    unit = match.group("unit").lower()
    unit = _ENGLISH_UNIT_ALIASES.get(unit, unit)
    seconds = _SECONDS_PER_UNIT.get(unit)
    if seconds is None:
        return None
    return max(0.0, count * seconds)


def _arabic_relative_seconds(text, now):
    normalized = _normalize_arabic_digits(text)
    lowered = normalized.lower()

    # "now" / "moments ago" style labels are effectively zero.
    if "الآن" in normalized or "الان" in normalized or "لحظ" in normalized:
        return 0.0

    for token, unit, count in _ARABIC_DUAL_UNITS:
        if token in normalized:
            return max(0.0, count * _SECONDS_PER_UNIT[unit])

    for token, unit in _ARABIC_UNITS:
        if token not in normalized:
            continue
        numeric = re.search(r"\d+(?:[.,]\d+)?", normalized)
        if numeric:
            count = float(numeric.group(0).replace(",", "."))
        else:
            count = None
            for word, value in _ARABIC_NUMBER_WORDS.items():
                if word in normalized:
                    count = float(value)
                    break
            if count is None:
                count = 1.0
        return max(0.0, count * _SECONDS_PER_UNIT[unit])

    return None


def parse_posted_age_seconds(posted, now=None):
    """Return how many seconds ago ``posted`` was, or ``None`` if unknown.

    Accepts the formats the scrapers actually receive:
      * epoch seconds/milliseconds (Freelancer ``submitdate``),
      * ISO-8601 dates/datetimes (Mostaql ``<time datetime>``),
      * English relative labels, with or without a marketplace prefix
        ("2 days ago", "Posted 20 minutes ago" -- Wuzzuf/LinkedIn/Upwork),
      * Arabic relative labels ("منذ ٣ أيام" -- Nafezly/Kafiil).
    ``None`` (or an unparseable value) means "unknown": callers must keep the
    job rather than drop it. Callers that need a hard age guarantee (Upwork's
    freshness gate) drop unknown values explicitly.
    """
    if posted is None:
        return None
    if isinstance(posted, (int, float)):
        value = float(posted)
    else:
        text = clean_text(str(posted))
        if not text or text.upper() in {"N/A", "NA", "NONE", "-"}:
            return None

        # Upwork and other marketplaces wrap the relative value in a label:
        # "Posted 20 minutes ago", "Reposted 2 hours ago", "Posted: 30+
        # minutes ago". Without stripping it, the label is unparseable and a
        # day-old posting is treated as "unknown" (i.e. fresh) forever.
        text = _POSTED_LABEL_PREFIX.sub("", text, count=1).strip(" :")
        # "Posted 30+ minutes ago" -> "30 minutes ago"; timezone offsets such
        # as "+00:00" are untouched because the plus must precede a unit word.
        text = re.sub(
            r"\s*\+\s*(?=(?:sec|second|min|minute|hour|hr|day|week|month|year))",
            " ",
            text,
            flags=re.IGNORECASE,
        ).strip()
        lowered = text.lower()
        if lowered in _ZERO_AGE_LABELS:
            return 0.0
        if lowered == "yesterday":
            return float(_SECONDS_PER_UNIT["day"])

        # Epoch seconds / milliseconds. Require >= 1e9 so a bare YYYYMMDD
        # date (which fromisoformat also accepts) is never mistaken for one.
        if re.fullmatch(r"\d+(?:\.\d+)?", text):
            value = float(text)
            if value >= 1e12:
                value /= 1000.0
            if value >= 1e9:
                now = float(now if now is not None else time.time())
                return max(0.0, now - value)

        if any("\u0600" <= char <= "\u06ff" for char in text):
            seconds = _arabic_relative_seconds(text, now)
            if seconds is not None:
                return seconds

        seconds = _relative_seconds(text, now)
        if seconds is not None:
            return seconds

        # ISO-8601 (date or datetime, optional timezone/offset).
        try:
            moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            now = float(now if now is not None else time.time())
            return max(0.0, now - moment.timestamp())
        except (ValueError, TypeError):
            pass

        # RFC-2822 fallback (e.g. "Wed, 02 Jan 2026 10:00:00 GMT").
        try:
            moment = parsedate_to_datetime(text)
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            now = float(now if now is not None else time.time())
            return max(0.0, now - moment.timestamp())
        except (TypeError, ValueError, OverflowError):
            pass

        return None

    # A bare numeric value passed through from a parser.
    if value >= 1e12:
        value /= 1000.0
    if value < 1e9:
        return None
    now = float(now if now is not None else time.time())
    return max(0.0, now - value)


def is_job_stale(posted, now=None, max_age_days=MAX_JOB_AGE_DAYS):
    """True only when ``posted`` is confidently older than the cutoff."""
    if not max_age_days or float(max_age_days) <= 0:
        return False
    age = parse_posted_age_seconds(posted, now)
    if age is None:
        return False
    return age > float(max_age_days) * 24.0 * 60.0 * 60.0


def filter_fresh_jobs(jobs, now=None, max_age_days=MAX_JOB_AGE_DAYS):
    """Drop jobs whose ``Posted`` label is confidently older than the cutoff.

    Returns ``(kept, dropped_count)``. Jobs without a parseable ``Posted``
    value are kept (conservative).
    """
    if not max_age_days or float(max_age_days) <= 0:
        return list(jobs), 0
    now = float(now if now is not None else time.time())
    kept = []
    dropped = 0
    for job in jobs:
        posted = job.get("Posted", job.get("posted", ""))
        if is_job_stale(posted, now=now, max_age_days=max_age_days):
            dropped += 1
            continue
        kept.append(job)
    return kept, dropped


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


def _merge_output_snapshot(filename, records, limit=1000, stale_urls=()):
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
    stale_urls = {str(url) for url in stale_urls if url}
    merged = list(new_records)
    merged.extend(
        record
        for record in existing
        if isinstance(record, dict)
        and record.get("url") not in new_urls
        and record.get("url") not in stale_urls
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
    # Track all discovered keys, including stale cards, before filtering.
    _, updated_seen_keys = report_new_jobs(discovered, seen_keys)
    filtered = filter_before_details(discovered)
    freshness_now = time.time()
    stale_urls = {
        job.get("Link")
        for job in filtered
        if is_job_stale(job.get("Posted", job.get("posted", "")), now=freshness_now)
        and job.get("Link")
    }
    filtered, stale_dropped = filter_fresh_jobs(filtered, now=freshness_now)
    if stale_dropped:
        print(
            f"[{platform}] Freshness cutoff: dropped {stale_dropped} "
            f"listing(s) older than {MAX_JOB_AGE_DAYS:g} days."
        )
    detailed = deduplicate_jobs(await fetch_details(filtered))

    blocked = peek_rate_limit(platform)
    if blocked is not None:
        print(
            f"[{platform}] Origin rate-limited/refused during detail fetch "
            f"({blocked.get('reason')}); keeping the last good snapshot."
        )
        return []

    output_records = to_output_schema(detailed)
    if output_records or stale_urls:
        merged = _merge_output_snapshot(
            output_file, output_records, stale_urls=stale_urls
        )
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
