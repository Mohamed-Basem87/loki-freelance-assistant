"""Contract tests for independent direct scraper outputs and launcher wiring."""
import asyncio
import json

import pytest


def test_platform_scrapers_have_separate_runtime_files(monkeypatch):
    monkeypatch.delenv("SCRAPER_DATA_DIR", raising=False)
    from scraper.freelancer_scraper import (
        OUTPUT_FILE as freelancer_output,
        STATE_FILE as freelancer_state,
    )
    from scraper.kafiil_scraper import (
        OUTPUT_FILE as kafiil_output,
        STATE_FILE as kafiil_state,
    )
    from scraper.linkedin_scraper import (
        OUTPUT_FILE as linkedin_output,
        SEEN_STATE_FILE as linkedin_seen,
        build_linkedin_search_url,
    )
    from scraper.mostaql_scraper import (
        OUTPUT_FILE as mostaql_output,
        STATE_FILE as mostaql_state,
    )
    from scraper.nafezly_scraper import (
        OUTPUT_FILE as nafezly_output,
        STATE_FILE as nafezly_state,
    )
    from scraper.wuzzuf_scraper import (
        OUTPUT_FILE as wuzzuf_output,
        SEEN_STATE_FILE as wuzzuf_seen,
        build_wuzzuf_search_url,
    )

    outputs = {
        linkedin_output,
        wuzzuf_output,
        mostaql_output,
        kafiil_output,
        freelancer_output,
        nafezly_output,
    }
    states = {
        linkedin_seen,
        wuzzuf_seen,
        mostaql_state,
        kafiil_state,
        freelancer_state,
        nafezly_state,
    }
    assert len(outputs) == 6
    assert len(states) == 6
    assert all(path.parent == linkedin_output.parent for path in outputs | states)
    assert linkedin_output.parent.name == "scraper"
    assert linkedin_output.parent.parent.name == "database"
    assert "sortBy=DD" in build_linkedin_search_url()
    assert build_wuzzuf_search_url().startswith("https://wuzzuf.net/search/jobs")


def test_scraper_data_dir_defaults_to_persisted_database_and_is_overridable(
    monkeypatch,
):
    import scraper.common as common

    monkeypatch.delenv("SCRAPER_DATA_DIR", raising=False)
    assert common.scraper_data_dir() == common.PROJECT_ROOT / "database" / "scraper"
    monkeypatch.setenv("SCRAPER_DATA_DIR", "custom/scraper-data")
    assert common.scraper_data_dir() == common.PROJECT_ROOT / "custom" / "scraper-data"


def test_file_source_paths_follow_the_same_data_dir_override(monkeypatch):
    from app.infra.runtime_config import BASE_DIR
    from app.wiring.composition import _resolve_scraper_file_path

    monkeypatch.delenv("SCRAPER_DATA_DIR", raising=False)
    assert _resolve_scraper_file_path(
        "database/scraper/mostaql_jobs.json", "Mostaql"
    ) == str(BASE_DIR / "database" / "scraper" / "mostaql_jobs.json")
    monkeypatch.setenv("SCRAPER_DATA_DIR", "custom/scraper-data")
    assert _resolve_scraper_file_path(
        "database/scraper/mostaql_jobs.json", "Mostaql"
    ) == str(BASE_DIR / "custom" / "scraper-data" / "mostaql_jobs.json")
    absolute = str(BASE_DIR / "explicit" / "jobs.json")
    assert _resolve_scraper_file_path(absolute, "Mostaql") == absolute


