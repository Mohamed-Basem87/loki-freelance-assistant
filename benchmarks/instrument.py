"""Measurement instrumentation for the benchmark harness.

Wraps the real implementation calls without changing their behavior:
  * ``time.process_time`` CPU seconds and ``time.perf_counter`` wall seconds
  * ``tracemalloc`` peak allocated bytes and ``psutil`` RSS delta
  * bytes written to files (via ``io.open`` handle write interception)
  * snapshot reads/writes, state saves, ``json.dumps`` / ``json.dump`` counts
  * asyncio event-loop lag via a 5ms ticker probe
"""

from __future__ import annotations

import asyncio
import builtins
import io
import json
import time
import tracemalloc
from dataclasses import dataclass, field
from pathlib import Path

import psutil

LOOP_TICK_SECONDS = 0.005


def _preload_targets():
    """Import the modules under test before patching ``io.open`` so import
    side effects (e.g. .pyc writes) never count against workload disk bytes."""
    import app.adapters.sources.scraper_file  # noqa: F401
    import app.services.state  # noqa: F401
    import app.wiring.scraper_scheduler  # noqa: F401
    import scraper.direct_common  # noqa: F401
    import scraper.upwork_scraper  # noqa: F401


_preload_targets()


@dataclass
class Counters:
    disk_bytes_written: int = 0
    write_calls: int = 0
    snapshot_reads: int = 0
    snapshot_writes: int = 0
    state_saves: int = 0
    json_dumps: int = 0
    json_dump: int = 0
    loop_lag_samples: list[float] = field(default_factory=list)
    loop_lag_max_s: float = 0.0
    loop_lag_p95_s: float = 0.0
    jobs_processed: int = 0
    duplicates: int = 0
    missed_jobs: int = 0
    expected_jobs: int = 0
    simulated_latency_total_s: float = 0.0
    simulated_latency_max_s: float = 0.0

    @property
    def state_serializations(self) -> int:
        # StateManager.save() calls json.dumps() twice per save.
        return self.json_dumps

    def as_dict(self) -> dict:
        out = {
            k: v for k, v in self.__dict__.items() if k != "loop_lag_samples"
        }
        out["state_serializations"] = self.state_serializations
        return out


class _CountingFile:
    """Lightweight transparent proxy counting bytes handed to ``write()``."""

    def __init__(self, handle, counters: Counters):
        self._handle = handle
        self._counters = counters
        self._encoding = getattr(handle, "encoding", None) or "utf-8"

    def _count(self, data) -> int:
        if isinstance(data, (bytes, bytearray, memoryview)):
            return len(data)
        try:
            return len(data.encode(self._encoding))
        except Exception:
            return len(str(data).encode("utf-8", "replace"))

    def write(self, data):
        self._counters.disk_bytes_written += self._count(data)
        self._counters.write_calls += 1
        return self._handle.write(data)

    def writelines(self, lines):
        for line in lines:
            self.write(line)
        return None

    def __enter__(self):
        self._handle.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb):
        return self._handle.__exit__(exc_type, exc, tb)

    def __iter__(self):
        return iter(self._handle)

    def __getattr__(self, name):
        return getattr(self._handle, name)


class Instrumentation:
    """Patch file writes and serialization counters for one measured iteration."""

    def __init__(self, counters: Counters | None = None):
        self.counters = counters if counters is not None else Counters()
        self._patches: list[tuple[object, str, object]] = []

    def _patch(self, obj, name: str, replacement):
        self._patches.append((obj, name, getattr(obj, name)))
        setattr(obj, name, replacement)

    def __enter__(self):
        c = self.counters
        real_io_open = io.open
        real_json_dumps = json.dumps
        real_json_dump = json.dump
        write_modes = frozenset("wax+")

        def counting_open(file, mode="r", *args, **kwargs):
            handle = real_io_open(file, mode, *args, **kwargs)
            if any(ch in write_modes for ch in str(mode)):
                return _CountingFile(handle, c)
            return handle

        def counting_dumps(*args, **kwargs):
            c.json_dumps += 1
            return real_json_dumps(*args, **kwargs)

        def counting_dump(*args, **kwargs):
            c.json_dump += 1
            return real_json_dump(*args, **kwargs)

        self._patch(io, "open", counting_open)
        self._patch(builtins, "open", counting_open)
        self._patch(json, "dumps", counting_dumps)
        self._patch(json, "dump", counting_dump)

        # Count real implementation reads/writes on the preloaded modules.
        import app.adapters.sources.scraper_file as sf_module
        import app.services.state as state_module
        import scraper.direct_common as dc_module
        import scraper.upwork_scraper as upwork_module

        def wrap_count(obj, name, counter_field):
            original = getattr(obj, name)

            def wrapper(*args, **kwargs):
                setattr(c, counter_field, getattr(c, counter_field) + 1)
                return original(*args, **kwargs)

            self._patch(obj, name, wrapper)

        wrap_count(sf_module.ScraperFileClient, "read", "snapshot_reads")
        # FileJobSource.poll() uses read_for_poll() on the optimized checkout;
        # count it under the same metric so before/after read counts stay
        # comparable (one client read/path-check per poll).
        if hasattr(sf_module.ScraperFileClient, "read_for_poll"):
            wrap_count(sf_module.ScraperFileClient, "read_for_poll", "snapshot_reads")
        wrap_count(dc_module, "load_snapshot", "snapshot_reads")
        wrap_count(dc_module, "atomic_write_json", "snapshot_writes")
        wrap_count(state_module.StateManager, "save", "state_saves")
        if hasattr(upwork_module, "_load_snapshot"):
            wrap_count(upwork_module, "_load_snapshot", "snapshot_reads")

        return self

    def __exit__(self, exc_type, exc, tb):
        for obj, name, original in reversed(self._patches):
            setattr(obj, name, original)
        self._patches.clear()
        return False


