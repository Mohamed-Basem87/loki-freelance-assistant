"""Shared incremental engine for independent direct job-marketplace scrapers.

Each direct platform supplies only its own URLs and parsers; this module owns
the bounded, durable mechanics that must be identical across platforms:

  * newest-first listing discovery with a bounded forward scan;
  * a slow, durable catch-up cursor so a page missed during downtime is
    eventually revisited without crawling the whole history every minute;
  * a durable pending queue so a failed detail fetch is retried later and is
    never silently skipped;
  * request budgets, conservative concurrency/pacing, bounded retries with
    jitter, and ``Retry-After`` / blocked-origin pauses;
  * atomic snapshot + state writes, with the cursor/seen set advanced only
    after the snapshot containing those records has been safely persisted;
  * structured per-platform logs with counts and statuses, never response
    bodies or credentials.

The module performs no configuration lookup and creates no platform-specific
state; a platform module owns its own paths and identity.
"""
import asyncio
import inspect
import json
import os
import random
import re
import tempfile
import time
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urljoin

from scrapling.parser import Selector

try:
    from .common import (
        HTTP_TIMEOUT,
        MAX_JOB_AGE_DAYS,
        build_output_record,
        clean_text,
        get_attr,
        is_job_stale,
        parse_posted_age_seconds,
        strip_html_tags,
    )
except ImportError:  # direct execution: python scraper/<platform>_scraper.py
    from common import (
        HTTP_TIMEOUT,
        MAX_JOB_AGE_DAYS,
        build_output_record,
        clean_text,
        get_attr,
        is_job_stale,
        parse_posted_age_seconds,
        strip_html_tags,
    )

try:
    from curl_cffi.requests import AsyncSession as CurlCffiAsyncSession
except ImportError:  # pragma: no cover - requirements pin curl_cffi
    CurlCffiAsyncSession = None


DEFAULT_CATCHUP_INTERVAL_SECONDS = 600.0
# Catch-up only recovers a real gap. While successful cycles keep landing,
# page-1 polling is already current and walking older pages is just a slow
# history backfill. The gate opens when the last successful cycle is older
# than this threshold (e.g. the process was down, paused, or blocked).
DEFAULT_CATCHUP_MIN_GAP_SECONDS = 900.0
DEFAULT_MAX_FORWARD_PAGES = 2
DEFAULT_MAX_CATCHUP_PAGES = 1
DEFAULT_MAX_DETAILS_PER_CYCLE = 20
DEFAULT_DETAIL_CONCURRENCY = 2
DEFAULT_DETAIL_PACING_SECONDS = 1.0
DEFAULT_REQUEST_BUDGET_PER_CYCLE = 40
DEFAULT_SNAPSHOT_MAX_RECORDS = 1000
DEFAULT_MAX_PENDING = 1000
DEFAULT_MAX_SEEN = 200_000

MAX_TRANSIENT_RETRIES = 2
BACKOFF_BASE_SECONDS = 2.0
BACKOFF_CAP_SECONDS = 30.0
BLOCKED_403_SECONDS = 1800.0
BLOCKED_429_DEFAULT_SECONDS = 900.0
# A Cloudflare edge/origin outage (520-524, incl. 522 "connection timed out")
# is transient. Pause the origin for a while instead of failing the whole
# scheduler run, which would mark the worker dead and flip the container to
# unhealthy over one marketplace's downtime.
BLOCKED_5XX_DEFAULT_SECONDS = 600.0
MAX_RETRY_AFTER_SECONDS = 86_400.0

# Cloudflare-fronted marketplaces can accept one curl_cffi browser fingerprint
# and challenge another (during the Dec 2026 Nafezly incident the page served
# 200 to chrome133a/safari while chrome136 got a challenge/5xx). On positive
# challenge evidence, this shared client tries the pinned profiles in order
# and keeps the first one that works. This is a bounded compatibility retry,
# not a way around access controls.
PINNED_IMPERSONATIONS = ("chrome136", "chrome133a", "safari")
DEFAULT_IMPERSONATION = "chrome"
# Positive evidence of a bot challenge: Cloudflare sets ``cf-mitigated`` on
# challenged responses, and interstitials carry one of these markers. A bare
# 401/403 without either is treated as a refusal, not a challenge, so we do
# not retry a plain access denial with other fingerprints. Nonstandard 999
# refusal responses are handled by the request pipeline as a cooldown too.
CHALLENGE_HEADER = "cf-mitigated"
CHALLENGE_MARKERS = (
    "just a moment",
    "cf-chl",
    "cf-browser-verification",
    "attention required! | cloudflare",
    "enable javascript and cookies",
    "verify you are human",
    "checking your browser",
)
TRANSIENT_HTTP_STATUSES = (408, 425, 500, 502, 503, 504, 520, 521, 522, 523, 524)
CLOUDFLARE_UNAVAILABLE_STATUSES = (520, 521, 522, 523, 524)

# A single bad detail page should stay a per-card retry. A detail batch where
# most cards fail with 5xx means the endpoint itself is down, so pause the
# origin for the same interval instead of hammering it every cycle.
DETAIL_5XX_PAUSE_MIN_FAILURES = 3
DETAIL_5XX_PAUSE_RATIO = 0.75
# A card whose detail URL keeps failing on its own (e.g. a deleted project that
# permanently returns HTTP 500) must not be retried forever. The 5xx batch
# guard above deliberately does not fire for a single card, so without this
# cap one dead project is refetched every cycle and consumes the detail
# budget indefinitely. After this many attempts the card is abandoned: marked
# seen and retired from the pending queue/snapshot so it cannot be
# rediscovered. Origin blocks and budget exhaustion are exempt -- only
# per-card failures count.
DEFAULT_MAX_DETAIL_ATTEMPTS = 8


class BudgetExhausted(RuntimeError):
    """Raised when this cycle's request budget has been spent."""


class HttpStatusError(RuntimeError):
    """A non-retryable HTTP response."""

    def __init__(self, status, url=""):
        super().__init__(f"HTTP {status} for {url}" if url else f"HTTP {status}")
        self.status = status
        self.url = url


class OriginBlocked(RuntimeError):
    """The origin asked us to stop (rate limit / block).

    We pause the whole origin and never attempt a workaround: no CAPTCHA
    solving, access-control bypass, proxy/IP rotation, or evasion.
    """

    def __init__(self, status, retry_after, reason):
        super().__init__(reason)
        self.status = status
        self.retry_after = float(retry_after or 0.0)
        self.reason = reason