def test_file_source_config_reads_platform_specific_snapshots():
    from app.infra.runtime_config import JOB_SOURCES

    settings = {source.id: source.settings for source in JOB_SOURCES}
    intervals = {source.id: source.poll_interval for source in JOB_SOURCES}
    enabled = {cfg.id: cfg.enabled for cfg in JOB_SOURCES}
    assert settings["linkedin"]["file_path"] == "database/scraper/linkedin_jobs.json"
    assert settings["wuzzuf"]["file_path"] == "database/scraper/wuzzuf_jobs.json"
    assert settings["mostaql"]["file_path"] == "database/scraper/mostaql_jobs.json"
    assert settings["kafiil"]["file_path"] == "database/scraper/kafiil_jobs.json"
    assert settings["freelancer"]["file_path"] == "database/scraper/freelancer_jobs.json"
    assert settings["nafezly"]["file_path"] == "database/scraper/nafezly_jobs.json"
    assert settings["upwork"]["file_path"] == "database/scraper/upwork_jobs.json"
    for source_id in ("mostaql", "kafiil", "nafezly", "freelancer"):
        assert intervals[source_id] == 60
        assert enabled[source_id] is True
    assert intervals["linkedin"] == 300
    assert intervals["wuzzuf"] == 300
    assert intervals["upwork"] == 60
    assert enabled["upwork"] is True


def test_freelancer_source_is_its_own_job_source():
    from app.adapters.sources.scraper_file import (
        FreelancerFileJobSource,
        KafiilFileJobSource,
        MostaqlFileJobSource,
        NafezlyFileJobSource,
    )
    from app.infra.runtime_config import JOB_SOURCES

    adapters = {source.id: source.adapter for source in JOB_SOURCES}
    assert "FreelancerFileJobSource" in adapters["freelancer"]
    assert "MostaqlFileJobSource" in adapters["mostaql"]
    assert "KafiilFileJobSource" in adapters["kafiil"]
    assert "NafezlyFileJobSource" in adapters["nafezly"]
    classes = {
        FreelancerFileJobSource,
        KafiilFileJobSource,
        MostaqlFileJobSource,
        NafezlyFileJobSource,
    }
    assert len({cls.__name__ for cls in classes}) == 4


def test_platform_pipeline_writes_its_own_normalized_snapshot(tmp_path):
    from scraper.common import run_platform_pipeline

    async def scenario():
        async def discover():
            return [{
                "Platform": "LinkedIn",
                "Title": "Backend Engineer",
                "Description": "Build APIs",
                "Company": "Example",
                "Link": "https://linkedin.example/jobs/1",
            }]

        async def details(jobs):
            return jobs

        output = tmp_path / "linkedin.json"
        seen = tmp_path / "linkedin-seen.json"
        records = await run_platform_pipeline(
            "LinkedIn", discover, details, output, seen
        )

        assert records == [{
            "title": "Backend Engineer",
            "description": "Build APIs",
            "raw_text": "Backend Engineer\n\nBuild APIs",
            "source": "LinkedIn",
            "url": "https://linkedin.example/jobs/1",
            "company": "Example",
        }]
        assert json.loads(output.read_text(encoding="utf-8")) == records
        assert seen.exists()

    asyncio.run(scenario())


def test_platform_pipeline_drops_stale_listings_but_marks_them_seen(tmp_path):
    from scraper.common import load_seen_keys, run_platform_pipeline

    async def scenario():
        async def discover():
            return [
                {
                    "Platform": "Wuzzuf",
                    "Title": "Fresh Job",
                    "Description": "Fresh",
                    "Company": "Example",
                    "Link": "https://wuzzuf.example/jobs/1",
                    "Posted": "2 hours ago",
                },
                {
                    "Platform": "Wuzzuf",
                    "Title": "Old Job",
                    "Description": "Old",
                    "Company": "Example",
                    "Link": "https://wuzzuf.example/jobs/2",
                    "Posted": "10 days ago",
                },
            ]

        detailed_links = []

        async def details(jobs):
            detailed_links.extend(job["Link"] for job in jobs)
            return jobs

        output = tmp_path / "wuzzuf.json"
        seen = tmp_path / "wuzzuf-seen.json"
        output.write_text(
            json.dumps([
                {"url": "https://wuzzuf.example/jobs/2", "title": "Old Job"},
                {"url": "https://wuzzuf.example/jobs/3", "title": "Other History"},
            ]),
            encoding="utf-8",
        )
        records = await run_platform_pipeline(
            "Wuzzuf", discover, details, output, seen
        )

        # Only the fresh listing is fetched and persisted ...
        assert detailed_links == ["https://wuzzuf.example/jobs/1"]
        assert [record["url"] for record in records] == [
            "https://wuzzuf.example/jobs/1"
        ]
        assert [record["url"] for record in json.loads(output.read_text(encoding="utf-8"))] == [
            "https://wuzzuf.example/jobs/1",
            "https://wuzzuf.example/jobs/3",
        ]
        # ... but the stale id is recorded as seen so it is not re-evaluated.
        assert load_seen_keys(seen) == {
            "Wuzzuf|https://wuzzuf.example/jobs/1",
            "Wuzzuf|https://wuzzuf.example/jobs/2",
        }

    asyncio.run(scenario())


