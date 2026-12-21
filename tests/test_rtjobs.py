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
import re
import time
import uuid
from types import SimpleNamespace

import pytest

import app.services.job_detail_enrichment as enrichment
import app.services.message_processor as message_processor
import app.services.state as state_module
from app.adapters.parsers import rtjobs as rtjobs_parser
from app.adapters.repositories.postgres import PostgresRepository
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
import app.services.job_processor as job_processor
from app.wiring.source_worker import SourceWorker

LINKEDIN_URL = "https://www.linkedin.com/jobs/view/4123456789/"
WUZZUF_URL = "https://wuzzuf.net/jobs/p/backend-engineer-acme-eg"


class MessageEntityTextUrl:
    def __init__(self, url):
        self.url = url


class MessageEntityUrl:
    def __init__(self, url):
        # Telethon's auto-link entity carries offset/length only; unlike
        # MessageEntityTextUrl it has no destination URL property.
        self.offset = 0
        self.length = len(url)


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


def test_hidden_link_accepts_wrapped_sdk_entity_with_url_target():
    class WrappedEntity:
        url = LINKEDIN_URL

    assert extract_hidden_job_url([WrappedEntity()]) == LINKEDIN_URL


def test_hidden_link_is_empty_when_only_plain_url_entities_exist():
    entities = [MessageEntityUrl("https://nafes.ai")]
    assert extract_hidden_job_url(entities) == ""


def test_allow_listed_origins_are_classified():
    assert classify_job_url(LINKEDIN_URL) == "linkedin"
    assert classify_job_url(WUZZUF_URL) == "wuzzuf"
    assert classify_job_url("https://eg.indeed.com/viewjob?jk=1") is None
    assert classify_job_url("https://www.naukrigulf.com/foo") is None
    assert classify_job_url("") is None
    assert classify_job_url("HTTPS://WWW.LINKEDIN.COM:443/jobs/view/1") == "linkedin"
    assert classify_job_url("https://jobs.linkedin.com/jobs/view/1") == "linkedin"
    assert classify_job_url("https://linkedin.com:8443/jobs/view/1") is None
    assert classify_job_url("https://@linkedin.com/jobs/view/1") is None
    assert classify_job_url("https://:@linkedin.com/jobs/view/1") is None
    assert classify_job_url("https://linkedin.com.evil.org/jobs/view/1") is None
    assert classify_job_url("ftp://linkedin.com/jobs/view/1") is None
    assert classify_job_url("https://例え.テスト/jobs/view/1") is None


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


def test_configured_source_route_takes_precedence_over_template_fallback(monkeypatch):
    captured = {}

    async def fake_process_job(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(message_processor, "process_job", fake_process_job)
    monkeypatch.setattr(
        message_processor, "parse_job", lambda source, text: _fake_job(source, text)
    )
    monkeypatch.setattr(
        message_processor,
        "get_channel_source_routes",
        lambda: {"-100999": "nafezly"},
    )

    event = _event("Nafezly Projects", NEW_POST, [MessageEntityTextUrl(LINKEDIN_URL)])
    assert asyncio.run(message_processor.process_message(event)) is True
    assert captured["job"]["source"] == "nafezly"
    assert "enrich_detail" not in captured["job"]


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


def test_telegram_source_route_prevents_template_fallback_routing():
    source = _telegram_source(channel_routes={"-100999": "mostaql"})
    job = source._parse_message(
        _message("Mostaql", NEW_POST, [MessageEntityTextUrl(LINKEDIN_URL)]),
        "-100999",
        "-100999",
    )
    assert job["source"] == "mostaql"
    assert not job.get("enrich_detail")
    assert not job.get("skip")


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


_enrichment_identity_map = {}
_enrichment_attempt_keys = set()


async def _enrich(job, *, identity_source, job_id):
    logical_key = (identity_source, str(job_id))
    identity_source = _enrichment_identity_map.setdefault(
        logical_key, f"{identity_source}-test-{uuid.uuid4().hex}"
    )
    _enrichment_attempt_keys.add((identity_source, str(job_id)))
    return await enrich_job_detail(
        job,
        identity_source=identity_source,
        job_id=job_id,
        attempt_store=job_processor.state,
    )


@pytest.fixture(autouse=True)
def _reset_enrichment():
    _enrichment_identity_map.clear()
    _enrichment_attempt_keys.clear()
    enrichment.reset_state()
    yield
    enrichment.reset_state()

    async def clear_test_attempts():
        for identity_source, job_id in _enrichment_attempt_keys:
            await job_processor.state.clear_rtjobs_detail_attempt(identity_source, job_id)

    asyncio.run(clear_test_attempts())
    _enrichment_identity_map.clear()
    _enrichment_attempt_keys.clear()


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
        _enrich(job, identity_source="-100999", job_id="7")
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
            _enrich(_detail_job(), identity_source="-100999", job_id="7")
        )

    result = asyncio.run(
        _enrich(_detail_job(), identity_source="-100999", job_id="7")
    )
    assert result["description"] == "Now available."


