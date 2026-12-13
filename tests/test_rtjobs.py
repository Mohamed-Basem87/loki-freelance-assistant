"""RTJobs Telegram ingestion tests.

Covers the pieces that make RTJobs sector channels safe to ingest:

* the link-card parser (title/company/posted/recruiter, repost variant),
* hidden ``MessageEntityTextUrl`` extraction (never the plain
  ``MessageEntityUrl`` used for company domains),
* the LinkedIn/Wuzzuf allow-list and per-message source routing,
* skip-vs-process behavior in the message processor and the generic
  source worker (a skipped message must still advance the watermark),
* inline detail enrichment: success, hold-for-retry, and the bounded
  title-only fallback,
* the cross-source dedupe keys for LinkedIn and Wuzzuf URLs.
"""
import asyncio
from types import SimpleNamespace

import pytest

import app.services.job_detail_enrichment as enrichment
import app.services.message_processor as message_processor
from app.adapters.parsers import rtjobs as rtjobs_parser
from app.adapters.sources.telegram import TelegramChannelJobSource
from app.domain.source_ids import CHANNELS_SOURCE_ID
from app.domain.telegram_links import (
    apply_rtjobs_routing,
    classify_job_url,
    extract_hidden_job_url,
    looks_like_rtjobs,
)
from app.services.job_detail_enrichment import (
    DetailEnrichmentPendingError,
    enrich_job_detail,
)
from app.services.job_processor import _extract_project_id
from app.wiring.source_worker import SourceWorker

LINKEDIN_URL = "https://www.linkedin.com/jobs/view/4123456789/"
WUZZUF_URL = "https://wuzzuf.net/jobs/p/backend-engineer-acme-eg"


class MessageEntityTextUrl:
    def __init__(self, url):
        self.url = url


class MessageEntityUrl:
    def __init__(self, url):
        self.url = url


NEW_POST = """🇪🇬 🆕 Senior Backend Engineer
🏢 Acme Corp
🕐 Posted 2 hours ago
👤 Recruiter Name — Talent @ Acme

View"""

REPOST = """🇪🇬 🔁 Data Analyst
🏢 Beta LLC
🕐 Reposted 1 day ago · first seen 3 days ago

View"""


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

def test_rtjobs_parser_extracts_the_link_card_template():
    job = rtjobs_parser.parse("RTJobs - AI & Data", NEW_POST)

    assert job["title"] == "Senior Backend Engineer"
    assert job["company"] == "Acme Corp"
    assert job["posted"] == "Posted 2 hours ago"
    assert job["recruiter"] == "Recruiter Name — Talent @ Acme"
    # No body text on a link card: the detail page supplies the description.
    assert job["description"] == ""


def test_rtjobs_parser_handles_the_repost_variant():
    job = rtjobs_parser.parse("RTJobs - Data", REPOST)

    assert job["title"] == "Data Analyst"
    assert job["company"] == "Beta LLC"
    assert job["posted"].startswith("Reposted 1 day ago")
    assert job["recruiter"] == ""


def test_rtjobs_parser_tolerates_leading_bidi_marks():
    marked = "\u200f\u200e" + NEW_POST.replace("\n", "\n\u200e")
    job = rtjobs_parser.parse("RTJobs - AI & Data", marked)

    assert job["title"] == "Senior Backend Engineer"
    assert job["company"] == "Acme Corp"
    assert looks_like_rtjobs("The Sector", marked) is True


# ---------------------------------------------------------------------------
# Hidden-link extraction / allow-list
# ---------------------------------------------------------------------------

def test_hidden_link_ignores_plain_message_entity_url():
    entities = [
        MessageEntityUrl("https://nafes.ai"),
        MessageEntityTextUrl(LINKEDIN_URL),
    ]
    assert extract_hidden_job_url(entities) == LINKEDIN_URL


def test_hidden_link_is_empty_when_only_plain_url_entities_exist():
    entities = [MessageEntityUrl("https://nafes.ai")]
    assert extract_hidden_job_url(entities) == ""


def test_allow_listed_origins_are_classified():
    assert classify_job_url(LINKEDIN_URL) == "linkedin"
    assert classify_job_url(WUZZUF_URL) == "wuzzuf"
    assert classify_job_url("https://eg.indeed.com/viewjob?jk=1") is None
    assert classify_job_url("https://www.naukrigulf.com/foo") is None
    assert classify_job_url("") is None