def test_launcher_runs_all_platforms_and_isolates_one_failure(monkeypatch, tmp_path):
    import scraper.scraper as launcher

    invoked = []

    def make_runner(name, failure=False):
        async def runner():
            invoked.append(name)
            if failure:
                raise RuntimeError(f"{name} failed")
            return {"platform": name}
        return runner

    platforms = tuple(
        (name, make_runner(name, failure=(name == "freelancer")), 0)
        for name in ("mostaql", "kafiil", "freelancer", "nafezly", "linkedin", "wuzzuf")
    )
    monkeypatch.setattr(launcher, "PLATFORMS", platforms)

    with pytest.raises(RuntimeError, match="1 platform scraper"):
        asyncio.run(
            launcher.main(now=lambda: 1000.0, state_file=tmp_path / "launcher.json")
        )

    assert set(invoked) == {
        "mostaql", "kafiil", "freelancer", "nafezly", "linkedin", "wuzzuf"
    }
    state = json.loads((tmp_path / "launcher.json").read_text(encoding="utf-8"))
    for name in invoked:
        assert state[f"{name}_last_run_at"] == 1000.0
    assert "freelancer_last_success_at" not in state


def test_launcher_keeps_legacy_cadence_but_runs_direct_platforms_every_tick(
    monkeypatch, tmp_path
):
    import scraper.scraper as launcher

    invoked = []

    def make_runner(name):
        async def runner():
            invoked.append(name)
            return {"platform": name}
        return runner

    platforms = tuple(
        (name, make_runner(name), 300 if name in {"linkedin", "wuzzuf"} else 0)
        for name in ("mostaql", "linkedin", "wuzzuf")
    )
    monkeypatch.setattr(launcher, "PLATFORMS", platforms)
    state_file = tmp_path / "launcher.json"

    asyncio.run(launcher.main(now=lambda: 1000.0, state_file=state_file))
    assert invoked == ["mostaql", "linkedin", "wuzzuf"]

    invoked.clear()
    asyncio.run(launcher.main(now=lambda: 1060.0, state_file=state_file))
    assert invoked == ["mostaql"]

    invoked.clear()
    asyncio.run(launcher.main(now=lambda: 1300.0, state_file=state_file))
    assert invoked == ["mostaql", "linkedin", "wuzzuf"]


def test_launcher_default_platforms_use_guard_bounded_cadence(monkeypatch):
    import scraper.scraper as launcher

    assert [interval for _name, _runner, interval in launcher.PLATFORMS] == [
        0, 0, 0, 0, 0, 300, 180
    ]
    due = launcher._due_platforms({}, 1000.0)
    assert [name for name, _runner in due] == [
        "linkedin", "wuzzuf", "mostaql", "kafiil", "nafezly", "freelancer", "upwork"
    ]


def test_launcher_rate_limit_cooldown_skips_then_recovers(monkeypatch, tmp_path):
    import scraper.common as common
    import scraper.scraper as launcher

    invoked = []
    limit_next = {"linkedin": True}

    def make_runner(name):
        async def runner():
            invoked.append(name)
            if name == "linkedin" and limit_next["linkedin"]:
                limit_next["linkedin"] = False
                common.record_rate_limit("LinkedIn", 429, 0, "HTTP 429")
            return {"platform": name}
        return runner

    platforms = tuple(
        (name, make_runner(name), 0)
        for name in ("mostaql", "linkedin", "wuzzuf")
    )
    monkeypatch.setattr(launcher, "PLATFORMS", platforms)
    state_file = tmp_path / "launcher.json"

    asyncio.run(launcher.main(now=1000.0, state_file=state_file))
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert state["linkedin_cooldown_until"] == 1300.0
    assert state["linkedin_rate_limit_streak"] == 1
    assert state["linkedin_cooldown_reason"] == "HTTP 429"
    assert state["wuzzuf_cooldown_until"] == 0.0

    invoked.clear()
    asyncio.run(launcher.main(now=1060.0, state_file=state_file))
    assert invoked == ["mostaql", "wuzzuf"]

    invoked.clear()
    asyncio.run(launcher.main(now=1301.0, state_file=state_file))
    assert invoked == ["mostaql", "linkedin", "wuzzuf"]
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert state["linkedin_cooldown_until"] == 0.0
    assert state["linkedin_rate_limit_streak"] == 0


