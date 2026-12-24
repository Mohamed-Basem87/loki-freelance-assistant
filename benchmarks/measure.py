"""Reproducible baseline/after measurement runner for the Loki optimization.

Examples:
    python -m benchmarks.measure --out benchmarks/measurement.json
    python -m benchmarks.measure --out benchmarks/after_full.json
    python -m benchmarks.measure --quick --out quick.json
    python -m benchmarks.measure --only large_state_50k --iterations 2 --out state.json

All fixtures are generated in disposable temp directories. Environment paths
are redirected into a temp directory *before* app imports, so production data
cannot be read or written.
"""

from __future__ import annotations

import argparse
import asyncio
import atexit
import json
import os
import platform
import shutil
import sys
import tempfile
import time
from pathlib import Path

# Redirect every runtime path to a scratch directory before importing app code.
_SCRATCH = tempfile.mkdtemp(prefix="loki_bench_env_")
atexit.register(lambda: shutil.rmtree(_SCRATCH, ignore_errors=True))
os.environ.update(
    {
        "STATE_FILE_PATH": str(Path(_SCRATCH) / "state.json"),
        "DATABASE_FILE_PATH": str(Path(_SCRATCH) / "loki_bench.db"),
        "HEARTBEAT_FILE_PATH": str(Path(_SCRATCH) / "heartbeat.txt"),
        "SCRAPER_DATA_DIR": str(Path(_SCRATCH) / "scraper"),
        "DATABASE_URL": "postgresql://invalid:invalid@127.0.0.1:1/invalid",
        "REDIS_URL": "redis://127.0.0.1:1/0",
    }
)

from benchmarks import fixtures, import_probe, workloads  # noqa: E402
from benchmarks.instrument import LOOP_TICK_SECONDS, aggregate, run_measured  # noqa: E402


def run_scenario(name: str, prepare, run, *, iterations: int, quick: bool, tick: float):
    samples = []
    extras = []
    for i in range(iterations):
        with tempfile.TemporaryDirectory(prefix=f"loki_bench_{name}_") as tmp:
            ctx = prepare(Path(tmp), quick)
            measured, raw_counters, extra = asyncio.run(
                run_measured(lambda c: run(ctx, c), tick=tick)
            )
            samples.append(measured)
            extras.append(extra or {})
    return {
        "description": (run.__doc__ or "").strip() or name,
        "iterations": iterations,
        "metrics": aggregate(samples),
        "counter_details": {
            k: sorted({json.dumps(e[k], sort_keys=True) for e in extras})
            for k in {key for e in extras for key in e}
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    # Never default to the committed baseline artifacts: a plain invocation
    # must not silently overwrite benchmarks/baseline*.json.
    parser.add_argument("--out", default="benchmarks/measurement.json")
    parser.add_argument("--quick", action="store_true", help="smaller fixtures, 1 iteration")
    parser.add_argument("--iterations", type=int, default=None)
    parser.add_argument("--loop-tick", type=float, default=LOOP_TICK_SECONDS)
    parser.add_argument("--only", nargs="*", default=None, choices=list(workloads.WORKLOADS))
    parser.add_argument("--no-import-probe", action="store_true")
    args = parser.parse_args()

    quick = args.quick
    iterations = args.iterations if args.iterations is not None else (1 if quick else 3)
    if iterations < 1:
        parser.error("--iterations must be >= 1")

    selected = args.only if args.only else list(workloads.WORKLOADS)
    results = {
        "schema": "loki-benchmark/1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "mode": "quick" if quick else "full",
        "iterations": iterations,
        "loop_tick_s": args.loop_tick,
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "processor": platform.processor(),
            "cwd": str(Path.cwd()),
            "isolation": "temp dirs only; STATE_FILE_PATH/DATABASE_FILE_PATH/HEARTBEAT_FILE_PATH/SCRAPER_DATA_DIR redirected",
        },
        "scenarios": {},
    }

    for name in selected:
        prepare, run = workloads.WORKLOADS[name]
        t0 = time.perf_counter()
        entry = run_scenario(
            name, prepare, run, iterations=iterations, quick=quick, tick=args.loop_tick
        )
        entry["driver_wall_s"] = time.perf_counter() - t0
        results["scenarios"][name] = entry
        median = entry["metrics"]["wall_s"]["median"]
        print(
            f"[benchmark] {name:28s} median wall={median:.4f}s "
            f"cpu={entry['metrics']['cpu_s']['median']:.4f}s "
            f"jobs={entry['metrics']['jobs_processed']['median']:.0f}",
            flush=True,
        )

    if not args.no_import_probe:
        with tempfile.TemporaryDirectory(prefix="loki_bench_import_") as tmp:
            env = dict(os.environ)
            env.update(
                {
                    "STATE_FILE_PATH": str(Path(tmp) / "state.json"),
                    "DATABASE_FILE_PATH": str(Path(tmp) / "loki.db"),
                    "HEARTBEAT_FILE_PATH": str(Path(tmp) / "heartbeat.txt"),
                    "SCRAPER_DATA_DIR": str(Path(tmp) / "scraper"),
                }
            )
            results["import_probe"] = {
                "schema": "loki-import-probe/1",
                "python": sys.version.split()[0],
                "modules": [
                    import_probe.probe(m, repetitions=min(iterations, 3), env=env)
                    for m in import_probe.MODULES
                ],
            }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"[benchmark] wrote {out_path}")


if __name__ == "__main__":
    main()