async def _loop_lag_probe(counters: Counters, stop: asyncio.Event, tick: float):
    last = time.perf_counter()
    while not stop.is_set():
        await asyncio.sleep(tick)
        now = time.perf_counter()
        lag = max(0.0, (now - last) - tick)
        counters.loop_lag_samples.append(lag)
        last = now


async def run_measured(workload_fn, *, tick: float = LOOP_TICK_SECONDS):
    """Run ``workload_fn`` under a 5ms loop-lag probe and full instrumentation.

    ``workload_fn`` may be sync or async. It receives a ``Counters`` instance
    and may update the workload-specific counters (jobs_processed, duplicates,
    missed_jobs, expected_jobs, simulated_latency_*).
    """
    counters = Counters()
    proc = psutil.Process()
    stop = asyncio.Event()
    probe = asyncio.create_task(_loop_lag_probe(counters, stop, tick))
    try:
        tracemalloc.start()
        rss_before = proc.memory_info().rss
        cpu_before = time.process_time()
        wall_before = time.perf_counter()
        with Instrumentation(counters):
            result = workload_fn(counters)
            if asyncio.iscoroutine(result) or hasattr(result, "__await__"):
                result = await result
        wall_s = time.perf_counter() - wall_before
        cpu_s = time.process_time() - cpu_before
        rss_delta = proc.memory_info().rss - rss_before
        _, tm_peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
        stop.set()
        await probe

    samples = counters.loop_lag_samples
    if samples:
        ordered = sorted(samples)
        counters.loop_lag_max_s = max(ordered)
        p95_idx = min(len(ordered) - 1, int(0.95 * len(ordered)))
        counters.loop_lag_p95_s = ordered[p95_idx]

    measured = {
        "cpu_s": cpu_s,
        "wall_s": wall_s,
        "tracemalloc_peak_bytes": float(tm_peak),
        "rss_delta_bytes": float(rss_delta),
        "disk_bytes_written": float(counters.disk_bytes_written),
        "write_calls": float(counters.write_calls),
        "snapshot_reads": float(counters.snapshot_reads),
        "snapshot_writes": float(counters.snapshot_writes),
        "state_saves": float(counters.state_saves),
        "state_serializations": float(counters.state_serializations),
        "json_dumps": float(counters.json_dumps),
        "json_dump": float(counters.json_dump),
        "loop_lag_max_s": counters.loop_lag_max_s,
        "loop_lag_p95_s": counters.loop_lag_p95_s,
        "loop_samples": float(len(samples)),
        "jobs_processed": float(counters.jobs_processed),
        "expected_jobs": float(counters.expected_jobs),
        "duplicates": float(counters.duplicates),
        "missed_jobs": float(counters.missed_jobs),
        "simulated_latency_total_s": counters.simulated_latency_total_s,
        "simulated_latency_max_s": counters.simulated_latency_max_s,
    }
    return measured, counters.as_dict(), result


def aggregate(samples: list[dict]) -> dict:
    """Report median and max/tail for every numeric metric."""
    out = {}
    for key in samples[0]:
        values = sorted(s[key] for s in samples)
        n = len(values)
        mid = n // 2
        median = values[mid] if n % 2 else (values[mid - 1] + values[mid]) / 2
        out[key] = {
            "median": median,
            "max": values[-1],
            "min": values[0],
            "samples": values,
        }
    return out
