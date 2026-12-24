"""Scenario workloads exercising the real Loki implementation components.

Each workload has ``prepare(tmp_path, quick)`` (runs OUTSIDE the measurement
window) and ``run(ctx, counters)`` (measured, sync or async). All files live in
a disposable temp directory; every URL uses ``*.invalid``.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import time
from pathlib import Path

import scraper.direct_common as dc
import scraper.upwork_scraper as upwork
from app.adapters.sources.scraper_file import (
    FreelancerFileJobSource,
    KafiilFileJobSource,
    LinkedInFileJobSource,
    MostaqlFileJobSource,
    NafezlyFileJobSource,
    ScraperFileClient,
    UpworkFileJobSource,
    WuzzufFileJobSource,
)
from app.services import state as state_module
from app.wiring import scraper_scheduler

from benchmarks import fixtures
from benchmarks.instrument import Counters

SOURCE_CLASSES = {
    "LinkedIn": LinkedInFileJobSource,
    "Wuzzuf": WuzzufFileJobSource,
    "Mostaql": MostaqlFileJobSource,
    "Kafiil": KafiilFileJobSource,
    "Freelancer": FreelancerFileJobSource,
    "Nafezly": NafezlyFileJobSource,
    "Upwork": UpworkFileJobSource,
}


class Ledger:
    """Tracks published job identities, duplicates, misses and simulated latency."""

    def __init__(self, counters: Counters):
        self.c = counters
        self.discovered: dict[str, float] = {}
        self.expected: dict[str, int] = {}
        self.emitted: dict[str, int] = {}
        self._run_start = time.perf_counter()
        self._epoch: float | None = None

    def expect(self, identity: str, discovered_ts: float = 0.0, count: int = 1):
        self.expected[identity] = count
        if discovered_ts:
            self.discovered[identity] = discovered_ts
            self._epoch = (
                discovered_ts
                if self._epoch is None
                else max(self._epoch, discovered_ts)
            )

    def expect_records(self, records, count: int = 1):
        for rec in records:
            url = rec.get("url") or rec.get("Link") or ""
            self.expect(url, float(rec.get("_discovered_ts") or 0.0), count=count)

    def add(self, jobs):
        # Shift the simulated clock so that the newest fixture discovery aligns
        # with the start of the measured run. Real wall-clock fixture age cancels
        # out; what remains is simulated discovery-to-publish delay caused by the
        # measured workload itself.
        elapsed = time.perf_counter() - self._run_start
        publish_ts = (self._epoch or 0.0) + elapsed
        for job in jobs:
            identity = job.get("url") or job.get("job_id") or job.get("uid")
            if not identity:
                continue
            identity = str(identity)
            self.emitted[identity] = self.emitted.get(identity, 0) + 1
            self.c.jobs_processed += 1
            ts = self.discovered.get(identity)
            if ts:
                latency = max(0.0, publish_ts - ts)
                self.c.simulated_latency_total_s += latency
                self.c.simulated_latency_max_s = max(
                    self.c.simulated_latency_max_s, latency
                )

    def finalize(self):
        self.c.expected_jobs = sum(self.expected.values())
        self.c.duplicates = sum(
            max(0, got - self.expected.get(ident, 0))
            for ident, got in self.emitted.items()
        )
        self.c.missed_jobs = sum(
            max(0, want - self.emitted.get(ident, 0))
            for ident, want in self.expected.items()
        )
        return self


def _make_source(platform: str, path: Path):
    return SOURCE_CLASSES[platform](
        client=ScraperFileClient(file_path=str(path), platform=platform)
    )


def _records_for(platform: str, indices, *, desc_len=480, base_ts=0.0):
    return [
        fixtures.make_record(
            i,
            platform,
            desc_len=desc_len,
            language=("en", "ar", "mixed")[i % 3],
            discovered_ts=base_ts + i * 0.001,
        )
        for i in indices
    ]


async def _poll_and_mark(source, ledger: Ledger):
    jobs = await source.poll()
    ledger.add(jobs)
    for job in jobs:
        await source.mark_seen(job)
    return jobs


# ---------------------------------------------------------------------------
# 1. Empty snapshots
# ---------------------------------------------------------------------------

def prepare_empty(tmp_path: Path, quick: bool):
    missing = tmp_path / "missing.json"
    empty = tmp_path / "empty.json"
    fixtures.write_json(empty, [])
    return {"missing": missing, "empty": empty}


async def run_empty(ctx, c: Counters):
    ledger = Ledger(c)
    for path in (ctx["missing"], ctx["empty"]):
        source = _make_source("LinkedIn", path)
        await _poll_and_mark(source, ledger)
    assert c.jobs_processed == 0
    assert len(c.loop_lag_samples) >= 0
    ledger.finalize()


# ---------------------------------------------------------------------------
# 2. Unchanged snapshots (repeated polls of the same file)
# ---------------------------------------------------------------------------

def prepare_unchanged(tmp_path: Path, quick: bool):
    n = 50 if quick else 200
    polls = 3 if quick else 6
    base_ts = time.time() - 30.0
    records = _records_for("LinkedIn", range(n), desc_len=600, base_ts=base_ts)
    path = tmp_path / "jobs_results.json"
    fixtures.write_json(path, records)
    return {"path": path, "records": records, "polls": polls, "source": _make_source("LinkedIn", path)}


async def run_unchanged(ctx, c: Counters):
    ledger = Ledger(c)
    ledger.expect_records(ctx["records"], count=1)
    for _ in range(ctx["polls"]):
        await _poll_and_mark(ctx["source"], ledger)
    ledger.finalize()
    assert c.jobs_processed == len(ctx["records"])
    assert c.duplicates == 0 and c.missed_jobs == 0


# ---------------------------------------------------------------------------
# 3. Small incremental changes
# ---------------------------------------------------------------------------

def prepare_incremental(tmp_path: Path, quick: bool):
    start = 30 if quick else 100
    rounds = 3 if quick else 5
    per_round = 3
    base_ts = time.time() - 20.0
    initial = _records_for("LinkedIn", range(start), base_ts=base_ts)
    path = tmp_path / "jobs_results.json"
    fixtures.write_json(path, initial)
    updates = [
        _records_for(
            "LinkedIn",
            range(start + r * per_round, start + (r + 1) * per_round),
            base_ts=base_ts + (r + 1) * 0.05,
        )
        for r in range(rounds)
    ]
    return {"path": path, "initial": initial, "updates": updates, "source": _make_source("LinkedIn", path)}


async def run_incremental(ctx, c: Counters):
    ledger = Ledger(c)
    ledger.expect_records(ctx["initial"], count=1)
    all_records = list(ctx["initial"])
    await _poll_and_mark(ctx["source"], ledger)
    for batch in ctx["updates"]:
        all_records.extend(batch)
        fixtures.write_json(ctx["path"], all_records)
        ledger.expect_records(batch, count=1)
        await _poll_and_mark(ctx["source"], ledger)
    ledger.finalize()
    assert c.duplicates == 0 and c.missed_jobs == 0


# ---------------------------------------------------------------------------
# 4. 1000 records per platform (7 platforms)
# ---------------------------------------------------------------------------

def prepare_1000_per_platform(tmp_path: Path, quick: bool):
    n = 100 if quick else 1000
    base_ts = time.time() - 60.0
    records = []
    for p_idx, platform in enumerate(fixtures.PLATFORMS):
        records.extend(
            _records_for(
                platform,
                range(p_idx * 100_000, p_idx * 100_000 + n),
                desc_len=520,
                base_ts=base_ts + p_idx * 0.1,
            )
        )
    path = tmp_path / "jobs_results.json"
    fixtures.write_json(path, records)
    sources = [_make_source(p, path) for p in fixtures.PLATFORMS]
    return {"path": path, "records": records, "sources": sources}


async def run_1000_per_platform(ctx, c: Counters):
    ledger = Ledger(c)
    ledger.expect_records(ctx["records"], count=1)
    for source in ctx["sources"]:
        await _poll_and_mark(source, ledger)
    ledger.finalize()
    assert c.duplicates == 0 and c.missed_jobs == 0


# ---------------------------------------------------------------------------
# 5. Large Upwork history: _merge_snapshot + atomic_write_json + Upwork poll
# ---------------------------------------------------------------------------

def prepare_upwork_history(tmp_path: Path, quick: bool):
    existing_n = 600 if quick else 4000
    fresh_n = 5 if quick else 25
    base_ts = time.time() - 120.0
    existing = [
        fixtures.upwork_record(i, desc_len=550, discovered_ts=base_ts + i * 0.0005)
        for i in range(existing_n)
    ]
    # Include a few duplicate URLs in the fresh batch to exercise dedup.
    fresh = [
        fixtures.upwork_record(
            existing_n + i, desc_len=700, discovered_ts=time.time() - 0.5
        )
        for i in range(fresh_n)
    ]
    fresh.append(dict(existing[0]))
    fresh.append(dict(existing[existing_n // 2]))
    return {
        "existing": existing,
        "fresh": fresh,
        "snapshot": tmp_path / "upwork_jobs.json",
        "source_snapshot": tmp_path / "jobs_results.json",
    }


async def run_upwork_history(ctx, c: Counters):
    ledger = Ledger(c)
    merged = upwork._merge_snapshot(ctx["existing"], ctx["fresh"])
    dc.atomic_write_json(ctx["snapshot"], merged)
    normalized = []
    for rec in merged:
        normalized.append(
            {
                "title": rec.get("Title", ""),
                "description": rec.get("Description", ""),
                "raw_text": f"{rec.get('Title', '')}\n\n{rec.get('Description', '')}",
                "source": "Upwork",
                "url": rec.get("Link") or rec.get("url") or "",
                "company": rec.get("Company", ""),
                "_discovered_ts": rec.get("_discovered_ts", 0.0),
            }
        )
    fixtures.write_json(ctx["source_snapshot"], normalized)
    ledger.expect_records(normalized, count=1)
    source = _make_source("Upwork", ctx["source_snapshot"])
    await _poll_and_mark(source, ledger)
    ledger.finalize()
    assert c.duplicates == 0 and c.missed_jobs == 0


# ---------------------------------------------------------------------------
# 6. Long multilingual descriptions (up to 200k chars)
# ---------------------------------------------------------------------------

def prepare_long_descriptions(tmp_path: Path, quick: bool):
    lengths = [200_000, 150_000, 100_000, 60_000, 25_000, 10_000] if not quick else [200_000, 50_000, 10_000]
    langs = ["en", "ar", "mixed"]
    base_ts = time.time() - 15.0
    records = [
        fixtures.make_record(
            i,
            "LinkedIn",
            desc_len=length,
            language=langs[i % 3],
            discovered_ts=base_ts + i * 0.01,
        )
        for i, length in enumerate(lengths)
    ]
    path = tmp_path / "jobs_results.json"
    fixtures.write_json(path, records)
    return {"path": path, "records": records, "out": tmp_path / "large_snapshot.json"}


async def run_long_descriptions(ctx, c: Counters):
    ledger = Ledger(c)
    ledger.expect_records(ctx["records"], count=1)
    source = _make_source("LinkedIn", ctx["path"])
    await _poll_and_mark(source, ledger)
    dc.atomic_write_json(ctx["out"], ctx["records"])
    ledger.finalize()
    assert c.duplicates == 0 and c.missed_jobs == 0


# ---------------------------------------------------------------------------
# 7. Large state file (50k cross-source claims)
# ---------------------------------------------------------------------------

def prepare_large_state(tmp_path: Path, quick: bool):
    claims_n = 5_000 if quick else 50_000
    new_n = 4 if quick else 20
    state_path = tmp_path / "state.json"
    claimed_at = time.time() - 60.0
    fixtures.write_json(
        state_path,
        {"_cross_source_seen": fixtures.make_claims(claims_n, claimed_at=claimed_at)},
    )
    return {"state_path": state_path, "claims_n": claims_n, "new_n": new_n}


async def run_large_state(ctx, c: Counters):
    ledger = Ledger(c)
    original = state_module.STATE_FILE
    state_module.STATE_FILE = ctx["state_path"]
    try:
        mgr = state_module.StateManager()
        mgr.load()
        assert len(mgr.data["_cross_source_seen"]) == ctx["claims_n"]
        for i in range(ctx["new_n"]):
            pid = f"fresh-project-{i:06d}"
            uid = f"fresh-uuid-{i:06d}"
            ledger.expect(pid)
            assert mgr.claim_cross_source_project(pid, uid) is True
            # Idempotent retry from the same job_uuid: no save.
            assert mgr.claim_cross_source_project(pid, uid) is True
            # Conflicting claimant: rejected, no save.
            assert mgr.claim_cross_source_project(pid, "different-uuid") is False
            ledger.add([{"url": pid}])
        mgr.load()  # state reload after writes
        assert len(mgr.data["_cross_source_seen"]) == ctx["claims_n"] + ctx["new_n"]
        mgr.save()
        ledger.finalize()
        assert c.duplicates == 0 and c.missed_jobs == 0
    finally:
        state_module.STATE_FILE = original


# ---------------------------------------------------------------------------
# 8. Multiple simultaneous source updates (7 platforms)
# ---------------------------------------------------------------------------

def prepare_simultaneous(tmp_path: Path, quick: bool):
    per_platform = 60 if quick else 300
    rounds = 2 if quick else 4
    increment = 5
    base_ts = time.time() - 30.0
    files = {}
    sources = {}
    all_records = {}
    for p_idx, platform in enumerate(fixtures.PLATFORMS):
        path = tmp_path / f"{platform.lower()}_jobs.json"
        records = _records_for(
            platform,
            range(p_idx * 100_000, p_idx * 100_000 + per_platform),
            desc_len=450,
            base_ts=base_ts + p_idx * 0.01,
        )
        fixtures.write_json(path, records)
        files[platform] = path
        sources[platform] = _make_source(platform, path)
        all_records[platform] = records
    updates = {}
    for r in range(rounds):
        round_updates = {}
        for p_idx, platform in enumerate(fixtures.PLATFORMS):
            start = p_idx * 100_000 + per_platform + r * increment
            round_updates[platform] = _records_for(
                platform, range(start, start + increment), base_ts=time.time() - 0.2
            )
        updates[r] = round_updates
    return {
        "files": files,
        "sources": sources,
        "all_records": all_records,
        "updates": updates,
        "rounds": rounds,
    }


async def run_simultaneous(ctx, c: Counters):
    ledger = Ledger(c)
    for records in ctx["all_records"].values():
        ledger.expect_records(records, count=1)
    for source in ctx["sources"].values():
        await _poll_and_mark(source, ledger)
    for r in range(ctx["rounds"]):
        for platform, batch in ctx["updates"][r].items():
            ctx["all_records"][platform].extend(batch)
            fixtures.write_json(ctx["files"][platform], ctx["all_records"][platform])
            ledger.expect_records(batch, count=1)
        await asyncio.gather(
            *(_poll_and_mark(src, ledger) for src in ctx["sources"].values())
        )
    ledger.finalize()
    assert c.duplicates == 0 and c.missed_jobs == 0


# ---------------------------------------------------------------------------
# 9. Retry / restart (failed job not mark_seen, state reload)
# ---------------------------------------------------------------------------

def prepare_retry_restart(tmp_path: Path, quick: bool):
    n = 80 if quick else 400
    base_ts = time.time() - 25.0
    records = _records_for("LinkedIn", range(n), desc_len=400, base_ts=base_ts)
    path = tmp_path / "jobs_results.json"
    fixtures.write_json(path, records)
    state_path = tmp_path / "state.json"
    fixtures.write_json(
        state_path,
        {
            "_cross_source_seen": {
                "restart-project": {
                    "job_uuid": "durable-uuid",
                    "claimed_at": time.time() - 10.0,
                }
            }
        },
    )
    return {"path": path, "records": records, "state_path": state_path}


async def run_retry_restart(ctx, c: Counters):
    ledger = Ledger(c)
    records = ctx["records"]
    half = len(records) // 2
    source = _make_source("LinkedIn", ctx["path"])
    first = await source.poll()
    for job in first:
        ledger.add([job])
    for job in first[:half]:
        await source.mark_seen(job)
    # Simulate a processing failure on the second half: no mark_seen().
    retry = await source.poll()
    assert [j["url"] for j in retry] == [r["url"] for r in records[half:]]
    ledger.add(retry)
    for job in retry:
        await source.mark_seen(job)
    assert await source.poll() == []
    ledger.expect_records(records[:half], count=1)
    ledger.expect_records(records[half:], count=2)
    ledger.finalize()

    # Restart: fresh source instance (empty in-memory _seen) + persisted state.
    original = state_module.STATE_FILE
    state_module.STATE_FILE = ctx["state_path"]
    try:
        mgr = state_module.StateManager()
        mgr.load()
        assert mgr.claim_cross_source_project("restart-project", "durable-uuid") is True
        assert mgr.claim_cross_source_project("restart-project", "other-uuid") is False
        restarted = _make_source("LinkedIn", ctx["path"])
        restart_jobs = await restarted.poll()
        assert len(restart_jobs) == len(records)
    finally:
        state_module.STATE_FILE = original
    assert c.duplicates == 0 and c.missed_jobs == 0
    return {"restart_poll_jobs": len(restart_jobs)}


# ---------------------------------------------------------------------------
# 10. Snapshot merge + atomic writes (repeated fsync-backed snapshots)
# ---------------------------------------------------------------------------

def prepare_snapshot_write(tmp_path: Path, quick: bool):
    existing_n = 200 if quick else 1000
    fresh_n = 5 if quick else 25
    cycles = 2 if quick else 5
    base_ts = time.time() - 10.0
    existing = [
        fixtures.make_record(i, "Mostaql", desc_len=600, language="ar", discovered_ts=base_ts + i * 0.0005)
        for i in range(existing_n)
    ]
    fresh_batches = [
        [
            fixtures.make_record(
                existing_n + r * fresh_n + i,
                "Mostaql",
                desc_len=600,
                language="mixed",
                discovered_ts=base_ts + 5.0 + r,
            )
            for i in range(fresh_n)
        ]
        for r in range(cycles)
    ]
    return {
        "existing": existing,
        "fresh_batches": fresh_batches,
        "path": tmp_path / "mostaql_jobs.json",
    }


async def run_snapshot_write(ctx, c: Counters):
    ledger = Ledger(c)
    current = list(ctx["existing"])
    fixtures.write_json(ctx["path"], current)
    ledger.expect_records(current, count=1)
    ledger.add(current)
    for batch in ctx["fresh_batches"]:
        merged = await _merge_via_direct_scraper(ctx["path"], batch)
        ledger.expect_records(batch, count=1)
        ledger.add(batch)
    # Verify final snapshot respects DirectScraper's configured cap.
    expected_snapshot = len(current) + sum(len(b) for b in ctx["fresh_batches"])
    cap = dc.DEFAULT_SNAPSHOT_MAX_RECORDS
    if cap > 0:
        expected_snapshot = min(expected_snapshot, cap)
    assert len(dc.load_snapshot(ctx["path"])) == expected_snapshot
    ledger.finalize()
    assert c.duplicates == 0 and c.missed_jobs == 0
    return {"merged_records": merged}


async def _merge_via_direct_scraper(path: Path, fresh_batch):
    """Use the real DirectScraper._merge_snapshot (which calls load_snapshot and
    atomic_write_json) without any HTTP client."""
    scraper = dc.DirectScraper(
        platform="Mostaql",
        source_id="mostaql",
        output_file=path,
        state_file=path.with_suffix(".state.json"),
        listing_url=lambda page: "https://mostaql.invalid/page",
        parse_listing=lambda resp: [],
        parse_detail=lambda card, resp: {},
    )
    successes = [({"id": r["url"]}, r) for r in fresh_batch]
    return scraper._merge_snapshot(successes)


# ---------------------------------------------------------------------------
# 11. Scheduler subprocess runner with bounded high-volume output
# ---------------------------------------------------------------------------

def prepare_scheduler_subprocess(tmp_path: Path, quick: bool):
    lines = 400 if quick else 3000
    signals = 6 if quick else 12
    script = tmp_path / "synthetic_scraper.py"
    script.write_text(
        "import json, pathlib, sys\n"
        f"for i in range({lines}):\n"
        '    print(f"Fetched (200) synthetic listing line {i}")\n'
        f"for i in range({signals}):\n"
        '    print(f"[DirectScraper:Synthetic] cycle_end platform=P{i} new=3")\n'
        'pathlib.Path("jobs_results.json").write_text(json.dumps([{"title": "x"}]))\n',
        encoding="utf-8",
    )
    return {"script": script, "workdir": tmp_path, "lines": lines, "signals": signals}


async def run_scheduler_subprocess(ctx, c: Counters):
    ledger = Ledger(c)
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = await scraper_scheduler._run_scraper_once(
            ctx["script"], ctx["workdir"], timeout=60
        )
    captured = buffer.getvalue()
    assert code == 0, f"synthetic child exited with {code}"
    assert f"signals={ctx['signals']}" in captured
    assert (ctx["workdir"] / "jobs_results.json").exists()
    for i in range(ctx["signals"]):
        ledger.expect(f"synthetic-cycle-{i}")
    ledger.add([{"url": f"synthetic-cycle-{i}"} for i in range(ctx["signals"])])
    ledger.finalize()
    assert c.duplicates == 0 and c.missed_jobs == 0
    return {"child_lines": ctx["lines"], "echoed_lines": len(captured.splitlines())}


WORKLOADS = {
    "empty_snapshot": (prepare_empty, run_empty),
    "unchanged_polls": (prepare_unchanged, run_unchanged),
    "small_incremental": (prepare_incremental, run_incremental),
    "records_1000_per_platform": (prepare_1000_per_platform, run_1000_per_platform),
    "large_upwork_history": (prepare_upwork_history, run_upwork_history),
    "long_descriptions": (prepare_long_descriptions, run_long_descriptions),
    "large_state_50k": (prepare_large_state, run_large_state),
    "simultaneous_7_sources": (prepare_simultaneous, run_simultaneous),
    "retry_restart": (prepare_retry_restart, run_retry_restart),
    "snapshot_merge_write": (prepare_snapshot_write, run_snapshot_write),
    "scheduler_subprocess": (prepare_scheduler_subprocess, run_scheduler_subprocess),
}