def test_enrichment_falls_back_to_title_only_after_the_cap(monkeypatch):
    monkeypatch.setenv("RTJOBS_DETAIL_MAX_ATTEMPTS", "2")

    async def fake_fetch(job, url, origin):
        return {"DetailBlocked": True, "Description": ""}

    monkeypatch.setattr(enrichment, "_fetch_detail_page", fake_fetch)

    with pytest.raises(DetailEnrichmentPendingError):
        asyncio.run(
            _enrich(_detail_job(), identity_source="-100999", job_id="7")
        )

    result = asyncio.run(
        _enrich(_detail_job(), identity_source="-100999", job_id="7")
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
        _enrich(_detail_job(), identity_source="-100999", job_id="7")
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
        _enrich(job, identity_source="-100999", job_id="7")
    )
    assert result["description"] == ""
    assert called["fetch"] is False


def test_enrichment_rejects_untrusted_host_before_fetch(monkeypatch):
    called = {"fetch": False}

    async def fake_fetch(job, url, origin):
        called["fetch"] = True
        return {"Description": "should never be read"}

    monkeypatch.setattr(enrichment, "_fetch_detail_page", fake_fetch)
    with pytest.raises(ValueError, match="non-allow-listed"):
        asyncio.run(
            _enrich(
                _detail_job("http://127.0.0.1/admin", "linkedin"),
                identity_source="-100999",
                job_id="untrusted",
            )
        )
    assert called["fetch"] is False


@pytest.mark.parametrize(
    "url",
    [
        "https://www.linkedin.com/jobs/view/4123456789",
        "https://www.linkedin.com/jobs/view/4123456789/",
        "https://www.linkedin.com/jobs/view/4123456789?refId=x",
        "https://www.linkedin.com/jobs/view/senior-engineer-acme-4123456789/",
        "https://www.linkedin.com/jobs/view/senior-engineer-acme-4123456789?eBP=x",
    ],
)
def test_linkedin_job_id_parser_accepts_share_url_variants(url):
    assert enrichment._linkedin_job_id(url) == "4123456789"


def test_detail_attempt_cap_survives_enrichment_state_reset(monkeypatch):
    monkeypatch.setenv("RTJOBS_DETAIL_MAX_ATTEMPTS", "2")
    calls = {"n": 0}

    async def fake_fetch(job, url, origin):
        calls["n"] += 1
        return {"DetailBlocked": True, "Description": ""}

    monkeypatch.setattr(enrichment, "_fetch_detail_page", fake_fetch)
    identity = "-100999-attempt-persistence"
    job_id = "retry-persistent-1"
    with pytest.raises(DetailEnrichmentPendingError):
        asyncio.run(_enrich(_detail_job(), identity_source=identity, job_id=job_id))

    # Simulate process recreation: only the loop-bound semaphore is reset.
    enrichment.reset_state()
    result = asyncio.run(
        _enrich(_detail_job(), identity_source=identity, job_id=job_id)
    )
    assert result["description"] == ""
    assert calls["n"] == 2

    # If processing crashed before row creation, replay is title-only and
    # does not perform a sixth request after the persistent cap is reached.
    asyncio.run(_enrich(
        _detail_job(), identity_source=identity, job_id=job_id
    ))
    assert calls["n"] == 2


