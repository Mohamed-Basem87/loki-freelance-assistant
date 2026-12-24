"""Regression tests for snapshot ingestion in app.adapters.sources.scraper_file.

Covers stat-fingerprint caching, off-event-loop reads/normalization, bounded
LRU dedup, and retry preservation when a snapshot is unchanged.
"""

import asyncio
import builtins
import json
import os
import threading
import time
from collections import OrderedDict

import pytest

from app.adapters.sources.scraper_file import (
    DEFAULT_SEEN_LIMIT,
    LinkedInFileJobSource,
    ScraperFileClient,
)


def test_normalization_failure_retries_unchanged_snapshot(tmp_path):
    snap = _write(tmp_path / "jobs.json", [_record(1)])
    source = _make_source(snap)
    normalize = source._normalize_snapshot

    def fail_once(records):
        source._normalize_snapshot = normalize
        raise RuntimeError("temporary normalization failure")

    source._normalize_snapshot = fail_once
    with pytest.raises(RuntimeError):
        asyncio.run(source.poll())
    assert [job["url"] for job in asyncio.run(source.poll())] == [_url(1)]


def test_cancelled_poll_retries_unchanged_snapshot(tmp_path):
    snap = _write(tmp_path / "jobs.json", [_record(1)])
    source = _make_source(snap)
    normalize = source._normalize_snapshot
    entered = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    def slow_normalize(records):
        entered.set()
        try:
            if not release.wait(5):
                raise TimeoutError("test normalization was not released")
            return normalize(records)
        finally:
            finished.set()

    async def scenario():
        source._normalize_snapshot = slow_normalize
        task = asyncio.create_task(source.poll())
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            release.set()
            assert await asyncio.to_thread(finished.wait, 5)
        source._normalize_snapshot = normalize
        assert [job["url"] for job in await source.poll()] == [_url(1)]

    asyncio.run(scenario())


def _record(index, *, platform="LinkedIn", desc_len=80):
    title = f"Role {index}"
    description = "d" * desc_len
    return {
        "title": title,
        "description": description,
        "raw_text": f"{title}\n\n{description}",
        "source": platform,
        "url": f"https://linkedin.invalid/jobs/view/{index}",
        "company": "Acme",
    }


def _url(index):
    return f"https://linkedin.invalid/jobs/view/{index}"


def _write(path, records):
    path.write_text(json.dumps(records), encoding="utf-8")
    return path


def _make_source(path, *, platform="LinkedIn", seen_limit=None):
    return LinkedInFileJobSource(
        client=ScraperFileClient(file_path=str(path), platform=platform),
        **({"seen_limit": seen_limit} if seen_limit is not None else {}),
    )


@pytest.fixture
def read_counter(monkeypatch):
    """Install an open/json.load counter scoped to one target path."""

    def install(path):
        real_open = builtins.open
        real_load = json.load
        counts = {"opens": 0, "loads": 0}
        target = str(path)

        def tracking_open(file, *args, **kwargs):
            if str(file) == target:
                counts["opens"] += 1
            return real_open(file, *args, **kwargs)

        def tracking_load(*args, **kwargs):
            counts["loads"] += 1
            return real_load(*args, **kwargs)

        monkeypatch.setattr(builtins, "open", tracking_open)
        monkeypatch.setattr(json, "load", tracking_load)
        return counts

    return install


def test_client_caches_by_fingerprint_and_reparses_only_on_change(tmp_path, read_counter):
    snap = _write(tmp_path / "jobs.json", [_record(1)])
    counts = read_counter(snap)
    client = ScraperFileClient(file_path=str(snap), platform="LinkedIn")

    assert [r["url"] for r in client.read()] == [_url(1)]
    first_fp = client.last_fingerprint
    assert first_fp is not None
    assert counts == {"opens": 1, "loads": 1}

    assert [r["url"] for r in client.read()] == [_url(1)]
    assert client.last_fingerprint == first_fp
    assert counts == {"opens": 1, "loads": 1}, "unchanged fingerprint must not read or parse"

    _write(snap, [_record(1), _record(2)])
    assert [r["url"] for r in client.read()] == [_url(1), _url(2)]
    assert client.last_fingerprint != first_fp
    assert counts == {"opens": 2, "loads": 2}


def test_client_invalid_or_missing_snapshot_is_never_cached(tmp_path, read_counter):
    bad = tmp_path / "bad.json"
    bad.write_text('[{"source": "LinkedIn", ', encoding="utf-8")
    counts = read_counter(bad)
    client = ScraperFileClient(file_path=str(bad), platform="LinkedIn")
    assert client.read() == []
    assert client.last_fingerprint is None
    assert client.read() == []
    assert counts == {"opens": 2, "loads": 2}, "malformed file must be retried on next poll"

    _write(bad, [_record(7)])
    assert [r["url"] for r in client.read()] == [_url(7)]
    assert client.last_fingerprint is not None
    assert counts == {"opens": 3, "loads": 3}

    bad.unlink()
    assert client.read() == []
    assert client.last_fingerprint is None


