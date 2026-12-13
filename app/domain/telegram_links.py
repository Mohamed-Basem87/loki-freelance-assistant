"""RTJobs link/origin helpers for Telegram ingestion.

RTJobs sector channels are aggregators: one channel carries LinkedIn,
Wuzzuf, Indeed, Naukrigulf and other origins mixed together. The actual
job link is never in the message body -- it is hidden behind the "View"
text as a ``MessageEntityTextUrl`` entity. A plain ``MessageEntityUrl``
can also be present on company domains (``Nafes.ai``, ``7Bots.ai``),
so only the text-link entity may be treated as the job URL.

These helpers keep that extraction, the LinkedIn/Wuzzuf allow-list, and
the per-message source routing in one place so the live path and the
poll-mode JobSource cannot drift apart.
"""
from urllib.parse import urlparse

RTJOBS_SOURCE = "rtjobs"

LINKEDIN_ORIGIN = "linkedin"
WUZZUF_ORIGIN = "wuzzuf"
ALLOWED_ORIGINS = (LINKEDIN_ORIGIN, WUZZUF_ORIGIN)

# The marker line every RTJobs post currently starts with.
_TITLE_PREFIX = "🇪🇬"
_TITLE_MARKERS = ("🆕", "🔁")
_COMPANY_PREFIX = "🏢"
_POSTED_PREFIX = "🕐"
# Bidi/formatting marks Telegram may prepend to a line.
_HEADER_CHARS = "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\ufeff"


def _line_starts_with(line, prefix):
    return line.strip().lstrip(_HEADER_CHARS).startswith(prefix)


def _is_hidden_text_link(entity):
    """Identify hidden URL entities by their URL target, without SDK coupling.

    Telethon's auto-linked ``MessageEntityUrl`` has no ``url`` target;
    ``MessageEntityTextUrl`` does. Duck typing also tolerates Telethon
    subclasses and test/application wrappers without importing the SDK here.
    """
    return isinstance(getattr(entity, "url", None), str) and bool(entity.url.strip())


def extract_hidden_job_url(entities):
    """Return the hidden text-link target from a Telegram message.

    Only ``MessageEntityTextUrl`` entities are considered. When more
    than one is present, an allow-listed (LinkedIn/Wuzzuf) target wins
    so a secondary hidden link can never shadow the actual job URL.
    """
    candidates = []
    for entity in entities or ():
        if not _is_hidden_text_link(entity):
            continue
        url = str(getattr(entity, "url", "") or "").strip()
        if url:
            candidates.append(url)

    for url in candidates:
        if classify_job_url(url):
            return url
    return candidates[0] if candidates else ""


def classify_job_url(url):
    """Return ``"linkedin"``/``"wuzzuf"`` for an allow-listed URL.

    Every other origin (Indeed, Naukrigulf, ...) returns ``None`` -- those
    posts are skipped, never turned into jobs.
    """
    if not url:
        return None
    try:
        parsed = urlparse(str(url).strip())
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme.lower() not in ("http", "https"):
        return None
    if parsed.username or parsed.password:
        return None
    if port is not None and port != (443 if parsed.scheme.lower() == "https" else 80):
        return None
    host = (parsed.hostname or "").lower().rstrip(".")
    if host == "linkedin.com" or host.endswith(".linkedin.com"):
        return LINKEDIN_ORIGIN
    if host == "wuzzuf.net" or host.endswith(".wuzzuf.net"):
        return WUZZUF_ORIGIN
    return None


def looks_like_rtjobs(source, text=""):
    """True when the chat is an RTJobs sector channel (or its template).

    The channel title containing ``RTJobs`` is the primary signal. The
    post template is the rename-proof fallback: every RTJobs message is
    ``🇪🇬 🆕/🔁 <title>`` + ``🏢 <company>`` + ``🕐 ...``.
    """
    normalized = (source or "").casefold()
    if RTJOBS_SOURCE in normalized or "rt jobs" in normalized:
        return True

    lines = (text or "").splitlines()
    has_title = any(
        _line_starts_with(line, _TITLE_PREFIX)
        and any(marker in line for marker in _TITLE_MARKERS)
        for line in lines
    )
    has_company = any(_line_starts_with(line, _COMPANY_PREFIX) for line in lines)
    has_posted = any(_line_starts_with(line, _POSTED_PREFIX) for line in lines)
    return has_title and has_company and has_posted


def apply_rtjobs_routing(job, entities=None):
    """Apply RTJobs origin filtering to an already-parsed job.

    * The hidden link becomes ``job["url"]``.
    * Allow-listed origins overwrite ``job["source"]`` with the
      marketplace id and set ``job["enrich_detail"]`` so the detail page
      is fetched before classification.
    * Anything else (Indeed, Naukrigulf, a missing link) is marked
      ``job["skip"]``; callers confirm the message without processing it,
      so the watermark still advances.
    """
    url = extract_hidden_job_url(entities)
    if url:
        job["url"] = url

    origin = classify_job_url(url)
    if origin:
        job["source"] = origin
        job["enrich_detail"] = True
        job.pop("skip", None)
    else:
        job["skip"] = True
        job["enrich_detail"] = False
        job["skip_reason"] = (
            "missing hidden job link" if not url else "unsupported origin"
        )
    return job