def test_detail_attempt_ttl_prunes_capped_attempts_on_read(monkeypatch, tmp_path):
    manager = state_module.StateManager()
    key = "-100999\x1fexpired-job"
    old = time.time() - state_module._RTJOBS_DETAIL_ATTEMPTS_TTL_SECONDS - 1
    manager.data = {
        state_module._RTJOBS_DETAIL_ATTEMPTS_KEY: {
            key: {"count": 5, "updated_at": old}
        }
    }
    monkeypatch.setattr(state_module, "STATE_FILE", tmp_path / "state.json")

    assert manager.get_rtjobs_detail_attempt("-100999", "expired-job") == 0
    assert key not in manager.data[state_module._RTJOBS_DETAIL_ATTEMPTS_KEY]
    assert (tmp_path / "state.json").exists()


def test_detail_configuration_rejects_non_finite_and_invalid_values(monkeypatch):
    monkeypatch.setenv("RTJOBS_DETAIL_TIMEOUT_SECONDS", "Infinity")
    with pytest.raises(ValueError, match="finite positive"):
        enrichment.validate_config()
    monkeypatch.setenv("RTJOBS_DETAIL_TIMEOUT_SECONDS", "25")
    monkeypatch.setenv("RTJOBS_DETAIL_CONCURRENCY", "0")
    with pytest.raises(ValueError, match="positive integer"):
        enrichment.validate_config()


def test_telegram_composition_fails_when_enabled_without_channels(monkeypatch):
    import app.wiring.composition as composition
    from types import SimpleNamespace

    monkeypatch.setattr(composition, "TARGET_CHANNELS", set())
    monkeypatch.setattr(
        composition, "RUNTIME", SimpleNamespace(enabled_workers=("telegram",))
    )
    with pytest.raises(RuntimeError, match="TARGET_CHANNEL_IDS"):
        composition.compose()


def test_telegram_composition_rejects_stale_partial_channel_list(monkeypatch):
    import app.wiring.composition as composition
    from types import SimpleNamespace

    monkeypatch.setattr(
        composition,
        "TARGET_CHANNELS",
        {-1001335768304, -1002142292720, -1001994689105},
    )
    monkeypatch.setattr(
        composition, "RUNTIME", SimpleNamespace(enabled_workers=("telegram",))
    )
    with pytest.raises(RuntimeError, match="25 RTJobs channels"):
        composition.compose()


def test_telegram_composition_accepts_mostaql_bot_route(monkeypatch):
    """Mostaql may be served by any bot/chat id, not the old fixed channels."""
    import app.wiring.composition as composition
    from app.infra.config import RTJOBS_CHANNEL_IDS
    from types import SimpleNamespace

    monkeypatch.setattr(
        composition,
        "TARGET_CHANNELS",
        set(RTJOBS_CHANNEL_IDS) | {-1001335768304, 8803139465},
    )
    monkeypatch.setattr(
        composition, "RUNTIME", SimpleNamespace(enabled_workers=("telegram",))
    )
    monkeypatch.setenv(
        "CHANNEL_SOURCE_ROUTES", "-1001335768304=nafezly,8803139465=mostaql"
    )
    monkeypatch.delenv("DATABASE_URL", raising=False)

    # Validation passes; composition then fails on the next required env var.
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        composition.compose()


def test_telegram_composition_requires_a_mostaql_route(monkeypatch):
    import app.wiring.composition as composition
    from app.infra.config import RTJOBS_CHANNEL_IDS
    from types import SimpleNamespace

    monkeypatch.setattr(
        composition,
        "TARGET_CHANNELS",
        set(RTJOBS_CHANNEL_IDS) | {-1001335768304, 8803139465},
    )
    monkeypatch.setattr(
        composition, "RUNTIME", SimpleNamespace(enabled_workers=("telegram",))
    )
    monkeypatch.setenv("CHANNEL_SOURCE_ROUTES", "-1001335768304=nafezly")

    with pytest.raises(RuntimeError, match="mostaql"):
        composition.compose()


