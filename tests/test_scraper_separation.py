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
    assert settings["linkedin"]["file_path"] == "database/scraper/linkedin_jobs.json"
    assert settings["wuzzuf"]["file_path"] == "database/scraper/wuzzuf_jobs.json"
    assert settings["mostaql"]["file_path"] == "database/scraper/mostaql_jobs.json"
    assert settings["kafiil"]["file_path"] == "database/scraper/kafiil_jobs.json"
    assert settings["freelancer"]["file_path"] == "database/scraper/freelancer_jobs.json"
    assert settings["nafezly"]["file_path"] == "database/scraper/nafezly_jobs.json"
    for source_id in ("mostaql", "kafiil", "freelancer", "nafezly"):
        assert intervals[source_id] == 60
        assert {cfg.id: cfg.enabled for cfg in JOB_SOURCES}[source_id] is True
    assert intervals["linkedin"] == 300
    assert intervals["wuzzuf"] == 300
    assert {cfg.id: cfg.enabled for cfg in JOB_SOURCES}["freehub"] is False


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
