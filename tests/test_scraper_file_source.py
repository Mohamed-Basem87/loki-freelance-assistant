"""app.adapters.sources.scraper_file tests: JSON-snapshot JobSources.

The adapters are configuration-free: a ScraperFileClient reads one
platform's slice of the scraper's jobs_results.json snapshot and
FileJobSource drives poll()/normalize()/mark_seen() exactly like the
in-process source_worker expects. No config or network is touched here
(links resolve against a tmp_path JSON file).
"""

import asyncio
import json

import pytest

from app.adapters.sources.scraper_file import (
    FreelancerFileJobSource,
    KafiilFileJobSource,
    LinkedInFileJobSource,
    MostaqlFileJobSource,
    NafezlyFileJobSource,
    ScraperFileClient,
    WuzzufFileJobSource,
)


def _record(title="Senior Backend Engineer", platform="LinkedIn",
            url="https://linkedin.invalid/jobs/view/1", company="Acme"):
    return {
        "title": title,
        "description": "A detailed job description.",
        "raw_text": f"{title}\n\nA detailed job description.",
        "source": platform,
        "url": url,
        "company": company,
    }


def _write_snapshot(path, records):
    path.write_text(json.dumps(records), encoding="utf-8")
    return path


def test_client_filters_platform_and_tolerates_garbage(tmp_path):
    snap = _write_snapshot(
        tmp_path / "jobs_results.json",
        [
            _record(platform="LinkedIn", url="https://linkedin.invalid/jobs/view/1"),
            _record(platform="Wuzzuf", url="https://wuzzuf.invalid/job/2"),
            None,
            {"source": "WUZZUF", "title": "Mixed case", "url": "https://wuzzuf.invalid/job/3"},
        ],
    )
    client = ScraperFileClient(file_path=str(snap), platform="Wuzzuf")
    records = client.read()
    assert [r["url"] for r in records] == [
        "https://wuzzuf.invalid/job/2",
        "https://wuzzuf.invalid/job/3",
    ]


def test_client_missing_file_returns_empty(tmp_path):
    client = ScraperFileClient(
        file_path=str(tmp_path / "does_not_exist.json"), platform="LinkedIn"
    )
    assert client.read() == []