@dataclass
class RequestBudget:
    limit: int
    spent: int = 0

    def available(self):
        return self.spent < self.limit

    def charge(self):
        if not self.available():
            raise BudgetExhausted(f"request budget of {self.limit} exhausted")
        self.spent += 1


class DirectResponse:
    """Minimal response facade shared by the real client and test fakes."""

    __slots__ = ("status", "url", "text", "body", "headers", "_selector")

    def __init__(self, status, url="", text="", body=b"", headers=None):
        self.status = status
        self.url = url or ""
        self.text = text or ""
        self.body = body or b""
        self.headers = {
            str(key).lower(): str(value)
            for key, value in dict(headers or {}).items()
        }
        self._selector = None

    def css(self, query):
        if self._selector is None:
            self._selector = Selector(content=self.text or "", url=self.url)
        return self._selector.css(query)

    def json(self):
        return json.loads(self.text)


def coerce_response(raw):
    if isinstance(raw, DirectResponse):
        return raw
    status = getattr(raw, "status", None)
    if status is None:
        status = getattr(raw, "status_code", None)
    text = getattr(raw, "text", None)
    body = getattr(raw, "content", None) or b""
    if text is None:
        try:
            text = body.decode("utf-8", "ignore")
        except Exception:
            text = ""
    return DirectResponse(
        status=status,
        url=str(getattr(raw, "url", "") or ""),
        text=text,
        body=body,
        headers=getattr(raw, "headers", None),
    )


class DirectHttpClient:
    """Small curl_cffi client used by the platform modules in production.

    Cloudflare-fronted marketplaces sometimes challenge one curl_cffi browser
    fingerprint while serving another normally. On a challenge we retry the
    pinned profiles in order and remember the first one that works. This is a
    bounded client-compatibility retry: there is no CAPTCHA solving, proxy/IP
    rotation, or access-control bypass.
    """

    def __init__(
        self,
        headers=None,
        impersonations=None,
        session=None,
        on_extra_attempt=None,
    ):
        if session is None:
            if CurlCffiAsyncSession is None:  # pragma: no cover
                raise RuntimeError(
                    "curl_cffi is required to run direct scrapers; install "
                    "requirements.txt or inject a fetcher."
                )
            session = CurlCffiAsyncSession()
        self.headers = dict(headers or {})
        self._session = session
        self._impersonations = tuple(impersonations or PINNED_IMPERSONATIONS)
        self._preferred = DEFAULT_IMPERSONATION
        self._on_extra_attempt = on_extra_attempt

    @property
    def preferred_impersonation(self):
        return self._preferred

    def set_preferred_impersonation(self, profile):
        """Restore a previously successful profile from this scraper's state."""
        allowed = set(self._impersonations) | {DEFAULT_IMPERSONATION}
        if isinstance(profile, str) and profile in allowed:
            self._preferred = profile

    def set_extra_attempt_hook(self, hook):
        """Charge the caller's per-cycle budget for each fallback attempt."""
        self._on_extra_attempt = hook

    @staticmethod
    def _looks_challenged(response):
        headers = response.headers or {}
        if headers.get(CHALLENGE_HEADER):
            return True
        head = (response.text or "")[:8000].lower()
        return any(marker in head for marker in CHALLENGE_MARKERS)

    async def _get_with(self, url, impersonation):
        raw = await self._session.get(
            url,
            impersonate=impersonation,
            headers=self.headers or None,
            timeout=HTTP_TIMEOUT,
            allow_redirects=True,
        )
        return coerce_response(raw)

    async def get(self, url):
        response = await self._get_with(url, self._preferred)
        if not self._looks_challenged(response):
            return response

        # The preferred profile was challenged. Try the pinned profiles in
        # order; keep the first that is not challenged and reuse it next time.
        # Every extra attempt is charged to the caller's cycle budget so the
        # fallback cannot silently exceed the configured request cap.
        for impersonation in self._impersonations:
            if impersonation == self._preferred:
                continue
            if self._on_extra_attempt is not None:
                try:
                    self._on_extra_attempt()
                except BudgetExhausted:
                    break
            candidate = await self._get_with(url, impersonation)
            if self._looks_challenged(candidate):
                continue
            print(
                f"[DirectHttpClient] profile fallback "
                f"{self._preferred!r} -> {impersonation!r} for {url}"
            )
            self._preferred = impersonation
            return candidate
        return response

    async def aclose(self):
        close = getattr(self._session, "close", None)
        if close is None:
            return
        result = close()
        if inspect.isawaitable(result):
            await result


def node_text(node):
    """Text of a parsed node including descendants, normalized."""
    if node is None:
        return ""
    try:
        return clean_text(node.get_all_text())
    except Exception:
        return clean_text(getattr(node, "text", ""))


def absolute(base, href):
    return urljoin(base, href) if href else ""


def extract_project_id(href, *, base=""):
    """Return the numeric project id from a marketplace project URL.

    All three HTML marketplaces use ``/project/<id>-<slug>`` links. The id
    is the only stable identity across title edits, while the slug (and
    therefore the full URL) can change, so callers use the id to build a
    canonical record URL and fetch details through the listing href.
    """
    if not href:
        return ""
    full = absolute(base, href) if base else href
    match = re.search(r"/project/(\d+)(?:[-/?#]|$)", full)
    if match:
        return match.group(1)
    match = re.search(r"/project/(\d+)$", full)
    return match.group(1) if match else ""


def parse_retry_after(value, now):
    """Return a bounded delay in seconds from an HTTP Retry-After header."""
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        seconds = float(raw)
        return max(0.0, min(seconds, MAX_RETRY_AFTER_SECONDS))
    except ValueError:
        pass
    try:
        moment = parsedate_to_datetime(raw)
    except Exception:
        return None
    if moment is None:
        return None
    try:
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone_utc())
        delay = moment.timestamp() - float(now)
    except Exception:
        return None
    return max(0.0, min(delay, MAX_RETRY_AFTER_SECONDS))


def timezone_utc():
    from datetime import timezone

    return timezone.utc