def test_routing_sets_marketplace_source_and_enrichment():
    job = {"source": CHANNELS_SOURCE_ID, "url": ""}
    apply_rtjobs_routing(job, [MessageEntityTextUrl(WUZZUF_URL)])

    assert job["url"] == WUZZUF_URL
    assert job["source"] == "wuzzuf"
    assert job["enrich_detail"] is True
    assert not job.get("skip")


def test_routing_marks_other_origins_as_skip():
    job = {"source": CHANNELS_SOURCE_ID, "url": ""}
    apply_rtjobs_routing(
        job, [MessageEntityTextUrl("https://eg.indeed.com/viewjob?jk=abc")]
    )

    assert job["skip"] is True
    assert job["enrich_detail"] is False


def test_looks_like_rtjobs_by_title_and_by_template():
    assert looks_like_rtjobs("RTJobs - AI & Data") is True
    assert looks_like_rtjobs("Some renamed sector", NEW_POST) is True
    assert looks_like_rtjobs("Mostaql Projects", "عنوان المشروع : x") is False


def test_parser_registry_resolves_the_rtjobs_adapter():
    from app.services.parser import parse_job

    job = parse_job("RTJobs - AI & Data", NEW_POST)
    assert job["title"] == "Senior Backend Engineer"
    assert job["company"] == "Acme Corp"


# ---------------------------------------------------------------------------
# message_processor routing / skip / hold
# ---------------------------------------------------------------------------

def _event(title, text, entities=None, message_id=1):
    return SimpleNamespace(
        id=message_id,
        chat_id=-100999,
        chat=SimpleNamespace(title=title),
        raw_text=text,
        entities=entities,
        buttons=None,
    )


def _fake_job(source, text):
    return {
        "title": "Title",
        "description": "",
        "raw_text": text,
        "source": source,
        "url": "",
        "budget": "",
    }