def test_launcher_cooldown_escalates_and_honors_retry_after(monkeypatch, tmp_path):
    import scraper.common as common
    import scraper.scraper as launcher

    async def runner():
        common.record_rate_limit("wuzzuf", 429, 900, "HTTP 429")
        return []

    monkeypatch.setattr(
        launcher, "PLATFORMS", (("wuzzuf", runner, 0),)
    )
    state_file = tmp_path / "launcher.json"

    asyncio.run(launcher.main(now=1000.0, state_file=state_file))
    state = json.loads(state_file.read_text(encoding="utf-8"))
    # Retry-After (900s) is honored over the 300s base cooldown.
    assert state["wuzzuf_cooldown_until"] == 1900.0

    asyncio.run(launcher.main(now=1901.0, state_file=state_file))
    state = json.loads(state_file.read_text(encoding="utf-8"))
    # Second consecutive hit: 600s base, still dominated by Retry-After.
    assert state["wuzzuf_rate_limit_streak"] == 2
    assert state["wuzzuf_cooldown_until"] == 2801.0


def test_rate_limited_legacy_run_keeps_last_good_snapshot(tmp_path):
    from scraper.common import (
        clear_rate_limit, record_rate_limit, run_platform_pipeline,
    )

    existing = [{
        "title": "Old Job",
        "description": "Old description",
        "raw_text": "Old Job\n\nOld description",
        "source": "LinkedIn",
        "url": "https://linkedin.example/jobs/old",
        "company": "Acme",
    }]
    output = tmp_path / "linkedin.json"
    seen = tmp_path / "linkedin-seen.json"
    output.write_text(json.dumps(existing), encoding="utf-8")

    async def scenario():
        async def discover():
            record_rate_limit("LinkedIn", 429, 60, "HTTP 429 on search")
            return []

        async def details(jobs):
            return jobs

        try:
            records = await run_platform_pipeline(
                "LinkedIn", discover, details, output, seen
            )
        finally:
            clear_rate_limit("LinkedIn")

        assert records == []
        assert json.loads(output.read_text(encoding="utf-8")) == existing
        assert not seen.exists()

    asyncio.run(scenario())


def test_pipeline_merges_new_records_and_keeps_existing_urls(tmp_path):
    from scraper.common import run_platform_pipeline

    existing = [{
        "title": "Old Job",
        "description": "Old description",
        "raw_text": "Old Job\n\nOld description",
        "source": "LinkedIn",
        "url": "https://linkedin.example/jobs/old",
        "company": "Acme",
    }]
    output = tmp_path / "linkedin.json"
    seen = tmp_path / "linkedin-seen.json"
    output.write_text(json.dumps(existing), encoding="utf-8")

    async def scenario():
        async def discover():
            return [{
                "Platform": "LinkedIn",
                "Title": "Backend Engineer",
                "Description": "Build APIs",
                "Company": "Example",
                "Link": "https://linkedin.example/jobs/new",
            }]

        async def details(jobs):
            return jobs

        records = await run_platform_pipeline(
            "LinkedIn", discover, details, output, seen
        )

        stored = json.loads(output.read_text(encoding="utf-8"))
        assert {record["url"] for record in stored} == {
            "https://linkedin.example/jobs/old",
            "https://linkedin.example/jobs/new",
        }
        assert stored[0]["url"] == "https://linkedin.example/jobs/new"
        assert records[0]["url"] == "https://linkedin.example/jobs/new"

    asyncio.run(scenario())