def _repair_json_control_chars(raw):
    """Escape raw control characters inside JSON strings.

    Some marketplaces embed JSON-LD with literal newlines inside string
    values (confirmed: Nafezly's JobPosting description/datePosted). That is
    invalid JSON even though browsers accept the script tag, so a plain
    ``json.loads`` rejects the whole block and loses the description.
    """
    out = []
    in_string = False
    escaping = False
    replacements = {"\n": "\\n", "\r": "\\r", "\t": "\\t"}
    for char in raw:
        if in_string:
            if escaping:
                out.append(char)
                escaping = False
                continue
            if char == "\\":
                out.append(char)
                escaping = True
                continue
            if char == '"':
                out.append(char)
                in_string = False
                continue
            if char in replacements:
                out.append(replacements[char])
                continue
            if ord(char) < 0x20:
                out.append(" ")
                continue
            out.append(char)
            continue
        if char == '"':
            in_string = True
        out.append(char)
    return "".join(out)


def tolerant_json_loads(raw):
    try:
        return json.loads(raw)
    except Exception:
        return json.loads(_repair_json_control_chars(raw))


def extract_jsonld_jobposting_tolerant(response):
    """Like common.extract_jsonld_jobposting, but tolerant of invalid JSON."""
    try:
        nodes = response.css("script[type='application/ld+json']")
    except Exception:
        return None
    for node in nodes:
        raw = getattr(node, "text", None)
        if not raw:
            continue
        try:
            data = tolerant_json_loads(raw)
        except Exception:
            continue
        candidates = data if isinstance(data, list) else [data]
        expanded = []
        for item in candidates:
            if isinstance(item, dict) and "@graph" in item:
                expanded.extend(item.get("@graph") or ())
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
                result["description"] = strip_html_tags(item["description"])
            org = item.get("hiringOrganization")
            if isinstance(org, dict) and org.get("name"):
                result["company"] = clean_text(org["name"])
            if result:
                return result
    return None