def test_new_job_emitted_once_and_unchanged_snapshot_skips_reads(tmp_path, read_counter):
    snap = _write(tmp_path / "jobs.json", [_record(1)])
    counts = read_counter(snap)
    source = _make_source(snap)
    normalize_calls = []
    real_normalize = source.normalize

    def counting_normalize(record):
        normalize_calls.append(record["url"])
        return real_normalize(record)

    source.normalize = counting_normalize

    first = asyncio.run(source.poll())
    assert [job["url"] for job in first] == [_url(1)]
    assert counts == {"opens": 1, "loads": 1}
    assert normalize_calls == [_url(1)]
    asyncio.run(source.mark_seen(first[0]))

    for _ in range(3):
        assert asyncio.run(source.poll()) == []
    assert counts == {"opens": 1, "loads": 1}, "unchanged polls must not read/parse the file"
    assert normalize_calls == [_url(1)], "unchanged polls must not normalize"

    _write(snap, [_record(2), _record(1)])
    second = asyncio.run(source.poll())
    assert [job["url"] for job in second] == [_url(2)]
    assert counts == {"opens": 2, "loads": 2}
    assert normalize_calls == [_url(1), _url(2), _url(1)]


def test_failed_job_retried_on_unchanged_snapshot_until_mark_seen(tmp_path, read_counter):
    snap = _write(tmp_path / "jobs.json", [_record(1), _record(2), _record(3)])
    counts = read_counter(snap)
    source = _make_source(snap)

    def forbid_normalize(_record):
        raise AssertionError("unchanged snapshot must not normalize")

    first = asyncio.run(source.poll())
    assert [job["url"] for job in first] == [_url(1), _url(2), _url(3)]
    asyncio.run(source.mark_seen(first[0]))
    asyncio.run(source.mark_seen(first[1]))
    # first[2] failed processing -> never mark_seen.

    source.normalize = forbid_normalize
    for _ in range(4):
        assert [job["url"] for job in asyncio.run(source.poll())] == [_url(3)]
    assert counts == {"opens": 1, "loads": 1}

    failed = asyncio.run(source.poll())[0]
    asyncio.run(source.mark_seen(failed))
    assert asyncio.run(source.poll()) == []
    assert counts == {"opens": 1, "loads": 1}


def test_atomic_replacement_with_new_inode_is_detected(tmp_path, read_counter):
    snap = _write(tmp_path / "jobs.json", [_record(1)])
    counts = read_counter(snap)
    source = _make_source(snap)
    assert [j["url"] for j in asyncio.run(source.poll())] == [_url(1)]
    asyncio.run(source.mark_seen({"url": _url(1)}))
    assert asyncio.run(source.poll()) == []

    old_inode = os.stat(snap).st_ino
    temp = tmp_path / "jobs.json.tmp"
    _write(temp, [_record(2), _record(1)])
    os.replace(temp, snap)
    assert os.stat(snap).st_ino != old_inode, "test requires a distinct inode"

    jobs = asyncio.run(source.poll())
    assert [j["url"] for j in jobs] == [_url(2)]
    assert counts["opens"] == 2
    asyncio.run(source.mark_seen(jobs[0]))
    assert asyncio.run(source.poll()) == []
    assert counts["opens"] == 2


def test_malformed_snapshot_returns_empty_then_recovers(tmp_path, read_counter):
    snap = _write(tmp_path / "jobs.json", [_record(1)])
    counts = read_counter(snap)
    source = _make_source(snap)
    first = asyncio.run(source.poll())
    asyncio.run(source.mark_seen(first[0]))
    assert asyncio.run(source.poll()) == []

    snap.write_text('[{"source": "LinkedIn", "url": ', encoding="utf-8")
    assert asyncio.run(source.poll()) == []
    # Malformed read must be retried, not cached as an unchanged fingerprint.
    assert counts["opens"] >= 2
    before_repair = counts["opens"]
    assert asyncio.run(source.poll()) == []
    assert counts["opens"] == before_repair + 1

    _write(snap, [_record(1), _record(2)])
    jobs = asyncio.run(source.poll())
    assert [j["url"] for j in jobs] == [_url(2)]
    asyncio.run(source.mark_seen(jobs[0]))
    assert asyncio.run(source.poll()) == []


def test_missing_file_at_startup_then_created_later(tmp_path):
    snap = tmp_path / "jobs.json"
    source = _make_source(snap)
    assert asyncio.run(source.poll()) == []
    assert source._client.last_fingerprint is None

    _write(snap, [_record(1)])
    jobs = asyncio.run(source.poll())
    assert [j["url"] for j in jobs] == [_url(1)]
    asyncio.run(source.mark_seen(jobs[0]))
    assert asyncio.run(source.poll()) == []

    _write(snap, [_record(1), _record(2)])
    assert [j["url"] for j in asyncio.run(source.poll())] == [_url(2)]