@pytest.mark.parametrize(
    "linkedin_target,wuzzuf_target",
    [
        ("http://127.0.0.1/admin", "http://127.0.0.1/admin"),
        (
            "http://www.linkedin.com/jobs/view/1",
            "http://wuzzuf.net/jobs/p/backend",
        ),
        (
            "https://@linkedin.com/jobs/view/1",
            "https://@wuzzuf.net/jobs/p/backend",
        ),
    ],
)
def test_scraper_detail_redirects_cannot_leave_the_marketplace_host(
    linkedin_target, wuzzuf_target
):
    from scraper.linkedin_scraper import _request_detail as linkedin_request
    from scraper.wuzzuf_scraper import _request_detail as wuzzuf_request

    class Response:
        def __init__(self, status, headers=None):
            self.status_code = status
            self.status = status
            self.headers = headers or {}
            self.url = "https://www.linkedin.com/jobs/view/1"
            self.text = ""
            self.content = b""

    class LinkedInSession:
        def __init__(self):
            self.urls = []

        async def get(self, url, **kwargs):
            self.urls.append(url)
            return Response(302, {"Location": linkedin_target})

    class WuzzufSession:
        def __init__(self):
            self.urls = []

        async def get(self, url, **kwargs):
            self.urls.append(url)
            return Response(302, {"Location": wuzzuf_target})

    linkedin = LinkedInSession()
    wuzzuf = WuzzufSession()

    async def run():
        with pytest.raises(ValueError, match="left the allow-listed"):
            await linkedin_request(
                linkedin,
                "https://www.linkedin.com/jobs/view/1",
                allowed_redirect_hosts=("linkedin.com",),
            )
        with pytest.raises(ValueError, match="left the allow-listed"):
            await wuzzuf_request(
                wuzzuf,
                "https://wuzzuf.net/jobs/p/backend",
                allowed_redirect_hosts=("wuzzuf.net",),
            )

    asyncio.run(run())
    assert linkedin.urls == ["https://www.linkedin.com/jobs/view/1"]
    assert wuzzuf.urls == ["https://wuzzuf.net/jobs/p/backend"]


def test_standalone_wuzzuf_scraper_follows_same_host_redirects(monkeypatch):
    import scraper.wuzzuf_scraper as wuzzuf_scraper

    class Response:
        def __init__(self, status, headers=None):
            self.status = status
            self.headers = headers or {}

    class Session:
        def __init__(self):
            self.requests = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, **kwargs):
            self.requests.append((url, kwargs))
            if len(self.requests) == 1:
                return Response(302, {"Location": "/jobs/p/backend-role/"})
            return Response(200)

    session = Session()
    monkeypatch.setattr(wuzzuf_scraper, "FetcherSession", lambda **kwargs: session)
    monkeypatch.setattr(wuzzuf_scraper, "parse_wuzzuf_detail", lambda job, response: job)
    jobs = [{"Link": "https://wuzzuf.net/jobs/p/backend-role"}]

    result = asyncio.run(wuzzuf_scraper.scrape_wuzzuf_details(jobs))

    assert result == jobs
    assert [url for url, _ in session.requests] == [
        "https://wuzzuf.net/jobs/p/backend-role",
        "https://wuzzuf.net/jobs/p/backend-role/",
    ]
    assert all(kwargs["follow_redirects"] is False for _, kwargs in session.requests)


# ---------------------------------------------------------------------------
# Cross-source dedupe keys
# ---------------------------------------------------------------------------

def test_project_id_keeps_mostaql_numeric_shape():
    assert _extract_project_id("https://mostaql.com/project/52103") == "52103"


def test_project_id_for_linkedin_and_wuzzuf_is_platform_prefixed():
    assert _extract_project_id(LINKEDIN_URL) == "linkedin:4123456789"
    assert _extract_project_id(WUZZUF_URL) == "wuzzuf:backend-engineer-acme-eg"
    assert _extract_project_id(
        "https://www.linkedin.com/jobs/view/senior-engineer-acme-4123456789/"
    ) == "linkedin:4123456789"
    # URL-encoded / mixed-case slugs normalize to the same key.
    assert (
        _extract_project_id("https://wuzzuf.net/jobs/p/Backend%20Engineer-Acme")
        == "wuzzuf:backend engineer-acme"
    )