def test_client_invalid_json_returns_empty(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("this is not json", encoding="utf-8")
    client = ScraperFileClient(file_path=str(bad), platform="LinkedIn")
    assert client.read() == []


def test_poll_returns_only_this_platforms_normalized_records(tmp_path):
    snap = _write_snapshot(
        tmp_path / "jobs_results.json",
        [
            _record(platform="LinkedIn", url="https://linkedin.invalid/jobs/view/1"),
            _record(platform="Wuzzuf", url="https://wuzzuf.invalid/job/2"),
        ],
    )
    source = WuzzufFileJobSource(
        client=ScraperFileClient(file_path=str(snap), platform="Wuzzuf")
    )
    jobs = asyncio.run(source.poll())
    assert [job["url"] for job in jobs] == ["https://wuzzuf.invalid/job/2"]
    job = jobs[0]
    assert job["identity_source"] == "wuzzuf"
    assert job["job_id"] == job["url"]
    assert job["source"] == "Wuzzuf"
    assert job["title"] == "Senior Backend Engineer"
    assert job["company"] == "Acme"


def test_normalize_falls_back_to_built_raw_text(tmp_path):
    snap = _write_snapshot(
        tmp_path / "jobs_results.json",
        [{"source": "LinkedIn", "title": "DevOps", "description": "Ops work.", "url": "https://linkedin.invalid/jobs/view/9"}],
    )
    source = LinkedInFileJobSource(
        client=ScraperFileClient(file_path=str(snap), platform="LinkedIn")
    )
    job = asyncio.run(source.poll())[0]
    assert job["raw_text"] == "DevOps\n\nOps work."
    assert job["identity_source"] == "linkedin"


def test_poll_skips_already_seen_jobs(tmp_path):
    snap = _write_snapshot(
        tmp_path / "jobs_results.json",
        [_record(url="https://linkedin.invalid/jobs/view/7")],
    )
    source = LinkedInFileJobSource(
        client=ScraperFileClient(file_path=str(snap), platform="LinkedIn")
    )
    assert len(asyncio.run(source.poll())) == 1
    asyncio.run(source.mark_seen({"url": "https://linkedin.invalid/jobs/view/7"}))
    assert asyncio.run(source.poll()) == []


def test_poll_dedupes_duplicate_urls_in_one_batch(tmp_path):
    snap = _write_snapshot(
        tmp_path / "jobs_results.json",
        [
            _record(url="https://linkedin.invalid/jobs/view/3"),
            _record(url="https://linkedin.invalid/jobs/view/3"),
        ],
    )
    source = LinkedInFileJobSource(
        client=ScraperFileClient(file_path=str(snap), platform="LinkedIn")
    )
    jobs = asyncio.run(source.poll())
    assert len(jobs) == 1
    assert jobs[0]["url"] == "https://linkedin.invalid/jobs/view/3"


def test_identity_source_matches_source_id():
    assert LinkedInFileJobSource(
        client=ScraperFileClient(file_path="unused.json", platform="LinkedIn")
    ).identity_source == "linkedin"
    assert WuzzufFileJobSource(
        client=ScraperFileClient(file_path="unused.json", platform="Wuzzuf")
    ).identity_source == "wuzzuf"
    for source_class, platform in (
        (MostaqlFileJobSource, "Mostaql"),
        (KafiilFileJobSource, "Kafiil"),
        (FreelancerFileJobSource, "Freelancer"),
        (NafezlyFileJobSource, "Nafezly"),
    ):
        source = source_class(
            client=ScraperFileClient(file_path="unused.json", platform=platform)
        )
        assert source.identity_source == source.id
        assert source.id == platform.lower()


def test_direct_platform_adapter_delivers_through_source_worker(tmp_path):
    from app.wiring.source_worker import SourceWorker

    snap = _write_snapshot(
        tmp_path / "mostaql_jobs.json",
        [
            _record(
                platform="Mostaql",
                url="https://mostaql.com/project/123",
            )
        ],
    )
    source = MostaqlFileJobSource(
        client=ScraperFileClient(file_path=str(snap), platform="Mostaql")
    )
    delivered = []

    async def process(job, source_arg):
        delivered.append((job, source_arg))

    class _Logger:
        async def log_error(self, source_id, error, uid=""):
            raise AssertionError(f"unexpected error: {error}")

    class _StopAfterOnePoll(Exception):
        pass

    worker = SourceWorker(source, process, interval=0, logger=_Logger())

    async def stop_idle(_duration):
        raise _StopAfterOnePoll

    worker._idle_loop = stop_idle

    async def scenario():
        with pytest.raises(_StopAfterOnePoll):
            await asyncio.wait_for(worker.run(), timeout=5)

    asyncio.run(scenario())

    assert len(delivered) == 1
    job, delivered_source = delivered[0]
    assert delivered_source is source
    assert job["url"] == "https://mostaql.com/project/123"
    assert job["identity_source"] == "mostaql"
    assert job["source"] == "Mostaql"


def test_poll_skips_blank_url_records_instead_of_collapsing_them(tmp_path):
    snap = _write_snapshot(
        tmp_path / "jobs_results.json",
        [
            _record(
                title="No URL one",
                url="",
            ),
            _record(
                title="No URL two",
                url="",
            ),
            _record(
                title="Valid job",
                url="https://linkedin.invalid/jobs/view/4",
            ),
        ],
    )
    source = LinkedInFileJobSource(
        client=ScraperFileClient(file_path=str(snap), platform="LinkedIn")
    )
    jobs = asyncio.run(source.poll())
    assert [job["title"] for job in jobs] == ["Valid job"]


def test_poll_never_emits_jobs_with_a_blank_identity(tmp_path):
    snap = _write_snapshot(
        tmp_path / "jobs_results.json",
        [
            _record(title="Blank", url=""),
            _record(title="Valid", url="https://linkedin.invalid/jobs/view/5"),
        ],
    )
    source = LinkedInFileJobSource(
        client=ScraperFileClient(file_path=str(snap), platform="LinkedIn")
    )
    jobs = asyncio.run(source.poll())
    assert jobs, "valid job must still be produced"
    for job in jobs:
        identity = job.get("job_id") or job.get("uid") or job.get("url")
        assert identity and str(identity).strip() != ""


def test_job_identity_rejects_blank_identity():
    source = LinkedInFileJobSource(
        client=ScraperFileClient(file_path="unused.json", platform="LinkedIn")
    )
    for bad in (None, "", "   "):
        try:
            source.job_identity({"job_id": bad})
        except ValueError:
            continue
        raise AssertionError(f"job_identity accepted a blank identity: {bad!r}")


def test_job_identity_keeps_zero_like_ids():
    source = LinkedInFileJobSource(
        client=ScraperFileClient(file_path="unused.json", platform="LinkedIn")
    )
    assert source.job_identity({"job_id": "0"}) == "0"