def test_message_processor_routes_linkedin_rtjobs_post(monkeypatch):
    captured = {}

    async def fake_process_job(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(message_processor, "process_job", fake_process_job)
    monkeypatch.setattr(
        message_processor, "parse_job", lambda source, text: _fake_job(source, text)
    )

    event = _event("RTJobs - AI & Data", NEW_POST, [MessageEntityTextUrl(LINKEDIN_URL)])
    assert asyncio.run(message_processor.process_message(event)) is True

    job = captured["job"]
    assert job["source"] == "linkedin"
    assert job["url"] == LINKEDIN_URL
    assert job["enrich_detail"] is True


def test_message_processor_confirms_skipped_rtjobs_post_without_processing(monkeypatch):
    called = {"process_job": False}

    async def fake_process_job(**kwargs):
        called["process_job"] = True

    monkeypatch.setattr(message_processor, "process_job", fake_process_job)
    monkeypatch.setattr(
        message_processor, "parse_job", lambda source, text: _fake_job(source, text)
    )

    event = _event(
        "RTJobs - AI & Data",
        NEW_POST,
        [MessageEntityTextUrl("https://eg.indeed.com/viewjob?jk=abc")],
    )
    # True means "confirmed / watermark may advance", even though no job
    # was created for the unsupported origin.
    assert asyncio.run(message_processor.process_message(event)) is True
    assert called["process_job"] is False


def test_message_processor_holds_detail_pending_without_logging(monkeypatch):
    errors = []

    async def fake_process_job(**kwargs):
        raise DetailEnrichmentPendingError("blocked page; retry later")

    async def fake_log_error(*args, **kwargs):
        errors.append(args)

    monkeypatch.setattr(message_processor, "process_job", fake_process_job)
    monkeypatch.setattr(
        message_processor, "parse_job", lambda source, text: _fake_job(source, text)
    )
    monkeypatch.setattr(message_processor.logger, "log_error", fake_log_error)

    event = _event("RTJobs - AI & Data", NEW_POST, [MessageEntityTextUrl(LINKEDIN_URL)])
    assert asyncio.run(message_processor.process_message(event)) is False
    assert errors == []


# ---------------------------------------------------------------------------
# TelegramChannelJobSource._parse_message
# ---------------------------------------------------------------------------

class _RecordingParser:
    def __init__(self):
        self.calls = []

    def parse(self, source, text):
        self.calls.append(source)
        return {"title": "", "description": "", "url": "", "raw_text": text}


class _FakeStateStore:
    async def get_last_message_id(self, channel):
        return 0

    async def async_set_last_message_id(self, channel, message_id):
        return None


def _telegram_source(parser=None, channel_routes=None):
    return TelegramChannelJobSource(
        client=None,
        channels=[-100999],
        parser=parser or _RecordingParser(),
        state_store=_FakeStateStore(),
        channel_routes=channel_routes,
    )


def _message(title, text, entities=None, chat_id=-100999):
    return SimpleNamespace(
        id=7,
        chat_id=chat_id,
        raw_text=text,
        chat=SimpleNamespace(title=title),
        entities=entities,
        buttons=None,
    )


def test_telegram_source_parse_message_routes_rtjobs_origin_and_source():
    parser = _RecordingParser()
    source = _telegram_source(parser)

    job = source._parse_message(
        _message("RTJobs - AI & Data", NEW_POST, [MessageEntityTextUrl(WUZZUF_URL)]),
        "-100999",
        "-100999",
    )

    assert parser.calls == ["RTJobs"]
    assert job["source"] == "wuzzuf"
    assert job["url"] == WUZZUF_URL
    assert job["enrich_detail"] is True
    assert job["identity_source"] == "-100999"


def test_telegram_source_parse_message_template_fallback_for_renamed_channel():
    parser = _RecordingParser()
    source = _telegram_source(parser)

    job = source._parse_message(
        _message("The Sector", NEW_POST, [MessageEntityTextUrl(LINKEDIN_URL)]),
        "-100999",
        "-100999",
    )

    assert parser.calls == ["RTJobs"]
    assert job["source"] == "linkedin"


def test_telegram_source_parse_message_marks_other_origins_skip():
    source = _telegram_source()

    job = source._parse_message(
        _message(
            "RTJobs - AI & Data",
            NEW_POST,
            [MessageEntityTextUrl("https://www.naukrigulf.com/job/1")],
        ),
        "-100999",
        "-100999",
    )

    assert job["skip"] is True


# ---------------------------------------------------------------------------
# Detail enrichment
# ---------------------------------------------------------------------------

def _detail_job(url=LINKEDIN_URL, source="linkedin"):
    return {
        "title": "Senior Backend Engineer",
        "description": "",
        "raw_text": "Senior Backend Engineer",
        "company": "",
        "url": url,
        "source": source,
    }


@pytest.fixture(autouse=True)
def _reset_enrichment():
    enrichment.reset_state()
    yield
    enrichment.reset_state()


def test_enrichment_fills_description_from_detail_page(monkeypatch):
    async def fake_fetch(job, url, origin):
        return {
            "Description": "Full job description.",
            "Title": "Senior Backend Engineer",
            "Company": "Acme Corp",
        }

    monkeypatch.setattr(enrichment, "_fetch_detail_page", fake_fetch)

    job = _detail_job()
    result = asyncio.run(
        enrich_job_detail(job, identity_source="-100999", job_id="7")
    )

    assert result["description"] == "Full job description."
    assert result["company"] == "Acme Corp"
    assert "Full job description." in result["raw_text"]


def test_enrichment_holds_then_succeeds_within_the_attempt_cap(monkeypatch):
    monkeypatch.setenv("RTJOBS_DETAIL_MAX_ATTEMPTS", "3")
    calls = {"n": 0}

    async def fake_fetch(job, url, origin):
        calls["n"] += 1
        if calls["n"] < 2:
            return {"DetailBlocked": True, "Description": ""}
        return {"Description": "Now available."}

    monkeypatch.setattr(enrichment, "_fetch_detail_page", fake_fetch)

    with pytest.raises(DetailEnrichmentPendingError):
        asyncio.run(
            enrich_job_detail(_detail_job(), identity_source="-100999", job_id="7")
        )

    result = asyncio.run(
        enrich_job_detail(_detail_job(), identity_source="-100999", job_id="7")
    )
    assert result["description"] == "Now available."


def test_enrichment_falls_back_to_title_only_after_the_cap(monkeypatch):
    monkeypatch.setenv("RTJOBS_DETAIL_MAX_ATTEMPTS", "2")

    async def fake_fetch(job, url, origin):
        return {"DetailBlocked": True, "Description": ""}

    monkeypatch.setattr(enrichment, "_fetch_detail_page", fake_fetch)

    with pytest.raises(DetailEnrichmentPendingError):
        asyncio.run(
            enrich_job_detail(_detail_job(), identity_source="-100999", job_id="7")
        )

    result = asyncio.run(
        enrich_job_detail(_detail_job(), identity_source="-100999", job_id="7")
    )
    # Held once, then processed title-only; never fabricated a description.
    assert result["description"] == ""


def test_enrichment_timeout_counts_as_a_failed_attempt(monkeypatch):
    monkeypatch.setenv("RTJOBS_DETAIL_MAX_ATTEMPTS", "1")
    monkeypatch.setenv("RTJOBS_DETAIL_TIMEOUT_SECONDS", "0.01")

    async def slow_fetch(job, url, origin):
        await asyncio.sleep(1)
        return {"Description": "too late"}

    monkeypatch.setattr(enrichment, "_fetch_detail_page", slow_fetch)

    result = asyncio.run(
        enrich_job_detail(_detail_job(), identity_source="-100999", job_id="7")
    )
    assert result["description"] == ""


def test_enrichment_is_a_noop_for_non_allow_listed_jobs(monkeypatch):
    called = {"fetch": False}

    async def fake_fetch(job, url, origin):
        called["fetch"] = True
        return {"Description": "x"}

    monkeypatch.setattr(enrichment, "_fetch_detail_page", fake_fetch)

    job = _detail_job(source="indeed")
    result = asyncio.run(
        enrich_job_detail(job, identity_source="-100999", job_id="7")
    )
    assert result["description"] == ""
    assert called["fetch"] is False


# ---------------------------------------------------------------------------
# Cross-source dedupe keys
# ---------------------------------------------------------------------------

def test_project_id_keeps_mostaql_numeric_shape():
    assert _extract_project_id("https://mostaql.com/project/52103") == "52103"


def test_project_id_for_linkedin_and_wuzzuf_is_platform_prefixed():
    assert _extract_project_id(LINKEDIN_URL) == "linkedin:4123456789"
    assert _extract_project_id(WUZZUF_URL) == "wuzzuf:backend-engineer-acme-eg"
    # URL-encoded / mixed-case slugs normalize to the same key.
    assert (
        _extract_project_id("https://wuzzuf.net/jobs/p/Backend%20Engineer-Acme")
        == "wuzzuf:backend engineer-acme"
    )


# ---------------------------------------------------------------------------
# Source worker: skip and hold semantics
# ---------------------------------------------------------------------------

class _FakeSource:
    id = "fake-rtjobs"

    def __init__(self, jobs):
        self._jobs = list(jobs)
        self.seen = []

    async def poll(self):
        if not self._jobs:
            # Idle forever once the batch is drained; the test cancels run().
            await asyncio.sleep(3600)
        batch, self._jobs = self._jobs, []
        return batch

    async def mark_seen(self, job):
        self.seen.append(job["job_id"])


class _FakeWorkerLogger:
    def __init__(self):
        self.errors = []

    async def log_error(self, *args, **kwargs):
        self.errors.append(args)


async def _run_worker_briefly(worker, predicate, ticks=100):
    task = asyncio.create_task(worker.run())
    try:
        for _ in range(ticks):
            await asyncio.sleep(0.005)
            if predicate():
                break
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


def test_source_worker_confirms_skipped_jobs_and_holds_pending_jobs():
    processed = []
    jobs = [
        {"job_id": "1", "skip": True},
        {"job_id": "2"},
        {"job_id": "3"},
        {"job_id": "4"},
    ]

    async def process_job(job, source):
        if job["job_id"] == "3":
            raise DetailEnrichmentPendingError("detail page blocked")
        processed.append(job["job_id"])

    source = _FakeSource(jobs)
    logger = _FakeWorkerLogger()
    worker = SourceWorker(source, process_job, interval=60, logger=logger)

    asyncio.run(_run_worker_briefly(worker, lambda: len(source.seen) >= 3))

    # Skipped #1 is confirmed without processing; #3 is held (not seen).
    assert processed == ["2", "4"]
    assert source.seen == ["1", "2", "4"]
    # A hold is expected control-flow, not a worker error.
    assert logger.errors == []