def test_marketplace_dedupe_keys_require_allow_listed_hosts():
    assert _extract_project_id("https://example.org/jobs/view/4123456789") is None
    assert _extract_project_id("https://linkedin.com.evil.org/jobs/view/4123456789") is None
    assert _extract_project_id("https://evilwuzzuf.net/jobs/p/backend-role") is None
    assert _extract_project_id("https://wuzzuf.net/jobs/p/backend-role") == "wuzzuf:backend-role"
    assert _extract_project_id("ftp://www.linkedin.com/jobs/view/4123456789") is None
    assert _extract_project_id("ftp://wuzzuf.net/jobs/p/backend-role") is None
    assert _extract_project_id("www.linkedin.com/jobs/view/4123456789") is None
    assert _extract_project_id("www.wuzzuf.net/jobs/p/backend-role") is None


def test_postgres_legacy_marketplace_lookup_uses_bounded_url_candidates():
    expected_uuid = "legacy-job-uuid"
    captured = {}

    class Result:
        def fetchone(self):
            return (expected_uuid,)

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def execute(self, statement, params):
            captured["statement"] = str(statement)
            captured["params"] = params
            return Result()

    class Engine:
        def connect(self):
            return Connection()

    repository = object.__new__(PostgresRepository)
    repository._engine = Engine()
    urls = {
        "https://www.linkedin.com/jobs/view/4123456789",
        "https://linkedin.com/jobs/view/4123456789",
    }
    assert repository._sync_find_marketplace_job_uuid(
        "linkedin", urls, project_id="linkedin:4123456789"
    ) == expected_uuid
    assert 'lower("Source") = :source' in captured["statement"]
    assert 'lower("URL") IN (' in captured["statement"]
    assert captured["params"]["source"] == "linkedin"
    assert {value for key, value in captured["params"].items() if key.startswith("url_")} == urls
    assert captured["params"]["project_pattern"] == r"/jobs/view/(?:[^/?#]*-)?4123456789(?:[/?#]|$)"


def test_marketplace_url_pattern_matches_percent_encoded_wuzzuf_slug():
    pattern = PostgresRepository._marketplace_project_url_pattern(
        "wuzzuf", "wuzzuf:backend role"
    )
    assert pattern is not None
    assert re.search(pattern, "https://www.wuzzuf.net/jobs/p/backend%20role/")
    assert re.search(pattern, "https://wuzzuf.net/jobs/p/backend role")
    unicode_pattern = PostgresRepository._marketplace_project_url_pattern(
        "wuzzuf", "wuzzuf:éclair role"
    )
    assert re.search(unicode_pattern.lower(), "https://wuzzuf.net/jobs/p/%c3%89clair%20role".lower())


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


def test_source_worker_parallelism_preserves_per_channel_order():
    active = {"count": 0, "maximum": 0}
    started = []

    async def process_job(job, source):
        active["count"] += 1
        active["maximum"] = max(active["maximum"], active["count"])
        started.append((job["identity_source"], job["job_id"]))
        await asyncio.sleep(0.01)
        active["count"] -= 1

    source = _FakeSource([])
    logger = _FakeWorkerLogger()
    worker = SourceWorker(source, process_job, interval=60, logger=logger, parallelism=2)
    jobs = [
        {"job_id": "1", "identity_source": "chat-a"},
        {"job_id": "2", "identity_source": "chat-a"},
        {"job_id": "1", "identity_source": "chat-b"},
        {"job_id": "2", "identity_source": "chat-b"},
    ]
    asyncio.run(worker._run_ordered_parallel(jobs))
    assert active["maximum"] == 2
    for channel in ("chat-a", "chat-b"):
        assert [job_id for chat, job_id in started if chat == channel] == ["1", "2"]


def test_telegram_poll_mark_seen_does_not_cross_a_held_gap():
    class MutableState(_FakeStateStore):
        def __init__(self):
            self.last = 0

        async def get_last_message_id(self, channel):
            return self.last

        async def async_set_last_message_id(self, channel, message_id):
            self.last = message_id

    source = TelegramChannelJobSource(
        client=None, channels=[-100999], parser=_RecordingParser(), state_store=MutableState()
    )
    source._inflight["-100999"] = __import__("collections").deque([1, 2, 3])

    async def run():
        await source.mark_seen({"identity_source": "-100999", "job_id": "1"})
        # Message 2 is held and never passed to mark_seen.
        await source.mark_seen({"identity_source": "-100999", "job_id": "3"})

    asyncio.run(run())
    assert source.state_store.last == 1
    assert list(source._inflight["-100999"]) == [2, 3]
