"""Tests for independent direct marketplace scrapers.

All HTTP is faked and clocks/sleeps are injected, so these tests never touch
a live marketplace or wait on real rate limits.
"""
import asyncio
import json
from pathlib import Path

import pytest

from scraper.direct_common import (
    BLOCKED_403_SECONDS,
    BLOCKED_5XX_DEFAULT_SECONDS,
    DirectHttpClient,
    DirectResponse,
    DirectScraper,
    HttpStatusError,
    atomic_write_json,
    load_state,
    parse_retry_after,
)


def _html(body, status=200, headers=None, url=""):
    return DirectResponse(status, url=url, text=body, headers=headers)


class FakeFetcher:
    """Callable HTTP fake with a recorded request log."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    async def __call__(self, url):
        self.calls.append(url)
        result = self.handler(url)
        if isinstance(result, Exception):
            raise result
        return result


class SleepRecorder:
    def __init__(self):
        self.calls = []

    async def __call__(self, delay):
        self.calls.append(delay)


def _listing_scraper(tmp_path, *, inline=True, posted_by_id=None, **overrides):
    posted_by_id = posted_by_id or {}

    def parse_listing(response):
        return [
            {
                "id": str(item),
                "title": f"Job {item}",
                "url": f"https://example.invalid/project/{item}",
                "detail_url": f"https://example.invalid/project/{item}",
                "posted": posted_by_id.get(str(item), ""),
            }
            for item in response.json()
        ]

    def parse_detail(card, response):
        return {"description": f"Description for {card['id']}"}

    settings = dict(
        platform="Example",
        source_id="example",
        output_file=tmp_path / "example_jobs.json",
        state_file=tmp_path / "example_state.json",
        listing_url=lambda page: f"https://example.invalid/list?page={page}",
        parse_listing=parse_listing,
        parse_detail=parse_detail,
        inline_details=inline,
        detail_pacing=0,
        max_details_per_cycle=10,
        request_budget_per_cycle=20,
    )
    settings.update(overrides)
    return DirectScraper(**settings)


def _page_listing(pages):
    def handler(url):
        if "/list?page=" not in url:
            return _html("", status=404)
        page = int(url.rsplit("=", 1)[1])
        return _html(json.dumps(pages.get(page, [])))

    return handler


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def test_mostaql_listing_and_detail_parsing():
    from scraper.mostaql_scraper import parse_detail, parse_listing

    listing = _html(
        """
        <div class="project-row">
          <h2><a href="/project/123-build-an-api">Build an API</a></h2>
          <ul class="project__meta"><li><bdi>Acme Co</bdi></li></ul>
          <time datetime="2026-01-02">2 Jan</time>
          <p class="project__brief">Short brief</p>
        </div>
        """
    )
    cards = parse_listing(listing)
    assert cards == [
        {
            "id": "123",
            "title": "Build an API",
            "company": "Acme Co",
            "url": "https://mostaql.com/project/123",
            "detail_url": "https://mostaql.com/project/123-build-an-api",
            "preview": "Short brief",
            "posted": "2026-01-02",
        }
    ]

    parsed = parse_detail(
        cards[0],
        _html('<div class="carda__content"><p>Full <b>description</b></p></div>'),
    )
    assert parsed["description"] == "Full description"


def test_mostaql_detail_uses_earliest_bid_as_original_posted_date():
    from scraper.mostaql_scraper import parse_detail, parse_listing

    listing = _html(
        """
        <div class="project-row">
          <h2><a href="/project/123-bumped-project">Bumped project</a></h2>
          <time datetime="2026-12-04 15:37:56">منذ ساعة</time>
        </div>
        """
    )
    card = parse_listing(listing)[0]
    detail = _html(
        """
        <div class="meta-rows">
          <div class="meta-row">
            <div class="meta-value"><time datetime="2026-12-04 15:37:56">منذ ساعة</time></div>
          </div>
        </div>
        <div class="carda__content"><p>Old project, republished</p></div>
        <div class="media bidder">
          <ul class="bid__meta list-meta-items">
            <li class="time"><a class="text-muted"><time datetime="2026-10-18 06:40:18">منذ شهر</time></a></li>
          </ul>
        </div>
        <div class="media bidder">
          <ul class="bid__meta list-meta-items">
            <li class="time"><a class="text-muted"><time datetime="2026-10-19 07:00:00">منذ شهر</time></a></li>
          </ul>
        </div>
        """
    )

    parsed = parse_detail(card, detail)
    assert parsed["posted"] == "2026-10-18 06:40:18+00:00"


def test_kafiil_listing_and_detail_parsing():
    from scraper.kafiil_scraper import parse_detail, parse_listing

    listing = _html(
        """
        <div class="project-box">
          <a class="name" href="/project/456-website">
            <span class="tag">مفتوح</span> Build a website
          </a>
          <a class="text user" href="/u/client">Client Name</a>
          <p class="price">$100</p>
          <p class="info-content">Preview text</p>
          <div class="down"><span class="text">منذ 5 دقائق</span></div>
        </div>
        """
    )
    cards = parse_listing(listing)
    assert len(cards) == 1
    assert cards[0]["id"] == "456"
    assert cards[0]["title"] == "Build a website"
    assert cards[0]["company"] == "Client Name"
    assert cards[0]["url"] == "https://kafiil.com/project/456"
    assert cards[0]["detail_url"] == "https://kafiil.com/project/456-website"
    assert cards[0]["price"] == "$100"
    assert cards[0]["posted"] == "منذ 5 دقائق"

    parsed = parse_detail(
        cards[0],
        _html(
            """
            <div class="block">
              <div class="block-head"><div class="title">تفاصيل المشروع</div></div>
              <div class="has-padding"><p>Need a full website.</p></div>
            </div>
            """
        ),
    )
    assert parsed["description"] == "Need a full website."


def test_nafezly_tolerates_jsonld_newlines_and_keeps_listing_company():
    from scraper.nafezly_scraper import parse_detail, parse_listing

    listing = _html(
        """
        <div class="project-box">
          <a href="/project/789-design">Design a logo</a>
          <a class="js-profile-app-gate" href="/profile/1">Real Client</a>
          <h3>Logo preview</h3>
          <span>منذ ساعة</span>
        </div>
        """
    )
    cards = parse_listing(listing)
    assert len(cards) == 1
    assert cards[0]["id"] == "789"
    assert cards[0]["title"] == "Design a logo"
    assert cards[0]["company"] == "Real Client"
    assert cards[0]["posted"] == "منذ ساعة"

    detail = _html(
        '<script type="application/ld+json">'
        '{"@context":"https://schema.org","@type":"JobPosting",'
        '"title":"Logo Designer","description":"Line one\nLine two",'
        '"hiringOrganization":{"name":"Nafezly"}}'
        "</script>"
    )
    parsed = parse_detail(cards[0], detail)
    assert parsed["title"] == "Logo Designer"
    assert parsed["company"] == "Real Client"
    assert parsed["description"] == "Line one Line two"


def test_freelancer_api_parsing_uses_inline_description():
    from scraper.freelancer_scraper import build_listing_url, parse_detail, parse_listing

    body = {
        "result": {
            "projects": [
                {
                    "id": 42,
                    "title": "Data pipeline",
                    "seo_url": "data-pipeline/42",
                    "description": "<p>Full description</p>",
                    "preview_description": "Preview",
                    "submitdate": 1700000000,
                    "bid_stats": {"bid_count": 3},
                    "budget": {"minimum": 100.0},
                }
            ]
        }
    }
    cards = parse_listing(_html(json.dumps(body)))
    assert cards[0]["id"] == "42"
    assert cards[0]["url"] == "https://www.freelancer.com/projects/data-pipeline/42"
    assert cards[0]["description"] == "Full description"
    assert parse_detail(cards[0], None)["description"] == "Full description"

    assert "offset=10" in build_listing_url(2)
    assert "limit=10" in build_listing_url(1)
    assert "full_description=true" in build_listing_url(1)


# ---------------------------------------------------------------------------
# Freshness cutoff
# ---------------------------------------------------------------------------


def test_parse_posted_age_seconds_handles_marketplace_formats():
    from datetime import datetime, timezone

    from scraper.common import parse_posted_age_seconds

    base = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()
    now = base + 2 * 24 * 60 * 60

    # ISO-8601 date/datetime, tz-aware and naive.
    assert parse_posted_age_seconds("2026-01-01T00:00:00+00:00", now) == 172800
    assert parse_posted_age_seconds("2026-01-01", base + 3600) == 3600
    # Epoch seconds and milliseconds.
    assert parse_posted_age_seconds(str(int(base)), now) == 172800
    assert parse_posted_age_seconds(str(int(base * 1000)), now) == 172800
    assert parse_posted_age_seconds(int(base), base + 3600) == 3600
    # English relative labels, including the "a/an" singular.
    assert parse_posted_age_seconds("2 days ago", now) == 172800
    assert parse_posted_age_seconds("an hour ago", now) == 3600
    assert parse_posted_age_seconds("5 mins ago", now) == 300
    assert parse_posted_age_seconds("30 mins", now) == 1800
    # Marketplace wrappers (Upwork cards) must not defeat the relative parse.
    assert parse_posted_age_seconds("Posted 20 minutes ago", now) == 1200
    assert parse_posted_age_seconds("Posted: 2 hours ago", now) == 7200
    assert parse_posted_age_seconds("Reposted 30+ minutes ago", now) == 1800
    assert parse_posted_age_seconds("Posted yesterday", now) == 86400
    assert parse_posted_age_seconds("Posted just now", now) == 0
    # Arabic relative labels, including Arabic-Indic digits and the dual form.
    assert parse_posted_age_seconds("منذ 3 أيام", now) == 259200
    assert parse_posted_age_seconds("منذ ٣ أيام", now) == 259200
    assert parse_posted_age_seconds("منذ يومين", now) == 172800
    assert parse_posted_age_seconds("منذ عامين", now) == 2 * 365 * 24 * 60 * 60
    assert parse_posted_age_seconds("منذ 5 دقائق", now) == 300
    # Unknown / unparseable values stay unknown so the job is kept.
    for value in ("", None, "N/A", "-", "soonish", "unknown 1 year ago?"):
        assert parse_posted_age_seconds(value, now) is None


def test_is_job_stale_only_drops_confidently_old_dates():
    from scraper.common import is_job_stale

    assert is_job_stale("10 days ago", max_age_days=7) is True
    assert is_job_stale("منذ 10 أيام", max_age_days=7) is True
    assert is_job_stale("2 days ago", max_age_days=7) is False
    assert is_job_stale("6 days ago", max_age_days=7) is False
    # Exactly at the cutoff is kept (strictly greater-than comparison).
    assert is_job_stale("7 days ago", max_age_days=7) is False
    # Unknown dates are never stale (conservative on parsing misses).
    for value in ("", None, "N/A", "soonish"):
        assert is_job_stale(value, max_age_days=7) is False
    # A disabled cutoff keeps everything.
    assert is_job_stale("400 days ago", max_age_days=0) is False


def test_filter_fresh_jobs_drops_only_confidently_old_listings():
    from scraper.common import filter_fresh_jobs

    jobs = [
        {"Link": "fresh", "Posted": "2 hours ago"},
        {"Link": "old", "Posted": "10 days ago"},
        {"Link": "unknown", "Posted": ""},
        {"Link": "arabic-old", "posted": "منذ 10 أيام"},
    ]
    kept, dropped = filter_fresh_jobs(jobs, max_age_days=7)
    assert [job["Link"] for job in kept] == ["fresh", "unknown"]
    assert dropped == 2

    # Disabling the cutoff keeps every job untouched.
    everyone, none_dropped = filter_fresh_jobs(jobs, max_age_days=0)
    assert everyone == jobs
    assert none_dropped == 0


# ---------------------------------------------------------------------------
# Discovery, cursors, pending queue
# ---------------------------------------------------------------------------


def test_discovery_is_bounded_to_forward_pages(tmp_path):
    scraper = _listing_scraper(
        tmp_path,
        max_forward_pages=2,
        max_catchup_pages=0,
    )
    fetcher = FakeFetcher(_page_listing({1: [1], 2: [2], 3: [3]}))

    result = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1000.0, sleep=SleepRecorder())
    )

    assert result["new"] == 2
    assert result["persisted"] == 2
    assert [url.rsplit("=", 1)[1] for url in fetcher.calls] == ["1", "2"]
    snapshot = json.loads(Path(scraper.output_file).read_text(encoding="utf-8"))
    assert [record["url"] for record in snapshot] == [
        "https://example.invalid/project/1",
        "https://example.invalid/project/2",
    ]
    state = load_state(scraper.state_file, "Example")
    assert state["seen"] == ["1", "2"]


def test_stale_cards_are_skipped_but_recorded_seen(tmp_path):
    scraper = _listing_scraper(
        tmp_path,
        max_catchup_pages=0,
        max_job_age_days=7,
        posted_by_id={"1": "10 days ago", "2": "2 hours ago"},
    )
    fetcher = FakeFetcher(_page_listing({1: [1, 2]}))

    result = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1000.0, sleep=SleepRecorder())
    )

    assert result["new"] == 1
    assert result["stale_skipped"] == 1
    assert result["persisted"] == 1
    snapshot = json.loads(Path(scraper.output_file).read_text(encoding="utf-8"))
    assert [record["url"] for record in snapshot] == [
        "https://example.invalid/project/2"
    ]
    # The stale id is remembered so neither the forward scan nor the catch-up
    # cursor re-evaluates it every cycle, even though it has no job record.
    state = load_state(scraper.state_file, "Example")
    assert set(state["seen"]) == {"1", "2"}
    assert state["pending"] == []


def test_stale_known_card_is_removed_from_existing_snapshot(tmp_path):
    scraper = _listing_scraper(
        tmp_path,
        max_catchup_pages=0,
        max_job_age_days=7,
        posted_by_id={"1": "10 days ago"},
    )
    Path(scraper.output_file).write_text(
        json.dumps([{"url": "https://example.invalid/project/1", "title": "Old"}]),
        encoding="utf-8",
    )
    atomic_write_json(
        scraper.state_file,
        {"seen": ["1"], "pending": [], "catchup_page": 2},
    )
    fetcher = FakeFetcher(_page_listing({1: [1]}))

    result = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1000.0, sleep=SleepRecorder())
    )

    assert result["new"] == 0
    assert result["stale_skipped"] == 1
    assert result["persisted"] == 0
    assert fetcher.calls == ["https://example.invalid/list?page=1"]
    assert json.loads(Path(scraper.output_file).read_text(encoding="utf-8")) == []


def test_minute_freshness_gate_drops_stale_and_unknown_cards(tmp_path):
    scraper = _listing_scraper(
        tmp_path,
        max_catchup_pages=0,
        max_job_age_days=7,
        max_age_minutes=10,
        drop_unknown_posted=True,
        posted_by_id={
            "1": "20 minutes ago",
            "2": "5 minutes ago",
            "3": "",
            "4": "2 hours ago",
        },
    )
    fetcher = FakeFetcher(_page_listing({1: [1, 2, 3, 4]}))

    result = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1000.0, sleep=SleepRecorder())
    )

    assert result["new"] == 1
    assert result["stale_skipped"] == 3
    assert result["persisted"] == 1
    snapshot = json.loads(Path(scraper.output_file).read_text(encoding="utf-8"))
    assert [record["url"] for record in snapshot] == [
        "https://example.invalid/project/2"
    ]
    # Unknown (empty) and too-old labels are remembered as seen, so they are
    # not re-evaluated every cycle and can never be notified later.
    state = load_state(scraper.state_file, "Example")
    assert set(state["seen"]) == {"1", "2", "3", "4"}


def test_emit_per_cycle_keeps_the_newest_and_leaves_the_rest_unseen(tmp_path):
    scraper = _listing_scraper(
        tmp_path,
        max_catchup_pages=0,
        max_job_age_days=7,
        max_age_minutes=10,
        drop_unknown_posted=True,
        emit_per_cycle=1,
        posted_by_id={
            "1": "8 minutes ago",
            "2": "1 minute ago",
            "3": "5 minutes ago",
        },
    )
    fetcher = FakeFetcher(_page_listing({1: [1, 2, 3]}))

    result = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1000.0, sleep=SleepRecorder())
    )

    assert result["new"] == 1
    assert result["persisted"] == 1
    snapshot = json.loads(Path(scraper.output_file).read_text(encoding="utf-8"))
    assert [record["url"] for record in snapshot] == [
        "https://example.invalid/project/2"
    ]
    # The capped cards are still fresh, so they are not marked seen: a later
    # cycle emits them while they remain inside the window.
    state = load_state(scraper.state_file, "Example")
    assert state["seen"] == ["2"]


def test_emit_capped_candidate_expires_while_pending(tmp_path):
    scraper = _listing_scraper(
        tmp_path,
        inline=False,
        max_catchup_pages=0,
        max_age_minutes=10,
        drop_unknown_posted=True,
        emit_per_cycle=1,
        max_detail_attempts=5,
        posted_by_id={"1": "1 minute ago", "2": "2 minutes ago"},
    )
    clock = [1000.0]

    def handler(url):
        if "/list?page=" in url:
            return _page_listing({1: [1, 2]})(url)
        raise RuntimeError("temporary detail failure")

    first = asyncio.run(
        scraper.run(
            fetcher=FakeFetcher(handler),
            now=lambda: clock[0],
            sleep=SleepRecorder(),
        )
    )
    assert first["pending"] == 1
    state = load_state(scraper.state_file, "Example")
    assert len(state["pending"]) == 1
    assert state["pending"][0]["id"] == "1"

    clock[0] = 1000.0 + 11 * 60
    second = asyncio.run(
        scraper.run(
            fetcher=FakeFetcher(handler),
            now=lambda: clock[0],
            sleep=SleepRecorder(),
        )
    )
    state = load_state(scraper.state_file, "Example")
    assert state["pending"] == []
    assert set(state["seen"]) == {"1", "2"}
    assert second["stale_skipped"] >= 1


def test_detail_corrected_posted_date_retires_a_bumped_listing(tmp_path):
    def parse_detail(card, response):
        # Mirrors Mostaql: the card showed a fresh republish date, but the
        # first bid proves the project itself is much older.
        return {"description": "old project", "posted": "10 days ago"}

    scraper = _listing_scraper(
        tmp_path,
        inline=True,
        max_catchup_pages=0,
        max_job_age_days=2,
        parse_detail=parse_detail,
    )
    # The bumped record is already in the snapshot; the corrected date must
    # remove it instead of persisting it again.
    Path(scraper.output_file).write_text(
        json.dumps([{"url": "https://example.invalid/project/1", "title": "Old"}]),
        encoding="utf-8",
    )
    fetcher = FakeFetcher(_page_listing({1: [1]}))

    result = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1000.0, sleep=SleepRecorder())
    )

    assert result["persisted"] == 0
    assert result["stale_skipped"] == 1
    # The corrected-stale id is retired: no snapshot record, no retry queue.
    assert json.loads(Path(scraper.output_file).read_text(encoding="utf-8")) == []
    state = load_state(scraper.state_file, "Example")
    assert state["seen"] == ["1"]
    assert state["pending"] == []


def test_catchup_runs_after_a_downtime_gap(tmp_path):
    scraper = _listing_scraper(
        tmp_path,
        max_forward_pages=2,
        max_catchup_pages=1,
        catchup_interval_seconds=600,
        catchup_min_gap_seconds=900,
    )
    atomic_write_json(
        scraper.state_file,
        {
            "seen": ["1"],
            "pending": [],
            "catchup_page": 3,
            "last_catchup_at": 1000.0,
            # Last successful cycle was two hours before this run.
            "last_success_at": 1000.0,
        },
    )
    fetcher = FakeFetcher(_page_listing({1: [1, 2], 2: [3], 3: [4]}))

    result = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 8200.0, sleep=SleepRecorder())
    )

    # Pages 1-2 were scanned forward (two unseen cards), so catch-up picked up
    # the next older page.
    assert result["persisted"] == 3
    assert fetcher.calls[-1].endswith("page=3")
    state = load_state(scraper.state_file, "Example")
    assert state["seen"] == ["1", "2", "3", "4"]
    assert state["catchup_page"] == 4
    assert state["last_catchup_at"] == 8200.0


def test_catchup_is_paused_while_cycles_keep_succeeding(tmp_path):
    scraper = _listing_scraper(
        tmp_path,
        max_forward_pages=2,
        max_catchup_pages=1,
        catchup_interval_seconds=600,
        catchup_min_gap_seconds=900,
    )
    atomic_write_json(
        scraper.state_file,
        {
            "seen": ["1", "2"],
            "pending": [],
            "catchup_page": 3,
            "last_catchup_at": 0.0,
            # The previous cycle succeeded 60s ago, so page 1 is current.
            "last_success_at": 940.0,
        },
    )
    fetcher = FakeFetcher(_page_listing({1: [1], 2: [2], 3: [3]}))

    result = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1000.0, sleep=SleepRecorder())
    )

    assert result["persisted"] == 0
    assert all(not url.endswith("page=3") for url in fetcher.calls)
    state = load_state(scraper.state_file, "Example")
    # Cursor and catch-up timestamp are unchanged; no history was walked.
    assert state["catchup_page"] == 3
    assert state["last_catchup_at"] == 0.0


def test_catchup_recovery_walks_multiple_pages_across_cycles(tmp_path):
    """A downtime gap must stay open across cycles until the sweep finishes.

    Every successful cycle refreshes ``last_success_at``; the recovery flag
    must keep the cursor advancing instead of closing the gate after the
    first resumed page.
    """
    scraper = _listing_scraper(
        tmp_path,
        max_forward_pages=2,
        max_catchup_pages=1,
        catchup_interval_seconds=600,
        catchup_min_gap_seconds=900,
    )
    atomic_write_json(
        scraper.state_file,
        {
            "seen": ["1"],
            "pending": [],
            # A deep legacy cursor must not be resumed mid-history; recovery
            # starts just below the forward-scan pages.
            "catchup_page": 43,
            "last_catchup_at": 1000.0,
            "last_success_at": 1000.0,
        },
    )
    pages = {1: [1, 2], 2: [3], 3: [4], 4: [5], 5: []}
    fetcher = FakeFetcher(_page_listing(pages))

    # Cycle 1: the forward scan fetches pages 1-2 (ids 2 and 3 unseen), so
    # recovery starts at page 3 -- not the deep legacy cursor (43).
    asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 8200.0, sleep=SleepRecorder())
    )
    state = load_state(scraper.state_file, "Example")
    assert state["seen"] == ["1", "2", "3", "4"]
    assert state["catchup_page"] == 4
    assert state["catchup_recovering"] is True
    assert any(url.endswith("page=3") for url in fetcher.calls)
    assert not any(url.endswith("page=43") for url in fetcher.calls)

    # Cycle 2 happens one catch-up interval later, so the 60s-cycle gap check
    # is now closed -- but recovery is still in progress and must fetch the
    # next page instead of abandoning the missed window. The forward scan now
    # stops at page 1 (no new cards), which must not disturb the recovery
    # cursor.
    asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 8800.0, sleep=SleepRecorder())
    )
    state = load_state(scraper.state_file, "Example")
    assert state["seen"] == ["1", "2", "3", "4", "5"]
    assert state["catchup_page"] == 5
    assert state["catchup_recovering"] is True

    # Cycle 3 reaches past the end of the listing and finishes the sweep.
    asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 9400.0, sleep=SleepRecorder())
    )
    state = load_state(scraper.state_file, "Example")
    assert state["seen"] == ["1", "2", "3", "4", "5"]
    assert state["catchup_page"] == 2
    assert state["catchup_recovering"] is False

    # A later healthy cycle does not reopen catch-up.
    calls_before = len(fetcher.calls)
    asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 10000.0, sleep=SleepRecorder())
    )
    new_calls = fetcher.calls[calls_before:]
    assert all("page=" not in url or url.endswith("page=1") for url in new_calls)
    assert load_state(scraper.state_file, "Example")["catchup_recovering"] is False


def test_catchup_does_not_skip_page_the_forward_scan_did_not_fetch(tmp_path):
    """Recovery starts after the last *fetched* forward page, not the max.

    When page 1 has no new cards the forward loop never fetches page 2, so
    starting recovery at ``max_forward_pages + 1`` (page 3) would skip an
    unseen page-2 listing for the whole sweep.
    """
    scraper = _listing_scraper(
        tmp_path,
        max_forward_pages=2,
        max_catchup_pages=1,
        catchup_interval_seconds=600,
        catchup_min_gap_seconds=900,
    )
    atomic_write_json(
        scraper.state_file,
        {
            "seen": ["1"],
            "pending": [],
            "catchup_page": 43,
            "last_catchup_at": 1000.0,
            "last_success_at": 1000.0,
        },
    )
    pages = {1: [1], 2: [2], 3: []}
    fetcher = FakeFetcher(_page_listing(pages))

    result = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 8200.0, sleep=SleepRecorder())
    )

    # Page 1 had no new cards, so page 2 was never scanned forward. Recovery
    # must start there instead of skipping to page 3.
    assert result["persisted"] == 1
    assert any(url.endswith("page=2") for url in fetcher.calls)
    assert not any(url.endswith("page=3") for url in fetcher.calls)
    assert not any(url.endswith("page=43") for url in fetcher.calls)
    state = load_state(scraper.state_file, "Example")
    assert state["seen"] == ["1", "2"]
    assert state["catchup_page"] == 3
    assert state["catchup_recovering"] is True


def test_env_float_rejects_non_finite_values(monkeypatch):
    from scraper.common import _env_float

    for raw in ("nan", "NaN", "inf", "-inf", "Infinity", "INF"):
        monkeypatch.setenv("MAX_JOB_AGE_DAYS", raw)
        assert _env_float("MAX_JOB_AGE_DAYS", 2.0) == 2.0

    monkeypatch.setenv("MAX_JOB_AGE_DAYS", "5")
    assert _env_float("MAX_JOB_AGE_DAYS", 2.0) == 5.0
    # A non-positive value is the supported way to disable the cutoff.
    monkeypatch.setenv("MAX_JOB_AGE_DAYS", "0")
    assert _env_float("MAX_JOB_AGE_DAYS", 2.0) == 0.0
    monkeypatch.setenv("MAX_JOB_AGE_DAYS", "notanumber")
    assert _env_float("MAX_JOB_AGE_DAYS", 2.0) == 2.0


def test_snapshot_failure_does_not_advance_seen_or_cursor(tmp_path):
    scraper = _listing_scraper(tmp_path, max_catchup_pages=0)
    fetcher = FakeFetcher(_page_listing({1: [1]}))

    def fail_snapshot(_successes, **_kwargs):
        raise OSError("disk full")

    scraper._merge_snapshot = fail_snapshot
    with pytest.raises(OSError, match="disk full"):
        asyncio.run(
            scraper.run(fetcher=fetcher, now=lambda: 1000.0, sleep=SleepRecorder())
        )

    assert not Path(scraper.output_file).exists()
    state = load_state(scraper.state_file, "Example")
    assert state["seen"] == []
    assert state["pending"] == []

    # A later successful run rediscovers and persists the same job.
    del scraper._merge_snapshot
    result = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1060.0, sleep=SleepRecorder())
    )
    assert result["persisted"] == 1
    assert load_state(scraper.state_file, "Example")["seen"] == ["1"]


def test_failed_detail_stays_pending_and_is_retried(tmp_path):
    scraper = _listing_scraper(
        tmp_path, inline=False, max_catchup_pages=0, max_details_per_cycle=5
    )
    mode = {"detail_ok": False}

    def handler(url):
        if "/list?page=" in url:
            return _html(json.dumps([1]))
        if mode["detail_ok"]:
            return _html("<p>ok</p>")
        return _html("upstream error", status=500)

    fetcher = FakeFetcher(handler)
    sleeps = SleepRecorder()

    first = asyncio.run(scraper.run(fetcher=fetcher, now=lambda: 1000.0, sleep=sleeps))
    assert first["persisted"] == 0
    # A single failing detail page must not pause the whole origin.
    assert first["blocked_until"] == 0.0
    state = load_state(scraper.state_file, "Example")
    assert state["seen"] == []
    assert [item["id"] for item in state["pending"]] == ["1"]
    assert not Path(scraper.output_file).exists()
    assert sleeps.calls, "transient detail failures should back off before giving up"

    mode["detail_ok"] = True
    second = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1060.0, sleep=SleepRecorder())
    )
    assert second["persisted"] == 1
    state = load_state(scraper.state_file, "Example")
    assert state["seen"] == ["1"]
    assert state["pending"] == []


def test_detail_batch_5xx_pauses_origin_instead_of_retrying_every_cycle(tmp_path):
    scraper = _listing_scraper(
        tmp_path, inline=False, max_catchup_pages=0, max_details_per_cycle=5
    )

    def handler(url):
        if "/list?page=" in url:
            return _html(json.dumps([1, 2, 3]))
        return _html("upstream error", status=500)

    fetcher = FakeFetcher(handler)

    result = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1000.0, sleep=SleepRecorder())
    )

    # Every detail page failed with a generic 5xx: the endpoint is down, so
    # pause the origin for the standard cooldown.
    assert result["persisted"] == 0
    assert result["blocked_until"] == 1000.0 + BLOCKED_5XX_DEFAULT_SECONDS
    state = load_state(scraper.state_file, "Example")
    assert "upstream-unavailable" in state["blocked_reason"]
    assert [item["id"] for item in state["pending"]] == ["1", "2", "3"]


def test_repeatedly_failing_detail_is_abandoned_after_cap(tmp_path):
    scraper = _listing_scraper(
        tmp_path,
        inline=False,
        max_catchup_pages=0,
        max_details_per_cycle=5,
        max_detail_attempts=3,
    )

    def handler(url):
        if "/list?page=" in url:
            return _html(json.dumps([1]))
        return _html("permanently broken project", status=500)

    fetcher = FakeFetcher(handler)

    def detail_calls():
        return [url for url in fetcher.calls if "/project/" in url]

    # One dead detail page is retried per cycle, but only up to the cap.
    for cycle, now in enumerate((1000.0, 1060.0), start=1):
        asyncio.run(
            scraper.run(fetcher=fetcher, now=lambda now=now: now, sleep=SleepRecorder())
        )
        state = load_state(scraper.state_file, "Example")
        assert [item["id"] for item in state["pending"]] == ["1"]
        assert state["seen"] == []
        assert state["pending"][0]["attempts"] == cycle

    third = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1120.0, sleep=SleepRecorder())
    )

    # The cap was reached: the card is retired, not requeued.
    assert third["detail_abandoned"] == 1
    assert third["pending"] == 0
    state = load_state(scraper.state_file, "Example")
    assert state["pending"] == []
    # Marked seen so the next cycle does not rediscover it.
    assert state["seen"] == ["1"]

    calls_after_abandon = len(detail_calls())
    asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1180.0, sleep=SleepRecorder())
    )
    assert len(detail_calls()) == calls_after_abandon, (
        "an abandoned card must not be fetched again"
    )
    assert load_state(scraper.state_file, "Example")["pending"] == []


def test_pending_overflow_keeps_oldest_and_holds_catchup_cursor(tmp_path):
    scraper = _listing_scraper(
        tmp_path,
        max_pending=1,
        max_details_per_cycle=0,
        max_catchup_pages=1,
        catchup_interval_seconds=600,
    )
    atomic_write_json(
        scraper.state_file,
        {
            "seen": [],
            "pending": [
                {
                    "id": "old",
                    "title": "Old",
                    "url": "https://example.invalid/project/old",
                    "first_seen_at": 1.0,
                    "attempts": 1,
                }
            ],
            "catchup_page": 5,
            "last_catchup_at": 0.0,
        },
    )
    fetcher = FakeFetcher(_page_listing({1: [1, 2], 5: ["old"]}))

    asyncio.run(scraper.run(fetcher=fetcher, now=lambda: 1000.0, sleep=SleepRecorder()))

    state = load_state(scraper.state_file, "Example")
    assert [item["id"] for item in state["pending"]] == ["old"]
    # Dropped newest cards must not be marked seen.
    assert state["seen"] == []
    # The cursor must be held at this cycle's start page, not advanced.
    assert state["catchup_page"] == 5
    assert state["last_catchup_at"] == 0.0


# ---------------------------------------------------------------------------
# Rate limiting, retries, atomic writes
# ---------------------------------------------------------------------------


def test_retry_after_429_pauses_origin_and_skips_next_cycle(tmp_path):
    scraper = _listing_scraper(tmp_path, max_catchup_pages=0)
    mode = {"limited": True}

    def handler(url):
        if mode["limited"]:
            return _html("", status=429, headers={"Retry-After": "120"})
        return _html(json.dumps([1]))

    fetcher = FakeFetcher(handler)
    first = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1000.0, sleep=SleepRecorder())
    )
    assert first["blocked_until"] == 1120.0
    state = load_state(scraper.state_file, "Example")
    assert state["blocked_until"] == 1120.0
    assert "rate-limited" in state["blocked_reason"]

    calls_after_pause = len(fetcher.calls)
    mode["limited"] = False
    paused = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1050.0, sleep=SleepRecorder())
    )
    assert paused["skipped"] is True
    assert len(fetcher.calls) == calls_after_pause

    resumed = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1200.0, sleep=SleepRecorder())
    )
    assert resumed["persisted"] == 1


def test_transient_transport_error_is_retried_with_backoff(tmp_path):
    scraper = _listing_scraper(
        tmp_path, max_catchup_pages=0, max_forward_pages=1
    )
    attempts = {"count": 0}

    def handler(url):
        attempts["count"] += 1
        if attempts["count"] == 1:
            return ConnectionError("network down")
        return _html(json.dumps([1]))

    sleeps = SleepRecorder()
    result = asyncio.run(
        scraper.run(fetcher=FakeFetcher(handler), now=lambda: 1000.0, sleep=sleeps)
    )
    assert result["persisted"] == 1
    assert result["requests"] == 2
    assert len(sleeps.calls) == 1 and sleeps.calls[0] > 0


class _ProfileSession:
    """Async curl_cffi stand-in that keys responses off the profile."""

    def __init__(self, responses):
        self.responses = responses
        self.calls = []
        self.closed = False

    async def get(self, url, impersonate=None, **kwargs):
        self.calls.append(impersonate)
        result = self.responses[impersonate]
        if isinstance(result, Exception):
            raise result
        return result

    async def close(self):
        self.closed = True


def test_http_client_falls_back_to_next_profile_on_challenge():
    session = _ProfileSession(
        {
            "chrome": _html("Just a moment...", status=403),
            "chrome136": _html("<html>real page</html>"),
        }
    )
    client = DirectHttpClient(session=session)

    response = asyncio.run(client.get("https://example.invalid/"))
    assert response.status == 200
    assert session.calls == ["chrome", "chrome136"]
    # The working profile is remembered for every later request.
    assert client._preferred == "chrome136"
    asyncio.run(client.get("https://example.invalid/next"))
    assert session.calls[-1] == "chrome136"


def test_http_client_treats_challenge_page_as_challenged():
    session = _ProfileSession(
        {
            "chrome": _html("<title>Just a moment...</title>", status=200),
            "chrome136": _html("<html>real page</html>", status=200),
        }
    )
    client = DirectHttpClient(session=session)

    response = asyncio.run(client.get("https://example.invalid/"))
    assert response.status == 200
    assert "real page" in response.text
    assert session.calls == ["chrome", "chrome136"]


def test_http_client_returns_last_response_when_all_profiles_challenged():
    session = _ProfileSession(
        {
            "chrome": _html("Just a moment...", status=403),
            "chrome136": _html("Just a moment...", status=403),
            "chrome133a": _html("Just a moment...", status=403),
            "safari": _html("Just a moment...", status=403),
        }
    )
    client = DirectHttpClient(session=session)

    response = asyncio.run(client.get("https://example.invalid/"))
    assert response.status == 403
    assert session.calls == ["chrome", "chrome136", "chrome133a", "safari"]


def test_http_client_does_not_fallback_on_bare_403():
    # A plain access denial is not a bot challenge: retrying with other
    # fingerprints would look like evasion and wastes polite request budget.
    session = _ProfileSession(
        {
            "chrome": _html("Forbidden", status=403),
            "chrome136": _html("<html>real page</html>"),
        }
    )
    client = DirectHttpClient(session=session)

    response = asyncio.run(client.get("https://example.invalid/"))
    assert response.status == 403
    assert session.calls == ["chrome"]


def test_http_client_does_not_fallback_on_bare_401():
    session = _ProfileSession(
        {
            "chrome": _html("Unauthorized", status=401),
            "chrome136": _html("<html>real page</html>"),
        }
    )
    client = DirectHttpClient(session=session)

    response = asyncio.run(client.get("https://example.invalid/"))
    assert response.status == 401
    assert session.calls == ["chrome"]


def test_http_client_falls_back_on_cf_mitigated_header():
    session = _ProfileSession(
        {
            "chrome": _html(
                "Forbidden",
                status=403,
                headers={"cf-mitigated": "challenge"},
            ),
            "chrome136": _html("<html>real page</html>"),
        }
    )
    client = DirectHttpClient(session=session)

    response = asyncio.run(client.get("https://example.invalid/"))
    assert response.status == 200
    assert "real page" in response.text
    assert session.calls == ["chrome", "chrome136"]


def test_profile_fallback_attempts_are_charged_to_budget(tmp_path):
    scraper = _listing_scraper(
        tmp_path, inline=True, max_catchup_pages=0, max_forward_pages=1
    )
    session = _ProfileSession(
        {
            "chrome": _html("Just a moment...", status=403),
            "chrome136": _html("Just a moment...", status=403),
            "chrome133a": _html("Just a moment...", status=403),
            "safari": _html("Just a moment...", status=403),
        }
    )
    client = DirectHttpClient(session=session)

    result = asyncio.run(
        scraper.run(client=client, now=lambda: 1000.0, sleep=SleepRecorder())
    )

    # One initial request plus three fallback attempts, all charged.
    assert result["requests"] == 4
    assert session.calls == ["chrome", "chrome136", "chrome133a", "safari"]
    assert result["blocked_until"] == 1000.0 + BLOCKED_403_SECONDS


def test_profile_fallback_stops_when_budget_is_exhausted(tmp_path):
    scraper = _listing_scraper(
        tmp_path,
        inline=True,
        max_catchup_pages=0,
        max_forward_pages=1,
        request_budget_per_cycle=2,
    )
    session = _ProfileSession(
        {
            "chrome": _html("Just a moment...", status=403),
            "chrome136": _html("Just a moment...", status=403),
            "chrome133a": _html("<html>real page</html>"),
            "safari": _html("<html>real page</html>"),
        }
    )
    client = DirectHttpClient(session=session)

    result = asyncio.run(
        scraper.run(client=client, now=lambda: 1000.0, sleep=SleepRecorder())
    )

    # The budget covers the initial call and one fallback; the second
    # fallback is skipped rather than exceeding the cycle cap.
    assert session.calls == ["chrome", "chrome136"]
    assert result["requests"] == 2
    assert result["blocked_until"] == 1000.0 + BLOCKED_403_SECONDS


def test_http_client_restores_saved_profile_and_ignores_invalid():
    session = _ProfileSession({"chrome136": _html("<html>real page</html>")})
    client = DirectHttpClient(session=session)

    client.set_preferred_impersonation("chrome136")
    assert client.preferred_impersonation == "chrome136"
    response = asyncio.run(client.get("https://example.invalid/"))
    assert response.status == 200
    assert session.calls == ["chrome136"]

    # An unknown/legacy profile is ignored rather than breaking the client.
    client.set_preferred_impersonation("netscape")
    assert client.preferred_impersonation == "chrome136"


def test_successful_fallback_profile_is_persisted_and_reused(tmp_path):
    scraper = _listing_scraper(
        tmp_path, inline=True, max_catchup_pages=0, max_forward_pages=1
    )
    first_session = _ProfileSession(
        {
            "chrome": _html("Just a moment...", status=403),
            "chrome136": _html(json.dumps([1])),
        }
    )
    first_client = DirectHttpClient(session=first_session)
    first = asyncio.run(
        scraper.run(client=first_client, now=lambda: 1000.0, sleep=SleepRecorder())
    )
    assert first["persisted"] == 1
    assert first_session.calls == ["chrome", "chrome136"]
    state = load_state(scraper.state_file, "Example")
    assert state["http_impersonation"] == "chrome136"

    second_session = _ProfileSession(
        {
            "chrome": _html("Just a moment...", status=403),
            "chrome136": _html(json.dumps([2])),
        }
    )
    second_client = DirectHttpClient(session=second_session)
    second = asyncio.run(
        scraper.run(client=second_client, now=lambda: 1060.0, sleep=SleepRecorder())
    )
    assert second["persisted"] == 1
    # The saved profile is used first, so no repeated challenge probe.
    assert second_session.calls == ["chrome136"]


def test_999_pauses_origin_with_long_cooldown(tmp_path):
    scraper = _listing_scraper(
        tmp_path, inline=True, max_catchup_pages=0, max_forward_pages=1
    )
    fetcher = FakeFetcher(lambda url: _html("refused", status=999))

    result = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1000.0, sleep=SleepRecorder())
    )

    assert result["blocked_until"] == 1000.0 + BLOCKED_403_SECONDS
    state = load_state(scraper.state_file, "Example")
    assert "access-refused" in state["blocked_reason"]

    # The paused origin is skipped without another request next cycle.
    paused = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1100.0, sleep=SleepRecorder())
    )
    assert paused["skipped"] is True
    assert len(fetcher.calls) == 1


def test_cloudflare_522_pauses_origin_instead_of_failing(tmp_path):
    scraper = _listing_scraper(
        tmp_path, max_catchup_pages=0, max_forward_pages=1
    )
    fetcher = FakeFetcher(lambda url: _html("", status=522))

    result = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1000.0, sleep=SleepRecorder())
    )

    # 522 is retried twice, then paused instead of raised.
    assert result["requests"] == 3
    assert result["blocked_until"] == 1000.0 + BLOCKED_5XX_DEFAULT_SECONDS
    state = load_state(scraper.state_file, "Example")
    assert state["blocked_until"] == 1000.0 + BLOCKED_5XX_DEFAULT_SECONDS
    assert "upstream-unavailable" in state["blocked_reason"]

    # The paused origin is skipped without a single request next cycle.
    paused = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1100.0, sleep=SleepRecorder())
    )
    assert paused["skipped"] is True
    assert len(fetcher.calls) == 3


def test_upstream_500_during_discovery_pauses_origin(tmp_path):
    scraper = _listing_scraper(
        tmp_path, max_catchup_pages=0, max_forward_pages=1
    )
    fetcher = FakeFetcher(lambda url: _html("upstream error", status=500))

    result = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1000.0, sleep=SleepRecorder())
    )

    assert result["requests"] == 3
    assert result["blocked_until"] == 1000.0 + BLOCKED_5XX_DEFAULT_SECONDS
    state = load_state(scraper.state_file, "Example")
    assert "HTTP 500" in state["blocked_reason"]


def test_403_still_pauses_origin_with_long_cooldown(tmp_path):
    scraper = _listing_scraper(
        tmp_path, max_catchup_pages=0, max_forward_pages=1
    )
    fetcher = FakeFetcher(lambda url: _html("nope", status=403))

    result = asyncio.run(
        scraper.run(fetcher=fetcher, now=lambda: 1000.0, sleep=SleepRecorder())
    )

    assert result["blocked_until"] == 1000.0 + BLOCKED_403_SECONDS
    state = load_state(scraper.state_file, "Example")
    assert "access-refused" in state["blocked_reason"]


def test_parse_retry_after_accepts_seconds_and_http_dates():
    assert parse_retry_after("120", 0) == 120
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT", 1445412400) == 80
    assert parse_retry_after("not-a-date", 0) is None


def test_atomic_write_leaves_previous_file_untouched_on_failure(tmp_path):
    target = tmp_path / "snapshot.json"
    target.write_text('[{"url": "old"}]', encoding="utf-8")

    with pytest.raises(TypeError):
        atomic_write_json(target, {"not-json": object()})

    assert json.loads(target.read_text(encoding="utf-8")) == [{"url": "old"}]
    assert list(tmp_path.glob(".*.tmp")) == []


def test_upwork_selection_emits_only_the_newest_recent_card():
    from scraper.upwork_scraper import select_fresh_upwork_jobs

    now = 1_700_000_000.0
    jobs = [
        {"Link": "https://upwork.example/jobs/old", "Posted": "Posted 1 day ago"},
        {"Link": "https://upwork.example/jobs/stale", "Posted": "Posted 20 minutes ago"},
        {"Link": "https://upwork.example/jobs/bumped", "Posted": "Posted 3 minutes ago"},
        {"Link": "https://upwork.example/jobs/fresh", "Posted": "Posted 30 seconds ago"},
        {"Link": "https://upwork.example/jobs/fresher", "Posted": "Posted just now"},
        {"Link": "https://upwork.example/jobs/unknown", "Posted": "Posted on Jan 5"},
    ]

    selected, stats = select_fresh_upwork_jobs(jobs, now=now, max_age_minutes=2)
    assert [job["Link"] for job in selected] == [
        "https://upwork.example/jobs/fresher"
    ]
    assert stats == {
        "candidates": 6,
        "fresh": 2,
        "unseen_fresh": 2,
        "known_skipped": 0,
        "stale_dropped": 3,
        "unknown_posted": 1,
        "emitted": 1,
        "oldest_emitted_seconds": 0.0,
    }

    # A wider window keeps the ranking and still caps the emitted count.
    selected, stats = select_fresh_upwork_jobs(
        jobs, now=now, max_age_minutes=30, limit=2
    )
    assert [job["Link"] for job in selected] == [
        "https://upwork.example/jobs/fresher",
        "https://upwork.example/jobs/fresh",
    ]
    assert stats["stale_dropped"] == 1
    assert stats["emitted"] == 2

    # A 10-minute ceiling (the shipped default) drops the 20-minute card but
    # keeps the 3-minute one.
    selected, stats = select_fresh_upwork_jobs(
        jobs, now=now, max_age_minutes=10, limit=5
    )
    links = [job["Link"] for job in selected]
    assert "https://upwork.example/jobs/stale" not in links
    assert "https://upwork.example/jobs/bumped" in links
    assert stats["stale_dropped"] == 2
    assert stats["emitted"] == 3

    # Already-emitted jobs are skipped so the next-newest unseen card wins.
    selected, stats = select_fresh_upwork_jobs(
        jobs,
        now=now,
        max_age_minutes=10,
        limit=1,
        exclude_urls={"https://upwork.example/jobs/fresher"},
    )
    assert [job["Link"] for job in selected] == [
        "https://upwork.example/jobs/fresh"
    ]
    assert stats["known_skipped"] == 1

    excluded = {
        "https://upwork.example/jobs/fresher",
        "https://upwork.example/jobs/fresh",
        "https://upwork.example/jobs/bumped",
        "https://upwork.example/jobs/stale",
        "https://upwork.example/jobs/old",
        "https://upwork.example/jobs/unknown",
    }
    selected, stats = select_fresh_upwork_jobs(
        jobs, now=now, max_age_minutes=10, exclude_urls=excluded
    )
    assert selected == []
    assert stats["known_skipped"] == 3


def test_upwork_run_persists_seen_urls_across_restart(tmp_path, monkeypatch):
    import scraper.upwork_scraper as upwork

    now = 1_700_000_000.0
    monkeypatch.setattr(upwork, "OUTPUT_FILE", tmp_path / "upwork.json")
    monkeypatch.setattr(upwork, "STATE_FILE", tmp_path / "upwork_state.json")
    monkeypatch.setattr(upwork, "EMITTED_URLS_FILE", tmp_path / "emitted_urls.json")
    monkeypatch.setattr(upwork, "UPWORK_MAX_AGE_MINUTES", 10.0)
    monkeypatch.setattr(
        upwork,
        "scrape_upwork",
        lambda **_kwargs: asyncio.sleep(0, result=[
            {"Link": "https://upwork.example/jobs/a", "Title": "A", "Posted": "Posted just now", "Description": "Description A", "DescriptionSource": "search_card", "Platform": "Upwork"},
            {"Link": "https://upwork.example/jobs/b", "Title": "B", "Posted": "Posted 1 minute ago", "Description": "Description B", "DescriptionSource": "search_card", "Platform": "Upwork"},
        ]),
    )
    monkeypatch.setattr(upwork, "scrape_upwork_details", lambda jobs: asyncio.sleep(0, result=jobs))

    first = asyncio.run(upwork.run(now=now))
    second = asyncio.run(upwork.run(now=now + 60))

    assert first["emitted"] == 1
    assert second["emitted"] == 1
    records = json.loads((tmp_path / "upwork.json").read_text(encoding="utf-8"))
    assert {record["url"] for record in records} == {
        "https://upwork.example/jobs/a",
        "https://upwork.example/jobs/b",
    }
    seen_state = json.loads((tmp_path / "emitted_urls.json").read_text(encoding="utf-8"))
    assert set(seen_state["urls"]) == {record["url"] for record in records}


def test_upwork_drops_job_that_ages_out_during_enrichment(tmp_path, monkeypatch):
    import scraper.upwork_scraper as upwork

    cycle_now = 1_700_000_000.0
    clock = [cycle_now]
    monkeypatch.setattr(upwork, "OUTPUT_FILE", tmp_path / "upwork.json")
    monkeypatch.setattr(upwork, "STATE_FILE", tmp_path / "upwork_state.json")
    monkeypatch.setattr(upwork, "EMITTED_URLS_FILE", tmp_path / "emitted_urls.json")
    monkeypatch.setattr(upwork, "UPWORK_MAX_AGE_MINUTES", 10.0)
    monkeypatch.setattr(
        upwork,
        "scrape_upwork",
        lambda **_kwargs: asyncio.sleep(0, result=[
            {
                "Link": "https://upwork.example/jobs/aging",
                "Title": "Aging job",
                "Posted": "Posted 2 minutes ago",
                "Description": "Description",
                "DescriptionSource": "search_card",
                "Platform": "Upwork",
            }
        ]),
    )

    async def slow_enrichment(jobs):
        clock[0] = cycle_now + 9 * 60
        return jobs

    monkeypatch.setattr(upwork, "scrape_upwork_details", slow_enrichment)

    result = asyncio.run(upwork.run(now=lambda: clock[0]))

    assert result["emitted"] == 0
    assert json.loads((tmp_path / "upwork.json").read_text(encoding="utf-8")) == []


def test_upwork_search_probes_next_page_when_top_pool_has_no_eligible_job(monkeypatch):
    import scraper.upwork_scraper as upwork

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    monkeypatch.setattr(upwork, "upwork_session", lambda: Session())
    monkeypatch.setattr(upwork, "UPWORK_PER_PAGE", 2)
    monkeypatch.setattr(upwork, "UPWORK_ROTATION_MAX_PAGES", 3)
    calls = []

    async def page(_session, _semaphore, *, page, **_kwargs):
        calls.append(page)
        card = {
            "Link": f"https://upwork.example/jobs/{page}",
            "Posted": "Posted 20 minutes ago" if page == 1 else "Posted 1 minute ago",
        }
        return {
            "page": page,
            "url": "",
            "status": 200,
            "error": None,
            "jobs": [card, {**card, "Link": card["Link"] + "-second"}],
            "total": 100,
            "next": "next" if page == 1 else "",
        }

    monkeypatch.setattr(upwork, "fetch_upwork_search_page", page)
    jobs = asyncio.run(
        upwork.scrape_upwork(
            exclude_urls={"https://upwork.example/jobs/already-emitted"},
            now=1_700_000_000.0,
        )
    )
    assert calls == [1, 2]
    assert len(jobs) == 4
