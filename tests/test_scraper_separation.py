"""Contract tests for independent LinkedIn/Wuzzuf scraper outputs."""
import asyncio
import json


def test_platform_scrapers_have_separate_runtime_files():
    from scraper.linkedin_scraper import (
        OUTPUT_FILE as linkedin_output,
        SEEN_STATE_FILE as linkedin_seen,
        build_linkedin_search_url,
    )
    from scraper.wuzzuf_scraper import (
        OUTPUT_FILE as wuzzuf_output,
        SEEN_STATE_FILE as wuzzuf_seen,
        build_wuzzuf_search_url,
    )

    assert linkedin_output != wuzzuf_output
    assert linkedin_seen != wuzzuf_seen
    assert linkedin_output.parent == wuzzuf_output.parent
    assert "sortBy=DD" in build_linkedin_search_url()
    assert build_wuzzuf_search_url().startswith("https://wuzzuf.net/search/jobs")


def test_file_source_config_reads_platform_specific_snapshots():
    from app.infra.runtime_config import JOB_SOURCES

    settings = {source.id: source.settings for source in JOB_SOURCES}
    assert settings["linkedin"]["file_path"] == "scraper/linkedin_jobs.json"
    assert settings["wuzzuf"]["file_path"] == "scraper/wuzzuf_jobs.json"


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


def test_legacy_launcher_runs_both_independent_scrapers(monkeypatch):
    import scraper.scraper as launcher

    invoked = []

    async def linkedin():
        invoked.append("linkedin")
        return []

    async def wuzzuf():
        invoked.append("wuzzuf")
        return []

    monkeypatch.setattr(launcher, "run_linkedin", linkedin)
    monkeypatch.setattr(launcher, "run_wuzzuf", wuzzuf)

    assert asyncio.run(launcher.main()) == [[], []]
    assert set(invoked) == {"linkedin", "wuzzuf"}