def atomic_write_json(path, payload):
    """Write JSON via a temporary file in the same directory + os.replace."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=str(path.parent),
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete=False,
    )
    temp_path = Path(handle.name)
    try:
        with handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    finally:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


def load_json(path, default):
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def load_snapshot(path):
    data = load_json(path, [])
    return [item for item in data if isinstance(item, dict) and item.get("url")]


def _empty_state(platform):
    return {
        "version": 1,
        "platform": platform,
        "seen": [],
        "pending": [],
        "http_impersonation": DEFAULT_IMPERSONATION,
        "catchup_page": 2,
        "last_catchup_at": 0.0,
        # True while a catch-up sweep opened by a downtime gap is still in
        # progress. It stays set across successful cycles (which otherwise
        # refresh ``last_success_at`` and would immediately close the gap
        # gate) until the sweep reaches its stopping condition.
        "catchup_recovering": False,
        "last_success_at": 0.0,
        "last_cycle_at": 0.0,
        "blocked_until": 0.0,
        "blocked_reason": "",
        "last_error": "",
    }


def load_state(path, platform):
    data = load_json(path, None)
    if not isinstance(data, dict):
        return _empty_state(platform)
    state = _empty_state(platform)
    state.update(data)
    if not isinstance(state.get("seen"), list):
        state["seen"] = []
    if not isinstance(state.get("pending"), list):
        state["pending"] = []
    return state


def _jittered_backoff(attempt):
    base = min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * (2 ** max(0, attempt - 1)))
    return base + random.uniform(0, 1)


def _format_seconds(value):
    try:
        return f"{float(value):.1f}"
    except (TypeError, ValueError):
        return "n/a"


@dataclass
class DirectScraper:
    """Configuration + pipeline for one independent direct platform."""

    platform: str
    source_id: str
    output_file: Path
    state_file: Path
    listing_url: Callable[[int], str]
    parse_listing: Callable[[DirectResponse], list]
    parse_detail: Callable[[dict, Any], dict]
    inline_details: bool = False
    max_forward_pages: int = DEFAULT_MAX_FORWARD_PAGES
    max_catchup_pages: int = DEFAULT_MAX_CATCHUP_PAGES
    catchup_interval_seconds: float = DEFAULT_CATCHUP_INTERVAL_SECONDS
    catchup_min_gap_seconds: float = DEFAULT_CATCHUP_MIN_GAP_SECONDS
    max_details_per_cycle: int = DEFAULT_MAX_DETAILS_PER_CYCLE
    max_detail_attempts: int = DEFAULT_MAX_DETAIL_ATTEMPTS
    detail_concurrency: int = DEFAULT_DETAIL_CONCURRENCY
    detail_pacing: float = DEFAULT_DETAIL_PACING_SECONDS
    request_budget_per_cycle: int = DEFAULT_REQUEST_BUDGET_PER_CYCLE
    snapshot_max_records: int = DEFAULT_SNAPSHOT_MAX_RECORDS
    max_pending: int = DEFAULT_MAX_PENDING
    max_seen: int = DEFAULT_MAX_SEEN
    max_job_age_days: float = MAX_JOB_AGE_DAYS
    # Optional tighter freshness ceiling for cadence-throttled feeds. Zero
    # disables it (the default); ``max_job_age_days`` still applies. When set,
    # a card older than this, or (with ``drop_unknown_posted``) one whose
    # posted label cannot be parsed, is dropped at discovery and marked seen so
    # it can never be notified or retried later.
    max_age_minutes: float = 0.0
    drop_unknown_posted: bool = False
    # Optional cap on how many fresh cards one cycle may hand to the detail /
    # output stage. Cards beyond the cap stay unseen (they are still fresh) and
    # are emitted by a later cycle while they remain inside the window.
    emit_per_cycle: int = 0
    request_headers: dict = field(default_factory=dict)
    blocked_markers: tuple = ()

    # ------------------------------------------------------------------
    # logging
    # ------------------------------------------------------------------
    def _log(self, event, **fields):
        parts = [f"[DirectScraper:{self.platform}]", str(event)]
        for key, value in fields.items():
            text = str(value).replace("\n", " ").replace("\r", " ")
            parts.append(f"{key}={text}")
        print(" ".join(parts))

    # ------------------------------------------------------------------
    # HTTP
    # ------------------------------------------------------------------
    async def _request(self, url, *, budget, metrics, fetcher, now, sleep):
        attempt = 0
        while True:
            budget.charge()
            metrics["requests"] += 1
            try:
                raw = await fetcher(url)
            except BudgetExhausted:
                # The budget hook ran dry mid-fallback. Do not treat this as a
                # transport error and retry it; stop this cycle instead.
                raise
            except Exception as exc:
                metrics["transport_errors"] += 1
                if attempt >= MAX_TRANSIENT_RETRIES:
                    raise
                attempt += 1
                delay = _jittered_backoff(attempt)
                metrics["backoff_seconds"] += delay
                self._log(
                    "retry",
                    reason=type(exc).__name__,
                    attempt=attempt,
                    delay_s=_format_seconds(delay),
                )
                await sleep(delay)
                continue

            response = coerce_response(raw)
            status_key = f"status_{response.status}"
            metrics[status_key] = metrics.get(status_key, 0) + 1

            if response.status == 200:
                if self.blocked_markers:
                    head = (response.text or "")[:8000].lower()
                    if any(marker.lower() in head for marker in self.blocked_markers):
                        raise OriginBlocked(
                            response.status,
                            BLOCKED_403_SECONDS,
                            "blocked-page-marker",
                        )
                return response

            if response.status == 429:
                delay = parse_retry_after(
                    response.headers.get("retry-after"), now()
                )
                raise OriginBlocked(
                    response.status,
                    delay if delay is not None else BLOCKED_429_DEFAULT_SECONDS,
                    "rate-limited",
                )

            if response.status in (401, 403, 999):
                delay = parse_retry_after(
                    response.headers.get("retry-after"), now()
                )
                raise OriginBlocked(
                    response.status,
                    delay if delay is not None else BLOCKED_403_SECONDS,
                    "access-refused",
                )

            if response.status in TRANSIENT_HTTP_STATUSES:
                retry_after = parse_retry_after(
                    response.headers.get("retry-after"), now()
                )
                if response.status == 503 and retry_after is not None:
                    raise OriginBlocked(
                        response.status, retry_after, "upstream-unavailable"
                    )
                if attempt >= MAX_TRANSIENT_RETRIES:
                    # A Cloudflare edge/origin outage (520-524) is not our
                    # fault and usually heals on its own. Pause this origin
                    # instead of raising, so one marketplace's downtime cannot
                    # fail the whole scheduler run and mark the worker dead.
                    if response.status in CLOUDFLARE_UNAVAILABLE_STATUSES:
                        raise OriginBlocked(
                            response.status,
                            BLOCKED_5XX_DEFAULT_SECONDS,
                            "upstream-unavailable",
                        )
                    raise HttpStatusError(response.status, url)
                attempt += 1
                delay = _jittered_backoff(attempt)
                metrics["backoff_seconds"] += delay
                self._log(
                    "retry",
                    reason=f"HTTP {response.status}",
                    attempt=attempt,
                    delay_s=_format_seconds(delay),
                )
                await sleep(delay)
                continue

            raise HttpStatusError(response.status, url)

    # ------------------------------------------------------------------
    # discovery
    # ------------------------------------------------------------------
    @staticmethod
    def _card_id(card):
        value = card.get("id")
        return str(value).strip() if value is not None else ""

    def _known_ids(self, state):
        known = {str(value) for value in state.get("seen") or []}
        for item in state.get("pending") or []:
            if isinstance(item, dict):
                value = self._card_id(item)
                if value:
                    known.add(value)
        return known

    def _normalize_cards(self, cards):
        normalized = []
        for card in cards or ():
            if not isinstance(card, dict):
                continue
            card_id = self._card_id(card)
            if not card_id:
                continue
            card = dict(card)
            card["id"] = card_id
            normalized.append(card)
        return normalized

    def _is_past_freshness(self, posted, now):
        """True when ``posted`` is older than this scraper's freshness limits.

        ``max_job_age_days`` is the broad shared window; the optional
        ``max_age_minutes`` is the tighter ceiling used by cadence-throttled
        feeds (Freelancer) so a bid-bumped old project cannot be notified
        hours later. An unknown age is kept unless ``drop_unknown_posted`` is
        set, in which case it is treated as stale -- "unknown" must not mean
        "fresh" for a feed with a hard recency promise.
        """
        if is_job_stale(posted, now=now, max_age_days=self.max_job_age_days):
            return True
        if self.max_age_minutes > 0:
            age = parse_posted_age_seconds(posted, now=now)
            if age is None:
                return bool(self.drop_unknown_posted)
            return age > float(self.max_age_minutes) * 60.0
        return False

    def _freeze_posted_age(self, card, now):
        """Freeze relative listing ages at first discovery for pending retries."""
        if self.max_age_minutes <= 0 or card.get("_freshness_posted_at") is not None:
            return
        age = parse_posted_age_seconds(card.get("posted"), now=now)
        if age is not None:
            card["_freshness_posted_at"] = float(now) - age

    def _card_is_past_freshness(self, card, now):
        posted_at = card.get("_freshness_posted_at")
        if posted_at is not None and self.max_age_minutes > 0:
            age = max(0.0, float(now) - float(posted_at))
            return age > float(self.max_age_minutes) * 60.0
        return self._is_past_freshness(card.get("posted"), now)

    async def _discover(self, state, *, budget, metrics, fetcher, now, sleep):
        """Bounded newest-first discovery plus slow durable catch-up.

        Two independent motions, both bounded by the cycle's request budget:

        * **Forward scan.** Page 1 is always fetched. If it contains new
          cards, a few newer pages are fetched to absorb a burst. This is
          what keeps a 60-second cycle current.
        * **Catch-up cursor.** One older page is revisited at most every
          ``catchup_interval_seconds``, and only after a real gap: the last
          successful cycle must be older than
          ``catchup_min_gap_seconds``. While cycles keep succeeding, page 1
          polling already covers new listings, so walking older pages would
          just backfill history. After downtime/pausing the cursor walks
          the missed window back without scanning the whole history in one
          cycle, and wraps to page 2 when the listing is exhausted.

        Nothing here persists state; the caller persists the returned
        cursor only after the snapshot containing the discovered records
        has been written successfully.
        """
        current = float(now())
        known = self._known_ids(state)
        new_cards = []
        stale_cards = []
        stale_card_ids = set()
        deferred = []
        for item in state.get("emit_deferred") or []:
            if not isinstance(item, dict):
                continue
            card = dict(item)
            self._freeze_posted_age(card, current)
            card_id = self._card_id(card)
            if card_id:
                known.add(card_id)
            if self._card_is_past_freshness(card, current):
                stale_cards.append(card)
                stale_card_ids.add(card_id)
                metrics["stale_skipped"] += 1
            else:
                deferred.append(card)
        pages_fetched = 0
        page_cache = {}
        cursor_updates = {}

        async def fetch_page(page):
            nonlocal pages_fetched
            if page in page_cache:
                return page_cache[page]
            response = await self._request(
                self.listing_url(page),
                budget=budget,
                metrics=metrics,
                fetcher=fetcher,
                now=now,
                sleep=sleep,
            )
            cards = self._normalize_cards(self.parse_listing(response))
            page_cache[page] = cards
            pages_fetched += 1
            metrics["listing_pages"] += 1
            return cards

        def collect(cards):
            found = []
            for card in cards:
                card = dict(card)
                self._freeze_posted_age(card, current)
                stale = self._card_is_past_freshness(card, current)
                if stale:
                    # Recheck stale listings even when their id is already in
                    # durable state. This lets catch-up retire entries that
                    # were written to a snapshot before the freshness cutoff.
                    if card["id"] not in stale_card_ids:
                        stale_cards.append(card)
                        stale_card_ids.add(card["id"])
                        metrics["stale_skipped"] += 1
                    continue
                if card["id"] in known:
                    continue
                known.add(card["id"])
                found.append(card)
                new_cards.append(card)
            return found

        page_one = await fetch_page(1)
        if not page_one:
            raise RuntimeError("listing page 1 returned no recognizable job cards")
        page_one_new = collect(page_one)
        # Highest page the forward scan actually fetched. Recovery must begin
        # just past this, not past the configured maximum: the loop below stops
        # early when page 1 has no new cards (or on an empty/known page), so
        # the configured max is not necessarily what was scanned.
        last_forward_page = 1
        self._log(
            "listing",
            page=1,
            cards=len(page_one),
            new=len(page_one_new),
        )

        if page_one_new and self.max_forward_pages > 1:
            for page in range(2, self.max_forward_pages + 1):
                if not budget.available():
                    break
                try:
                    cards = await fetch_page(page)
                except BudgetExhausted:
                    break
                last_forward_page = page
                if not cards:
                    break
                page_new = collect(cards)
                self._log(
                    "listing",
                    page=page,
                    cards=len(cards),
                    new=len(page_new),
                )
                if not page_new:
                    break

        catchup_page = max(2, int(state.get("catchup_page") or 2))
        last_catchup = float(state.get("last_catchup_at") or 0.0)
        last_success = float(state.get("last_success_at") or 0.0)
        interval_elapsed = (current - last_catchup) >= float(
            self.catchup_interval_seconds
        )
        # A zero ``last_success_at`` means fresh/unknown state: start from
        # page 1 polling instead of assuming a gap and backfilling history.
        gap_elapsed = (
            last_success > 0
            and (current - last_success) >= float(self.catchup_min_gap_seconds)
        )

        # Recovery is sticky across cycles. A downtime gap opens it once, but
        # every successful cycle refreshes ``last_success_at``; relying on the
        # gap check alone would therefore close the gate after the very first
        # resumed cycle and abandon most of the missed window. Persisting a
        # ``catchup_recovering`` flag lets the sweep keep walking page by page
        # until it reaches its stopping condition.
        recovering = bool(state.get("catchup_recovering"))
        catchup_enabled = self.max_catchup_pages > 0
        if not catchup_enabled:
            recovering = False
        elif not recovering and interval_elapsed and gap_elapsed:
            recovering = True
            # Start just past the pages the forward scan actually fetched, not
            # a possibly-deep legacy cursor and not the configured maximum: the
            # forward loop can stop before the max, so starting at max+1 could
            # skip a page it never scanned.
            catchup_page = max(2, int(last_forward_page) + 1)
            self._log(
                "catchup_start",
                catchup_page=catchup_page,
                forward_pages=last_forward_page,
                gap_s=_format_seconds(current - last_success),
            )

        catchup_due = recovering and interval_elapsed
        recovery_start_page = catchup_page
        recovery_complete = False
        if catchup_due:
            page = catchup_page
            end_page = page + self.max_catchup_pages - 1
            fetched_any = False
            while page <= end_page:
                if not budget.available():
                    break
                try:
                    cards = await fetch_page(page)
                except HttpStatusError as exc:
                    if exc.status in (404, 410):
                        page = 2
                        recovery_complete = True
                        break
                    raise
                except BudgetExhausted:
                    break
                fetched_any = True
                if not cards:
                    # Past the end of the listing: the sweep is done and the
                    # next gap restarts from the oldest reachable page.
                    page = 2
                    recovery_complete = True
                    break
                page_new = collect(cards)
                self._log(
                    "listing",
                    page=page,
                    cards=len(cards),
                    new=len(page_new),
                    catchup=True,
                )
                if not page_new:
                    # Reached a page whose cards are all already known: the
                    # missed window has been bridged, so recovery is done.
                    recovery_complete = True
                    break
                page += 1
            cursor_updates["catchup_page"] = page
            if fetched_any:
                cursor_updates["last_catchup_at"] = current
        else:
            cursor_updates["catchup_page"] = catchup_page
        cursor_updates["catchup_recovering"] = recovering and not recovery_complete
        cursor_updates["catchup_start_page"] = recovery_start_page
        cursor_updates["catchup_due"] = catchup_due

        # Deferred cards retain their original age reference across cycles.
        # Reconsider them before newly discovered work, but do not mark them
        # seen until actually emitted.
        new_cards = deferred + new_cards

        # Optional per-cycle emission cap. Discovery can return a bubble of new
        # cards (a burst, or a candidate pool fetched specifically to rank
        # freshness). Keep only the newest N so the expensive downstream
        # stages stay bounded. The dropped cards are *not* marked seen -- they
        # are still fresh, so a later cycle emits them while inside the window.
        emit_emitted = len(new_cards)
        discovered_new = len(new_cards)
        all_new_cards = list(new_cards)
        if self.emit_per_cycle > 0 and len(new_cards) > self.emit_per_cycle:
            def _card_age(card):
                age = parse_posted_age_seconds(card.get("posted"), now=current)
                return float("inf") if age is None else age

            new_cards = sorted(new_cards, key=_card_age)[: self.emit_per_cycle]
            emit_emitted = len(new_cards)
        emitted_ids = {self._card_id(card) for card in new_cards}
        cursor_updates["emit_deferred"] = [
            dict(card) for card in all_new_cards
            if self._card_id(card) not in emitted_ids
        ]

        self._log(
            "discover",
            pages=pages_fetched,
            new=discovered_new,
            emitted=emit_emitted,
            stale_skipped=len(stale_cards),
            catchup_page=cursor_updates.get("catchup_page"),
            catchup_due=catchup_due,
            catchup_recovering=cursor_updates["catchup_recovering"],
            catchup_age_s=_format_seconds(
                current - float(state.get("last_catchup_at") or 0.0)
            ),
            last_success_age_s=_format_seconds(
                current - float(state.get("last_success_at") or 0.0)
            ),
        )
        return new_cards, cursor_updates, stale_cards

    # ------------------------------------------------------------------
    # details
    # ------------------------------------------------------------------
    def _build_record(self, card, parsed):
        description = strip_html_tags((parsed or {}).get("description") or "")
        if not description:
            raise ValueError("empty description")
        title = clean_text((parsed or {}).get("title") or card.get("title") or "")
        company = clean_text(
            (parsed or {}).get("company") or card.get("company") or ""
        )
        record = build_output_record(
            {
                "Title": title,
                "Description": description,
                "Company": company,
                "Platform": self.platform,
                "Link": card.get("url") or "",
            }
        )
        if not record.get("url"):
            raise ValueError("missing canonical URL")
        return record

    async def _fetch_detail(self, card, *, budget, metrics, fetcher, now, sleep):
        if self.inline_details:
            return self.parse_detail(card, None)
        response = await self._request(
            card.get("detail_url") or card.get("url"),
            budget=budget,
            metrics=metrics,
            fetcher=fetcher,
            now=now,
            sleep=sleep,
        )
        return self.parse_detail(card, response)

    async def _process_details(
        self, cards, *, budget, metrics, fetcher, now, sleep
    ):
        current = float(now())
        successes = []
        stale = []
        abandoned = []
        remaining = {}
        blocked = None
        semaphore = asyncio.Semaphore(max(1, int(self.detail_concurrency)))

        async def one(card):
            try:
                async with semaphore:
                    if not self.inline_details and self.detail_pacing:
                        await sleep(float(self.detail_pacing))
                    parsed = await self._fetch_detail(
                        card,
                        budget=budget,
                        metrics=metrics,
                        fetcher=fetcher,
                        now=now,
                        sleep=sleep,
                    )
                return card, parsed, None
            except Exception as exc:  # classified below
                return card, None, exc

        results = await asyncio.gather(*(one(card) for card in cards))
        detail_5xx = 0
        for card, parsed, error in results:
            card_id = self._card_id(card)
            if error is None:
                # Some listings expose a bumped/edited date on the card but
                # a more reliable original date on the detail page (Mostaql
                # republish). A parser may return ``posted`` with that
                # corrected value; only a confidently stale result is
                # dropped, and it is not queued for retry.
                corrected_posted = (parsed or {}).get("posted")
                if corrected_posted and self._is_past_freshness(
                    corrected_posted, current
                ):
                    stale.append(card)
                    metrics["stale_skipped"] += 1
                    continue
                try:
                    record = self._build_record(card, parsed)
                except Exception as exc:
                    error = exc
                else:
                    successes.append((card, record))
                    metrics["detail_ok"] += 1
                    continue

            metrics["detail_failed"] += 1
            if isinstance(error, HttpStatusError) and error.status >= 500:
                detail_5xx += 1
            if isinstance(error, OriginBlocked):
                blocked = blocked or error
                remaining[card_id] = self._pending_entry(
                    card,
                    error=f"{error.reason} (HTTP {error.status})",
                    now=current,
                )
                continue
            if isinstance(error, BudgetExhausted):
                remaining[card_id] = self._pending_entry(
                    card, error="request budget exhausted", now=current
                )
                continue
            remaining[card_id] = self._pending_entry(
                card,
                error=f"{type(error).__name__}: {error}",
                now=current,
            )
            entry = remaining[card_id]
            cap = int(self.max_detail_attempts or 0)
            if cap > 0 and int(entry.get("attempts") or 0) >= cap:
                # This card keeps failing on its own. Retire it so a single
                # dead detail page cannot consume request budget every cycle:
                # ``run`` marks the id seen and drops it from the snapshot
                # via the stale list, so it is not rediscovered.
                del remaining[card_id]
                abandoned.append(card)
                metrics["detail_abandoned"] += 1

        attempted = len(results)
        if (
            blocked is None
            and attempted >= DETAIL_5XX_PAUSE_MIN_FAILURES
            and detail_5xx >= DETAIL_5XX_PAUSE_MIN_FAILURES
            and detail_5xx / attempted >= DETAIL_5XX_PAUSE_RATIO
        ):
            # Most of the batch failed with a generic 5xx, so the detail
            # endpoint itself looks down rather than a single bad card. Pause
            # the origin briefly instead of re-hammering it every cycle.
            blocked = OriginBlocked(
                500,
                BLOCKED_5XX_DEFAULT_SECONDS,
                "upstream-unavailable",
            )
        stale.extend(abandoned)
        return successes, remaining, blocked, stale

    @staticmethod
    def _pending_entry(card, *, error, now):
        entry = dict(card)
        entry["attempts"] = int(card.get("attempts") or 0) + 1
        entry["last_error"] = error[:500]
        entry["last_attempt_at"] = float(now)
        entry.setdefault("first_seen_at", float(now))
        return entry

    # ------------------------------------------------------------------
    # snapshot
    # ------------------------------------------------------------------
    def _merge_snapshot(self, successes, stale_urls=()):
        existing = load_snapshot(self.output_file)
        new_urls = {record["url"] for _, record in successes}
        stale_urls = {str(url) for url in stale_urls if url}
        merged = [record for _, record in successes]
        merged.extend(
            record
            for record in existing
            if record.get("url") not in new_urls
            and record.get("url") not in stale_urls
        )
        if self.snapshot_max_records > 0:
            merged = merged[: self.snapshot_max_records]
        if merged != existing:
            atomic_write_json(self.output_file, merged)
        return len(merged)

    # ------------------------------------------------------------------
    # run
    # ------------------------------------------------------------------
    async def run(self, *, fetcher=None, now=None, sleep=None, client=None):
        now = now or time.time
        sleep = sleep or asyncio.sleep
        metrics = {
            "requests": 0,
            "listing_pages": 0,
            "detail_ok": 0,
            "detail_failed": 0,
            "detail_abandoned": 0,
            "transport_errors": 0,
            "backoff_seconds": 0.0,
            "stale_skipped": 0,
        }
        started = time.monotonic()
        state = load_state(self.state_file, self.platform)
        current = float(now())
        start_catchup_page = max(2, int(state.get("catchup_page") or 2))
        start_last_catchup_at = float(state.get("last_catchup_at") or 0.0)
        if float(state.get("blocked_until") or 0.0) > current:
            self._log(
                "origin_paused",
                until=state.get("blocked_until"),
                remaining_s=_format_seconds(
                    float(state["blocked_until"]) - current
                ),
                reason=state.get("blocked_reason") or "",
            )
            return {
                "platform": self.platform,
                "skipped": True,
                "blocked_until": state.get("blocked_until"),
                "requests": 0,
            }

        budget = RequestBudget(int(self.request_budget_per_cycle))

        def charge_extra_attempt():
            # Profile fallback inside the client makes extra HTTP calls. Charge
            # each one to the cycle budget/metrics so a challenged cycle cannot
            # silently exceed the configured politeness cap.
            budget.charge()
            metrics["requests"] += 1

        close_client = False
        if fetcher is None:
            client = client or DirectHttpClient(headers=self.request_headers)
            restore_profile = getattr(client, "set_preferred_impersonation", None)
            if restore_profile is not None:
                restore_profile(state.get("http_impersonation"))
            set_hook = getattr(client, "set_extra_attempt_hook", None)
            if set_hook is not None:
                set_hook(charge_extra_attempt)
            fetcher = client.get
            close_client = client is not None and not hasattr(client, "_injected")

        self._log(
            "cycle_start",
            budget=budget.limit,
            pending=len(state.get("pending") or []),
            catchup_page=state.get("catchup_page"),
        )

        try:
            new_cards, cursor_updates, stale_cards = await self._discover(
                state,
                budget=budget,
                metrics=metrics,
                fetcher=fetcher,
                now=now,
                sleep=sleep,
            )

            pending_by_id = {}
            stale_ids = {self._card_id(card) for card in stale_cards}
            for item in state.get("pending") or []:
                if isinstance(item, dict):
                    card_id = self._card_id(item)
                    if card_id:
                        if card_id in stale_ids:
                            continue
                        if self._card_is_past_freshness(item, current):
                            stale_ids.add(card_id)
                            stale_cards.append(item)
                            metrics["stale_skipped"] += 1
                            continue
                        pending_by_id[card_id] = dict(item)
            for card in new_cards:
                card_id = card["id"]
                existing = pending_by_id.get(card_id)
                entry = dict(card)
                if existing:
                    entry["attempts"] = int(existing.get("attempts") or 0)
                    entry["first_seen_at"] = existing.get("first_seen_at", current)
                else:
                    entry["attempts"] = 0
                    entry["first_seen_at"] = current
                pending_by_id[card_id] = entry

            # A capped discovery remains unseen, but once queued it must not
            # gain extra life merely because detail processing was deferred.
            for card_id, item in list(pending_by_id.items()):
                self._freeze_posted_age(item, current)
                if self._card_is_past_freshness(item, current):
                    stale_ids.add(card_id)
                    stale_cards.append(item)
                    pending_by_id.pop(card_id)
                    metrics["stale_skipped"] += 1

            capped = False
            if len(pending_by_id) > self.max_pending > 0:
                # Keep the oldest entries (they have waited longest and are
                # processed first) and drop the newest. A dropped newest
                # card is not marked seen, so it is rediscovered from page 1
                # on a later cycle instead of being lost permanently.
                ordered = sorted(
                    pending_by_id.values(),
                    key=lambda item: (
                        float(item.get("first_seen_at") or 0.0),
                        item["id"],
                    ),
                )
                keep_ids = {item["id"] for item in ordered[: self.max_pending]}
                dropped = len(pending_by_id) - len(keep_ids)
                pending_by_id = {
                    card_id: item
                    for card_id, item in pending_by_id.items()
                    if card_id in keep_ids
                }
                capped = True
                self._log(
                    "pending_capped",
                    cap=self.max_pending,
                    dropped=dropped,
                )

            queue = sorted(
                pending_by_id.values(),
                key=lambda item: (
                    int(item.get("attempts") or 0),
                    float(item.get("first_seen_at") or 0.0),
                    item["id"],
                ),
            )
            selected = queue[: max(0, int(self.max_details_per_cycle))]

            successes = []
            remaining = {}
            blocked = None
            detail_stale = []
            if selected:
                successes, remaining, blocked, detail_stale = await self._process_details(
                    selected,
                    budget=budget,
                    metrics=metrics,
                    fetcher=fetcher,
                    now=now,
                    sleep=sleep,
                )
            # A detail page can reveal that a listing was republished on top
            # of an old project. Retire those from the snapshot and mark them
            # seen exactly like a stale listing card, so they are not retried.
            for card in detail_stale:
                card_id = self._card_id(card)
                if card_id:
                    stale_ids.add(card_id)
                    stale_cards.append(card)
            for card in queue[len(selected) :]:
                card_id = self._card_id(card)
                if card_id:
                    remaining[card_id] = card

            # Persist the snapshot BEFORE advancing seen/cursor. If this
            # write fails, the exception propagates and no state is saved,
            # so the same jobs are rediscovered/retried next cycle.
            snapshot_size = None
            stale_urls = {card.get("url") for card in stale_cards if card.get("url")}
            if successes or stale_urls:
                snapshot_size = self._merge_snapshot(successes, stale_urls=stale_urls)

            seen = [str(value) for value in state.get("seen") or []]
            seen_set = set(seen)
            # Old listings the freshness cutoff skipped are recorded as seen
            # (without a snapshot record) so neither the forward scan nor the
            # catch-up cursor keeps re-evaluating them every cycle.
            for card_id in stale_ids:
                if card_id and card_id not in seen_set:
                    seen.append(card_id)
                    seen_set.add(card_id)
            for card, _record in successes:
                card_id = self._card_id(card)
                if card_id and card_id not in seen_set:
                    seen.append(card_id)
                    seen_set.add(card_id)
            if self.max_seen > 0:
                seen = seen[-self.max_seen :]

            state["seen"] = seen
            state["pending"] = list(remaining.values())
            state["emit_deferred"] = cursor_updates.get("emit_deferred", [])
            if capped:
                # Do not advance the catch-up cursor past cards we could not
                # queue. If a catch-up sweep ran this cycle, rewind to the page
                # it started on and keep the sweep open so those pages are
                # walked again; otherwise leave the cursor and recovery flag
                # untouched. The next attempt happens immediately rather than
                # waiting a full interval.
                if cursor_updates.get("catchup_due", False):
                    rewind_page = cursor_updates.get(
                        "catchup_start_page", start_catchup_page
                    )
                    state["catchup_page"] = rewind_page
                    state["last_catchup_at"] = start_last_catchup_at
                    state["catchup_recovering"] = True
                else:
                    state["catchup_page"] = cursor_updates.get(
                        "catchup_page", start_catchup_page
                    )
                    state["last_catchup_at"] = cursor_updates.get(
                        "last_catchup_at", start_last_catchup_at
                    )
                    state["catchup_recovering"] = bool(
                        cursor_updates.get("catchup_recovering", False)
                    )
                self._log(
                    "catchup_held",
                    catchup_page=state["catchup_page"],
                    reason="pending_queue_capped",
                )
            else:
                state["catchup_page"] = cursor_updates.get(
                    "catchup_page", state.get("catchup_page", 2)
                )
                state["last_catchup_at"] = cursor_updates.get(
                    "last_catchup_at", state.get("last_catchup_at", 0.0)
                )
                state["catchup_recovering"] = bool(
                    cursor_updates.get(
                        "catchup_recovering", state.get("catchup_recovering", False)
                    )
                )
            state["last_success_at"] = current
            state["last_cycle_at"] = current
            state["last_error"] = ""
            if blocked is not None:
                state["blocked_until"] = current + blocked.retry_after
                state["blocked_reason"] = (
                    f"{blocked.reason} (HTTP {blocked.status})"
                )
                self._log(
                    "origin_paused",
                    status=blocked.status,
                    reason=blocked.reason,
                    retry_after_s=_format_seconds(blocked.retry_after),
                )
            else:
                state["blocked_until"] = 0.0
                state["blocked_reason"] = ""

            atomic_write_json(self.state_file, state)

            duration = time.monotonic() - started
            self._log(
                "cycle_end",
                duration_s=_format_seconds(duration),
                requests=metrics["requests"],
                listing_pages=metrics["listing_pages"],
                new=len(new_cards),
                stale_skipped=metrics["stale_skipped"],
                persisted=len(successes),
                detail_failed=metrics["detail_failed"],
                detail_abandoned=metrics["detail_abandoned"],
                pending=len(state["pending"]),
                snapshot_records=snapshot_size,
                catchup_page=state["catchup_page"],
                statuses=",".join(
                    f"{key[7:]}={value}"
                    for key, value in sorted(metrics.items())
                    if key.startswith("status_")
                ),
                blocked=bool(blocked),
            )
            return {
                "platform": self.platform,
                "new": len(new_cards),
                "stale_skipped": metrics["stale_skipped"],
                "persisted": len(successes),
                "pending": len(state["pending"]),
                "detail_abandoned": metrics["detail_abandoned"],
                "requests": metrics["requests"],
                "blocked_until": state.get("blocked_until") or 0.0,
            }

        except OriginBlocked as exc:
            state["blocked_until"] = current + exc.retry_after
            state["blocked_reason"] = f"{exc.reason} (HTTP {exc.status})"
            state["last_cycle_at"] = current
            state["last_error"] = state["blocked_reason"]
            atomic_write_json(self.state_file, state)
            self._log(
                "origin_paused",
                status=exc.status,
                reason=exc.reason,
                retry_after_s=_format_seconds(exc.retry_after),
            )
            return {
                "platform": self.platform,
                "request_error": state["blocked_reason"],
                "requests": metrics["requests"],
                "blocked_until": state["blocked_until"],
            }

        except HttpStatusError as exc:
            if exc.status >= 500:
                # Discovery/catch-up escaped with an upstream 5xx after
                # retries. Pause this origin rather than failing the whole
                # scheduler run; the next cycle resumes automatically.
                state["blocked_until"] = current + BLOCKED_5XX_DEFAULT_SECONDS
                state["blocked_reason"] = (
                    f"upstream-unavailable (HTTP {exc.status})"
                )
                state["last_cycle_at"] = current
                state["last_error"] = state["blocked_reason"]
                atomic_write_json(self.state_file, state)
                self._log(
                    "origin_paused",
                    status=exc.status,
                    reason="upstream-unavailable",
                    retry_after_s=_format_seconds(BLOCKED_5XX_DEFAULT_SECONDS),
                )
                return {
                    "platform": self.platform,
                    "request_error": state["blocked_reason"],
                    "requests": metrics["requests"],
                    "blocked_until": state["blocked_until"],
                }
            self._log(
                "cycle_failed",
                error=f"{type(exc).__name__}: {exc}",
                requests=metrics["requests"],
            )
            raise

        except Exception as exc:
            self._log(
                "cycle_failed",
                error=f"{type(exc).__name__}: {exc}",
                requests=metrics["requests"],
            )
            raise

        finally:
            # DirectHttpClient instances are scoped to one run and closed
            # below. Persist successful profile choices so the next polling
            # cycle does not repeat the same challenge probes.
            preferred = getattr(client, "preferred_impersonation", None)
            if isinstance(preferred, str) and preferred != state.get(
                "http_impersonation", DEFAULT_IMPERSONATION
            ):
                state["http_impersonation"] = preferred
                try:
                    atomic_write_json(self.state_file, state)
                except Exception as exc:
                    self._log(
                        "profile_state_write_failed",
                        error=type(exc).__name__,
                    )
            if close_client:
                try:
                    await client.aclose()
                except Exception as exc:
                    self._log("client_close_failed", error=type(exc).__name__)