def test_bounded_seen_cache_evicts_old_identities_and_mark_seen_updates_recency(tmp_path):
    snap = _write(tmp_path / "jobs.json", [_record(1), _record(2), _record(3)])
    source = _make_source(snap, seen_limit=2)
    assert isinstance(source._seen, OrderedDict)
    assert DEFAULT_SEEN_LIMIT >= 50_000

    first = asyncio.run(source.poll())
    assert [j["url"] for j in first] == [_url(1), _url(2), _url(3)]
    # Mark 1, then 2, then touch 1 again -> recency order [2, 1]; 3 pending.
    asyncio.run(source.mark_seen({"url": _url(1)}))
    asyncio.run(source.mark_seen({"url": _url(2)}))
    asyncio.run(source.mark_seen({"url": _url(1)}))
    assert list(source._seen) == [_url(2), _url(1)]

    # 3 is emitted (failed), then marking it evicts least-recently-used 2.
    assert [j["url"] for j in asyncio.run(source.poll())] == [_url(3)]
    asyncio.run(source.mark_seen({"url": _url(3)}))
    assert list(source._seen) == [_url(1), _url(3)]
    assert len(source._seen) == 2


def test_seen_payloads_released_and_lru_eviction_does_not_reemit(tmp_path):
    """Only pending payloads stay in memory; LRU eviction is safe because
    durable Postgres is authoritative for job identity/processing state."""
    snap = _write(tmp_path / "jobs.json", [_record(1), _record(2), _record(3)])
    source = _make_source(snap, seen_limit=2)
    initial = asyncio.run(source.poll())
    assert len(initial) == 3
    for job in initial:
        asyncio.run(source.mark_seen(job))
    assert list(source._seen) == [_url(2), _url(3)]
    assert source._pending == {}, "seen job payloads must be released, not pinned"

    # Evicting _url(1) from the LRU does not re-emit it on unchanged polls
    # (which would only cause a redundant durable get_job() query).
    for _ in range(3):
        assert asyncio.run(source.poll()) == []

    # A failed job stays pending until mark_seen, then its payload is released.
    _write(snap, [_record(1), _record(2), _record(3), _record(4)])
    changed = asyncio.run(source.poll())
    assert [j["url"] for j in changed] == [_url(1), _url(4)]
    asyncio.run(source.mark_seen({"url": _url(4)}))
    assert [j["url"] for j in asyncio.run(source.poll())] == [_url(1)]
    assert len(source._pending) == 1


def test_poll_does_not_block_event_loop_on_large_snapshot(tmp_path):
    records = [_record(i, desc_len=1500) for i in range(2500)]
    snap = _write(tmp_path / "large.json", records)
    tick = 0.005

    async def ticker(stop):
        lags = []
        last = time.perf_counter()
        while not stop.is_set():
            await asyncio.sleep(tick)
            now = time.perf_counter()
            lags.append(max(0.0, (now - last) - tick))
            last = now
        return lags

    async def scenario():
        stop = asyncio.Event()
        probe = asyncio.create_task(ticker(stop))
        await asyncio.sleep(0)
        # Fresh source/client each iteration forces a full file read + parse +
        # normalization (the expensive path that used to block the loop).
        for _ in range(3):
            jobs = await _make_source(snap).poll()
            assert len(jobs) == len(records)
        stop.set()
        return await probe

    lags = asyncio.run(scenario())
    assert lags, "ticker must have sampled the loop"
    assert max(lags) < 0.08, f"event loop blocked for {max(lags):.4f}s"


def test_poll_does_not_retain_a_duplicate_raw_record_cache(tmp_path, read_counter):
    """FileJobSource keeps only one snapshot cache (normalized jobs), not both
    raw parsed records and normalized jobs."""
    snap = _write(tmp_path / "jobs.json", [_record(1), _record(2)])
    counts = read_counter(snap)
    source = _make_source(snap)

    first = asyncio.run(source.poll())
    assert [j["url"] for j in first] == [_url(1), _url(2)]
    assert source._client.last_fingerprint is not None
    assert source._client._cache_records is None
    assert counts == {"opens": 1, "loads": 1}

    asyncio.run(source.mark_seen(first[0]))
    assert [j["url"] for j in asyncio.run(source.poll())] == [_url(2)]
    assert counts == {"opens": 1, "loads": 1}

    # Direct client.read() calls remain cached as before.
    assert [r["url"] for r in source._client.read()] == [_url(1), _url(2)]
    assert counts == {"opens": 2, "loads": 2}
    assert [r["url"] for r in source._client.read()] == [_url(1), _url(2)]
    assert counts == {"opens": 2, "loads": 2}


def test_blank_identity_warning_and_batch_dedup_preserved(tmp_path, capsys):
    snap = _write(
        tmp_path / "jobs.json",
        [
            _record(1),
            _record(1),
            {"title": "No URL", "description": "x", "source": "LinkedIn", "url": ""},
        ],
    )
    source = _make_source(snap)
    jobs = asyncio.run(source.poll())
    assert [j["url"] for j in jobs] == [_url(1)]
    assert "skipping snapshot record without a URL/identity" in capsys.readouterr().out
